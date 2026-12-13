"""Emoji reactions on news posts."""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import post_reactions as pr  # noqa: E402


def test_adding_a_reaction_counts_it():
    mine, counts = pr.toggle([], {"like": 2}, "fire")
    assert mine == ["fire"]
    assert counts == {"like": 2, "fire": 1}


def test_choosing_it_again_takes_it_back():
    mine, counts = pr.toggle(["fire", "like"], {"like": 2, "fire": 1}, "fire")
    assert mine == ["like"]
    assert counts == {"like": 2}


def test_count_never_goes_below_zero():
    mine, counts = pr.toggle(["love"], {}, "love")
    assert mine == []
    assert counts == {}


def test_unknown_reaction_is_refused():
    with pytest.raises(pr.ReactionError) as exc:
        pr.toggle([], {}, "poop")
    assert exc.value.status_code == 400


def test_stored_values_are_cleaned():
    assert pr.clean_reactions(["wow", "bogus", "like", "like", 3]) == ["like", "wow"]
    assert pr.clean_counts({"like": "3", "fire": 0, "bogus": 5, "love": None}) == {"like": 3}
    assert pr.clean_counts(None) == {}
