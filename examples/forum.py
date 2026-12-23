"""A forum. The posts of a topic are in one account that grows with each post,
so there is room for thousands. Readers can tip a post, and moderators hide
posts and ban people."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Seed, Signer, account, address_of, create_account, i64, instruction,
    lamports_of, minimum_balance, now, read, require, resize, struct, transfer_lamports, u64, write,
)

POST_SIZE: u64 = 32 + 8 + 8 + 1 + 4 + 280  # each post gets the same room, so it is easy to find
MAX_POSTS: u64 = 30_000  # an account can have 10 MB


@struct
class Post:
    author: Address
    written_at: i64
    tips: u64
    is_hidden: bool
    text: Annotated[str, Max(280)]


@account
class Forum:
    owner: Address
    name: Annotated[str, Max(32)]
    topics: u64
    moderators: Annotated[set[Address], Max(10)]
    banned: Annotated[set[Address], Max(100)]

    def seeds(self) -> tuple[Seed, ...]:
        return ("forum", self.name)

    def is_moderator(self, person: Address) -> bool:
        return person == self.owner or person in self.moderators


@account
class Topic:
    forum: Address
    number: u64
    title: Annotated[str, Max(80)]
    posts: Address  # the account with all posts, one after the other
    count: u64
    is_closed: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("topic", self.forum, self.number)

    def place_of(self, posts: AnyAccount, number: u64) -> u64:
        """Where a post begins. All changes of ``posts`` go through this check."""
        require(posts.key == self.posts, "the posts of another topic")
        require(number < self.count, "there is no such post")
        return number * POST_SIZE


@instruction
def create_forum(owner: Payer, forum: Init[Forum], name: Annotated[str, Max(32)]) -> None:
    require(name.strip() != "", "a forum needs a name")
    forum.owner = owner.key
    forum.name = name


@instruction
def set_moderator(owner: Signer, forum: Mut[Forum], person: Address, is_moderator: bool) -> None:
    require(forum.owner == owner.key, "only the owner")
    if is_moderator:
        forum.moderators.add(person)
    else:
        forum.moderators.discard(person)


@instruction
def ban(moderator: Signer, forum: Mut[Forum], person: Address, is_banned: bool) -> None:
    require(forum.is_moderator(moderator.key), "only moderators")
    require(not forum.is_moderator(person), "moderators cannot be banned")
    if is_banned:
        forum.banned.add(person)
    else:
        forum.banned.discard(person)


@instruction
def open_topic(
    author: Payer, forum: Mut[Forum], topic: Init[Topic], posts: Mut[AnyAccount], title: Annotated[str, Max(80)],
) -> u64:
    """Returns the number of the topic. ``posts`` begins empty."""
    require(author.key not in forum.banned, "you are banned")
    require(title.strip() != "", "a topic needs a title")
    topic.forum = address_of(forum)
    topic.number = forum.topics
    topic.title = title
    topic.posts = posts.key
    forum.topics += 1
    create_account(author, posts, 0, seeds=("posts", address_of(topic)))
    return topic.number


@instruction
def write_post(
    author: Mut[Signer], forum: Forum, topic: Mut[Topic], posts: Mut[AnyAccount], text: Annotated[str, Max(280)],
) -> u64:
    """Returns the number of the post. The author pays for its room."""
    require(topic.forum == address_of(forum), "a topic of another forum")
    require(author.key not in forum.banned, "you are banned")
    require(not topic.is_closed, "this topic is closed")
    require(topic.count < MAX_POSTS, "this topic is full")
    require(text.strip() != "", "write something")
    number = topic.count
    topic.count += 1
    place = topic.place_of(posts, number)
    size = topic.count * POST_SIZE
    transfer_lamports(author, posts, minimum_balance(size) - min(minimum_balance(size), lamports_of(posts)))
    resize(posts, size)
    write(posts, place, Post(author.key, now(), 0, False, text))
    return number


@instruction
def tip(reader: Mut[Signer], topic: Topic, posts: Mut[AnyAccount], author: Mut[AnyAccount], number: u64, amount: u64) -> None:
    place = topic.place_of(posts, number)
    post = read(posts, place, Post)
    require(post.author == author.key, "somebody else wrote this")
    require(not post.is_hidden, "this post is hidden")
    post.tips += amount
    write(posts, place, post)
    transfer_lamports(reader, author, amount)


@instruction
def hide(moderator: Signer, forum: Forum, topic: Topic, posts: Mut[AnyAccount], number: u64, is_hidden: bool) -> None:
    """Everybody can still read the bytes, but websites will not show them."""
    require(topic.forum == address_of(forum) and forum.is_moderator(moderator.key), "only moderators")
    place = topic.place_of(posts, number)
    post = read(posts, place, Post)
    post.is_hidden = is_hidden
    write(posts, place, post)


@instruction
def close_topic(moderator: Signer, forum: Forum, topic: Mut[Topic], is_closed: bool) -> None:
    require(topic.forum == address_of(forum) and forum.is_moderator(moderator.key), "only moderators")
    topic.is_closed = is_closed
