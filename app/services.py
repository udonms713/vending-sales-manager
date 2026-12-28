import sqlite3
import json
import re
from typing import Optional
from uuid import uuid4
from urllib.parse import unquote, urlsplit

from .csv_utils import (
    PRODUCT_MASTER_CSV_COLUMNS,
    write_csv,
)
from .db import connection_scope
from . import catalogue
from .schemas import (
    ProductCreate,
    ProductRead,
    ProductUpdate,
    VendingMachineCreate,
    VendingMachineRead,
)


DEFAULT_VENDING_MACHINE = VendingMachineCreate(
    name="青空ラボ｜飲料", location="デモ広場・東棟"
)


class ProductNotFoundError(ValueError):
    pass


class VendingMachineNotFoundError(ValueError):
    pass


def validate_non_negative_int(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer.")
    if value < 0:
        raise ValueError(f"{field_name} must be greater than or equal to 0.")
    return value


def _validate_positive_id(value: int, field_name: str) -> None:
    validate_non_negative_int(value, field_name)
    if value < 1:
        raise ValueError(f"{field_name} must be greater than or equal to 1.")


def calculate_sales_amount(sold_quantity: int, sale_price: int) -> int:
    quantity = validate_non_negative_int(sold_quantity, "sold_quantity")
    price = validate_non_negative_int(sale_price, "sale_price")
    return quantity * price


def _product_from_row(row: sqlite3.Row) -> ProductRead:
    return ProductRead(
        quantity_unit=row["quantity_unit"] if "quantity_unit" in row.keys() else "bottle",
        id=int(row["id"]),
        name=row["name"],
        category=row["category"],
        capacity=row["capacity"],
        sale_price=int(row["sale_price"]),
        pack_size=row["pack_size"],
        cost=None if row["cost"] is None else int(row["cost"]),
        display_order=int(row["display_order"]),
        is_active=bool(row["is_active"]),
        note=row["note"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        temperature=row["temperature"],
        image_path=row["image_path"],
        background_removal=bool(row["background_removal"]),
    )


def _vending_machine_from_row(row: sqlite3.Row) -> VendingMachineRead:
    return VendingMachineRead(
        machine_type=row["machine_type"] if "machine_type" in row.keys() else "beverage",
        id=int(row["id"]),
        name=row["name"],
        location=row["location"],
        is_active=bool(row["is_active"]),
        note=row["note"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _model_dump_exclude_unset(model: object) -> dict[str, object]:
    if hasattr(model, "model_dump"):
        return model.model_dump(exclude_unset=True)  # type: ignore[attr-defined]
    return model.dict(exclude_unset=True)  # type: ignore[attr-defined]


def validate_image_path(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if re.fullmatch(r"/media/product-images/[a-f0-9]{32}\.(?:jpg|png|webp)", value):
        return value
    if not value or any(ord(char) < 32 for char in value):
        raise ValueError("画像は /static/ 配下のパス、または http(s) URLを指定してください。")
    parsed = urlsplit(value)
    if parsed.scheme in ("http", "https") and parsed.hostname:
        return value
    decoded = unquote(parsed.path)
    if (not parsed.scheme and not parsed.netloc and decoded.startswith("/static/")
            and ".." not in decoded.split("/") and "\\" not in decoded):
        return value
    raise ValueError("画像は /static/ 配下のパス、または http(s) URLを指定してください。")


class ProductInUseError(ValueError):
    pass


def normalize_note(value: Optional[str]) -> Optional[str]:
    """The product editors share trimming, length and empty-note semantics."""
    if value is None:return None
    if len(value)>1000:raise ValueError("メモは1000文字以内で入力してください。")
    return value.strip() or None


def invalidate_tobacco_stock(connection, product_id):
    """An in-use catalogue change invalidates drafts, never the saved stock chain."""
    connection.execute('''UPDATE vending_machines SET stock_version=stock_version+1 WHERE id IN(
        SELECT machine_id FROM tobacco_brands WHERE product_id=? UNION
        SELECT machine_id FROM tobacco_stock_sources WHERE product_id=? UNION
        SELECT machine_id FROM tobacco_internal_slots WHERE product_id=?)''',(product_id,product_id,product_id))


def _check_product_identity(connection,name,capacity,exclude=None):
    identity=catalogue.key(name,capacity)
    for row in connection.execute("SELECT id,name,capacity FROM products WHERE (? IS NULL OR id<>?)",(exclude,exclude)):
        if catalogue.key(row["name"],row["capacity"])==identity:
            raise ValueError(f"同じ商品名・容量の商品が登録済みです（ID:{row['id']}）。温度は内部CLで設定してください。")


def delete_product(product_id,confirmation,connection=None):
    if connection is None:
        with connection_scope() as scoped:return delete_product(product_id,confirmation,scoped)
    if not connection.in_transaction:connection.execute("BEGIN IMMEDIATE")
    product=get_product(product_id,connection)
    if ((confirmation.id,confirmation.name,confirmation.capacity)!=(product.id,product.name,product.capacity)
            or (confirmation.quantity_unit is not None and confirmation.quantity_unit!=product.quantity_unit)):
        raise ProductInUseError("削除対象の商品情報が変更されています。再読み込みして商品名・容量・IDを確認してください。")
    try:refs=catalogue.references(connection,product_id)
    except (ValueError,TypeError,KeyError) as exc:raise ProductInUseError("過去の配置履歴を確認できないため、安全に削除できません。") from exc
    labels={"purchases":"仕入履歴","internal_slots":"現在のCL配置","sales_confirmation_items":"売上確認明細","weekly_sales_items":"旧週次売上","inventory":"在庫","layout_history":"過去の配置履歴","tobacco_brands":"たばこ機の銘柄設定"}
    labels['tobacco_front_slots']='たばこ機の正面配置'
    labels['tobacco_internal_slots']='たばこ機の内部配置'
    labels.update(tobacco_stock_sources='たばこ機の通常箱数設定',tobacco_stock_items='たばこ機の在庫・売上履歴',
                  tobacco_revisions='たばこ機の訂正・取消履歴',sales_confirmation_revisions='売上の訂正・取消履歴',
                  analysis_product_settings='保存済みの旧分析設定')
    if refs:raise ProductInUseError("参照中の商品は削除できません："+"、".join(labels.get(k,k)+f"（{n}件）" for k,n in refs.items()))
    row=dict(connection.execute("SELECT * FROM products WHERE id=?",(product_id,)).fetchone())
    connection.execute("INSERT OR IGNORE INTO product_id_aliases(old_product_id,product_id,original_product) VALUES(?,?,?)",(product_id,product_id,json.dumps(row,ensure_ascii=False)))
    try:connection.execute("DELETE FROM products WHERE id=?",(product_id,))
    except sqlite3.IntegrityError as exc:
        raise ProductInUseError("参照中の商品は削除できません。再読み込みして利用状況を確認してください。") from exc
    return {"deleted":True,"product_id":product_id}


def create_product(
    product: ProductCreate,
    connection: Optional[sqlite3.Connection] = None,
) -> ProductRead:
    if connection is None:
        with connection_scope() as scoped_connection:
            return create_product(product, scoped_connection)

    if product.temperature is not None:
        raise ValueError("温度は商品マスタではなく、商品配置の内部CLで設定してください。")
    if not connection.in_transaction:connection.execute("BEGIN IMMEDIATE")
    _check_product_identity(connection,product.name,product.capacity)
    columns = ["name", "category", "capacity", "sale_price", "cost", "pack_size", "display_order", "is_active", "note",
               "temperature", "image_path", "background_removal"]
    values = [product.name, product.category, product.capacity, product.sale_price,
              product.cost, product.pack_size, product.display_order, int(product.is_active), normalize_note(product.note),
              product.temperature, validate_image_path(product.image_path), int(product.background_removal)]
    stored_columns = {
        row["name"]: row for row in connection.execute("PRAGMA table_info(products)")
    }
    # Retain legacy NOT NULL/UNIQUE constraints without rebuilding the table.
    # The opaque code identifies only a new row; existing codes are never changed.
    if stored_columns["code"]["notnull"]:
        columns.append("code")
        values.append(f"P-{uuid4().hex}")
    if "price" in stored_columns:
        columns.append("price")
        values.append(product.sale_price)
    cursor = connection.execute(
        f"INSERT INTO products ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)})",
        values,
    )
    return get_product(int(cursor.lastrowid), connection)


def get_product(
    product_id: int,
    connection: Optional[sqlite3.Connection] = None,
) -> ProductRead:
    _validate_positive_id(product_id, "product_id")
    if connection is None:
        with connection_scope() as scoped_connection:
            return get_product(product_id, scoped_connection)

    row = connection.execute(
        """
        SELECT quantity_unit, id, name, category, capacity, sale_price, cost, pack_size, display_order,
               is_active, note, created_at, updated_at, temperature, image_path, background_removal
        FROM products
        WHERE id = ?
        """,
        (product_id,),
    ).fetchone()
    if row is None:
        raise ProductNotFoundError(f"Product not found: {product_id}")
    return _product_from_row(row)


def list_products(
    connection: Optional[sqlite3.Connection] = None,
    active_only: bool = False,
) -> list[ProductRead]:
    if connection is None:
        with connection_scope() as scoped_connection:
            return list_products(scoped_connection, active_only=active_only)

    rows = connection.execute(
        """
        SELECT quantity_unit, id, name, category, capacity, sale_price, cost, pack_size, display_order,
               is_active, note, created_at, updated_at, temperature, image_path, background_removal
        FROM products
        WHERE (? = 0 OR is_active = 1)
        ORDER BY display_order ASC, id ASC
        """,
        (int(active_only),),
    ).fetchall()
    return [_product_from_row(row) for row in rows]


def update_product(
    product_id: int,
    product: ProductUpdate,
    connection: Optional[sqlite3.Connection] = None,
) -> ProductRead:
    _validate_positive_id(product_id, "product_id")
    if connection is None:
        with connection_scope() as scoped_connection:
            return update_product(product_id, product, scoped_connection)

    if not connection.in_transaction:connection.execute("BEGIN IMMEDIATE")
    current=get_product(product_id, connection)
    if current.quantity_unit=='box':raise ValueError('たばこ銘柄は商品マスタのたばこ商品から変更してください。')
    data = _model_dump_exclude_unset(product)
    if "note" in data:data["note"]=normalize_note(data["note"])
    if data.get("temperature") is not None:
        raise ValueError("温度は商品マスタではなく、商品配置の内部CLで設定してください。")
    _check_product_identity(connection,data.get("name",current.name),data.get("capacity",current.capacity),product_id)
    if "image_path" in data:
        data["image_path"] = validate_image_path(data["image_path"])
    if not data:
        return get_product(product_id, connection)

    for field_name in ("name", "category", "capacity", "sale_price", "display_order"):
        if field_name in data and data[field_name] is None:
            raise ValueError(f"{field_name} cannot be null.")

    allowed_columns = (
        "name",
        "category",
        "capacity",
        "sale_price",
        "cost",
        "pack_size",
        "display_order",
        "note",
        "temperature",
        "image_path",
        "background_removal",
    )
    assignments: list[str] = []
    values: list[object] = []
    for column in allowed_columns:
        if column in data:
            assignments.append(f"{column} = ?")
            values.append(data[column])

    if not assignments:
        return get_product(product_id, connection)

    assignments.append("updated_at = CURRENT_TIMESTAMP")
    values.append(product_id)
    connection.execute(
        f"""
        UPDATE products
        SET {", ".join(assignments)}
        WHERE id = ?
        """,
        values,
    )
    return get_product(product_id, connection)


def deactivate_product(
    product_id: int,
    connection: Optional[sqlite3.Connection] = None,
) -> ProductRead:
    _validate_positive_id(product_id, "product_id")
    if connection is None:
        with connection_scope() as scoped_connection:
            return deactivate_product(product_id, scoped_connection)

    if not connection.in_transaction:connection.execute("BEGIN IMMEDIATE")
    product=get_product(product_id, connection)
    if not product.is_active:return product
    connection.execute(
        """
        UPDATE products
        SET is_active = 0,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (product_id,),
    )
    if product.quantity_unit=='box':invalidate_tobacco_stock(connection,product_id)
    return get_product(product_id, connection)


def register_initial_vending_machine(
    machine: Optional[VendingMachineCreate] = None,
    connection: Optional[sqlite3.Connection] = None,
) -> VendingMachineRead:
    if connection is None:
        with connection_scope() as scoped_connection:
            return register_initial_vending_machine(machine, scoped_connection)

    existing = connection.execute(
        """
        SELECT machine_type,id, name, location, is_active, note, created_at, updated_at
        FROM vending_machines
        ORDER BY id ASC
        LIMIT 1
        """
    ).fetchone()
    if existing is not None:
        return _vending_machine_from_row(existing)

    target = machine or DEFAULT_VENDING_MACHINE
    cursor = connection.execute(
        """
        INSERT INTO vending_machines (code, name, location, is_active, note)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            "SKY-D01",
            target.name,
            target.location,
            int(target.is_active),
            target.note,
        ),
    )
    return get_vending_machine(int(cursor.lastrowid), connection)


def get_vending_machine(
    vending_machine_id: int,
    connection: Optional[sqlite3.Connection] = None,
) -> VendingMachineRead:
    _validate_positive_id(vending_machine_id, "vending_machine_id")
    if connection is None:
        with connection_scope() as scoped_connection:
            return get_vending_machine(vending_machine_id, scoped_connection)

    row = connection.execute(
        """
        SELECT machine_type,id, name, location, is_active, note, created_at, updated_at
        FROM vending_machines
        WHERE id = ?
        """,
        (vending_machine_id,),
    ).fetchone()
    if row is None:
        raise VendingMachineNotFoundError(
            f"Vending machine not found: {vending_machine_id}"
        )
    return _vending_machine_from_row(row)


def export_products_csv(connection: Optional[sqlite3.Connection] = None) -> str:
    if connection is None:
        with connection_scope() as scoped_connection:
            return export_products_csv(scoped_connection)

    rows = connection.execute(
        """
        SELECT id, code, name, category, sale_price, cost, is_active
        FROM products
        ORDER BY display_order ASC, id ASC
        """
    ).fetchall()
    return write_csv(
        PRODUCT_MASTER_CSV_COLUMNS,
        [
            {
                "product_id": row["id"],
                "code": row["code"],
                "name": row["name"],
                "category": row["category"],
                "price": row["sale_price"],
                "cost": row["cost"],
                "is_active": int(row["is_active"]),
            }
            for row in rows
        ],
    )


