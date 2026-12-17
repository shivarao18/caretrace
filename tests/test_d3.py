"""Two allergy claims stay unresolved. A later receipt does not settle them."""

from __future__ import annotations

import json

from app.core.facts import facts_as_of, parse_ts
from app.core.scenario import load_scenario, play_scenario


def test_d3_contradiction_matches_the_answer_key(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "d3" / "scenario.json")
    expected = json.loads((fixtures_dir / "d3" / "expected.json").read_text(encoding="utf-8"))
    played = play_scenario(conn, scenario)
    rows = facts_as_of(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["T"]),
        k=parse_ts(expected["K"]),
        concept=expected["concept"],
    )
    actual = [
        {
            "fact_key": row["fact_key"],
            "state": row["state"],
            "status": row["value_json"]["status"],
            "unit_review": row["unit_review"],
        }
        for row in rows
    ]
    assert actual == expected["rows"]
    assert expected["later_source_does_not_settle"] is True
    assert sum(1 for row in rows if row["state"] == "active") == expected["settled_active_count"]
    assert not any(row["state"] == "superseded" for row in rows)
