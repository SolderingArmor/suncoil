"""A picture that everybody paints together, one pixel at a time, as in
Reddit's "r/place". It has 256 x 256 pixels in 16 colors; two pixels share a
byte, so the whole picture takes 32 KB."""

from typing import Annotated

from suncoil import (
    Address, AnyAccount, Exactly, Init, InitIfNeeded, Max, Mut, Payer, Seed, Signer, account, address_of,
    create_account, data_size, emit, event, i64, instruction, lamports_of, minimum_balance, now, read, require, resize,
    transfer_lamports, u8, u64, write,
)

SIZE: u64 = 256
BYTES: u64 = SIZE * SIZE // 2
STEP: u64 = 10_240  # an account can grow by so much in one instruction

Row = Annotated[bytes, Exactly(128)]


@event
class Painted:
    painter: Address
    x: u8
    y: u8
    color: u8


@account
class Canvas:
    owner: Address
    title: Annotated[str, Max(32)]
    pixels: Address  # the account with the picture, row by row
    wait: i64  # seconds between two pixels of a person
    price: u64  # for painting without waiting
    painted: u64
    is_frozen: bool

    def seeds(self) -> tuple[Seed, ...]:
        return ("canvas", self.title)


@account
class Painter:
    canvas: Address
    person: Address
    painted: u64
    next_at: i64

    def seeds(self) -> tuple[Seed, ...]:
        return ("painter", self.canvas, self.person)


@instruction
def create(
    owner: Payer, canvas: Init[Canvas], pixels: Mut[AnyAccount], title: Annotated[str, Max(32)], wait: i64, price: u64,
) -> None:
    """``grow`` is needed three times after this."""
    require(condition=title != "" and wait >= 0, message="a title, and a time to wait")
    canvas.owner = owner.key
    canvas.title = title
    canvas.pixels = pixels.key
    canvas.wait = wait
    canvas.price = price
    create_account(payer=owner, account=pixels, size=STEP, seeds=("pixels", address_of(canvas)))


@instruction
def grow(payer: Mut[Signer], canvas: Canvas, pixels: Mut[AnyAccount]) -> u64:
    """Anybody may help. Returns the new size."""
    require(condition=canvas.pixels == pixels.key, message="another picture")
    size = min(data_size(pixels) + STEP, BYTES)
    require(condition=size > data_size(pixels), message="it has its full size")
    rent = minimum_balance(size)
    transfer_lamports(source=payer, target=pixels, amount=max(rent, lamports_of(pixels)) - lamports_of(pixels))
    resize(account=pixels, size=size)
    return size


def put(pixels: Mut[AnyAccount], x: u8, y: u8, color: u8) -> u8:
    """Changes one half of a byte. Returns the old color."""
    place = u64(y) * SIZE // 2 + u64(x) // 2
    old = read(account=pixels, offset=place, type=u8)
    if x % 2 == 0:
        write(account=pixels, offset=place, value=old & 0xF0 | color)
        return old & 0x0F
    write(account=pixels, offset=place, value=old & 0x0F | color << 4)
    return old >> 4


@instruction
def paint(
    person: Payer, canvas: Mut[Canvas], pixels: Mut[AnyAccount], painter: InitIfNeeded[Painter], x: u8, y: u8, color: u8,
    pays: bool,
) -> u8:
    """Who does not want to wait can pay. Returns the old color."""
    require(condition=canvas.pixels == pixels.key, message="another picture")
    require(condition=not canvas.is_frozen, message="this picture is finished")
    require(condition=color < 16, message="there are 16 colors")
    painter.canvas = address_of(canvas)
    painter.person = person.key
    if pays:
        require(condition=canvas.price > 0, message="here everybody has to wait")
        transfer_lamports(source=person, target=canvas, amount=canvas.price)
    else:
        require(condition=now() >= painter.next_at, message="wait a moment")
        painter.next_at = now() + canvas.wait
    painter.painted += 1
    canvas.painted += 1
    emit(Painted(painter=person.key, x=x, y=y, color=color))
    return put(pixels=pixels, x=x, y=y, color=color)


@instruction
def stamp(
    owner: Signer, canvas: Canvas, pixels: Mut[AnyAccount], x: u8, y: u8, width: u8,
    colors: Annotated[list[u8], Max(256)],
) -> None:
    """The owner paints a small picture at once; 255 leaves a pixel as it is."""
    require(condition=canvas.owner == owner.key and canvas.pixels == pixels.key, message="not your picture")
    require(condition=not canvas.is_frozen, message="this picture is finished")
    require(condition=width > 0 and len(colors) % u64(width) == 0, message="rows of the same length")
    for i, color in enumerate(colors):
        if color == 255:
            continue
        require(condition=color < 16, message="there are 16 colors")
        down, right = divmod(i, u64(width))
        put(pixels=pixels, x=u8(u64(x) + right), y=u8(u64(y) + down), color=color)


@instruction
def count_color(canvas: Canvas, pixels: AnyAccount, y: u8, color: u8) -> u64:
    """How many pixels of a row have this color."""
    require(condition=canvas.pixels == pixels.key, message="another picture")
    row = read(account=pixels, offset=u64(y) * SIZE // 2, type=Row)
    return sum(u64(both & 0x0F == color) + u64(both >> 4 == color) for both in row)


@instruction
def freeze(owner: Signer, canvas: Mut[Canvas]) -> None:
    """Nobody can change the picture any more."""
    require(condition=canvas.owner == owner.key, message="not your picture")
    canvas.is_frozen = True


@instruction
def withdraw(owner: Mut[Signer], canvas: Mut[Canvas], amount: u64) -> None:
    require(condition=canvas.owner == owner.key, message="not your picture")
    transfer_lamports(source=canvas, target=owner, amount=amount)
