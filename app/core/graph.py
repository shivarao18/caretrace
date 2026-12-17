"""Dependency traversal. Retrieved edges never enter the impact set."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import psycopg

TRAVERSAL_RELATIONS = ("supplied", "cited", "produced", "derived")

_IMPACT_SQL = """
WITH RECURSIVE impact AS (
    SELECT
        'fact'::text AS kind,
        %(fact_id)s AS id,
        ARRAY[%(fact_id)s] AS path,
        FALSE AS cycle
    UNION
    SELECT
        e.child_type,
        e.child_id,
        impact.path || e.child_id,
        e.child_id = ANY (impact.path)
    FROM edges e
    JOIN impact
      ON e.parent_type = impact.kind
     AND e.parent_id = impact.id
    WHERE e.case_id = %(case_id)s
      AND e.run_id = %(run_id)s
      AND e.relation IN ('supplied', 'cited', 'produced', 'derived')
      AND NOT impact.cycle
)
SELECT kind, id, cycle FROM impact
"""


@dataclass
class Impact:
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    cycle: bool = False
    visits: dict[UUID, int] = field(default_factory=dict)


def record_edge(
    conn: psycopg.Connection,
    *,
    case_id,
    run_id,
    parent_type: str,
    parent_id,
    child_type: str,
    child_id,
    relation: str,
) -> None:
    from app.core.cases import new_id

    with conn.transaction():
        conn.execute(
            """
            INSERT INTO edges (
                id, case_id, parent_type, parent_id, child_type, child_id, relation, run_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT ON CONSTRAINT edges_unique_directed DO NOTHING
            """,
            (new_id(), case_id, parent_type, parent_id, child_type, child_id, relation, run_id),
        )


def impact(conn: psycopg.Connection, *, case_id, run_id, fact_id) -> Impact:
    fact = conn.execute(
        "SELECT case_id FROM fact_versions WHERE id = %s",
        (fact_id,),
    ).fetchone()
    if fact is None or fact["case_id"] != case_id:
        raise ValueError("fact is not in the requested case")
    rows = conn.execute(
        _IMPACT_SQL,
        {"fact_id": fact_id, "case_id": case_id, "run_id": run_id},
    ).fetchall()
    result = Impact()
    seen: set[UUID] = set()
    ordered_ids: list[UUID] = []
    visits: Counter[UUID] = Counter()
    for row in rows:
        if row["cycle"]:
            result.cycle = True
            continue
        if row["kind"] != "artifact":
            continue
        visits[row["id"]] += 1
        if row["id"] not in seen:
            seen.add(row["id"])
            ordered_ids.append(row["id"])
    result.visits = dict(visits)
    if ordered_ids:
        loaded = conn.execute(
            "SELECT * FROM artifacts WHERE id = ANY(%s)",
            (ordered_ids,),
        ).fetchall()
        by_id = {row["id"]: row for row in loaded}
        result.artifacts = [by_id[identifier] for identifier in ordered_ids if identifier in by_id]
    return result


def artifact_order(
    conn: psycopg.Connection,
    *,
    case_id,
    run_id,
    artifacts: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, set[str]], bool]:
    """Topological order of affected artifacts. A cycle is reported and not replayed."""
    by_logical: dict[str, dict[str, Any]] = {}
    for artifact in artifacts:
        current = by_logical.get(artifact["logical_id"])
        if current is None or artifact["version"] > current["version"]:
            by_logical[artifact["logical_id"]] = artifact
    if not by_logical:
        return [], {}, False
    id_to_logical = {row["id"]: logical for logical, row in by_logical.items()}
    edges = conn.execute(
        """
        SELECT * FROM edges
        WHERE case_id = %s
          AND run_id = %s
          AND relation IN ('supplied', 'cited', 'produced', 'derived')
        """,
        (case_id, run_id),
    ).fetchall()
    parents_of_decision: dict[Any, set[str]] = defaultdict(set)
    children_of_decision: dict[Any, set[str]] = defaultdict(set)
    for edge in edges:
        if edge["parent_type"] == "artifact" and edge["parent_id"] in id_to_logical and edge["child_type"] == "decision":
            parents_of_decision[edge["child_id"]].add(id_to_logical[edge["parent_id"]])
        if (
            edge["parent_type"] == "decision"
            and edge["child_type"] == "artifact"
            and edge["child_id"] in id_to_logical
        ):
            children_of_decision[edge["parent_id"]].add(id_to_logical[edge["child_id"]])
    successors: dict[str, set[str]] = {logical: set() for logical in by_logical}
    parents: dict[str, set[str]] = {logical: set() for logical in by_logical}
    indegree = {logical: 0 for logical in by_logical}
    for decision_id, parent_ids in parents_of_decision.items():
        for child in children_of_decision.get(decision_id, ()):
            for parent in parent_ids:
                if child == parent or child not in successors or parent not in successors:
                    continue
                if child not in successors[parent]:
                    successors[parent].add(child)
                    parents[child].add(parent)
                    indegree[child] += 1
    ready = sorted(logical for logical, degree in indegree.items() if degree == 0)
    ordered: list[str] = []
    while ready:
        node = ready.pop(0)
        ordered.append(node)
        newly_ready = []
        for child in sorted(successors[node]):
            indegree[child] -= 1
            if indegree[child] == 0:
                newly_ready.append(child)
        ready.extend(newly_ready)
        ready.sort()
    if len(ordered) != len(by_logical):
        return [by_logical[logical] for logical in ordered], parents, True
    return [by_logical[logical] for logical in ordered], parents, False


def label_path(
    conn: psycopg.Connection,
    *,
    case_id,
    run_id,
    fact_id,
    target_artifact_id,
) -> list[str]:
    edges = conn.execute(
        """
        SELECT parent_type, parent_id, child_type, child_id
        FROM edges
        WHERE case_id = %s
          AND run_id = %s
          AND relation IN ('supplied', 'cited', 'produced', 'derived')
        """,
        (case_id, run_id),
    ).fetchall()
    outgoing: dict[tuple[str, Any], list[tuple[str, Any]]] = defaultdict(list)
    for edge in edges:
        outgoing[(edge["parent_type"], edge["parent_id"])].append((edge["child_type"], edge["child_id"]))
    start = ("fact", fact_id)
    target = ("artifact", target_artifact_id)
    came_from: dict[tuple[str, Any], tuple[str, Any] | None] = {start: None}
    queue: deque[tuple[str, Any]] = deque([start])
    found = False
    while queue:
        node = queue.popleft()
        if node == target:
            found = True
            break
        for child in outgoing.get(node, []):
            if child not in came_from:
                came_from[child] = node
                queue.append(child)
    if not found:
        return []
    chain: list[tuple[str, Any]] = []
    cursor: tuple[str, Any] | None = target
    while cursor is not None:
        chain.append(cursor)
        cursor = came_from[cursor]
    chain.reverse()
    labels: list[str] = []
    for kind, identifier in chain:
        if kind == "fact":
            row = conn.execute(
                "SELECT fact_key FROM fact_versions WHERE id = %s",
                (identifier,),
            ).fetchone()
            if row:
                labels.append(row["fact_key"])
        elif kind == "artifact":
            row = conn.execute(
                "SELECT logical_id FROM artifacts WHERE id = %s",
                (identifier,),
            ).fetchone()
            if row:
                labels.append(row["logical_id"])
    return labels


def direct_inputs(conn: psycopg.Connection, artifact_id) -> list[str]:
    rows = conn.execute(
        """
        SELECT src.logical_id
        FROM edges produced
        JOIN edges incoming
          ON incoming.child_type = 'decision'
         AND incoming.child_id = produced.parent_id
         AND incoming.parent_type = 'artifact'
         AND incoming.relation IN ('supplied', 'derived')
        JOIN artifacts src ON src.id = incoming.parent_id
        WHERE produced.child_type = 'artifact'
          AND produced.child_id = %s
          AND produced.relation = 'produced'
        ORDER BY src.logical_id
        """,
        (artifact_id,),
    ).fetchall()
    return [row["logical_id"] for row in rows]
