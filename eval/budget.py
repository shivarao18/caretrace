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
    """Preflight ceiling, counted before any call runs.

    Four arms. Each arm plays the fixtures, records conversation turns, and
    searches the offline packs. Controls cover the null replay, the D8 publish
    and read-back, and the stale-fact probes. The measured count is reported
    next to this ceiling; the guard blocks a ceiling above the usable budget.
    """
    per_arm = 24
    controls = 12
    return 4 * per_arm + controls
