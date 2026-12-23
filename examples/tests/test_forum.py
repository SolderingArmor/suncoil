"""Tests for forum.py: an account that grows, bans, tips and wrong accounts."""

import random
from dataclasses import replace
from pathlib import Path

import pytest

from suncoil.client import Address, Keypair, LocalChain, Program, Record, TransactionFailed

NOW = 1_800_000_000
POST_SIZE = 333
MAX_POSTS = 30_000


class Forum:
    def __init__(self, chain: LocalChain, program: Program, name: str = "Gardening") -> None:
        self.chain, self.program, self.owner = chain, program, chain.wallet()
        program.create_forum(owner=self.owner, name=name)
        self.address: Address = program.Forum.address(name=name)

    def posts(self, topic: Address) -> Address:
        return Address.derive(self.program.address, "posts", topic)

    def open(self, author: Keypair, title: str = "Roses") -> Address:
        number = self.program.Forum.at(self.address).topics
        topic: Address = self.program.Topic.address(forum=self.address, number=number)
        self.program.open_topic(author=author, forum=self.address, topic=topic, posts=self.posts(topic), title=title)
        self.chain.advance(slots=1)
        return topic

    def write(self, author: Keypair, topic: Address, text: str, posts: Address | None = None) -> int:
        receipt = self.program.write_post(author=author, forum=self.address, topic=topic, posts=posts or self.posts(topic),
                                          text=text)
        self.chain.advance(slots=1)
        return int(receipt.returned)

    def read(self, topic: Address, number: int) -> Record:
        return self.program.read_struct(address=self.posts(topic), name="Post", offset=number * POST_SIZE)

    def tip(self, reader: Keypair, topic: Address, author: Address, number: int, amount: int = 5000) -> None:
        self.program.tip(reader=reader, topic=topic, posts=self.posts(topic), author=author, number=number, amount=amount)
        self.chain.advance(slots=1)

    def hide(self, moderator: Keypair, topic: Address, number: int, is_hidden: bool = True) -> None:
        self.program.hide(moderator=moderator, forum=self.address, topic=topic, posts=self.posts(topic), number=number,
                          is_hidden=is_hidden)
        self.chain.advance(slots=1)


@pytest.fixture
def forum(chain: LocalChain) -> Forum:
    chain.set_time(NOW)
    return Forum(chain=chain, program=chain.load(Path(__file__).parents[1] / "forum.py"))


def test_writing(forum: Forum) -> None:
    ann, bob = forum.chain.wallet(), forum.chain.wallet()
    topic = forum.open(ann)
    assert forum.write(author=ann, topic=topic, text="How do I cut them?") == 0
    assert forum.write(author=bob, topic=topic, text="In März 🌹") == 1
    first, second = forum.read(topic=topic, number=0), forum.read(topic=topic, number=1)
    assert (first.author, first.text, first.written_at) == (ann.address, "How do I cut them?", NOW)
    assert (second.author, second.text, second.tips, second.is_hidden) == (bob.address, "In März 🌹", 0, False)
    account = forum.chain.account(forum.posts(topic))
    assert account is not None and len(account.data) == 2 * POST_SIZE
    assert account.lamports == forum.chain.minimum_balance(2 * POST_SIZE), "each author paid for their post"


def test_tips(forum: Forum) -> None:
    ann, bob = forum.chain.wallet(), forum.chain.wallet()
    topic = forum.open(ann)
    for text in ("a", "b", "c"):
        forum.write(author=ann, topic=topic, text=text)
    before = forum.chain.balance(ann)
    forum.tip(reader=bob, topic=topic, author=ann.address, number=1)
    forum.tip(reader=bob, topic=topic, author=ann.address, number=1)
    assert forum.chain.balance(ann) == before + 10_000
    assert [forum.read(topic=topic, number=number).tips for number in range(3)] == [0, 10_000, 0]
    with pytest.raises(expected_exception=TransactionFailed, match="somebody else wrote this"):
        forum.tip(reader=bob, topic=topic, author=bob.address, number=1)
    for number in (3, 2**64 - 1, 2**64 // POST_SIZE + 1):
        with pytest.raises(expected_exception=TransactionFailed, match="there is no such post"):
            forum.tip(reader=bob, topic=topic, author=ann.address, number=number)


def test_moderators(forum: Forum) -> None:
    ann, bob, mallory = forum.chain.wallet(), forum.chain.wallet(), forum.chain.wallet()
    program, topic = forum.program, forum.open(mallory)
    forum.write(author=mallory, topic=topic, text="Buy my seeds!")
    with pytest.raises(expected_exception=TransactionFailed, match="only moderators"):
        forum.hide(moderator=ann, topic=topic, number=0)
    with pytest.raises(expected_exception=TransactionFailed, match="only the owner"):
        program.set_moderator(owner=ann, forum=forum.address, person=ann.address, is_moderator=True)
    program.set_moderator(owner=forum.owner, forum=forum.address, person=ann.address, is_moderator=True)
    forum.hide(moderator=ann, topic=topic, number=0)
    with pytest.raises(expected_exception=TransactionFailed, match="this post is hidden"):
        forum.tip(reader=bob, topic=topic, author=mallory.address, number=0)
    forum.hide(moderator=ann, topic=topic, number=0, is_hidden=False)
    forum.tip(reader=bob, topic=topic, author=mallory.address, number=0)

    program.ban(moderator=ann, forum=forum.address, person=mallory.address, is_banned=True)
    with pytest.raises(expected_exception=TransactionFailed, match="you are banned"):
        forum.write(author=mallory, topic=topic, text="Hello")
    with pytest.raises(expected_exception=TransactionFailed, match="you are banned"):
        forum.open(mallory)
    for person in (ann.address, forum.owner.address):
        with pytest.raises(expected_exception=TransactionFailed, match="moderators cannot be banned"):
            program.ban(moderator=ann, forum=forum.address, person=person, is_banned=True)
    program.ban(moderator=ann, forum=forum.address, person=mallory.address, is_banned=False)
    forum.write(author=mallory, topic=topic, text="Sorry")

    program.close_topic(moderator=ann, forum=forum.address, topic=topic, is_closed=True)
    with pytest.raises(expected_exception=TransactionFailed, match="this topic is closed"):
        forum.write(author=bob, topic=topic, text="Hello")


def test_accounts_of_others(forum: Forum) -> None:
    """The owner of one forum has no power in another one."""
    ann = forum.chain.wallet()
    other = Forum(chain=forum.chain, program=forum.program, name="Cooking")
    mine, theirs = forum.open(ann), other.open(ann)
    forum.write(author=ann, topic=mine, text="Hello")
    other.write(author=ann, topic=theirs, text="Hello")
    with pytest.raises(expected_exception=TransactionFailed, match="only moderators"):
        forum.program.hide(moderator=other.owner, forum=other.address, topic=mine, posts=forum.posts(mine), number=0,
                           is_hidden=True)
    with pytest.raises(expected_exception=TransactionFailed, match="a topic of another forum"):
        other.write(author=ann, topic=mine, text="Hello")
    with pytest.raises(expected_exception=TransactionFailed, match="the posts of another topic"):
        forum.write(author=ann, topic=mine, text="Hello", posts=forum.posts(theirs))
    with pytest.raises(TransactionFailed):  # the forum itself as "posts"
        forum.write(author=ann, topic=mine, text="Hello", posts=forum.address)
    with pytest.raises(TransactionFailed):  # the topic has another account for its posts
        number = forum.program.Forum.at(forum.address).topics
        topic = forum.program.Topic.address(forum=forum.address, number=number)
        forum.program.open_topic(author=ann, forum=forum.address, topic=topic, posts=forum.posts(mine), title="Mine")


def test_lamports_sent_before(forum: Forum) -> None:
    """Nobody can block a topic by sending lamports to its address."""
    ann = forum.chain.wallet()
    topic = forum.program.Topic.address(forum=forum.address, number=0)
    forum.chain.airdrop(address=forum.posts(topic), lamports=5_000_000)
    assert forum.open(ann) == topic
    forum.write(author=ann, topic=topic, text="first")
    assert forum.chain.balance(forum.posts(topic)) == 5_000_000
    forum.write(author=ann, topic=topic, text="second")
    assert forum.chain.balance(forum.posts(topic)) == max(5_000_000, forum.chain.minimum_balance(2 * POST_SIZE))


def test_wrong_texts(forum: Forum) -> None:
    ann = forum.chain.wallet()
    topic = forum.open(ann)
    for text in ("", "  \n "):
        with pytest.raises(expected_exception=TransactionFailed, match="write something"):
            forum.write(author=ann, topic=topic, text=text)
    with pytest.raises((TransactionFailed, ValueError)):
        forum.write(author=ann, topic=topic, text="x" * 281)
    forum.write(author=ann, topic=topic, text="x" * 280)
    with pytest.raises(expected_exception=TransactionFailed, match="a topic needs a title"):
        forum.open(author=ann, title="")


def test_a_long_topic(forum: Forum) -> None:
    """Random posts, tips and hidden posts, far beyond the first 10 KB."""
    rng = random.Random(1)
    people = [forum.chain.wallet() for _ in range(4)]
    topic = forum.open(people[0])
    posts: list[tuple[Address, str, int, bool]] = []
    for _ in range(250):
        action = rng.random()
        if action < 0.6 or not posts:
            person = rng.choice(people)
            text = "".join(rng.choices(population="abcäß€🌹 ", k=rng.randint(a=1, b=60))) + "."
            assert forum.write(author=person, topic=topic, text=text) == len(posts)
            posts.append((person.address, text, 0, False))
            continue
        number = rng.randrange(len(posts))
        author, text, tips, is_hidden = posts[number]
        if action < 0.8:
            is_hidden = not is_hidden
            forum.hide(moderator=forum.owner, topic=topic, number=number, is_hidden=is_hidden)
        elif not is_hidden:
            amount = rng.randint(a=1, b=10**6)
            forum.tip(reader=rng.choice([person for person in people if person.address != author]), topic=topic,
                      author=author, number=number, amount=amount)
            tips += amount
        posts[number] = author, text, tips, is_hidden
    found = [forum.read(topic=topic, number=number) for number in range(len(posts))]
    assert [(post.author, post.text, post.tips, post.is_hidden) for post in found] == posts
    assert len(posts) > 100


@pytest.mark.parametrize(argnames="name", argvalues=["", "  "])
def test_a_forum_needs_a_name(forum: Forum, name: str) -> None:
    with pytest.raises(expected_exception=TransactionFailed, match="a forum needs a name"):
        forum.program.create_forum(owner=forum.owner, name=name)


def test_a_full_topic(forum: Forum) -> None:
    ann = forum.chain.wallet()
    topic = forum.open(ann)
    topic_account, posts_account = forum.chain.account(topic), forum.chain.account(forum.posts(topic))
    assert topic_account is not None and posts_account is not None
    # As after 29,999 posts, which would take long to write.
    count = MAX_POSTS - 1
    data = forum.program.Topic.encode(**{**forum.program.Topic.at(topic), "count": count})
    forum.chain.set_account(address=topic,
                            account=replace(topic_account, data=data.ljust(len(topic_account.data), b"\0")))
    size = count * POST_SIZE
    forum.chain.set_account(address=forum.posts(topic), account=replace(posts_account, data=bytes(size),
                                                                        lamports=forum.chain.minimum_balance(size)))
    assert forum.write(author=ann, topic=topic, text="the last one") == count
    with pytest.raises(expected_exception=TransactionFailed, match="this topic is full"):
        forum.write(author=ann, topic=topic, text="one more")
