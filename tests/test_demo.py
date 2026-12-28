"""Run API contracts against disposable, synthetic data only."""
from datetime import date
from pathlib import Path
from uuid import uuid4
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import db, main
from demo.seed import seed


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "db" / "sample.sqlite3"
    monkeypatch.setattr(db, "DB_PATH", path)
    monkeypatch.setattr(db, "DATA_DIR", path.parent)
    for fn in (db.initialize_database, db.get_connection, db.connection_scope.__wrapped__):
        monkeypatch.setattr(fn, "__defaults__", (path,))
    connect = sqlite3.connect

    def isolated(database, *args, **kw):
        assert Path(database).resolve() == path.resolve()
        return connect(database, *args, **kw)

    monkeypatch.setattr(sqlite3, "connect", isolated)
    return path


@pytest.fixture
def api(store):
    with TestClient(main.app) as client:
        yield client


def add(client, name, price=150):
    r = client.post("/api/products", json=dict(name=name, capacity="350ml", category="その他",
                                               sale_price=price, pack_size=30))
    assert r.status_code == 201
    return r.json()["id"]


def order(*items):
    return dict(request_id=str(uuid4()), purchased_on="2026-04-30", items=list(items))


def item(pid, n, price, size=1):
    return dict(product_id=pid, quantity=n, price=price, pack_size=size,
                mode="case" if size > 1 else "piece")


def test_sales_allocation_profit_and_revisions(api):
    a, b = add(api, "空"), add(api, "森", 200)
    path = "/api/sales-confirmations"
    r = api.post(path, json=dict(vending_machine_id=1, previous_checked_at="2026-04-29T09:00:00+09:00",
                                 checked_at="2026-05-01T09:00:00+09:00", items=[
        dict(product_id=a, sold_quantity=4, temperature="HOT"),
        dict(product_id=b, sold_quantity=6, temperature="ICE")]))
    assert r.status_code == 201
    saved = r.json()
    assert saved["total_sales_amount"] == 1800
    url = path + "/" + str(saved["id"])
    before = api.get(url).json()
    data = order(item(a, 2, 2100, 30), item(b, 5, 76))
    batch = "/api/purchases/bottle/batch"
    result = api.post(batch, json=data)
    assert result.status_code == 201 and api.post(batch, json=data).json() == result.json()
    assert api.get(url).json() == before
    assert api.patch(f"/api/products/{a}", json={"pack_size": 12}).json()["pack_size"] == 12
    rows = api.get("/api/purchases/bottle").json()
    assert [(r["pack_size"], r["price"]) for r in rows] == [(5, 380), (60, 4200)]
    report = api.get("/api/analysis/profit?machine_id=1&start=2026-04-30&end=2026-05-01").json()
    s = report["summary"]["selected"]
    assert (s["amount"], s["quantity"], s["cost"], s["gross"], s["rate"]) == (1800, 10, 736, 1064, 59.1)
    assert [(m["quantity"], m["amount"]) for m in report["timeline"]] == [(5, 900), (5, 900)]
    correction = dict(version=saved["version"], items=[
        dict(id=row["id"], sold_quantity=1) for row in saved["items"]])
    updated = api.patch(url, json=correction)
    assert updated.is_success and updated.json()["total_sales_amount"] == 350
    canceled = api.post(url + "/cancel", json={"version": updated.json()["version"]})
    assert canceled.is_success and canceled.json()["canceled"]


def test_batch_atomic_and_history(api):
    a, b = add(api, "月"), add(api, "花")
    path = "/api/purchases/bottle"
    for invalid in (order(), order(item(a, 1, 100), item(b, 1, 200, 12)),
                    order(item(a, 1, 100), item(a, 1, 10)), order(item(a, 0, 1))):
        assert api.post(path + "/batch", json=invalid).status_code in (409, 422)
    assert api.get(path).json() == []
    data = order(item(a, 3, 125))
    rid, = api.post(path + "/batch", json=data).json()["ids"]
    url = f"{path}/{rid}"
    assert api.put(url, json=dict(product_id=b, purchased_on="2026-04-29", pack_size=10, price=950)).is_success
    assert api.get(path).json()[0]["price"] == 950
    assert api.delete(url).is_success and api.get(path).json() == []


def test_catalog_images_and_assets(api):
    assert api.get("/api/health").json() == {"status": "ok"}
    html = api.get("/").text
    for script in ("common", "app", "history", "operations", "tobacco", "analytics", "purchases"):
        assert f"/{script}.js?v=" in html
    product = dict(name="雲", category="その他", capacity="500ml", sale_price=130, pack_size=24)
    image = Path(__file__).parents[1] / "demo/images/D01.png"
    r = api.post("/api/products/with-image", files={
        "product": (None, json.dumps(product)), "image": ("cloud.png", image.read_bytes(), "image/png")})
    assert r.status_code == 201
    url = r.json()["image_path"]
    assert api.get(url).is_success
    assert api.get("/media/product-images/previews/v1/" + url.split("/")[-1] + ".webp").is_success


def test_layout_stock_and_reopen(store):
    seed(date(2026, 5, 31))
    with pytest.raises(FileExistsError):
        seed(date(2026, 6, 1))
    with TestClient(main.app) as client:
        assert len(client.get("/api/vending-machines").json()) == 2
        slots = client.get("/api/vending-machines/1/internal-slots").json()
        assert {s["temperature"] for s in slots if s["product"]} == {"HOT", "ICE"}
        for endpoint, count in (("front", 58), ("internal", 24)):
            layout = client.get(f"/api/tobacco/2/{endpoint}-layout").json()
            assert sum(s["product_id"] is not None for s in layout["slots"]) == count
        state = "/api/tobacco/2/state"
        pid = client.get("/api/tobacco/products").json()[0]["id"]
        assert client.post(f"/api/products/{pid}/reprocess-image", json={"background_removal": False}).is_success
        before = client.get(state).json()
        assert client.post("/api/purchases/box/batch", json=order(item(pid, 2, 4400, 10))).is_success
        assert client.get(state).json() == before
        data = dict(version=before["version"], checked_at="2026-06-01T10:00:00+09:00",
                    items=[dict(product_id=pid, before_quantity=15, restock_quantity=5,
                                interim_added=2, removed=1)])
        result = client.post("/api/tobacco/2/checks", json=data).json()["check"]
        assert result["total_boxes"] == 6 and result["items"][0]["after_quantity"] == 20
        assert client.get("/api/sales-confirmations?vending_machine_id=1").is_success
    with db.connection_scope() as c:
        assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert not c.execute("pragma foreign_key_check").fetchall()


def test_upgrade_without_purchase_data(store):
    db.initialize_database()
    with db.connection_scope() as c:
        c.execute("DROP TABLE purchases")
        c.execute("ALTER TABLE products DROP COLUMN pack_size")
        c.execute("PRAGMA user_version=9")
    db.initialize_database()
    db.initialize_database()
    with db.connection_scope() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert c.execute("SELECT pack_size FROM products").fetchall() == []
        assert c.execute("SELECT count(*) FROM purchases").fetchone()[0] == 0
