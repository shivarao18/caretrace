"""Combined admission, mid-stay change, discharge stop, and a late old note."""

from __future__ import annotations

import json

from app.core.facts import draft_facts, parse_ts
from app.core.scenario import load_scenario, play_scenario


def test_d1d2_snapshots_match_the_answer_key(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "d1d2" / "scenario.json")
    expected = json.loads((fixtures_dir / "d1d2" / "expected.json").read_text(encoding="utf-8"))
    played = play_scenario(conn, scenario)
    assert expected["late_note_does_not_overwrite_stop"] is True
    for snapshot in expected["snapshots"]:
        rows = draft_facts(
            conn,
            case_id=played["case_id"],
            t=parse_ts(snapshot["T"]),
            k=parse_ts(snapshot["K"]),
            concept=expected["concept"],
        )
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
        assert actual == snapshot["rows"], snapshot["name"]
