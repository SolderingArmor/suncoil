"""A collection of NFTs: people mint them until all are gone. Each one is a
token of which exactly one exists. An NFT can be staked: it stays in the
wallet, but cannot be moved, and earns reward tokens."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mint, Mut, Payer, Seed, Signer, TokenAccount, Wallet, account, address_of,
    close_account, create_mint, create_token_account, freeze_tokens, i64, instruction, mint_tokens, now, require,
    set_mint_authority, thaw_tokens, transfer_lamports, u32, u64,
)


@account
class Collection:
    creator: Address
    name: Annotated[str, Max(20)]
    symbol: Annotated[str, Max(10)]
    folder: Annotated[str, Max(100)]  # address of the descriptions, e.g. "https://example.com/cats/"
    price: u64
    limit: u32
    minted: u32
    reward_mint: Address
    per_day: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("collection", self.creator, self.symbol)


@account
class Stake:
    collection: Address
    nft: Address
    owner: Address
    since: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("stake", self.nft)


@instruction
def create(
    creator: Payer, collection: Init[Collection], reward_mint: Mut[Signer], name: Annotated[str, Max(20)],
    symbol: Annotated[str, Max(10)], folder: Annotated[str, Max(100)], price: u64, limit: u32, per_day: u64,
) -> None:
    """``reward_mint`` is a new keypair."""
    collection.creator = creator.key
    collection.name = name
    collection.symbol = symbol
    collection.folder = folder
    collection.price = price
    collection.limit = limit
    collection.reward_mint = reward_mint.key
    collection.per_day = per_day
    create_mint(payer=creator, mint=reward_mint, authority=address_of(collection), decimals=0)


@instruction
def mint(
    buyer: Payer, collection: Mut[Collection], creator: Mut[Wallet], nft: Mut[Signer], tokens: Mut[AnyAccount],
) -> u32:
    """``nft`` is a new keypair. Returns the number of the NFT."""
    require(condition=collection.creator == creator.key, message="wrong creator")
    require(condition=collection.minted < collection.limit, message="sold out")
    collection.minted += 1
    number = collection.minted
    transfer_lamports(source=buyer, target=creator, amount=collection.price)
    create_mint(
        payer=buyer, mint=nft, authority=address_of(collection), decimals=0, freeze_authority=address_of(collection),
        name=f"{collection.name} #{number}", symbol=collection.symbol, uri=f"{collection.folder}{number}.json",
    )
    create_token_account(payer=buyer, account=tokens, owner=buyer, mint=nft)
    mint_tokens(mint=nft, target=tokens, authority=collection, amount=1)
    set_mint_authority(mint=nft, authority=collection, new_authority=None)
    return number


@instruction
def stake(owner: Payer, collection: Collection, stake: Init[Stake], nft: Mint, tokens: Mut[TokenAccount]) -> None:
    require(condition=nft.freeze_authority == address_of(collection), message="not from this collection")
    require(condition=tokens.owner == owner.key and tokens.mint == nft.key and tokens.amount == 1,
            message="not your NFT")
    stake.collection = address_of(collection)
    stake.nft = nft.key
    stake.owner = owner.key
    stake.since = now()
    freeze_tokens(account=tokens, mint=nft, authority=collection)


@instruction
def unstake(
    owner: Payer, collection: Collection, stake: Mut[Stake], nft: Mint, tokens: Mut[TokenAccount],
    reward_mint: Mut[Mint], rewards: Mut[AnyAccount],
) -> u64:
    """Returns the reward. Full days count."""
    require(condition=stake.owner == owner.key and stake.collection == address_of(collection), message="not your stake")
    require(condition=stake.nft == nft.key and tokens.mint == nft.key and tokens.owner == owner.key,
            message="another NFT")
    require(condition=reward_mint.key == collection.reward_mint, message="wrong reward")
    reward = u64(now() - stake.since) // 86_400 * collection.per_day
    thaw_tokens(account=tokens, mint=nft, authority=collection)
    create_token_account(payer=owner, account=rewards, owner=owner, mint=reward_mint)
    mint_tokens(mint=reward_mint, target=rewards, authority=collection, amount=reward)
    close_account(account=stake, target=owner)
    return reward
