"""Every method of text, on text that the test chooses."""

from typing import Annotated

from suncoil import Init, Max, Mut, Payer, account, i64, instruction, u8, u64

Short = Annotated[str, Max(24)]
Long = Annotated[str, Max(200)]


@account
class Page:
    result: Long
    number: i64
    wide: Annotated[str, Max(400)]


@instruction
def create(payer: Payer, page: Init[Page]) -> None:
    pass


@instruction
def change(page: Mut[Page], what: u8, text: Short, other: Annotated[str, Max(6)], i: i64, j: i64) -> None:
    result: Long = ""
    if what == 0:
        result = text.upper()
    elif what == 1:
        result = text.lower()
    elif what == 2:
        result = f"{text.strip()}|{text.lstrip()}|{text.rstrip()}"
    elif what == 3:
        result = f"{text.strip(other)}|{text.lstrip(other)}|{text.rstrip(other)}"
    elif what == 4:
        result = text.removeprefix(other) + "|" + text.removesuffix(other)
    elif what == 5:
        result = text.replace(other, "<é>")
    elif what == 6:
        result = "ab" + text.replace("a", other)
    elif what == 7:
        parts: Annotated[list[Short], Max(25)] = text.split(other)
        result = "|".join(parts)
    elif what == 8:
        words: Annotated[list[Short], Max(12)] = text.split()
        result = "|".join(words)
    elif what == 9:
        first: Annotated[list[Short], Max(3)] = text.split(sep=other, maxsplit=2)
        result = "|".join(first)
    elif what == 10:
        result = text[i]
    elif what == 11:
        result = text[i:j]
    elif what == 12:
        result = text[i:j:2] + "|" + text[i:j:-1] + "|" + text[i:j:-3]
    elif what == 13:
        result = text[i:] + "|" + text[:j]
    elif what == 14:
        for position, character in enumerate(text):
            result += f"{position % 3}{character}"
    elif what == 15:
        result = "".join(character for character in reversed(text) if character not in other)
    page.result = result


@instruction
def measure(page: Mut[Page], what: u8, text: Short, other: Annotated[str, Max(6)]) -> None:
    number: i64 = 0
    if what == 0:
        number = i64(len(text))
    elif what == 1:
        number = i64(text.count(other))
    elif what == 2:
        number = text.find(other)
    elif what == 3:
        number = i64(text.index(other))
    elif what == 4:
        number = i64(ord(text))
    elif what == 5:
        number = i64(other in text) + 2 * i64(text < other) + 4 * i64(text == other)
    page.number = number


@instruction
def character(page: Mut[Page], number: u64) -> None:
    page.result = chr(number)


@instruction
def store(page: Mut[Page], text: Annotated[str, Max(300)]) -> None:
    page.wide = text


@instruction
def shorten(page: Mut[Page], text: Short) -> None:
    code: Annotated[str, Max(4)] = text.strip()
    page.result = code
