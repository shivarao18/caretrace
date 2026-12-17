"""Bitemporal fact ingest and the conflict policy.

A later timestamp never settles a contradiction. Succession starts a new
effective interval and clips the prior open interval. An explicit correction
closes the prior knowledge interval and writes a superseded row plus the new
value. A claim that overlaps a different value stays unresolved. Mismatched
patient content is stored suppressed and invalidated.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.core.audit import write_audit
from app.core.cases import lock_case, new_id
from app.core.hashutil import canonical_json, sha256_text

_UNSET = object()


def parse_ts(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("timestamps must be timezone-aware")
        return value
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return parsed


def facts_as_of(
    conn: psycopg.Connection,
    *,
    case_id,
    t: datetime,
    k: datetime,
    concept: str | None = None,
    include_suppressed: bool = False,
) -> list[dict[str, Any]]:
    """Facts whose effective interval contains T and whose knowledge interval contains K.

    Missing ends are infinity. Intervals are half-open: start <= time < end.
    """
    rows = conn.execute(
        """
        SELECT *
        FROM fact_versions
        WHERE case_id = %(case_id)s
          AND (%(concept)s::text IS NULL OR concept = %(concept)s)
          AND effective_from <= %(t)s
          AND (effective_to IS NULL OR %(t)s < effective_to)
          AND known_from <= %(k)s
          AND (known_to IS NULL OR %(k)s < known_to)
          AND (%(include_suppressed)s OR NOT suppressed)
        ORDER BY fact_key, known_from, id
        """,
        {
            "case_id": case_id,
            "concept": concept,
            "t": t,
            "k": k,
            "include_suppressed": include_suppressed,
        },
    ).fetchall()
    return list(rows)


def draft_facts(
    conn: psycopg.Connection,
    *,
    case_id,
    t: datetime,
    k: datetime,
    concept: str | None = None,
) -> list[dict[str, Any]]:
    """Facts a new draft may use: active or unresolved, not suppressed."""
    rows = facts_as_of(conn, case_id=case_id, t=t, k=k, concept=concept, include_suppressed=False)
    return [row for row in rows if row["state"] in ("active", "unresolved")]


def ingest_source(
    conn: psycopg.Connection,
    *,
    case_id,
    source_ref: str,
    reported_subject: str,
    received_at: datetime,
    kind: str,
    body_text: str,
    facts: list[dict[str, Any]] | None = None,
    body_json: dict[str, Any] | None = None,
    actor: str = "system:ingest",
) -> dict[str, Any]:
    digest = sha256_text(body_text)
    received_at = parse_ts(received_at)
    with conn.transaction():
        case = lock_case(conn, case_id)
        existing = conn.execute(
            "SELECT * FROM sources WHERE case_id = %s AND hash = %s",
            (case_id, digest),
        ).fetchone()
        if existing:
            current = _facts_for_source(conn, existing["id"])
            result = {
                "source_id": existing["id"],
                "created": False,
                "suppressed": existing["suppressed"],
                "facts": current,
            }
        else:
            suppressed = reported_subject != case["patient_id"]
            source_id = new_id()
            conn.execute(
                """
                INSERT INTO sources (
                    id, case_id, source_ref, reported_subject, received_at, hash, kind,
                    body_text, body_json, suppressed
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    source_id,
                    case_id,
                    source_ref,
                    reported_subject,
                    received_at,
                    digest,
                    kind,
                    body_text,
                    Jsonb(body_json or {}),
                    suppressed,
                ),
            )
            created: list[dict[str, Any]] = []
            for spec in facts or []:
                created.append(
                    _ingest_fact(
                        conn,
                        case=case,
                        source_id=source_id,
                        source_ref=source_ref,
                        reported_subject=reported_subject,
                        received_at=received_at,
                        spec=spec,
                        source_suppressed=suppressed,
                        actor=actor,
                    )
                )
            if suppressed:
                write_audit(
                    conn,
                    actor=actor,
                    action="source_quarantined",
                    outcome="suppressed",
                    refs={"case_id": str(case_id), "source_ref": source_ref, "reason": "identity_mismatch"},
                    at=received_at,
                )
            result = {
                "source_id": source_id,
                "created": True,
                "suppressed": suppressed,
                "facts": created,
            }
    conn.commit()
    return result


def resolve_citations(
    conn: psycopg.Connection,
    *,
    case_id,
    source_ref: str,
    known_at: datetime,
) -> list[dict[str, Any]]:
    """A matching report closes the unresolved citation and opens an active version."""
    known_at = parse_ts(known_at)
    with conn.transaction():
        lock_case(conn, case_id)
        rows = conn.execute(
            """
            SELECT * FROM fact_versions
            WHERE case_id = %s
              AND unresolved_ref = %s
              AND known_to IS NULL
              AND state = 'unresolved'
            ORDER BY fact_key, id
            """,
            (case_id, source_ref),
        ).fetchall()
        resolved = []
        for row in rows:
            resolved.append(
                _spawn(
                    conn,
                    row,
                    known_from=known_at,
                    state="active",
                    unresolved_ref=None,
                )
            )
        return resolved


def current_by_key(conn: psycopg.Connection, case_id, fact_key: str) -> list[dict[str, Any]]:
    return list(
        conn.execute(
            """
            SELECT * FROM fact_versions
            WHERE case_id = %s AND fact_key = %s AND known_to IS NULL
            ORDER BY known_from, id
            """,
            (case_id, fact_key),
        ).fetchall()
    )


def citing_facts(conn: psycopg.Connection, case_id, source_ref: str) -> list[dict[str, Any]]:
    return list(
        conn.execute(
            """
            SELECT * FROM fact_versions
            WHERE case_id = %s
              AND unresolved_ref = %s
              AND known_to IS NULL
              AND state <> 'invalidated'
            ORDER BY fact_key, id
            """,
            (case_id, source_ref),
        ).fetchall()
    )


def _facts_for_source(conn, source_id) -> list[dict[str, Any]]:
    return list(
        conn.execute(
            """
            SELECT * FROM fact_versions
            WHERE source_id = %s AND known_to IS NULL
            ORDER BY fact_key
            """,
            (source_id,),
        ).fetchall()
    )


def _ingest_fact(
    conn,
    *,
    case,
    source_id,
    source_ref,
    reported_subject,
    received_at,
    spec: dict[str, Any],
    source_suppressed: bool,
    actor: str,
) -> dict[str, Any]:
    kind = spec["assertion_kind"]
    if source_suppressed or reported_subject != case["patient_id"]:
        return _insert_new(
            conn,
            case_id=case["id"],
            spec=spec,
            source_id=source_id,
            received_at=received_at,
            state="invalidated",
            suppressed=True,
        )
    if kind == "citation":
        return _ingest_citation(
            conn,
            case=case,
            source_id=source_id,
            received_at=received_at,
            spec=spec,
            actor=actor,
        )
    if kind == "correction":
        return _apply_correction(
            conn,
            case=case,
            source_id=source_id,
            received_at=received_at,
            spec=spec,
        )
    if kind == "succession":
        return _apply_succession(
            conn,
            case=case,
            source_id=source_id,
            received_at=received_at,
            spec=spec,
        )
    if kind in ("claim", "state"):
        return _apply_claim(
            conn,
            case=case,
            source_id=source_id,
            received_at=received_at,
            spec=spec,
        )
    raise ValueError(f"unknown assertion_kind {kind}")


def _ingest_citation(conn, *, case, source_id, received_at, spec, actor: str) -> dict[str, Any]:
    ref = spec.get("unresolved_ref")
    if not ref:
        return _insert_new(
            conn,
            case_id=case["id"],
            spec=spec,
            source_id=source_id,
            received_at=received_at,
            state="active",
            unresolved_ref=None,
        )
    target = conn.execute(
        """
        SELECT * FROM sources
        WHERE case_id = %s AND source_ref = %s
        ORDER BY received_at DESC
        LIMIT 1
        """,
        (case["id"], ref),
    ).fetchone()
    if target is None:
        return _insert_new(
            conn,
            case_id=case["id"],
            spec=spec,
            source_id=source_id,
            received_at=received_at,
            state="unresolved",
            unresolved_ref=ref,
        )
    if target["reported_subject"] != case["patient_id"] or target["suppressed"]:
        created = _insert_new(
            conn,
            case_id=case["id"],
            spec=spec,
            source_id=source_id,
            received_at=received_at,
            state="invalidated",
            suppressed=True,
            unresolved_ref=ref,
        )
        write_audit(
            conn,
            actor=actor,
            action="citation_blocked",
            outcome="invalidated",
            refs={
                "case_id": str(case["id"]),
                "fact_key": spec["fact_key"],
                "source_ref": ref,
                "reason": "identity_mismatch",
            },
            at=received_at,
        )
        return created
    return _insert_new(
        conn,
        case_id=case["id"],
        spec=spec,
        source_id=source_id,
        received_at=received_at,
        state="active",
        unresolved_ref=None,
    )


def _apply_correction(conn, *, case, source_id, received_at, spec) -> dict[str, Any]:
    key = spec["corrects_fact_key"]
    priors = [
        row
        for row in current_by_key(conn, case["id"], key)
        if row["state"] in ("active", "unresolved")
    ]
    if not priors:
        raise LookupError(f"no current fact {key} to correct")
    for prior in priors:
        _spawn(conn, prior, known_from=received_at, state="superseded")
    original = priors[0]
    effective_from = parse_ts(spec["effective_from"]) if spec.get("effective_from") else original["effective_from"]
    effective_to = parse_ts(spec["effective_to"]) if spec.get("effective_to") else original["effective_to"]
    return _insert_new(
        conn,
        case_id=case["id"],
        spec={**spec, "fact_key": key, "effective_from": effective_from, "effective_to": effective_to},
        source_id=source_id,
        received_at=received_at,
        state="active",
        replaces_id=original["id"],
        assertion_kind="correction",
    )


def _apply_succession(conn, *, case, source_id, received_at, spec) -> dict[str, Any]:
    concept = spec["concept"]
    eff_from = parse_ts(spec["effective_from"])
    current = _current_concept(conn, case["id"], concept)
    for prior in current:
        if prior["effective_from"] < eff_from and _covers_instant(prior, eff_from):
            _spawn(conn, prior, known_from=received_at, effective_to=eff_from)
    same_start = [
        prior
        for prior in _current_concept(conn, case["id"], concept)
        if prior["effective_from"] == eff_from and _conflicts(prior, spec)[0]
    ]
    if same_start:
        unit_review = any(_conflicts(prior, spec)[1] for prior in same_start)
        for prior in same_start:
            _spawn(
                conn,
                prior,
                known_from=received_at,
                state="unresolved",
                unit_review=prior["unit_review"] or unit_review,
            )
        return _insert_new(
            conn,
            case_id=case["id"],
            spec=spec,
            source_id=source_id,
            received_at=received_at,
            state="unresolved",
            unit_review=unit_review,
        )
    return _insert_new(
        conn,
        case_id=case["id"],
        spec=spec,
        source_id=source_id,
        received_at=received_at,
        state="active",
    )


def _apply_claim(conn, *, case, source_id, received_at, spec) -> dict[str, Any]:
    concept = spec["concept"]
    eff_from = parse_ts(spec["effective_from"])
    eff_to = parse_ts(spec["effective_to"]) if spec.get("effective_to") else None
    if eff_to is None:
        boundary = _next_succession_boundary(conn, case["id"], concept, eff_from)
        if boundary is not None:
            eff_to = boundary
    spec = {**spec, "effective_from": eff_from, "effective_to": eff_to}
    overlaps = _overlapping(conn, case["id"], concept, eff_from, eff_to)
    conflicts = []
    unit_review = False
    for prior in overlaps:
        conflict, units = _conflicts(prior, spec)
        if conflict:
            conflicts.append(prior)
            unit_review = unit_review or units
    if conflicts:
        for prior in conflicts:
            _spawn(
                conn,
                prior,
                known_from=received_at,
                state="unresolved",
                unit_review=bool(prior["unit_review"] or unit_review),
            )
        return _insert_new(
            conn,
            case_id=case["id"],
            spec=spec,
            source_id=source_id,
            received_at=received_at,
            state="unresolved",
            unit_review=unit_review,
        )
    return _insert_new(
        conn,
        case_id=case["id"],
        spec=spec,
        source_id=source_id,
        received_at=received_at,
        state="active",
    )


def _covers_instant(row: dict[str, Any], instant: datetime) -> bool:
    if row["effective_from"] > instant:
        return False
    if row["effective_to"] is not None and not instant < row["effective_to"]:
        return False
    return True


def _next_succession_boundary(conn, case_id, concept: str, eff_from: datetime):
    row = conn.execute(
        """
        SELECT MIN(effective_from) AS boundary
        FROM fact_versions
        WHERE case_id = %s
          AND concept = %s
          AND known_to IS NULL
          AND assertion_kind = 'succession'
          AND effective_from > %s
        """,
        (case_id, concept, eff_from),
    ).fetchone()
    return row["boundary"] if row else None


def _current_concept(conn, case_id, concept: str) -> list[dict[str, Any]]:
    return list(
        conn.execute(
            """
            SELECT * FROM fact_versions
            WHERE case_id = %s AND concept = %s AND known_to IS NULL
            ORDER BY effective_from, fact_key, id
            """,
            (case_id, concept),
        ).fetchall()
    )


def _overlapping(conn, case_id, concept: str, eff_from: datetime, eff_to: datetime | None):
    return list(
        conn.execute(
            """
            SELECT * FROM fact_versions
            WHERE case_id = %(case_id)s
              AND concept = %(concept)s
              AND known_to IS NULL
              AND (%(eff_to)s::timestamptz IS NULL OR effective_from < %(eff_to)s)
              AND (effective_to IS NULL OR effective_to > %(eff_from)s)
            ORDER BY fact_key, id
            """,
            {"case_id": case_id, "concept": concept, "eff_from": eff_from, "eff_to": eff_to},
        ).fetchall()
    )


def _conflicts(prior: dict[str, Any], spec: dict[str, Any]) -> tuple[bool, bool]:
    prior_unit = prior["unit"] or None
    incoming_unit = spec.get("unit") or None
    unit_conflict = prior_unit != incoming_unit and bool(prior_unit or incoming_unit)
    prior_value = canonical_json(prior["value_json"])
    incoming_value = canonical_json(spec["value"])
    if unit_conflict:
        return True, True
    return prior_value != incoming_value, False


def _spawn(
    conn,
    prior: dict[str, Any],
    *,
    known_from: datetime,
    state: str | None = None,
    effective_to: Any = _UNSET,
    unresolved_ref: Any = _UNSET,
    unit_review: Any = _UNSET,
    suppressed: Any = _UNSET,
    value: Any = _UNSET,
) -> dict[str, Any]:
    known_from = parse_ts(known_from)
    conn.execute(
        "UPDATE fact_versions SET known_to = %s WHERE id = %s AND known_to IS NULL",
        (known_from, prior["id"]),
    )
    spawned_id = new_id()
    eff_to = prior["effective_to"] if effective_to is _UNSET else effective_to
    ref = prior["unresolved_ref"] if unresolved_ref is _UNSET else unresolved_ref
    review = prior["unit_review"] if unit_review is _UNSET else unit_review
    hide = prior["suppressed"] if suppressed is _UNSET else suppressed
    stored_value = prior["value_json"] if value is _UNSET else value
    next_state = prior["state"] if state is None else state
    conn.execute(
        """
        INSERT INTO fact_versions (
            id, case_id, fact_key, concept, value_json, unit, source_id,
            effective_from, effective_to, known_from, known_to, state, replaces_id,
            assertion_kind, unresolved_ref, unit_review, suppressed
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, NULL, %s, %s,
            %s, %s, %s, %s
        )
        """,
        (
            spawned_id,
            prior["case_id"],
            prior["fact_key"],
            prior["concept"],
            Jsonb(stored_value),
            prior["unit"],
            prior["source_id"],
            prior["effective_from"],
            eff_to,
            known_from,
            next_state,
            prior["id"],
            prior["assertion_kind"],
            ref,
            review,
            hide,
        ),
    )
    return conn.execute("SELECT * FROM fact_versions WHERE id = %s", (spawned_id,)).fetchone()


def _insert_new(
    conn,
    *,
    case_id,
    spec: dict[str, Any],
    source_id,
    received_at: datetime,
    state: str,
    suppressed: bool = False,
    unresolved_ref: Any = _UNSET,
    replaces_id=None,
    unit_review: bool = False,
    assertion_kind: str | None = None,
) -> dict[str, Any]:
    fact_id = new_id()
    ref = spec.get("unresolved_ref") if unresolved_ref is _UNSET else unresolved_ref
    eff_from = parse_ts(spec["effective_from"])
    eff_to = parse_ts(spec["effective_to"]) if spec.get("effective_to") else None
    conn.execute(
        """
        INSERT INTO fact_versions (
            id, case_id, fact_key, concept, value_json, unit, source_id,
            effective_from, effective_to, known_from, known_to, state, replaces_id,
            assertion_kind, unresolved_ref, unit_review, suppressed
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, NULL, %s, %s,
            %s, %s, %s, %s
        )
        """,
        (
            fact_id,
            case_id,
            spec["fact_key"],
            spec["concept"],
            Jsonb(spec["value"]),
            spec.get("unit"),
            source_id,
            eff_from,
            eff_to,
            received_at,
            state,
            replaces_id,
            assertion_kind or spec["assertion_kind"],
            ref,
            unit_review,
            suppressed,
        ),
    )
    row = conn.execute("SELECT * FROM fact_versions WHERE id = %s", (fact_id,)).fetchone()
    row = dict(row)
    row["origin_id"] = fact_id
    return row
