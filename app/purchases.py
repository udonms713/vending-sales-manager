"""Tax-inclusive pack prices shared by product, independent of machine stock."""
from collections import defaultdict
from datetime import date
from fractions import Fraction
from hashlib import sha256
import json
from uuid import UUID
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import analytics, analysis_scope, db
from .schemas import PositiveInt, NonNegativeInt

router = APIRouter()
Unit = Literal["bottle", "box"]


class Purchase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purchased_on: date
    product_id: PositiveInt
    pack_size: PositiveInt
    price: NonNegativeInt


@router.get("/api/purchases/{unit}")
def history(unit: Unit):
    with db.connection_scope() as c:
        return [dict(row) for row in c.execute("""
            SELECT h.*, p.name, p.capacity FROM purchases h JOIN products p ON p.id=h.product_id
            WHERE p.quantity_unit=? ORDER BY h.purchased_on DESC,h.id DESC""", (unit,))]


def save(unit, data, entry=None):
    with db.connection_scope() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM products WHERE id=? AND quantity_unit=?",
                         (data.product_id, unit)).fetchone():
            raise HTTPException(422, "対象の商品がありません。")
        values = (data.purchased_on.isoformat(), data.product_id, data.pack_size, data.price)
        if entry is None:
            entry = c.execute("""INSERT INTO purchases(purchased_on,product_id,pack_size,price)
                                 VALUES(?,?,?,?)""", values).lastrowid
        else:
            changed = c.execute("""UPDATE purchases SET purchased_on=?,product_id=?,pack_size=?,price=?
                WHERE id=? AND product_id IN (SELECT id FROM products WHERE quantity_unit=?)""",
                                (*values, entry, unit))
            if not changed.rowcount:
                raise HTTPException(404, "対象の仕入履歴がありません。")
        return {"id": entry}


@router.post("/api/purchases/{unit}", status_code=201)
def create(unit: Unit, data: Purchase):
    return save(unit, data)


class BatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: PositiveInt
    mode: Literal["case", "piece"]
    pack_size: PositiveInt
    quantity: PositiveInt
    price: NonNegativeInt


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    purchased_on: date
    items: list[BatchItem] = Field(min_length=1)


@router.post("/api/purchases/{unit}/batch", status_code=201)
def create_batch(unit: Unit, data: Batch):
    key = str(data.request_id)
    fingerprint = sha256((unit + data.model_dump_json()).encode()).hexdigest()
    limit = 2**53 - 1  # Keep quantities and yen exact in the browser.
    with db.connection_scope() as c:
        c.execute("BEGIN IMMEDIATE")
        # Optional replay log. Its creation rolls back with the first failed batch.
        c.execute("""CREATE TABLE IF NOT EXISTS purchase_batches (
            request_id TEXT PRIMARY KEY NOT NULL, fingerprint TEXT NOT NULL, ids TEXT NOT NULL
        )""")
        previous = c.execute("SELECT fingerprint,ids FROM purchase_batches WHERE request_id=?", (key,)).fetchone()
        if previous:
            if previous["fingerprint"] != fingerprint:
                raise HTTPException(409, "同じ受付番号で異なる仕入が登録されています。")
            return {"ids": json.loads(previous["ids"])}
        ids, seen, total = [], set(), 0
        for item in data.items:
            pid = item.product_id
            if pid in seen or pid > limit:
                raise HTTPException(422, "商品が重複しているか、商品番号が不正です。")
            seen.add(pid)
            product = c.execute("SELECT pack_size FROM products WHERE id=? AND quantity_unit=?",
                                (pid, unit)).fetchone()
            if not product:
                raise HTTPException(422, dict(product_id=pid, message="対象の商品がありません。"))
            size = product["pack_size"] if item.mode == "case" else 1
            if size != item.pack_size:
                raise HTTPException(409, dict(product_id=pid, message="入数が一致しません。商品マスタを確認してください。"))
            count, amount = size * item.quantity, item.price * item.quantity
            total += amount
            if max(count, total) > limit:
                raise HTTPException(422, dict(product_id=pid, message="数量または合計金額が大きすぎます。"))
            # Snapshot the converted count and total so legacy price/count stays exact.
            ids.append(c.execute("""INSERT INTO purchases(purchased_on,product_id,pack_size,price)
                                    VALUES(?,?,?,?)""", (data.purchased_on.isoformat(), pid, count, amount)).lastrowid)
        c.execute("INSERT INTO purchase_batches(request_id,fingerprint,ids) VALUES(?,?,?)",
                  (key, fingerprint, json.dumps(ids)))
        return {"ids": ids}


@router.put("/api/purchases/{unit}/{entry}")
def update(unit: Unit, entry: int, data: Purchase):
    return save(unit, data, entry)


@router.delete("/api/purchases/{unit}/{entry}")
def delete(unit: Unit, entry: int):
    with db.connection_scope() as c:
        deleted = c.execute("""DELETE FROM purchases WHERE id=? AND product_id IN
                            (SELECT id FROM products WHERE quantity_unit=?)""", (entry, unit))
        if not deleted.rowcount:
            raise HTTPException(404, "対象の仕入履歴がありません。")
        return {"id": entry}


def rounded(value, places=0):
    # Round the exact rational once, including negative half ties.
    scale = 10 ** places
    n = (abs(value) * scale + Fraction(1, 2)) // 1
    if value < 0:
        n = -n
    return n / scale if places else n


def totals(amount, quantity, cost):
    gross = amount - cost
    return dict(amount=amount, quantity=quantity, cost=rounded(cost), gross=rounded(gross),
                rate=rounded(100 * gross / amount, 1) if amount else None,
                average=rounded(cost / quantity, 2) if quantity else None)


def profit(c, machine_id, start, end, temperature, category, product_id):
    machine = analysis_scope.machine(c, machine_id)
    unit = "box" if machine["machine_type"] == "tobacco" else "bottle"
    if start > end:
        raise ValueError("開始日は終了日以前にしてください。")
    _, rows = analytics._load(c, "all" if unit == "box" else temperature, "all",
                              category, product_id, machine_id)
    prices = defaultdict(lambda: defaultdict(list))
    for pid, month, price, size in c.execute("""
        SELECT h.product_id,substr(h.purchased_on,1,7),h.price,h.pack_size
        FROM purchases h JOIN products p ON p.id=h.product_id
        WHERE p.quantity_unit=? AND substr(h.purchased_on,1,7)<=?
        ORDER BY h.purchased_on""", (unit, end.isoformat()[:7])):
        prices[month][pid].append(Fraction(price, size))
    changes = iter(sorted(prices.items()))
    change = next(changes, None)
    current = {}
    products = defaultdict(lambda: [0, 0, Fraction()])
    timeline = []
    excluded = 0
    for _, left, right, _, _ in analytics._periods(start, end, "month"):
        month = left.isoformat()[:7]
        while change and change[0] <= month:
            for pid, entries in change[1].items():
                current[pid] = sum(entries) / len(entries)
            change = next(changes, None)
        sales = count = 0
        cost = Fraction()
        recorded = False
        for row in rows:
            h = row["header"]
            if h["days"] <= 0 or h["previous_day"] >= right or h["current_day"] < left:
                continue
            amount, qty = analytics.item_slice(row, left, right)
            pid = row["product_id"]
            if pid not in current:
                excluded += amount
                continue
            if not qty and not analytics._offered(row):
                continue
            recorded = True
            expense = current[pid] * qty
            sales += amount
            count += qty
            cost += expense
            item = products[pid]
            item[0] += amount
            item[1] += qty
            item[2] += expense
        timeline.append(dict(label=month, recorded=recorded, **totals(sales, count, cost)))
    items = []
    for pid, name, capacity, image in c.execute(
            "SELECT id,name,capacity,image_path FROM products WHERE quantity_unit=? ORDER BY display_order,id", (unit,)):
        if pid in products:
            items.append(dict(id=pid, label=f"{name} / {capacity}", image=image, **totals(*products[pid])))
    def rank(row):
        amount, _, cost = products[row["id"]]
        return amount - cost
    for key, value in (("gross", rank), ("rate", lambda r: rank(r) / r["amount"])):
        eligible = [r for r in items if r[key] is not None]
        for index, item in enumerate(sorted(eligible, key=value, reverse=True), 1):
            item[key + "_rank"] = index
    summary = totals(*map(sum, zip(*products.values()))) if products else totals(0, 0, Fraction())
    return dict(machine_id=machine_id, start=start, end=end, excluded=excluded,
                summary={"selected":summary}, products=items, timeline=timeline)


@router.get("/api/analysis/profit")
def report(machine_id: int, start: date, end: date, temperature: Literal["all","HOT","ICE"]="all",
           category: str | None=None, product_id: int | None=None):
    with db.connection_scope() as c:
        c.execute("BEGIN")
        try:
            return profit(c, machine_id, start, end, temperature, category, product_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
