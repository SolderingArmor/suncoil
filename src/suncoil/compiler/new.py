"""``suncoil new``: a project that works right away."""

from __future__ import annotations

import json
import keyword
import re
from pathlib import Path

from ..project import ProjectError

_PACKAGE = Path(__file__).resolve().parents[1]

PYPROJECT = """\
[project]
name = "{name}"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[dependency-groups]
dev = ["suncoil[test]", "mypy"]

{source}[tool.suncoil]
program = "{module}.py"

[tool.mypy]
strict = true

[tool.pytest.ini_options]
testpaths = ["tests"]
"""

SOURCE = """\
[tool.uv.sources]
suncoil = {{ path = {path}, editable = true }}  # this computer's copy

"""

GITIGNORE = """\
.venv/
__pycache__/
target/

# Secret keys: back them up, but never commit them.
*keypair*.json
"""

README = """\
# {name}

A Solana program written in Python with Suncoil.

```bash
uv run suncoil check     # find mistakes
uv run suncoil test      # run the tests on a local chain
uv run suncoil client    # write a TypeScript client
uv run suncoil deploy    # deploy to devnet
```
"""


def templates_folder() -> Path:
    """The example programs: packaged as templates, or in the repository."""
    packaged = _PACKAGE / "templates"
    return packaged if packaged.is_dir() else _PACKAGE.parents[1] / "examples"


def source_setting() -> str:
    """Where a new project finds Suncoil: in the repository that this command
    runs from, or (the setting is empty) in the package index."""
    repository = _PACKAGE.parents[1]
    if not (repository / "pyproject.toml").is_file() or (_PACKAGE / "templates").is_dir():
        return ""
    return SOURCE.format(path=json.dumps(obj=str(repository), ensure_ascii=False))


def template_names() -> list[str]:
    return sorted(path.stem for path in templates_folder().glob("*.py"))


def create(name: str, template: str, parent: Path) -> Path:
    """Create the folder ``name`` in ``parent``; returns it."""
    module = name.replace("-", "_")
    if not re.fullmatch(pattern=r"[a-z][a-z0-9_]*", string=module) or keyword.iskeyword(module):
        raise ProjectError(f"`{name}` cannot be a project name: use lower-case letters, digits, `-` and `_`")
    if module in ("suncoil", "tests"):
        raise ProjectError(f"`{name}` is already the name of something else")
    folder = parent / name
    if folder.exists():
        raise ProjectError(f"{folder} exists already")

    source = templates_folder() / f"{template}.py"
    test = templates_folder() / "tests" / f"test_{template}.py"
    # The test refers to the program by its file name.
    test_text = test.read_text(encoding="utf-8").replace(f"{template}.py", f"{module}.py")
    files = {
        "pyproject.toml": PYPROJECT.format(name=name, module=module, source=source_setting()),
        ".gitignore": GITIGNORE,
        "README.md": README.format(name=name),
        f"{module}.py": source.read_text(encoding="utf-8"),
        f"tests/test_{module}.py": test_text,
    }
    for path, content in files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data=content, encoding="utf-8")
    return folder
