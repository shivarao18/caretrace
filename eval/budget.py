"""Free-tier budget. 20% of the 1,000-call cap stays reserved for rehearsal."""

from __future__ import annotations

CAP = 1000
RESERVE = 0.20
USABLE = int(CAP * (1 - RESERVE))


class BudgetExceeded(RuntimeError):
    def __init__(self, estimate: int, usable: int = USABLE):
        super().__init__(f"estimate {estimate} exceeds usable {usable}")
        self.estimate = estimate
        self.usable = usable


def usable_calls(cap: int = CAP, reserve: float = RESERVE) -> int:
    return int(cap * (1 - reserve))


def budget_allows(estimate: int, cap: int = CAP, reserve: float = RESERVE) -> bool:
    return estimate <= usable_calls(cap, reserve)


def estimate_final_suite() -> int:
    """Preflight ceiling for Meko calls, counted before any live call.

    Four arms. Each arm plays the fixtures, records conversation turns, and
    searches packs. Controls cover the D8 publish and read-back and the
    stale-fact probes. The measured Meko count is checked against this same
    usable budget while the run is in progress. LLM calls are reported
    separately and are not part of the ceiling.
    """
    per_arm = 24
    controls = 34  # Includes standalone setup, four rule events and an exclusion check.
    recovery = 4 * 3  # Open, upload and append for each revised draft.
    return 4 * per_arm + controls + recovery + 6  # Two summary uploads with trace and status.
