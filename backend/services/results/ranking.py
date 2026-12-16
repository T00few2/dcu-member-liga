"""Shared ranking helpers for league / season place assignment."""
from __future__ import annotations

# A plain score, or (score, tie-break, ...) compared left to right.
Score = int | tuple[int, ...]


def competition_places(scores: dict[str, Score] | list[tuple[str, Score]]) -> dict[str, int]:
    """
    Standard competition ranking (1224): equal scores share the same 1-based place;
    the next distinct score skips by the size of the tied group.

    Higher score ranks better. Used so declassified riders who share last-place
    league/GC points also share the same seasonal place and prestige points.
    Pass tuples to settle ties: only riders equal on every element share a place.
    """
    if isinstance(scores, dict):
        items = list(scores.items())
    else:
        items = list(scores)

    ranked = sorted(items, key=lambda item: item[1], reverse=True)
    places: dict[str, int] = {}
    i = 0
    while i < len(ranked):
        current = ranked[i][1]
        j = i + 1
        while j < len(ranked) and ranked[j][1] == current:
            j += 1
        place = i + 1
        for k in range(i, j):
            places[str(ranked[k][0])] = place
        i = j
    return places
