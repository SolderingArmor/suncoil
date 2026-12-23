"""Compiled programs evaluate in Python's order."""

from __future__ import annotations

from typing import Any

import pytest
from helpers import PROGRAMS

from suncoil.client import Keypair, LocalChain, Program


@pytest.fixture
def evaluation(chain: LocalChain) -> Program:
    return chain.load(PROGRAMS / "evaluation.py")


@pytest.fixture
def state(chain: LocalChain, evaluation: Program) -> Keypair:
    state = Keypair()
    evaluation.make(payer=chain.wallet(), state=state)
    return state


@pytest.mark.parametrize(argnames="instruction, expected", argvalues=[
    ("write_grid", {"n": 2, "grid": [[0, 9, 0], [0, 0, 0], [0, 0, 0]]}),
    ("value_before_index", {"n": 1, "items": [10, 5, 30]}),
    ("index_before_added", {"n": 1, "items": [11, 20, 30]}),
    ("index_before_appended", {"n": 3, "lists": [[5], [1, 2], []]}),
    ("index_reads_the_list", {"kept": [1, 7, 5], "items": [20, 20, 30], "pairs": [{"a": 1, "b": 7}]}),
    ("list_with_itself", {"kept": [1, 2, 1, 2, 1, 2, 1, 2]}),
    ("slice_after_its_list", {"n": 4, "kept": [1, 2], "lists": [[6, 7], [5, 6, 7], []]}),
    ("keywords_in_order", {"n": 3, "pairs": [{"a": 0, "b": 1}, {"a": 2, "b": 7}]}),
])
def test_changes(evaluation: Program, state: Keypair, instruction: str, expected: dict[str, Any]) -> None:
    getattr(evaluation, instruction)(state=state)
    data = evaluation.State.at(state)
    assert {name: data[name] for name in expected} == expected


def test_reads(evaluation: Program, state: Keypair) -> None:
    assert evaluation.read_grid(state=state).returned == 7


def test_conditions(evaluation: Program, state: Keypair) -> None:
    assert evaluation.index_in_a_condition(state=state).returned == 12
    data = evaluation.State.at(state)
    assert (data.n, data.lists) == (3, [[], [1], []])


def test_short_circuit(evaluation: Program, state: Keypair) -> None:
    assert evaluation.short_circuit(state=state, flag=False).returned is False
    assert evaluation.State.at(state).n == 0
    assert evaluation.short_circuit(state=state, flag=True).returned is True
    assert evaluation.State.at(state).lists[0] == [4]
