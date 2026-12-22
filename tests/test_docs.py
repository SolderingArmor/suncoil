"""Code in the documentation is correct: programs compile, the rest parses."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from suncoil.client import LocalChain
from suncoil.compiler.build import find_cargo_build_sbf
from suncoil.compiler.frontend import compile_source

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs/GUIDE.md"
BLOCKS = [(path.name, block) for path in (ROOT / "README.md", GUIDE)
          for block in re.findall(r"```python\n(.*?)```", path.read_text(encoding="utf-8"), re.DOTALL)]


@pytest.mark.parametrize("block", [b for _, b in BLOCKS], ids=[f"{n}-{i}" for i, (n, _) in enumerate(BLOCKS)])
def test_code_is_valid(block: str) -> None:
    if "@instruction" in block:
        compile_source(block, "example.py")
    else:
        ast.parse(block)


@pytest.mark.skipif(find_cargo_build_sbf() is None, reason="cargo-build-sbf not installed")
def test_guide_test_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chain: LocalChain) -> None:
    """The test in the guide passes for the guide's first program."""
    blocks = [b for name, b in BLOCKS if name == GUIDE.name]
    program = next(b for b in blocks if "class Vault" in b)
    test = next(b for b in blocks if "def test_only_the_owner" in b)
    (tmp_path / "bank.py").write_text(program)
    monkeypatch.chdir(tmp_path)
    names: dict[str, object] = {}
    exec(test, names)
    run = names["test_only_the_owner"]
    assert callable(run)
    run(chain)


def test_links() -> None:
    """Links between files, and to sections of the guide, lead somewhere."""
    for path in [ROOT / "README.md", *(ROOT / "docs").rglob("*.md")]:
        text = path.read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
            assert "://" in link or (path.parent / link).exists(), f"{path.name}: {link}"
    guide = GUIDE.read_text(encoding="utf-8")
    sections = {re.sub(r"[^\w -]", "", s.lower()).replace(" ", "-") for s in re.findall(r"^#+ (.*)$", guide, re.MULTILINE)}
    assert set(re.findall(r"\]\(#([^)]+)\)", guide)) <= sections
