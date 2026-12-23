"""Writes ``docs/REFERENCE.md`` from the docstrings and the lists below.
``SUNCOIL_UPDATE_GOLDEN=1 uv run pytest tests/test_docs.py`` updates the file."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src/suncoil"
REFERENCE = ROOT / "docs/REFERENCE.md"

HEAD = """# Reference

Every name in Suncoil, and every error. This file is generated from the source.
To learn Suncoil, start with the [tutorial](TUTORIAL.md).

- [Programs: `suncoil`](#programs-suncoil)
- [Clients and tests: `suncoil.client`](#clients-and-tests-suncoilclient)
- [Known addresses: `suncoil.addresses`](#known-addresses-suncoiladdresses)
- [Errors of running programs](#errors-of-running-programs)
- [Errors of `suncoil check`](#errors-of-suncoil-check)
"""

INTEGERS = "`u8` `u16` `u32` `u64` `u128` are whole numbers from 0, `i8` `i16` `i32` `i64` `i128` whole numbers " \
    "with a sign. The number is the size in bits. `u64(x)` converts, and fails if the value does not fit."

RUNTIME_ERRORS = {
    101: ("unknown instruction", "The program has no such instruction. Is the deployed version older than the client?"),
    102: ("the instruction data does not match the arguments", "The client was made for another version."),
    2000: ("the account must be writable", "The program says `Mut`; mark the account as writable in the call."),
    2002: ("the account must sign the transaction", "Pass the keypair, not only the address."),
    2005: ("the account must keep its rent-exempt minimum balance", "Take out less, or close the account."),
    2006: ("the address does not match the account's seeds", "Compute it with `program.Class.address(...)`."),
    2011: ("an account cannot be closed into itself", "Choose another account to receive the lamports."),
    2012: ("this is not the expected address", "The parameter has `At(...)`, or is a program with a fixed address."),
    2040: ("the same account was passed twice", "Two parameters that can change need two accounts."),
    3002: ("the account has a different type", "It belongs to the program, but to another `@account` class."),
    3003: ("the account data does not have the expected layout", "Was the class changed after the account was created?"),
    3005: ("not enough accounts", "The client was made for another version."),
    3007: ("the account does not exist or belongs to another program", "Create it first, and check the address."),
    3008: ("wrong program address", "Pass the program that the parameter names."),
    3011: ("the account already exists or is not a plain wallet", "`Init` creates an account only once: use "
           "`InitIfNeeded` if it may exist."),
    3012: ("the account is not initialized", "It exists, but has no content yet."),
    4102: ("the number does not fit in the target type", "Check the value before `u8(...)` and similar conversions."),
    5900: ("the index is out of range", "Compare it with `len(...)` first."),
    5901: ("the value is None", "Test `is not None` first."),
    5902: ("the list is full", "`Max(...)` is reached."),
    5903: ("the list is empty", "`pop()`, `min(items)` and `max(items)` need an item."),
    5904: ("outside the account's data, or not a valid value", "Check the offset of `read` or `write`."),
    5905: ("the program did not return a value of this type", "Use `returned_value` right after `invoke`."),
    5906: ("the accounts of this instruction need too much memory", "Use fewer or smaller accounts at once."),
    5907: ("the text is too long", "`Max(...)` counts bytes: `é` has two."),
    5908: ("the list or text does not contain this value", "Test `value in items` before `index(...)` and `remove(...)`."),
    5909: ("these bytes are not UTF-8 text", "`decode()` needs the bytes of a text."),
    5917: ("this text is not a whole number", "`u64(text)` needs digits, like `42`."),
    5918: ("tests like `isdigit()` only support ASCII characters",
           "Python knows digits and letters of many scripts; test other text with your own list."),
    5910: ("`lower()` does not support the letter `Σ`", "Its small form depends on its place in the word."),
    5911: ("the separator is empty", "`split(...)` needs text to look for."),
    5912: ("this is not one character", "`ord(...)` takes text with one character, and `chr(...)` the number of one."),
    5913: ("the dict or set does not contain this key", "Test `key in items` first, or use `items.get(key, default)` or `discard`."),
    5914: ("the dict or set is full", "`Max(...)` is reached."),
    5915: ("the dict or set is empty", "`popitem()` and `pop()` of a set need an item."),
    5916: ("the dict or set got or lost a key inside a loop over it", "Loop over a copy: `for key in list(items)`."),
}

COMPILE_ERRORS = {
    "SC0100": "The file is not valid Python.",
    "SC0101": "This form of statement cannot be used here.",
    "SC0102": "Suncoil does not support this part of Python; the hint shows what to use instead.",
    "SC0201": "The name is not defined or not imported.",
    "SC0202": "Imports must be `from suncoil import ...`, or from a file next to the program.",
    "SC0203": "The name exists already.",
    "SC0301": "This is not a type for values, or its size is missing or wrong.",
    "SC0302": "The operands do not fit together. Convert one of them, for example `u64(x)`.",
    "SC0303": "There is no such attribute, field or variant.",
    "SC0304": "This expression cannot be used here.",
    "SC0305": "The value has another type than needed.",
    "SC0306": "The value does not fit: too large, too long, or not valid.",
    "SC0307": "The type is not clear. Write it down: `x: u64 = 5`.",
    "SC0308": "Division by zero.",
    "SC0401": "The program has no `@instruction`.",
    "SC0402": "A decorator is missing, unknown or in the wrong place.",
    "SC0404": "The definition of a class is not possible.",
    "SC0405": "The parameters of a function are not possible.",
    "SC0406": "`return` does not match the return type.",
    "SC0407": "Creating accounts needs exactly one `Payer`.",
    "SC0408": "The type of an account parameter is not possible.",
    "SC0409": "A function is called with the wrong arguments.",
    "SC0410": "Parameters and loop variables cannot get a new value.",
    "SC0411": "The value cannot be changed, or Python would change a second place with it. For accounts, use "
              "`Mut[...]`; for a separate copy, use `deepcopy`.",
    "SC0412": "Accounts are not values: they cannot be stored or compared. Use their address.",
    "SC0413": "This cannot be a seed of an address.",
    "SC0414": "Seed fields never change after the account was created, because its address depends on them.",
    "SC0415": "Solana does not allow a call to another program after lamports were taken out of an account.",
    "SC0416": "Some path through the function ends without `return`.",
    "SC0417": "`close_account` is not possible here.",
    "SC0418": "This account cannot be used for this action.",
    "SC0419": "Functions cannot call themselves. Use a loop.",
    "SC0420": "A list gets a new value inside a loop over it.",
    "SC0421": "Two instructions or accounts could not be told apart.",
    "SC0423": "An optional account is used where it may be missing. Check it with `is not None` first.",
    "SC0422": "A variable is a copy of something that has changed since. In Python it would have changed too.",
}


def render() -> str:
    """The whole file."""
    parts = [HEAD, _program_names(), _client_names(), _addresses(), _runtime_errors(), _compile_errors()]
    return "\n".join(parts)


def _program_names() -> str:
    source = (PACKAGE / "__init__.py").read_text(encoding="utf-8")
    definitions = {**_definitions(PACKAGE / "address.py"), **_definitions(PACKAGE / "__init__.py")}
    exported = source[source.index("__all__"):source.index("]\n")]
    lines = ["## Programs: `suncoil`", ""]
    for title, names in re.findall(pattern=r"# (.*)\n((?:    [^#\n].*\n)+)", string=exported):
        lines += [f"### {title.capitalize()}", ""]
        found = re.findall(pattern=r'"(\w+)"', string=names)
        if "u64" in found:
            lines += [INTEGERS, ""]
        for name in found:
            if not re.fullmatch(pattern=r"[iu]\d+", string=name):
                lines += _entry(name=name, definition=definitions[name])
                node, _ = definitions[name]
                if isinstance(node, ast.ClassDef):
                    lines += _members(node)
    return "\n".join(lines)


def _client_names() -> str:
    source = (PACKAGE / "client/__init__.py").read_text(encoding="utf-8")
    exported = re.findall(pattern=r'"(\w+)"', string=source[source.index("__all__"):])
    definitions = {**_definitions(PACKAGE / "client/__init__.py"), **_definitions(PACKAGE / "address.py")}
    for file in sorted((PACKAGE / "client").glob("*.py")):
        definitions.update({k: v for k, v in _definitions(file).items() if k not in definitions})
    lines = ["## Clients and tests: `suncoil.client`", ""]
    for name in exported:
        node, doc = definitions[name]
        lines += _entry(name=name, definition=(node, doc))
        if isinstance(node, ast.ClassDef):
            lines += _members(node)
    return "\n".join(lines)


def _addresses() -> str:
    lines = ["## Known addresses: `suncoil.addresses`", "", "| Name | Address |", "|---|---|"]
    text = (PACKAGE / "addresses.py").read_text(encoding="utf-8")
    lines += [f"| `{name}` | `{address}` |" for name,
              address in re.findall(pattern=r'^(\w+) = Address\("(\w+)"\)', string=text, flags=re.M)]
    return "\n".join([*lines, ""])


def _runtime_errors() -> str:
    lines = ["## Errors of running programs", "",
             "Your own messages have codes from 6000. Codes below 5000 mean the same as in Anchor.", "",
             "| Code | Message | What to do |", "|---|---|---|"]
    lines += [f"| {code} | {message} | {advice} |" for code, (message, advice) in RUNTIME_ERRORS.items()]
    lines += ["| | arithmetic overflow, or division by zero | A number got too large or negative. Check first; use `u128` "
              "for products. |",
              "| | not enough lamports | Check `lamports_of(...)` first. |", "",
              "Other programs have their own codes. Those of the token programs start at 0: 1 is \"insufficient funds\", "
              "3 \"mint mismatch\", 4 \"owner does not match\".", ""]
    return "\n".join(lines)


def _compile_errors() -> str:
    lines = ["## Errors of `suncoil check`", "", "| Code | Meaning |", "|---|---|"]
    return "\n".join([*lines, *(f"| {code} | {text} |" for code, text in COMPILE_ERRORS.items()), ""])


# ---- reading the source ----

Definition = tuple[ast.stmt, str]


def _definitions(file: Path) -> dict[str, Definition]:
    """The public classes, functions and constants of a file, with their
    documentation. A constant has it in a string below, or in none."""
    found: dict[str, Definition] = {}
    body = ast.parse(file.read_text(encoding="utf-8")).body
    for node, following in zip(body, [*body[1:], None]):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef)):
            is_overload = any(isinstance(d, ast.Name) and d.id == "overload" for d in getattr(node, "decorator_list", []))
            if not is_overload:
                found[node.name] = (node, ast.get_docstring(node) or "")
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            is_text = isinstance(following, ast.Expr) and isinstance(following.value, ast.Constant)
            text = following.value.value if is_text else ""  # type: ignore[union-attr]
            found[node.targets[0].id] = (node, str(text))
    return found


def _entry(name: str, definition: Definition) -> list[str]:
    node, doc = definition
    return [f"#### `{name}`", "", *_signature(node), _markdown(doc), ""]


def _signature(node: ast.stmt) -> list[str]:
    if not isinstance(node, ast.FunctionDef):
        return []
    returned = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    return ["```text", f"{node.name}({ast.unparse(node.args)}){returned}", "```", ""]


def _members(cls: ast.ClassDef) -> list[str]:
    """The fields, properties and methods of a class, as a list."""
    lines: list[str] = []
    for node in cls.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and not node.target.id.startswith("_"):
            lines.append(f"- `{node.target.id}: {ast.unparse(node.annotation)}`")
        if not isinstance(node, ast.FunctionDef) or (node.name.startswith("_") and node.name != "__init__"):
            continue
        doc = " ".join(_markdown(ast.get_docstring(node) or "").split())
        if node.name == "__init__" or doc:
            lines.append(f"- `{_member_signature(cls=cls, node=node)}`" + (f": {doc}" if doc else ""))
    return [*lines, ""] if lines else []


def _member_signature(cls: ast.ClassDef, node: ast.FunctionDef) -> str:
    decorators = {ast.unparse(d) for d in node.decorator_list}
    returned = f" -> {ast.unparse(node.returns)}" if node.returns is not None and node.name != "__init__" else ""
    if "property" in decorators:
        return f".{node.name}{returned}"
    arguments = re.sub(pattern=r"^(self|cls)(, |$)", repl="", string=ast.unparse(node.args).replace("self, /", "self"))
    name = cls.name if node.name == "__init__" else f".{node.name}"
    return f"{name}({arguments}){returned}"


def _markdown(doc: str) -> str:
    """Docstrings mark code with two backticks and ``::``."""
    return doc.replace("``", "`").replace("::\n", ":\n").strip()
