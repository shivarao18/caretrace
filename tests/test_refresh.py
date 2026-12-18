"""A later case clock does not make the independent payer output stale."""
from fastapi.testclient import TestClient

from app.agents.llm import OfflineLLM
from app.api.app import create_app
from app.ops.demo import prepare_fresh


def test_refresh(conn, db_url, fixtures_dir, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    model = OfflineLLM()
    seed = prepare_fresh(conn, fixtures_root=fixtures_dir, llm=model, pause_for_review=True)
    app = create_app()
    app.state.demo_case_id = cid = seed["case_id"]
    app.state.refresh_llm = model
    url = f"/cases/{cid}"
    revision = conn.execute("SELECT revision FROM cases WHERE id=%s", (cid,)).fetchone()["revision"]
    data = {"recall": seed["recall_id"], "revision": revision}
    before = model.calls
    with TestClient(app) as client:
        page = client.get(url + "/dependencies").text
        assert page.count('class="sync-Stale"') == 3
        assert page.count('class="sync-Unaffected"') == 1
        assert "A5 · r" in page and "Refresh affected agents" in page
        client.post("/session", data={"role": "prior_authorization"})
        assert client.post(url + "/refresh", data=data).status_code == 403
        client.post("/session", data={"role": "reviewer"})
        assert client.post(url + "/refresh", data=dict(data, revision=0)).status_code == 409
        assert model.calls == before
        result = client.post(url + "/refresh", data=data)
        assert result.status_code == 200
        assert result.text.count('class="sync-Refreshed"') == 3
        assert "Refresh affected agents" not in result.text
        assert client.post(url + "/refresh", data=data).status_code == 409
        assert model.calls == before + 4
        versions = conn.execute("SELECT logical_id, max(version) AS v FROM artifacts WHERE case_id=%s GROUP BY logical_id", (cid,))
        assert {r["logical_id"]: r["v"] for r in versions if r["logical_id"] != "A-RETRIEVED"} == {
            "A1": 2, "A2": 2, "A3": 2, "A4": 2, "A5": 1,
        }
