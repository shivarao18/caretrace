"""Metric definitions from the v3 plan. Empty denominators are N/A, not zero."""

from __future__ import annotations


def precision(correct_affected: int, flagged: int) -> float | None:
    if flagged == 0:
        return None
    return correct_affected / flagged


def coverage(correct_affected: int, expected: int) -> float | None:
    if expected == 0:
        return None
    return correct_affected / expected


def stale_exposure(containing: int, eligible: int) -> float | None:
    if eligible == 0:
        return None
    return containing / eligible
