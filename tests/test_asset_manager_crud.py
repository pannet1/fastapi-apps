from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_inventory_ui_full_crud():
    # 1. Create a batch via UI form
    batch_resp = client.post(
        "/asset-manager/create-batch",
        data={
            "supplier": "CRUD Test Supplier",
            "desc": "CRUD Test Batch",
            "date_str": "2026-12-20",
        },
        follow_redirects=False,
    )
    assert batch_resp.status_code == 303

    batches_html = client.get("/asset-manager/batch").text
    assert "CRUD Test Supplier" in batches_html

    # Create an inventory item with flexible specs via /save-inventory
    create_resp = client.post(
        "/asset-manager/save-inventory",
        data={
            "batch_pk": "1",
            "brand": "Lenovo",
            "model": "ThinkPad X280",
            "serial": "CRUD-X280-001",
            "purchase_price": "10000",
            "profit": "3000",
            "status": "Servicing",
            "lot_item_id": "99",
            "specs": 'CPU: i5-8350U\nRAM: 8GB DDR4\nDisplay: 12.5"\nStorage: 256GB NVMe\nOS: Win 11\nAdaptor: Yes',
            "custody": "In Hand",
            "notes": "Keyboard test pending",
            "description": "Clean business ultrabook",
            "next_url": "/all-items",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 303
    assert create_resp.headers["location"] == "/asset-manager/all-items"

    # 2. Read / Filter / Search on /all-items
    inv = client.get("/asset-manager/api/agent/inventory").json()
    created = next(i for i in inv["items"] if i["serial"] == "CRUD-X280-001")
    iid = created["inventory_id"]
    assert "i5-8350U" in created["specs"]
    assert created["selling_price"] == 13000.0

    filtered = client.get("/asset-manager/all-items?status=Servicing&q=CRUD-X280-001")
    assert filtered.status_code == 200
    assert "ThinkPad X280" in filtered.text
    assert "i5-8350U" in filtered.text

    # 3. Update via /edit-item/{id} -> /update-item
    edit_page = client.get(f"/asset-manager/edit-item/{iid}")
    assert edit_page.status_code == 200
    assert "Clean business ultrabook" in edit_page.text

    upd_resp = client.post(
        "/asset-manager/update-item",
        data={
            "inventory_id": str(iid),
            "batch_id": "1",
            "lot_item_id": "99",
            "brand": "Lenovo",
            "model": "ThinkPad X280 Touch",
            "serial": "CRUD-X280-001",
            "specs": 'CPU: i5-8350U\nRAM: 16GB DDR4\nDisplay: 12.5" FHD\nStorage: 512GB NVMe\nOS: Win 11 Pro\nAdaptor: Yes',
            "custody": "In Hand",
            "notes": "Tested OK",
            "description": "Clean business ultrabook updated",
            "purchase_price": "10000",
            "total_expenses": "500",
            "profit": "3500",
            "selling_price": "14000",
            "status": "Ready",
        },
        follow_redirects=False,
    )
    assert upd_resp.status_code == 303

    inv_after = client.get("/asset-manager/api/agent/inventory").json()
    updated = next(i for i in inv_after["items"] if i["inventory_id"] == iid)
    assert updated["model"] == "ThinkPad X280 Touch"
    assert "16GB DDR4" in updated["specs"]
    assert updated["status"] == "Ready"
    assert updated["description"] == "Clean business ultrabook updated"

    # 4. Inspection Log Add + Delete
    log_resp = client.post(
        f"/asset-manager/add-inspection-log/{iid}",
        data={"log_date": "20-Dec-2026", "test_area": "Battery", "comments": "88% health"},
        follow_redirects=False,
    )
    assert log_resp.status_code == 303
    inv_logs = client.get("/asset-manager/api/agent/inventory").json()
    item_logs = next(i for i in inv_logs["items"] if i["inventory_id"] == iid)["inspection_logs"]
    assert len(item_logs) == 1
    assert item_logs[0]["test"] == "Battery"

    del_log_resp = client.post(
        f"/asset-manager/delete-inspection-log/{item_logs[0]['id']}",
        follow_redirects=False,
    )
    assert del_log_resp.status_code == 303

    # 5. Delete unsold item
    del_resp = client.post(
        f"/asset-manager/delete-item/{iid}",
        data={"next_url": "/all-items"},
        follow_redirects=False,
    )
    assert del_resp.status_code == 303
    inv_final = client.get("/asset-manager/api/agent/inventory").json()
    assert all(i["inventory_id"] != iid for i in inv_final["items"])


def test_inventory_sort_by_status():
    client.post(
        "/asset-manager/save-inventory",
        data={
            "batch_pk": "1",
            "brand": "Dell",
            "model": "Sort Servicing Unit",
            "serial": "SORT-SVC-1",
            "purchase_price": "1000",
            "profit": "500",
            "status": "Servicing",
        },
        follow_redirects=False,
    )
    client.post(
        "/asset-manager/save-inventory",
        data={
            "batch_pk": "1",
            "brand": "Dell",
            "model": "Sort Ready Unit",
            "serial": "SORT-RDY-1",
            "purchase_price": "1000",
            "profit": "500",
            "status": "Ready",
        },
        follow_redirects=False,
    )

    asc_html = client.get("/asset-manager/all-items?sort=status_asc").text
    assert asc_html.index("Sort Ready Unit") < asc_html.index("Sort Servicing Unit")

    desc_html = client.get("/asset-manager/all-items?sort=status_desc").text
    assert desc_html.index("Sort Servicing Unit") < desc_html.index("Sort Ready Unit")

    batch_asc_html = client.get("/asset-manager/add-items/1?sort=status_asc").text
    assert batch_asc_html.index("Sort Ready Unit") < batch_asc_html.index("Sort Servicing Unit")

    # Profit sorting on /add-items/1 (uses selling_price - purchase_price)
    client.post(
        "/asset-manager/save-inventory",
        data={
            "batch_pk": "1",
            "brand": "Dell",
            "model": "Profit High Unit",
            "serial": "PROFIT-HIGH-1",
            "purchase_price": "1000",
            "profit": "9000",
            "status": "Ready",
        },
        follow_redirects=False,
    )
    client.post(
        "/asset-manager/save-inventory",
        data={
            "batch_pk": "1",
            "brand": "Dell",
            "model": "Profit Low Unit",
            "serial": "PROFIT-LOW-1",
            "purchase_price": "5000",
            "profit": "-1000",
            "status": "Ready",
        },
        follow_redirects=False,
    )
    profit_desc = client.get("/asset-manager/add-items/1?sort=profit_desc").text
    assert profit_desc.index("Profit High Unit") < profit_desc.index("Profit Low Unit")
    profit_asc = client.get("/asset-manager/add-items/1?sort=profit_asc").text
    assert profit_asc.index("Profit Low Unit") < profit_asc.index("Profit High Unit")

    # Combined multi-column sort: Status primary (Ready first) + Profit secondary (High -> Low)
    client.post(
        "/asset-manager/save-inventory",
        data={
            "batch_pk": "1",
            "brand": "Dell",
            "model": "Servicing Mega Profit",
            "serial": "PROFIT-SVC-99",
            "purchase_price": "1000",
            "profit": "50000",
            "status": "Servicing",
        },
        follow_redirects=False,
    )
    combo = client.get("/asset-manager/add-items/1?sort=status_asc,profit_desc").text
    assert combo.index("Profit High Unit") < combo.index("Profit Low Unit") < combo.index("Servicing Mega Profit")
    # Clicking Status on status_asc,profit_desc preserves profit_desc
    assert "sort=status_desc,profit_desc" in combo
    # Clicking Profit on status_asc,profit_desc preserves status_asc
    assert "sort=status_asc,profit_asc" in combo
