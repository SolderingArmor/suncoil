"""Methods and formats of text, compared with Python."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from helpers import PROGRAMS, fails

from suncoil.client import Keypair, LocalChain, Program, TransactionFailed

ALPHABET = "aab  bAZ\t\n\x1c\u2003é€𝄞ßİŉ,,.İǅσ"
"""Letters of one to four bytes, of which some get longer in capitals."""


@pytest.fixture
def program(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "text.py")


@pytest.fixture
def page(chain: LocalChain, program: Program) -> Keypair:
    keypair = Keypair()
    program.create(payer=chain.wallet(), page=keypair)
    return keypair


def random_text(rng: random.Random, size: int) -> str:
    """Text of at most ``size`` bytes."""
    text = ""
    for _ in range(rng.randrange(size + 1)):
        letter = rng.choice(ALPHABET)
        text += letter if len((text + letter).encode()) <= size else ""
    return text


def changed(what: int, text: str, other: str, i: int, j: int) -> str:
    """The same as `change` in the program."""
    match what:
        case 0:
            return text.upper()
        case 1:
            return text.lower()
        case 2:
            return f"{text.strip()}|{text.lstrip()}|{text.rstrip()}"
        case 3:
            return f"{text.strip(other)}|{text.lstrip(other)}|{text.rstrip(other)}"
        case 4:
            return text.removeprefix(other) + "|" + text.removesuffix(other)
        case 5:
            return text.replace(other, "<é>")
        case 6:
            return "ab" + text.replace("a", other)
        case 7:
            return "|".join(text.split(other))
        case 8:
            return "|".join(text.split())
        case 9:
            return "|".join(text.split(sep=other, maxsplit=2))
        case 10:
            return text[i]
        case 11:
            return text[i:j]
        case 12:
            return text[i:j:2] + "|" + text[i:j:-1] + "|" + text[i:j:-3]
        case 13:
            return text[i:] + "|" + text[:j]
        case 14:
            return "".join(f"{position % 3}{character}" for position, character in enumerate(text))
    return "".join(character for character in reversed(text) if character not in other)


def measured(what: int, text: str, other: str) -> int:
    match what:
        case 0:
            return len(text)
        case 1:
            return text.count(other)
        case 2:
            return text.find(other)
        case 3:
            return text.index(other)
        case 4:
            return ord(text)
    return (other in text) + 2 * (text < other) + 4 * (text == other)


@pytest.mark.parametrize(argnames="what", argvalues=range(16))
def test_changes(program: Program, page: Keypair, what: int) -> None:
    rng = random.Random(what)
    for _ in range(40):
        text, other = random_text(rng=rng, size=24), random_text(rng=rng, size=rng.choice([1, 2, 6]))
        i, j = rng.randrange(start=-9, stop=9), rng.randrange(start=-9, stop=9)
        try:
            expected = changed(what=what, text=text, other=other, i=i, j=j)
        except (IndexError, ValueError):
            with pytest.raises(TransactionFailed):
                program.change(page=page, what=what, text=text, other=other, i=i, j=j)
            continue
        if what in (0, 1) and len(expected.encode()) > 24:  # `upper()` has the room of its text
            with fails(code=5907, message="the text is too long"):
                program.change(page=page, what=what, text=text, other=other, i=i, j=j)
            continue
        program.change(page=page, what=what, text=text, other=other, i=i, j=j)
        assert program.Page.at(page).result == expected, (text, other, i, j)


@pytest.mark.parametrize(argnames="what", argvalues=range(6))
def test_numbers(program: Program, page: Keypair, what: int) -> None:
    rng = random.Random(what)
    for _ in range(40):
        text, other = (random_text(rng=rng, size=rng.choice([1, 4, 24])),
                       random_text(rng=rng, size=rng.choice([1, 2, 6])))
        try:
            expected = measured(what=what, text=text, other=other)
        except (TypeError, ValueError):
            with fails(5908 if what == 3 else 5912):
                program.measure(page=page, what=what, text=text, other=other)
            continue
        program.measure(page=page, what=what, text=text, other=other)
        assert program.Page.at(page).number == expected, (text, other)


def test_errors(program: Program, page: Keypair) -> None:
    with fails(code=5910, message="does not support the letter"):
        program.change(page=page, what=1, text="ΟΔΟΣ", other="", i=0, j=0)
    with fails(code=5911, message="the separator is empty"):
        program.change(page=page, what=7, text="a", other="", i=0, j=0)
    with fails(code=5900, message="the index is out of range"):
        program.change(page=page, what=10, text="ab", other="", i=2, j=0)
    for number in (0xD800, 0x110000, 2**64 - 1):
        with fails(code=5912, message="not one character"):
            program.character(page=page, number=number)
    program.character(page=page, number=0x1D11E)
    assert program.Page.at(page).result == "𝄞"
    with fails(code=5907, message="the text is too long"):
        program.shorten(page=page, text=" 12345 ")
    program.shorten(page=page, text=" 1234 ")
    assert program.Page.at(page).result == "1234"


def test_long_text_is_not_cut(program: Program, page: Keypair) -> None:
    program.store(page=page, text="é" * 150)
    assert program.Page.at(page).wide == "é" * 150


INTEGERS = (0, 5, 1234, 1234567, 2**63 - 1, 2**64 - 1)
SIGNED = (0, -5, 1234, -1234567, -(2**63), 2**63 - 1)
NAMES = ("", "é", "abc", "𝄞€-abcdef")


def random_format(rng: random.Random, is_text: bool) -> str:
    """A format that Python accepts."""
    while True:
        align = rng.choice(["", rng.choice("<>^=")])
        spec = (rng.choice(["", "*", "0", "é", " "]) if align else "") + align
        spec += "" if is_text else rng.choice(["", "", "+", "-", " "]) + rng.choice(["", "", "#"])
        spec += rng.choice(["", "", "0"]) + rng.choice(["", str(rng.randrange(start=1, stop=32))])
        spec += rng.choice(["", f".{rng.randrange(5)}", "s"]) if is_text else rng.choice(["", "", ",", "_"]) + rng.choice("dxXbo ")
        spec = spec.removesuffix(" ") if not is_text else spec
        try:
            format("a" if is_text else 5, spec)
        except ValueError:
            continue
        if spec:
            return spec


def test_random_formats(chain: LocalChain, tmp_path: Path) -> None:
    rng = random.Random(3)
    numbers = [random_format(rng=rng, is_text=False) for _ in range(40)]
    texts = [random_format(rng=rng, is_text=True) for _ in range(20)]
    source = "from typing import Annotated\nfrom suncoil import Max, i64, instruction, u8, u64\n"
    for name, kind, formats in (("unsigned", "u64", numbers), ("signed", "i64", numbers),
                                ("text", "Annotated[str, Max(24)]", texts)):
        source += f"\n@instruction\ndef {name}(what: u8, value: {kind}) -> Annotated[str, Max(120)]:\n"
        source += "".join(f"    if what == {i}:\n        return f\"{{value:{spec}}}\"\n" for i, spec in enumerate(formats))
        source += '    return ""\n'
    path = tmp_path / "formats.py"
    path.write_text(data=source, encoding="utf-8")
    program = chain.load(path)
    for name, formats, values in (("unsigned", numbers, INTEGERS), ("signed", numbers, SIGNED), ("text", texts, NAMES)):
        for i, spec in enumerate(formats):
            for value in values:
                found = getattr(program, name)(what=i, value=value).returned
                assert found == format(value, spec), (spec, value)
