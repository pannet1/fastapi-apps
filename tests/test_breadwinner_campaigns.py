from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_breadwinner_field_actions_and_campaign_performance(tmp_path, monkeypatch):
    monkeypatch.setenv("TASKS_JSON_PATH", str(tmp_path / "tasks.json"))
    # 1. Create a field action linked to an active campaign
    resp1 = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Test Campaign Visit",
            "action": "Pitch switchboard demo to Mr. Stephan",
            "time": "14:00",
            "campaign_slug": "stephan_switchboard_retrofit"
        }
    )
    assert resp1.status_code == 200
    action1_data = resp1.json()
    action1_id = action1_data["action_id"]
    assert action1_data["campaign_slug"] == "stephan_switchboard_retrofit"

    # 2. Create an independent field action (no campaign)
    resp2 = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Personal Laptop Diagnostics",
            "action": "Clean motherboard fan and repaste thermal gel",
            "time": "16:00",
            "campaign_slug": None
        }
    )
    assert resp2.status_code == 200
    action2_data = resp2.json()
    action2_id = action2_data["action_id"]
    assert action2_data["campaign_slug"] is None

    try:
        # 3. Query filtered actions
        all_actions = client.get("/breadwinner/api/actions").json()["actions"]
        assert any(a["id"] == action1_id for a in all_actions)
        assert any(a["id"] == action2_id for a in all_actions)

        # Filter by campaign
        camp_actions = client.get("/breadwinner/api/actions?campaign_slug=stephan_switchboard_retrofit").json()["actions"]
        assert any(a["id"] == action1_id for a in camp_actions)
        assert not any(a["id"] == action2_id for a in camp_actions)

        # Filter by independent
        ind_actions = client.get("/breadwinner/api/actions?campaign_slug=independent").json()["actions"]
        assert any(a["id"] == action2_id for a in ind_actions)
        assert not any(a["id"] == action1_id for a in ind_actions)

        # 4. Check campaign performance endpoint
        perf_resp = client.get("/breadwinner/api/campaigns/stephan_switchboard_retrofit/performance")
        assert perf_resp.status_code == 200
        perf_data = perf_resp.json()
        assert perf_data["campaign"]["slug"] == "stephan_switchboard_retrofit"
        assert "metrics" in perf_data
        assert perf_data["metrics"]["total_actions"] >= 1
        assert any(a["id"] == action1_id for a in perf_data["actions"])

        # Mark action1 as done and check performance recalculation
        client.put(f"/breadwinner/api/actions/{action1_id}", json={"status": "done"})
        perf_resp2 = client.get("/breadwinner/api/campaigns/stephan_switchboard_retrofit/performance")
        perf_data2 = perf_resp2.json()
        assert perf_data2["metrics"]["completed_actions"] >= 1

        # 5. Check all campaigns performance summary endpoint
        all_perf_resp = client.get("/breadwinner/api/campaigns/performance")
        assert all_perf_resp.status_code == 200
        all_perf_data = all_perf_resp.json()
        assert "campaigns_performance" in all_perf_data
        assert "independent_actions" in all_perf_data
        assert all_perf_data["independent_actions"]["total"] >= 1

        # 6. Verify breadwinner dashboard HTML renders with grouped campaign relation
        dash_resp = client.get("/breadwinner/")
        assert dash_resp.status_code == 200
        assert "Campaigns" in dash_resp.text
        assert "Campaign Progress" in dash_resp.text
        assert "Independent" in dash_resp.text
        assert 'data-campaign-group="stephan_switchboard_retrofit"' in dash_resp.text
        assert 'data-campaign-group="independent"' in dash_resp.text
        assert "Scheduled Campaign Field Actions" in dash_resp.text
        assert "Independent Field Actions" in dash_resp.text

    finally:
        # Clean up test actions
        client.delete(f"/breadwinner/api/actions/{action1_id}")
        client.delete(f"/breadwinner/api/actions/{action2_id}")


def test_breadwinner_tasks_json_export(tmp_path, monkeypatch):
    import json

    tasks_file = tmp_path / "tasks.json"
    monkeypatch.setenv("TASKS_JSON_PATH", str(tasks_file))

    resp = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Verify Export Task",
            "action": "Confirm pending action syncs to tasks.json",
            "time": "12:15",
            "campaign_slug": None,
        },
    )
    assert resp.status_code == 200
    action_id = resp.json()["action_id"]

    try:
        exported = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert any(
            item["task"] == "Verify Export Task" and item["time"] == "12:15"
            for item in exported
        )

        # Marking done removes it from tasks.json
        upd = client.put(f"/breadwinner/api/actions/{action_id}", json={"status": "done"})
        assert upd.status_code == 200
        exported_after_done = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert not any(item["task"] == "Verify Export Task" for item in exported_after_done)

        # Reopening puts it back and explicit /api/actions/export succeeds cleanly
        reopen = client.put(f"/breadwinner/api/actions/{action_id}", json={"status": "pending"})
        assert reopen.status_code == 200
        exp = client.post("/breadwinner/api/actions/export")
        assert exp.status_code == 200
        exp_data = exp.json()
        assert exp_data["status"] == "exported"
        assert exp_data["path"] == str(tasks_file)
        assert exp_data["count"] >= 1
    finally:
        del_resp = client.delete(f"/breadwinner/api/actions/{action_id}")
        assert del_resp.status_code == 200
        exported_final = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert not any(item["task"] == "Verify Export Task" for item in exported_final)


def test_breadwinner_tasks_json_excludes_non_active_campaigns(tmp_path, monkeypatch):
    import json
    import sys
    from pathlib import Path

    breadwinner_src = str(Path(__file__).resolve().parents[1] / "apps" / "breadwinner" / "src")
    if breadwinner_src not in sys.path:
        sys.path.insert(0, breadwinner_src)
    from sm_database import get_connection

    tasks_file = tmp_path / "tasks.json"
    monkeypatch.setenv("TASKS_JSON_PATH", str(tasks_file))

    slug = "test_campaign_export_filter"
    camp_resp = client.post(
        "/breadwinner/api/campaigns",
        json={
            "slug": slug,
            "name": "Test Export Filter Campaign",
            "start_date": "2026-12-01",
            "end_date": "2026-12-31",
            "target_revenue": 1000.0,
            "status": "proposed",
        },
    )
    assert camp_resp.status_code == 200

    act_resp = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Campaign Filter Test Task",
            "action": "Should only export while campaign is active",
            "time": "12:30",
            "campaign_slug": slug,
        },
    )
    assert act_resp.status_code == 200
    action_id = act_resp.json()["action_id"]

    try:
        exported_proposed = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert not any(item["task"] == "Campaign Filter Test Task" for item in exported_proposed)
        assert not any(
            item["task"] == "Local Repair Shop Motherboard Triage Pitch"
            for item in exported_proposed
        )

        assert client.post(f"/breadwinner/api/campaigns/{slug}/agree").status_code == 200
        exported_active = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert any(item["task"] == "Campaign Filter Test Task" for item in exported_active)

        assert client.post(f"/breadwinner/api/campaigns/{slug}/disagree").status_code == 200
        exported_disagreed = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert not any(item["task"] == "Campaign Filter Test Task" for item in exported_disagreed)

        assert client.post(f"/breadwinner/api/campaigns/{slug}/agree").status_code == 200
        assert client.post(f"/breadwinner/api/campaigns/{slug}/complete").status_code == 200
        exported_completed = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert not any(item["task"] == "Campaign Filter Test Task" for item in exported_completed)
    finally:
        client.delete(f"/breadwinner/api/actions/{action_id}")
        conn = get_connection()
        conn.execute("DELETE FROM campaigns WHERE slug = ?", (slug,))
        conn.commit()
        conn.close()
        client.post("/breadwinner/api/actions/export")
