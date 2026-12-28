"""架空の巡回記録を業務サービスで生成する。既存のDBは開かない。"""
from datetime import date, datetime, time, timedelta, timezone
from math import cos, tau
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from app import db, operations, product_images, purchases, services, tobacco_api as api
from app.schemas import DisplaySlotUpdate, InternalSlotUpdate, ProductCreate, SalesConfirmationCreate

JST = timezone(timedelta(hours=9))
LABELS = "SORA HAKU AKI MIST MORI LUNO FINO KOMA LINN HARE NAGI UKI TANE ROKU UTA AOI TORO LILY NUIT YORI NOIR KIRI MAME MUGI".split()
FLAVORS = (
    "天然水 白ぶどう 橙ソーダ 微炭酸 緑茶 桃の雫 レモン水 紅茶 塩ライム "
    "赤りんご 深蒸し茶 梅ソーダ ハーブ水 黒ぶどう ベリー 青みかん "
    "コーンスープ ミルクティー カフェオレ ほうじ茶 ブラック ゆず茶 豆乳ラテ 麦茶"
).split()


def products(box):
    result = []
    for i, label in enumerate(LABELS):
        code = ("T" if box else "D") + f"{i + 1:02}"
        source = Path(__file__).parent / "images" / (code + ".png")
        price = (510 + 10 * (i % 7)) if box else (130 + 10 * ((i * 5) % 6))
        size = 10 if box else 24 if i < 12 else 30
        fields = dict(sale_price=price, pack_size=size, display_order=i + 1)
        if box:
            data = api.TobaccoProduct(name="ノリヴァ " + label, **fields)
        else:
            data = ProductCreate(name=label + " " + FLAVORS[i], category="その他",
                                 capacity="500ml" if i < 12 else "350ml", **fields)
        product = product_images.save_with_image(
            data, source.read_bytes(), source.name, writer=api.write_image_product if box else None)
        with db.connection_scope() as c:
            c.execute("UPDATE products SET code=? WHERE id=?", (code, product.id))
        result.append((product.id, size, price))
    return result


def place(drinks, packs, mid):
    for cl, (pid, _, _) in enumerate(drinks, 1):
        slot = InternalSlotUpdate(product_id=pid, temperature="HOT" if cl > 16 else "ICE")
        operations.update_internal_slot(1, cl, slot)
    for i in range(30):
        operations.update_display_slot(1, i // 10 + 1, i % 10 + 1,
                                       DisplaySlotUpdate(cl_number=i % 24 + 1))
    front = api.read_front(mid)
    api.save_front(mid, api.FrontLayout(version=front["version"], slots=[
        api.FrontSlot(row_number=s["row_number"], column_number=s["column_number"],
                      product_id=packs[i % 24][0]) for i, s in enumerate(front["slots"])]))
    inside = api.read_internal(mid)
    api.save_internal(mid, api.InternalLayout(
        version=inside["version"], stock_version=inside["stock_version"],
        slots=[api.InternalPosition(face_number=s["face_number"], row_number=s["row_number"],
                                    position_number=s["position_number"], product_id=packs[i][0],
                                    usual_stock=20)
               for i, s in enumerate(inside["slots"][:len(packs)])] +
              [api.InternalPosition(face_number=s["face_number"], row_number=s["row_number"],
                                    position_number=s["position_number"])
               for s in inside["slots"][len(packs):]]))


def supply(day, items, unit, period):
    rows = []
    for i, (pid, size, price) in enumerate(items):
        rate = 89 + i % 4 if unit == "box" else 53 + (i * 7) % 16
        cost = price * size * rate // 100 + (period % 3 - 1) * size
        rows.append(purchases.BatchItem(product_id=pid, quantity=2 if unit == "box" else 4 - i % 3,
                                        price=cost, pack_size=size, mode="case"))
    purchases.create_batch(unit, purchases.Batch(
        request_id=uuid5(NAMESPACE_URL, f"sky-demo/{unit}/{day}"), purchased_on=day, items=rows))


def seed(end: date):
    if db.DB_PATH.exists():
        raise FileExistsError("データベースが既に存在します。")
    db.DATA_DIR.mkdir(exist_ok=True)
    db.DB_PATH.touch(exist_ok=False)
    db.initialize_database()
    services.register_initial_vending_machine()
    mid = api.add_machine(api.MachineRegistration(
        name="青空ラボ｜たばこ", location="デモ広場・西棟", machine_type="tobacco")).id
    with db.connection_scope() as c:
        c.execute("UPDATE vending_machines SET code='SKY-T01' WHERE id=?", (mid,))
    drinks, packs = products(False), products(True)
    place(drinks, packs, mid)
    start = datetime.combine(end - timedelta(weeks=52), time(10), tzinfo=JST)
    version = api.read_internal(mid)["stock_version"]
    for week in range(53):
        day = start + timedelta(weeks=week)
        if week % 4 == 0 and week < 52:
            supply(day.date(), drinks, "bottle", week // 4)
            supply(day.date(), packs, "box", week // 4)
        stock = []
        for i, (pid, _, _) in enumerate(packs):
            sold = 3 + (23 - i) // 4 + round(2 * cos(i + week * .65))
            if week:
                stock.append(api.NewCount(product_id=pid, before_quantity=20 - sold,
                                          restock_quantity=sold))
            else:
                stock.append(api.NewCount(product_id=pid, after_quantity=20))
        version = api.create_check(mid, api.NewCheck(
            version=version, checked_at=day, items=stock))["version"]
        if not week:
            continue
        summer = cos(tau * (day.timetuple().tm_yday - 210) / 365)
        sales = []
        for i, (pid, _, _) in enumerate(drinks):
            hot = i >= 16
            trend = (1 + summer * (-.53 if hot else .38)) * (1 + .12 * cos(week * 1.35))
            qty = round((11 + (7 - i % 8) * 2) * trend + 2 * cos(week * .8 + i))
            sales.append(dict(product_id=pid, temperature="HOT" if hot else "ICE", sold_quantity=qty))
        operations.create_sales_confirmation(SalesConfirmationCreate(
            vending_machine_id=1, previous_checked_at=day - timedelta(days=7), checked_at=day, items=sales))
