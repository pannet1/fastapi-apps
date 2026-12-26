from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_breadwinner_field_actions_and_campaign_performance(tmp_path, monkeypatch):
    import sys
    from pathlib import Path

    breadwinner_src = str(Path(__file__).resolve().parents[1] / "apps" / "breadwinner" / "src")
    if breadwinner_src not in sys.path:
        sys.path.insert(0, breadwinner_src)
    from sm_database import get_connection

    monkeypatch.setenv("TASKS_JSON_PATH", str(tmp_path / "tasks.json"))

    active_slug = "test_active_field_actions"
    proposed_slug = "test_proposed_field_actions"
    completed_slug = "test_completed_field_actions"

    for slug, name in [
        (active_slug, "Test Active Field Actions"),
        (proposed_slug, "Test Proposed Field Actions"),
        (completed_slug, "Test Completed Field Actions"),
    ]:
        assert client.post(
            "/breadwinner/api/campaigns",
            json={
                "slug": slug,
                "name": name,
                "end_date": "2026-12-31",
                "target_revenue": 3200.0,
                "status": "proposed",
            },
        ).status_code == 200

    assert client.post(f"/breadwinner/api/campaigns/{active_slug}/agree").status_code == 200
    assert client.post(f"/breadwinner/api/campaigns/{completed_slug}/agree").status_code == 200
    assert client.post(f"/breadwinner/api/campaigns/{completed_slug}/complete").status_code == 200

    # 1. Create a field action linked to an active campaign
    resp1 = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Test Campaign Visit",
            "action": "Pitch switchboard demo to Mr. Stephan",
            "time": "14:00",
            "campaign_slug": active_slug,
        },
    )
    assert resp1.status_code == 200
    action1_data = resp1.json()
    action1_id = action1_data["action_id"]
    assert action1_data["campaign_slug"] == active_slug

    resp1b = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Test Campaign Follow-Up",
            "action": "Follow up with Mr. Stephan",
            "time": "15:00",
            "campaign_slug": active_slug,
        },
    )
    assert resp1b.status_code == 200
    action1b_id = resp1b.json()["action_id"]

    # 2. Create an independent field action (no campaign)
    resp2 = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Personal Laptop Diagnostics",
            "action": "Clean motherboard fan and repaste thermal gel",
            "time": "16:00",
            "campaign_slug": None,
        },
    )
    assert resp2.status_code == 200
    action2_data = resp2.json()
    action2_id = action2_data["action_id"]
    assert action2_data["campaign_slug"] is None

    # 2b. Create actions under proposed and completed campaigns (hidden in Field Actions UI)
    resp_prop = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Hidden Proposed Task",
            "action": "Should not render in Field Actions tab",
            "time": "16:30",
            "campaign_slug": proposed_slug,
        },
    )
    assert resp_prop.status_code == 200
    prop_action_id = resp_prop.json()["action_id"]

    resp_comp = client.post(
        "/breadwinner/api/actions",
        json={
            "task": "Hidden Completed Task",
            "action": "Should not render in Field Actions tab",
            "time": "17:00",
            "campaign_slug": completed_slug,
        },
    )
    assert resp_comp.status_code == 200
    comp_action_id = resp_comp.json()["action_id"]

    try:
        # 3. Query filtered actions
        all_actions = client.get("/breadwinner/api/actions").json()["actions"]
        assert any(a["id"] == action1_id for a in all_actions)
        assert any(a["id"] == action2_id for a in all_actions)

        # Filter by campaign
        camp_actions = client.get(f"/breadwinner/api/actions?campaign_slug={active_slug}").json()["actions"]
        assert any(a["id"] == action1_id for a in camp_actions)
        assert not any(a["id"] == action2_id for a in camp_actions)

        # Filter by independent
        ind_actions = client.get("/breadwinner/api/actions?campaign_slug=independent").json()["actions"]
        assert any(a["id"] == action2_id for a in ind_actions)
        assert not any(a["id"] == action1_id for a in ind_actions)

        # 4. Check campaign performance endpoint
        perf_resp = client.get(f"/breadwinner/api/campaigns/{active_slug}/performance")
        assert perf_resp.status_code == 200
        perf_data = perf_resp.json()
        assert perf_data["campaign"]["slug"] == active_slug
        assert "metrics" in perf_data
        assert perf_data["metrics"]["total_actions"] >= 1
        assert any(a["id"] == action1_id for a in perf_data["actions"])

        # Mark action1 as done -> campaign stays active while action1b is pending
        upd1 = client.put(f"/breadwinner/api/actions/{action1_id}", json={"status": "done"})
        assert upd1.status_code == 200
        assert "campaign_status" not in upd1.json()
        perf_resp2 = client.get(f"/breadwinner/api/campaigns/{active_slug}/performance")
        perf_data2 = perf_resp2.json()
        assert perf_data2["campaign"]["status"] == "active"
        assert perf_data2["metrics"]["completed_actions"] >= 1

        # 5. Check all campaigns performance summary endpoint
        all_perf_resp = client.get("/breadwinner/api/campaigns/performance")
        assert all_perf_resp.status_code == 200
        all_perf_data = all_perf_resp.json()
        assert "campaigns_performance" in all_perf_data
        assert "independent_actions" in all_perf_data
        assert all_perf_data["independent_actions"]["total"] >= 1

        # 6. Verify breadwinner dashboard Field Actions shows active + independent only,
        # and excludes proposed / completed campaign tasks.
        dash_resp = client.get("/breadwinner/")
        assert dash_resp.status_code == 200
        assert "Campaigns" in dash_resp.text
        assert "Campaign Progress" in dash_resp.text
        assert "Independent" in dash_resp.text
        assert f'data-campaign-group="{active_slug}"' in dash_resp.text
        assert 'data-campaign-group="independent"' in dash_resp.text
        assert f'data-campaign-group="{proposed_slug}"' not in dash_resp.text
        assert f'data-campaign-group="{completed_slug}"' not in dash_resp.text
        assert "Hidden Proposed Task" not in dash_resp.text
        assert "Hidden Completed Task" not in dash_resp.text
        assert f'<option value="{active_slug}">' in dash_resp.text
        assert f'<option value="{proposed_slug}">' not in dash_resp.text
        assert f'<option value="{completed_slug}">' not in dash_resp.text
        assert f"openAddActionForCampaign('{active_slug}')" in dash_resp.text
        assert f"restoreProposed('{active_slug}', '#actions')" in dash_resp.text
        assert f"restoreProposed('{active_slug}', '#campaigns')" in dash_resp.text
        assert "Scheduled Campaign Field Actions" in dash_resp.text
        assert "Independent Field Actions" in dash_resp.text

        # 7. Completing the final remaining task auto-completes the active campaign
        upd_final = client.put(f"/breadwinner/api/actions/{action1b_id}", json={"status": "done"})
        assert upd_final.status_code == 200
        assert upd_final.json().get("campaign_status") == "completed"
        perf_done = client.get(f"/breadwinner/api/campaigns/{active_slug}/performance").json()
        assert perf_done["campaign"]["status"] == "completed"
        dash_after = client.get("/breadwinner/")
        assert f'data-campaign-group="{active_slug}"' not in dash_after.text

    finally:
        # Clean up test actions and temporary campaigns
        for aid in (action1_id, action1b_id, action2_id, prop_action_id, comp_action_id):
            client.delete(f"/breadwinner/api/actions/{aid}")
        conn = get_connection()
        conn.execute(
            "DELETE FROM campaigns WHERE slug IN (?, ?, ?)",
            (active_slug, proposed_slug, completed_slug),
        )
        conn.commit()
        conn.close()
        client.post("/breadwinner/api/actions/export")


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

        reset_resp = client.put(f"/breadwinner/api/campaigns/{slug}", json={"status": "proposed"})
        assert reset_resp.status_code == 200
        exported_deferred = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert not any(item["task"] == "Campaign Filter Test Task" for item in exported_deferred)

        assert client.post(f"/breadwinner/api/campaigns/{slug}/agree").status_code == 200
        exported_reagreed = json.loads(tasks_file.read_text(encoding="utf-8"))
        assert any(item["task"] == "Campaign Filter Test Task" for item in exported_reagreed)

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


def test_campaign_create_date_auto_assigned_and_immutable(tmp_path, monkeypatch):
    import datetime
    import sqlite3
    import sys
    from pathlib import Path

    breadwinner_src = str(Path(__file__).resolve().parents[1] / "apps" / "breadwinner" / "src")
    if breadwinner_src not in sys.path:
        sys.path.insert(0, breadwinner_src)
    from sm_database import get_connection

    monkeypatch.setenv("TASKS_JSON_PATH", str(tmp_path / "tasks.json"))
    today = datetime.date.today().isoformat()
    slug = "test_immutable_create_date"

    try:
        # 1. Supplying create_date or extra fields on creation is rejected (422)
        assert client.post(
            "/breadwinner/api/campaigns",
            json={
                "slug": slug,
                "name": "Bad Create Date",
                "create_date": "2020-01-01",
                "end_date": "2027-01-15",
                "target_revenue": 5000.0,
            },
        ).status_code == 422

        # 2. Valid creation assigns today's create_date automatically
        create_resp = client.post(
            "/breadwinner/api/campaigns",
            json={
                "slug": slug,
                "name": "Immutable Create Date Test",
                "end_date": "2027-01-15",
                "target_revenue": 5000.0,
            },
        )
        assert create_resp.status_code == 200
        camp = create_resp.json()["campaign"]
        assert camp["create_date"] == today

        # 3. Attempting to tamper with create_date via PUT fails with 422
        assert client.put(
            f"/breadwinner/api/campaigns/{slug}",
            json={"create_date": "2021-05-05", "target_revenue": 6000.0},
        ).status_code == 422

        # 4. Updating allowed fields succeeds and preserves create_date
        good_put = client.put(
            f"/breadwinner/api/campaigns/{slug}",
            json={"target_revenue": 6500.0, "end_date": "2027-01-20"},
        )
        assert good_put.status_code == 200

        # 5. Direct SQLite UPDATE on create_date is blocked by trigger
        conn = get_connection()
        try:
            try:
                conn.execute("UPDATE campaigns SET create_date = '2020-01-01' WHERE slug = ?", (slug,))
                assert False, "Expected SQLite trigger to block create_date mutation"
            except sqlite3.DatabaseError:
                pass
            row = conn.execute("SELECT create_date, target_revenue FROM campaigns WHERE slug = ?", (slug,)).fetchone()
            assert row["create_date"] == today
            assert row["target_revenue"] == 6500.0
        finally:
            conn.close()

        # 6. Re-POSTing same slug preserves original create_date
        repost_resp = client.post(
            "/breadwinner/api/campaigns",
            json={
                "slug": slug,
                "name": "Immutable Create Date Test v2",
                "end_date": "2027-01-25",
                "target_revenue": 7000.0,
            },
        )
        assert repost_resp.status_code == 200
        assert repost_resp.json()["campaign"]["create_date"] == today
    finally:
        conn = get_connection()
        conn.execute("DELETE FROM campaigns WHERE slug = ?", (slug,))
        conn.commit()
        conn.close()
        client.post("/breadwinner/api/actions/export")
