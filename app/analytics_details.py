"""Read-only provenance, using the unchanged allocation and filtering functions."""
from datetime import date
from fractions import Fraction
from . import analytics

def details(connection, report, *, temperature="all", upper_category="all",
            detail_category=None, product_id=None, machine_id=None):
    headers, rows = analytics._load(connection, temperature, upper_category,
                                    detail_category, product_id,machine_id=report.get("machine_id",machine_id))
    start, end = date.fromisoformat(report["start"]), date.fromisoformat(report["end"])
    matched = {row["id"]: row for row in rows}
    sources = []
    selected_records = report["confirmations"] + [{"id": w["confirmation_id"]} for w in report["warnings"]
        if w["confirmation_id"] not in {c["id"] for c in report["confirmations"]}]
    for selected in selected_records:
        header = headers[selected["id"]]
        unallocated = report["basis"] == "estimate" and header["days"] <= 0
        items = []
        original_amount = matched_amount = allocated_amount = 0
        original_quantity = matched_quantity = allocated_quantity = Fraction(0)
        saved=connection.execute("SELECT * FROM sales_confirmation_items WHERE sales_confirmation_id=? AND NOT EXISTS (SELECT 1 FROM sales_confirmation_item_removals x WHERE x.item_id=sales_confirmation_items.id) ORDER BY id", (selected["id"],)).fetchall()
        if selected["id"]<0:saved=[matched[i] for i in matched if matched[i]["sales_confirmation_id"]==selected["id"]]
        for record in saved:
            item = dict(record)
            original_amount += item["sales_amount"]
            original_quantity += item["sold_quantity"]
            in_scope = item["id"] in matched
            allocated = None
            if in_scope:
                matched_amount += item["sales_amount"]
                matched_quantity += item["sold_quantity"]
            if in_scope and not unallocated:
                amount, quantity = analytics.item_slice(matched[item["id"]], start, end)
                allocated_amount += amount
                allocated_quantity += quantity
                allocated = analytics.values(amount, quantity)
            packed={"id": item["id"], "product_id": item["product_id"], "product_name": item["product_name"],
                "category": item["category"], "capacity": item["capacity"], "temperature": item["temperature"],
                "unit_price": str(item["unit_price"]), "original": analytics.values(item["sales_amount"], item["sold_quantity"]),
                "in_scope": in_scope, "allocated": allocated}
            if item.get("quantity_unit")=="box":
                for v in [packed["original"],packed["allocated"]]:
                    if v is not None:v.update(quantity_unit="box",quantities={"bottle":"0","box":v["quantity"]})
            items.append(packed)
        sources.append({"id": selected["id"], "previous_checked_at": header["previous_checked_at"],
            "checked_at": header["checked_at"], "days": header["days"],
            "original": analytics.values(original_amount, original_quantity),
            "matched_original": analytics.values(matched_amount, matched_quantity),
            "allocated": None if unallocated else analytics.values(allocated_amount, allocated_quantity),
            "allocation_status": "unallocated" if unallocated else "allocated", "items": items})
    for source in sources:
        if source['id']<0:
            for v in [source['original'],source['matched_original'],source['allocated']]:
                if v is not None:v.update(quantity_unit='box',quantities={'bottle':'0','box':v['quantity']})
    return {"record_state": ("unallocated" if not report["has_data"] and report["warnings"] else "none" if not report["has_data"] else
            "zero" if int(report["summary"]["selected"]["amount"]) == 0 else "sales"), "sources": sources}
