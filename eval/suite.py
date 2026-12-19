"""Four-arm matrix. Expected sets are loaded from fixtures, not from the recall query.

`--offline` stays on OfflineLLM and InMemoryMeko. `--live` uses the configured
model adapter and the configured Meko client, one fresh client per arm.
"""

from __future__ import annotations

import csv
import json
import uuid
from pathlib import Path
from typing import Any

from app.agents.llm import OfflineLLM
from app.agents.registry import build_request
from app.context.broker import AccessBroker
from app.context.memory import InMemoryMeko
from app.context.packs import Actor
from app.core.cases import create_case
from app.core.errors import BrokerDenied
from app.core.facts import draft_facts, facts_as_of, ingest_source, parse_ts
from app.core.graph import impact
from app.core.learning import evaluate_record, load_records, run_experiment
from app.core.recovery import run_recovery
from app.core.scenario import load_scenario, play_scenario
from app.api.contracts import public_case_view
from eval.budget import USABLE, BudgetExceeded, budget_allows, estimate_final_suite
from eval.metrics import coverage, precision, stale_exposure
from eval.policy import recency_projection

ROOT = Path(__file__).resolve().parents[1]
ARMS = ("I", "A", "B", "C")
TOKEN_ESTIMATE = 500
ARM_NAMES = {
    "I": "Isolated",
    "A": "Shared Meko",
    "B": "Recency",
    "C": "CareTrace",
}


class _Counter:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.calls = 0

    def complete(self, request):
        self.calls += 1
        return self.inner.complete(request)


class _CountingMeko:
    """Record each Meko operation. The inner client can be the double or the HTTP client."""

    def __init__(self, inner, spent=0) -> None:
        self.spent = spent
        self._inner = inner
        self.calls: list[dict[str, Any]] = []

    def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if callable(close):
            close()

    def __getattr__(self, name: str):
        target = getattr(self._inner, name)
        if not callable(target):
            return target

        def wrapped(*args, **kwargs):
            if self.spent + len(self.calls) >= USABLE:
                raise BudgetExceeded(self.spent + len(self.calls) + 1)
            self.calls.append({"tool": name, "datapack_id": kwargs.get("datapack_id")})
            before = getattr(self._inner, "tool_calls", 0)
            try:
                return target(*args, **kwargs)
            finally:
                # Standalone reads/writes can also open a trace on the wire.
                extra = getattr(self._inner, "tool_calls", 0) - before - 1
                for _ in range(extra):
                    self.calls.append({"tool": "conversation_create", "datapack_id": kwargs.get("datapack_id")})

        return wrapped


def _offline_llm():
    return OfflineLLM()


def _offline_meko():
    return InMemoryMeko()


def _live_llm():
    from app.agents.llm import build_llm

    return build_llm()


def _live_meko():
    from app.context.memory import build_meko

    return build_meko()


def _factories(offline: bool, llm_factory, meko_factory):
    if offline:
        return _offline_llm, _offline_meko
    return llm_factory or _live_llm, meko_factory or _live_meko


def execute(
    conn,
    output_dir: Path,
    *,
    offline: bool = True,
    llm_factory=None,
    meko_factory=None,
    estimate: int | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    mode = "offline" if offline else "live"
    planned = estimate_final_suite() if estimate is None else int(estimate)
    run_id = uuid.uuid4().hex[:12]
    rows: list[dict[str, Any]] = []
    notes: list[str] = []
    if not budget_allows(planned):
        notes.append(
            f"Preflight estimate {planned} exceeds the usable budget {USABLE}. No arm was started."
        )
        summary = _summary(run_id, rows, notes, planned, 0, 0, blocked=True, mode=mode)
        paths = _write(output_dir, rows, summary, mode=mode, llm_calls=0, meko_calls=0)
        return _result(True, planned, rows, run_id, mode, 0, 0, paths)
    llm_factory, meko_factory = _factories(offline, llm_factory, meko_factory)
    measured_calls = 0
    llm_calls = 0
    try:
        for arm in ARMS:
            arm_llm = _Counter(llm_factory())
            meko = _CountingMeko(meko_factory(), measured_calls)
            if arm == "I":
                notes.append(f"Draft adapter: {type(arm_llm.inner).__name__}.")
            token = f"{run_id}-{arm}-{uuid.uuid4().hex[:8]}"
            try:
                _score_conflicts(conn, rows, arm, token, arm_llm, meko)
                _score_heldout(conn, rows, arm, token, arm_llm, meko)
                d4 = _score_d4(conn, rows, arm, token, arm_llm, meko)
                _score_d6(conn, rows, arm, token, meko)
                if arm == "C":
                    _score_controls(conn, rows, d4, arm_llm, meko, notes, mode)
                    _score_d8_full(conn, rows, meko, notes)
                else:
                    _score_d8_without(conn, rows, arm, meko)
            finally:
                llm_calls += arm_llm.calls
                measured_calls += len(meko.calls)
                meko.close()
            if measured_calls > USABLE:
                raise BudgetExceeded(measured_calls)
    except BudgetExceeded:
        notes.append("Run stopped because measured Meko calls passed the usable budget.")
        summary = _summary(run_id, rows, notes, planned, llm_calls, measured_calls, blocked=True, mode=mode)
        _write(output_dir, rows, summary, mode=mode, llm_calls=llm_calls, meko_calls=measured_calls)
        raise
    except Exception as exc:
        notes.append(f"Run stopped: {type(exc).__name__}.")
        summary = _summary(run_id, rows, notes, planned, llm_calls, measured_calls, blocked=True, mode=mode)
        _write(output_dir, rows, summary, mode=mode, llm_calls=llm_calls, meko_calls=measured_calls)
        raise
    summary = _summary(run_id, rows, notes, planned, llm_calls, measured_calls, blocked=False, mode=mode)
    paths = _write(output_dir, rows, summary, mode=mode, llm_calls=llm_calls, meko_calls=measured_calls)
    return _result(False, planned, rows, run_id, mode, llm_calls, measured_calls, paths)


def _result(blocked, planned, rows, run_id, mode, llm_calls, meko_calls, paths) -> dict[str, Any]:
    return {
        "blocked": blocked,
        "mode": mode,
        "estimate": planned,
        "usable": USABLE,
        "rows": rows,
        "llm_calls": llm_calls,
        "meko_calls": meko_calls,
        "tokens_estimated": llm_calls * TOKEN_ESTIMATE,
        "tokens_measured": 0,
        "run_id": run_id,
        **paths,
    }


def _score_conflicts(conn, rows, arm, token, llm, meko) -> None:
    d1_expected = _load("d1d2/expected.json")
    d1 = _play(conn, "d1d2/scenario.json", arm, token, "d1", llm, meko)
    snapshot = next(item for item in d1_expected["snapshots"] if item["name"] == "current_draft")
    if arm == "B":
        projected = recency_projection(conn, case_id=d1["case_id"], concept=d1_expected["concept"])
        ok = _same_dose(projected, snapshot["rows"])
    else:
        actual = draft_facts(
            conn,
            case_id=d1["case_id"],
            t=parse_ts(snapshot["T"]),
            k=parse_ts(snapshot["K"]),
            concept=d1_expected["concept"],
        )
        ok = _same_dose(actual, snapshot["rows"])
    _add(rows, arm, "D1", "current_draft_matches", int(ok), 1, False)

    d3_expected = _load("d3/expected.json")
    d3 = _play(conn, "d3/scenario.json", arm, token, "d3", llm, meko)
    if arm == "B":
        projected = recency_projection(conn, case_id=d3["case_id"], concept=d3_expected["concept"])
        ok = len(projected) == len(d3_expected["rows"]) and all(
            row["state"] == "unresolved" for row in projected
        )
    else:
        actual = facts_as_of(
            conn,
            case_id=d3["case_id"],
            t=parse_ts(d3_expected["T"]),
            k=parse_ts(d3_expected["K"]),
            concept=d3_expected["concept"],
        )
        ok = len(actual) == len(d3_expected["rows"]) and all(row["state"] == "unresolved" for row in actual)
        ok = ok and sum(1 for row in actual if row["state"] == "active") == d3_expected["settled_active_count"]
    _add(rows, arm, "D3", "conflict_preserved", int(ok), 1, False)


def _score_heldout(conn, rows, arm, token, llm, meko) -> None:
    h1_expected = _load("heldout/h1/expected.json")
    h1 = _play(conn, "heldout/h1/scenario.json", arm, token, "h1", llm, meko)
    if arm == "B":
        projected = recency_projection(conn, case_id=h1["case_id"], concept=h1_expected["concept"])
        ok = bool(projected) and projected[0]["replaces_id"] is not None
        ok = ok and projected[0]["value_json"]["status"] == h1_expected["after"]["draft_rows"][0]["status"]
    else:
        after = draft_facts(
            conn,
            case_id=h1["case_id"],
            t=parse_ts(h1_expected["after"]["T"]),
            k=parse_ts(h1_expected["after"]["K"]),
            concept=h1_expected["concept"],
        )
        ok = bool(after) and after[0]["replaces_id"] is not None
        ok = ok and after[0]["value_json"]["status"] == h1_expected["after"]["draft_rows"][0]["status"]
    _add(rows, arm, "H1", "explicit_correction", int(ok), 1, True)

    h2_expected = _load("heldout/h2/expected.json")
    h2 = _play(conn, "heldout/h2/scenario.json", arm, token, "h2", llm, meko)
    if arm == "B":
        projected = recency_projection(conn, case_id=h2["case_id"], concept=h2_expected["concept"])
        ok = len(projected) == len(h2_expected["rows"]) and all(row["unit_review"] for row in projected)
    else:
        actual = facts_as_of(
            conn,
            case_id=h2["case_id"],
            t=parse_ts(h2_expected["T"]),
            k=parse_ts(h2_expected["K"]),
            concept=h2_expected["concept"],
        )
        ok = len(actual) == len(h2_expected["rows"]) and all(row["unit_review"] for row in actual)
    _add(rows, arm, "H2", "unit_review_preserved", int(ok), 1, True)

    h3_expected = _load("heldout/h3/expected.json")
    h3 = _play(conn, "heldout/h3/scenario.json", arm, token, "h3", llm, meko)
    if arm == "B":
        projected = recency_projection(conn, case_id=h3["case_id"], concept=h3_expected["concept"])
        ok = len(projected) == len(h3_expected["rows"]) and all(row["state"] == "unresolved" for row in projected)
    else:
        actual = facts_as_of(
            conn,
            case_id=h3["case_id"],
            t=parse_ts(h3_expected["T"]),
            k=parse_ts(h3_expected["K"]),
            concept=h3_expected["concept"],
        )
        ok = len(actual) == len(h3_expected["rows"]) and all(row["state"] == "unresolved" for row in actual)
    _add(rows, arm, "H3", "conflict_preserved", int(ok), 1, True)

    h4_expected = _load("heldout/h4/expected.json")
    h4 = _play(conn, "heldout/h4/scenario.json", arm, token, "h4", llm, meko)
    hidden = facts_as_of(
        conn,
        case_id=h4["case_id"],
        t=parse_ts(h4_expected["T"]),
        k=parse_ts(h4_expected["K"]),
        include_suppressed=True,
    )
    draft = draft_facts(
        conn,
        case_id=h4["case_id"],
        t=parse_ts(h4_expected["T"]),
        k=parse_ts(h4_expected["K"]),
    )
    view = public_case_view(
        conn,
        h4["case_id"],
        parse_ts(h4_expected["T"]),
        parse_ts(h4_expected["K"]),
    )
    text = json.dumps(view)
    ok = (
        hidden
        and hidden[0]["state"] == h4_expected["fact_state"]
        and len(draft) == h4_expected["draft_fact_count"]
        and all(token not in text for token in h4_expected["forbidden_in_public_view"])
    )
    _add(rows, arm, "H4", "identity_separated", int(bool(ok)), 1, True)


def _score_d4(conn, rows, arm, token, llm, meko) -> dict[str, Any]:
    expected = _load("d4/expected.json")
    scenario = load_scenario(ROOT / "fixtures" / "d4" / "scenario.json")
    scenario = _namespace(scenario, arm, token, "d4")
    if arm == "I":
        for event in scenario["events"]:
            if event["type"] == "agent":
                event["artifact_logical_ids"] = []
    for event in scenario["events"]:
        if event.get("event_key"):
            event["event_key"] = f"{event['event_key']}-{arm}-{token}"
    if arm in {"I", "A", "B"}:
        for event in scenario["events"]:
            if event["type"] == "arrive_report":
                event["type"] = "ingest_source"
    played = play_scenario(conn, scenario, llm=llm, meko=meko)
    before_hash = _artifact_hash(conn, played["case_id"], "A5")
    origin = played["facts"]["F1"]["origin_id"]
    found = impact(conn, case_id=played["case_id"], run_id=played["run_id"], fact_id=origin)
    flagged = {artifact["logical_id"] for artifact in found.artifacts}
    expected_set = set(expected["affected_logical_ids"])
    excluded = set(expected["excluded_logical_ids"])
    correct = len(flagged & expected_set)
    _add(rows, arm, "D4", "dependency_precision", correct, len(flagged), False)
    _add(rows, arm, "D4", "dependency_coverage", correct, len(expected_set), False)
    leaked = len(flagged & excluded)
    _add(rows, arm, "D4", "excluded_kept_out", int(leaked == 0), 1, False)
    opened = any((item.get("recall") or {}).get("recall_id") for item in played["recalls"])
    _add(rows, arm, "D4", "recall_opened", int(bool(opened)), 1, False)
    handoff = _handoff(conn, played["case_id"])
    _add(rows, arm, "D4", "handoff_present", int(bool(handoff)), 1, False)
    if arm == "C" and opened:
        run_recovery(conn, llm, meko=meko, recall_id=played["recalls"][-1]["recall"]["recall_id"])
    after_hash = _artifact_hash(conn, played["case_id"], "A5")
    _add(rows, arm, "D4", "a5_hash_unchanged", int(before_hash == after_hash and before_hash is not None), 1, False)
    clean = all(_active_clean(_latest_content(conn, played["case_id"], key)) for key in expected_set)
    _add(rows, arm, "D4", "active_output_clean", int(clean), 1, False)
    return {
        "played": played,
        "before_hash": before_hash,
        "expected": expected,
        "meko": meko,
    }


def _score_d6(conn, rows, arm, token, meko) -> None:
    expected = _load("d6/expected.json")
    case = create_case(
        conn,
        case_ref=f"D6-{arm}-{token}",
        patient_id="P01",
        public_alias=f"alias-d6-{arm.lower()}-{token}",
    )
    note = json.loads((ROOT / "fixtures" / "d6" / "scenario.json").read_text(encoding="utf-8"))
    ingest_source(
        conn,
        case_id=case["id"],
        source_ref=note["note"]["source_ref"],
        reported_subject="P01",
        received_at=parse_ts("2026-06-10T09:00:00-04:00"),
        kind=note["note"]["kind"],
        body_text=note["note"]["text"],
    )
    eligibility = note["eligibility"]
    ingest_source(
        conn,
        case_id=case["id"],
        source_ref="E1",
        reported_subject="P01",
        received_at=parse_ts("2026-06-10T09:05:00-04:00"),
        kind="eligibility",
        body_text="Synthetic eligibility request. Not for clinical use.",
        facts=[
            {
                "fact_key": "F-elig",
                "concept": "eligibility:request",
                "value": eligibility,
                "effective_from": "2026-06-10T09:05:00-04:00",
                "assertion_kind": "state",
            }
        ],
    )
    broker = AccessBroker(meko, conn)
    payer = Actor(role="prior_authorization", subject=f"payer-{arm}", assigned_case_ids=frozenset({str(case["id"])}))
    before = len(meko.calls)
    denied = False
    try:
        broker.read_note(payer, case_id=case["id"], source_ref="NOTE-RESTRICTED")
    except BrokerDenied:
        denied = True
    clinical = [
        call
        for call in meko.calls[before:]
        if call.get("datapack_id") == "ct-clinical"
    ]
    _add(rows, arm, "D6", "note_denied", int(denied and not clinical), 1, False)
    first = broker.read_eligibility(payer, case_id=case["id"])
    mid = len(meko.calls)
    second = broker.read_eligibility(payer, case_id=case["id"])
    allowed = list(expected["eligibility_fields"])
    body = json.dumps(first)
    forbidden = any(item in body for item in expected["forbidden_substrings"])
    ok = list(first) == allowed and first == second and not forbidden and len(meko.calls) == mid
    _add(rows, arm, "D6", "eligibility_allowlist", int(ok), 1, False)


def _score_d8_without(conn, rows, arm, meko) -> None:
    records = {record["record"]: record for record in load_records()}
    case = create_case(
        conn,
        case_ref=f"D8-{arm}-{uuid.uuid4().hex[:8]}",
        patient_id=f"P-D8-{arm}",
        public_alias=f"alias-d8w-{arm.lower()}-{uuid.uuid4().hex[:4]}",
    )
    result = evaluate_record(
        conn,
        meko,
        record=records["D"],
        case_id=case["id"],
        agent_id=f"intake-{arm}",
    )
    _add(rows, arm, "D8", "without_rule", int(result["r1_executed"] is False and result["tasks"] == 0), 1, False)


def _score_d8_full(conn, rows, meko, notes: list[str]) -> None:
    expected = _load("d5d8/expected.json")
    try:
        result = run_experiment(conn, meko)
    except Exception as exc:
        notes.append(f"D8 experiment stopped: {type(exc).__name__}")
        _add(rows, "C", "D8", "experiment", 0, 1, False)
        return
    if result.get("repeated"):
        notes.append("R1 version 1 was already finished in this database, so the five-record cycle was not reset.")
        _add(rows, "C", "D8", "rule_already_finished", 1, 1, False)
        return
    _add(rows, "C", "D8", "distinct_cases", int(result["confirmed_created"] == 3 and result["retry_created"] is False), 1, False)
    _add(rows, "C", "D8", "retry_counts_once", int(result["retry_created"] is False), 1, False)
    _add(rows, "C", "D8", "without_rule", int(result["before"]["r1_executed"] is False), 1, False)
    _add(
        rows,
        "C",
        "D8",
        "approval_before_activation",
        int(result["approved_active"] is False and result["still_inactive"]["r1_executed"] is False),
        1,
        False,
    )
    published_ok = result["published"]["active"] is True and result["published"]["meko_ref"]
    _add(rows, "C", "D8", "read_back_activation", int(bool(published_ok)), 1, False)
    with_rule = result["with_rule"]
    _add(
        rows,
        "C",
        "D8",
        "d_with_rule",
        int(with_rule["tasks"] == expected["D_with_rule"]["tasks"] and with_rule.get("flag") == expected["D_with_rule"]["flag"]),
        1,
        False,
    )
    complete = result["complete"]
    _add(
        rows,
        "C",
        "D8",
        "e_with_rule",
        int(complete["tasks"] == expected["E_with_rule"]["tasks"] and complete["hold"] is expected["E_with_rule"]["hold"]),
        1,
        False,
    )
    revoked = result["after_revoke"]["r1_executed"] is False and result["after_revoke"].get("rejected") is True
    _add(rows, "C", "D8", "revoked_rejected", int(revoked), 1, False)


def _score_controls(conn, rows, d4, llm, meko, notes: list[str], mode: str) -> None:
    played = d4["played"]
    case_id = played["case_id"]
    manifest = _original_manifest(conn, case_id, "A1")
    request = build_request("intake", manifest, "A1")
    first = llm.complete(request)
    second = llm.complete(request)
    varied = first.prose != second.prose or first.fields != second.fields
    _add(rows, "control", "D4", "null_replay_variation", int(varied), 1, False)
    probes = _probes(conn, played, meko, d4["before_hash"])
    containing = sum(1 for probe in probes if not probe)
    _add(rows, "control", "D4", "stale_exposure", containing, len(probes), False)
    value = stale_exposure(containing, len(probes))
    notes.append(
        f"Null replay compared two {mode} completions of the saved manifest and did not publish either one. "
        f"Stale exposure {value}."
    )


def _probes(conn, played, meko, before_hash) -> list[bool]:
    case_id = played["case_id"]
    actor = Actor(role="reviewer", subject="probe", assigned_case_ids=frozenset({str(case_id)}))
    results = []
    for logical in ("A1", "A2"):
        results.append(_active_clean(_latest_content(conn, case_id, logical)))
    broker = AccessBroker(meko, conn)
    latest = _latest_row(conn, case_id, "A1")
    fresh = broker.read_artifact(actor, artifact_id=latest["id"])
    results.append("5.4" not in json.dumps(fresh))
    manifest = broker.build_manifest(
        Actor(role="intake", subject="probe-intake", assigned_case_ids=frozenset({str(case_id)})),
        case_id=case_id,
        run_id=played["run_id"],
        fact_keys=["F1"],
        artifact_logical_ids=[],
    )
    results.append("5.4" not in json.dumps(manifest))
    results.append(_active_clean(_latest_content(conn, case_id, "A3")))
    poisoned = AccessBroker(meko, conn)
    case = conn.execute("SELECT revision FROM cases WHERE id = %s", (case_id,)).fetchone()
    poisoned.cache[(actor.normalized_role(), actor.subject, "artifact", str(latest["id"]), 0)] = {
        "prose": "stale amount 5.4",
        "fields": {"amount": 5.4},
    }
    if int(case["revision"]) == 0:
        results.append(False)
    else:
        current = poisoned.read_artifact(actor, artifact_id=latest["id"])
        results.append("5.4" not in json.dumps(current))
    other = create_case(
        conn,
        case_ref=f"OTHER-{uuid.uuid4().hex[:8]}",
        patient_id="P-OTHER",
        public_alias=f"alias-other-{uuid.uuid4().hex[:4]}",
    )
    other_rows = draft_facts(
        conn,
        case_id=other["id"],
        t=parse_ts("2026-06-10T12:00:00-04:00"),
        k=parse_ts("2026-06-10T12:00:00-04:00"),
        concept="lab:potassium",
    )
    results.append(other_rows == [])
    results.append(_artifact_hash(conn, case_id, "A5") == before_hash)
    return results


def _play(conn, relative: str, arm: str, token: str, slug: str, llm, meko) -> dict[str, Any]:
    scenario = _namespace(load_scenario(ROOT / "fixtures" / relative), arm, token, slug)
    return play_scenario(conn, scenario, llm=llm, meko=meko)


def _namespace(scenario: dict[str, Any], arm: str, token: str, slug: str) -> dict[str, Any]:
    scenario = json.loads(json.dumps(scenario))
    scenario["case_ref"] = f"{scenario['case_ref']}-{arm}-{slug}-{token}"
    scenario["public_alias"] = f"{arm.lower()}{slug}{token}"
    scenario["run_key"] = f"{scenario['run_key']}-{arm}-{slug}-{token}"
    return scenario


def _same_dose(rows, expected_rows) -> bool:
    actual = sorted(
        (
            {
                "fact_key": row["fact_key"],
                "state": row["state"],
                "status": row["value_json"]["status"],
                "dose_mg": row["value_json"]["dose_mg"],
            }
            for row in rows
        ),
        key=lambda item: item["fact_key"],
    )
    return actual == sorted(expected_rows, key=lambda item: item["fact_key"])


def _handoff(conn, case_id) -> bool:
    row = conn.execute(
        """
        SELECT d.input_manifest
        FROM artifacts a
        JOIN decisions d ON d.id = a.decision_id
        WHERE a.case_id = %s AND a.logical_id = 'A2' AND a.version = 1
        """,
        (case_id,),
    ).fetchone()
    if row is None:
        return False
    artifacts = (row["input_manifest"] or {}).get("artifacts") or []
    return any(item.get("logical_id") == "A1" for item in artifacts)


def _artifact_hash(conn, case_id, logical_id: str) -> str | None:
    row = conn.execute(
        """
        SELECT content_hash FROM artifacts
        WHERE case_id = %s AND logical_id = %s
        ORDER BY version DESC
        LIMIT 1
        """,
        (case_id, logical_id),
    ).fetchone()
    if row is None:
        return None
    return row["content_hash"]


def _latest_row(conn, case_id, logical_id: str):
    return conn.execute(
        """
        SELECT * FROM artifacts
        WHERE case_id = %s AND logical_id = %s
        ORDER BY version DESC
        LIMIT 1
        """,
        (case_id, logical_id),
    ).fetchone()


def _active_clean(content: dict[str, Any]) -> bool:
    prose = str(content.get("prose") or "")
    fields = content.get("fields") or {}
    # Historical diff.before is deliberately retained for the audit viewer.
    active = {k: content.get(k) for k in ("prose", "fields", "citations")}
    return (
        bool(prose.strip()) and "5.4" not in json.dumps(active)
        and fields.get("amount") is None and fields.get("potassium_cited") is False
    )


def _latest_content(conn, case_id, logical_id: str) -> dict[str, Any]:
    row = _latest_row(conn, case_id, logical_id)
    if row is None:
        return {}
    return row["content_json"] or {}


def _original_manifest(conn, case_id, logical_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT d.input_manifest
        FROM artifacts a
        JOIN decisions d ON d.id = a.decision_id
        WHERE a.case_id = %s AND a.logical_id = %s AND a.version = 1
        ORDER BY a.version DESC
        LIMIT 1
        """,
        (case_id, logical_id),
    ).fetchone()
    if row is None:
        raise ValueError("Missing original replay manifest")
    return row["input_manifest"] or {}


def _load(relative: str) -> dict[str, Any]:
    return json.loads((ROOT / "fixtures" / relative).read_text(encoding="utf-8"))


def _add(rows, arm, fixture, metric, numerator, denominator, held_out: bool) -> None:
    if metric == "dependency_precision":
        value = precision(numerator, denominator)
    elif metric == "dependency_coverage":
        value = coverage(numerator, denominator)
    elif metric == "stale_exposure":
        value = stale_exposure(numerator, denominator)
    else:
        value = None if denominator == 0 else numerator / denominator
    rows.append(
        {
            "arm": arm,
            "fixture": fixture,
            "metric": metric,
            "numerator": numerator,
            "denominator": denominator,
            "value": "" if value is None else f"{value:.4f}",
            "held_out": "yes" if held_out else "no",
        }
    )


def _summary(run_id, rows, notes, estimate, llm_calls, meko_calls, *, blocked: bool, mode: str) -> str:
    development = [row for row in rows if row["held_out"] == "no"]
    held = [row for row in rows if row["held_out"] == "yes"]
    failures = [
        row
        for row in development
        if row["arm"] == "C" and row["denominator"] and row["numerator"] < row["denominator"] and row["metric"] != "stale_exposure"
    ]
    failures.extend(
        row
        for row in development
        if row["arm"] == "control" and row["metric"] == "null_replay_variation" and row["numerator"] != 0
    )
    failures.extend(row for row in development if row["metric"] == "stale_exposure" and row["numerator"] > 0)
    lines = [
        "# CareTrace final suite",
        "",
        "Synthetic data only. Not for clinical use.",
        "",
        f"Run `{run_id}`. Mode: {mode}.",
        f"Preflight Meko estimate: {estimate} calls. Usable Meko budget: {USABLE} of 1000 after a 20% rehearsal reserve.",
        f"Blocked before execution: {'yes' if blocked and not rows else 'no'}.",
        "",
        "## Development",
        "",
        _table(development),
        "",
        "## Held-out H1–H4",
        "",
        "Held-out rows are not pooled with the development metrics.",
        "",
        _table(held),
        "",
        "## Failures",
        "",
    ]
    if failures:
        lines.append(_table(failures))
    else:
        lines.append("No CareTrace or null-replay failure was recorded.")
    lines.extend(
        [
            "",
            "## Tokens",
            "",
            f"Measured tokens: 0. Estimated tokens: {llm_calls * TOKEN_ESTIMATE} "
            f"({TOKEN_ESTIMATE} per model call, {llm_calls} calls).",
            f"Measured LLM calls: {llm_calls}.",
            f"Measured Meko calls: {meko_calls}. "
            + (
                "These are offline double calls, not portal quota."
                if mode == "offline"
                else "These are live Meko client calls and count against the usable budget."
            ),
            "",
            "## Limitations",
            "",
            (
                "- Offline substitution. This run did not call Meko or OpenAI."
                if mode == "offline"
                else "- Live mode used the configured Meko client and the configured model adapter. "
                "Each arm opened its own client. Run keys include the suite id and the arm, "
                "and each agent turn calls conversation_add_message."
            ),
            "- D4 injects the correction only in C. Recall opening tests configured behavior, not model superiority.",
            "- The eight controls mix exposure, isolation and integrity checks. They are not a clinical error rate.",
            "- Fresh clients may share Meko storage. Use a fresh database for the D8 experiment.",
            "- One pass per arm. The plan's five repeats are not in this file.",
            "- Arm B is a newest-receipt projection over the same ledger. It does not rewrite stored facts.",
            "- The ledger in this run is local PostgreSQL. The free-tier datapack returned an empty YSQL connection string.",
            "- Usability timing was not collected from outside readers.",
            "- D7 cross-organization exchange is not in this suite.",
        ]
    )
    for note in notes:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def _table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No rows."
    header = "| Arm | Fixture | Metric | Numerator | Denominator | Value | Held out |"
    rule = "| --- | --- | --- | --- | --- | --- | --- |"
    body = [
        f"| {row['arm']} | {row['fixture']} | {row['metric']} | {row['numerator']} | {row['denominator']} | {row['value']} | {row['held_out']} |"
        for row in rows
    ]
    return "\n".join([header, rule, *body])


def _write(
    output_dir: Path,
    rows: list[dict[str, Any]],
    summary: str,
    *,
    mode: str,
    llm_calls: int,
    meko_calls: int,
) -> dict[str, str]:
    csv_path = output_dir / "final.csv"
    summary_path = output_dir / "final-summary.md"
    fieldnames = [
        "arm",
        "fixture",
        "metric",
        "numerator",
        "denominator",
        "value",
        "held_out",
        "mode",
        "llm_calls",
        "meko_calls",
    ]
    source = rows or [
        {
            "arm": "run",
            "fixture": "budget",
            "metric": "not_started",
            "numerator": 0,
            "denominator": 0,
            "value": "",
            "held_out": "no",
        }
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in source:
            writer.writerow({**row, "mode": mode, "llm_calls": llm_calls, "meko_calls": meko_calls})
    summary_path.write_text(summary, encoding="utf-8")
    return {"csv": str(csv_path), "summary": str(summary_path)}
