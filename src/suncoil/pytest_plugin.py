"""Pytest fixture ``chain``: a new local chain for each test.

Pytest finds it by itself once ``suncoil[client]`` is installed::

    def test_deposit(chain: LocalChain) -> None:
        bank = chain.load("bank.py")
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from .client import LocalChain


@pytest.fixture
def chain() -> LocalChain:
    """A new, empty ``LocalChain``."""
    from .client import LocalChain

    return LocalChain()
