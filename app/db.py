from contextlib import contextmanager
from datetime import date, timedelta
import sqlite3
from pathlib import Path
from typing import Iterator

from .models import CREATE_TABLE_STATEMENTS, EXTENSION_TABLE_STATEMENTS


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "demo.sqlite3"
SCHEMA_VERSION = 10


class DatabaseMigrationError(RuntimeError):
    pass


def ensure_data_directory() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR


def _column_names(connection: sqlite3.Connection, table_name: str) -> set[str]:
    return {
        str(row["name"])
        for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _add_column_if_missing(
    connection: sqlite3.Connection,
    table_name: str,
    column_name: str,
    definition: str,
) -> bool:
    if column_name not in _column_names(connection, table_name):
        connection.execute(f"ALTER TABLE {table_name} ADD COLUMN {definition}")
        return True
    return False


def _week_number_from_sunday_start(week_start: date) -> int:
    year_start = date(week_start.year, 1, 1)
    first_sunday = year_start + timedelta(days=(6 - year_start.weekday()) % 7)
    if week_start < first_sunday:
        return 1
    return ((week_start - first_sunday).days // 7) + 1


def _migrate_existing_tables(connection: sqlite3.Connection) -> None:
    if _table_exists(connection, "products"):
        _add_column_if_missing(connection, "products", "code", "code TEXT")
        _add_column_if_missing(
            connection,
            "products",
            "category",
            "category TEXT NOT NULL DEFAULT ''",
        )
        _add_column_if_missing(
            connection,
            "products",
            "capacity",
            "capacity TEXT NOT NULL DEFAULT ''",
        )
        sale_price_added = _add_column_if_missing(
            connection,
            "products",
            "sale_price",
            "sale_price INTEGER NOT NULL DEFAULT 0 CHECK (sale_price >= 0)",
        )
        columns = _column_names(connection, "products")
        if sale_price_added:
            if "price" in columns:
                connection.execute("UPDATE products SET sale_price = price")
            elif connection.execute("SELECT 1 FROM products LIMIT 1").fetchone():
                raise DatabaseMigrationError("Cannot migrate products without a recorded price.")
        _add_column_if_missing(
            connection,
            "products",
            "cost",
            "cost INTEGER CHECK (cost IS NULL OR cost >= 0)",
        )
        _add_column_if_missing(
            connection,
            "products",
            "display_order",
            "display_order INTEGER NOT NULL DEFAULT 0",
        )
        _add_column_if_missing(connection, "products", "note", "note TEXT")

    if _table_exists(connection, "vending_machines"):
        _add_column_if_missing(connection, "vending_machines", "code", "code TEXT")
        _add_column_if_missing(
            connection,
            "vending_machines",
            "is_active",
            "is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))",
        )
        _add_column_if_missing(connection, "vending_machines", "note", "note TEXT")

    if _table_exists(connection, "weekly_sales"):
        year_added = _add_column_if_missing(
            connection,
            "weekly_sales",
            "target_year",
            "target_year INTEGER NOT NULL DEFAULT 1",
        )
        week_added = _add_column_if_missing(
            connection,
            "weekly_sales",
            "target_week",
            "target_week INTEGER NOT NULL DEFAULT 1",
        )
        _add_column_if_missing(connection, "weekly_sales", "note", "note TEXT")
        rows = connection.execute(
            """
            SELECT id, week_start_date
            FROM weekly_sales
            WHERE week_start_date IS NOT NULL
            """
        ).fetchall() if year_added or week_added else []
        for row in rows:
            week_start = date.fromisoformat(row["week_start_date"])
            values = {}
            if year_added:
                values["target_year"] = week_start.year
            if week_added:
                values["target_week"] = _week_number_from_sunday_start(week_start)
            connection.execute(
                "UPDATE weekly_sales SET "
                + ", ".join(f"{name} = ?" for name in values)
                + " WHERE id = ?",
                (*values.values(), row["id"]),
            )

    if _table_exists(connection, "weekly_sales_items"):
        # Existing history must not be assigned guessed prices or stock counts.
        missing_history = {
            "unit_price", "replenishment_quantity", "remaining_quantity", "sales_amount"
        } - _column_names(connection, "weekly_sales_items")
        if missing_history and connection.execute(
            "SELECT 1 FROM weekly_sales_items LIMIT 1"
        ).fetchone():
            raise DatabaseMigrationError(
                "Cannot infer missing historical values: " + ", ".join(sorted(missing_history))
            )
        _add_column_if_missing(
            connection,
            "weekly_sales_items",
            "unit_price",
            "unit_price INTEGER NOT NULL DEFAULT 0 CHECK (unit_price >= 0)",
        )
        sold_quantity_added = _add_column_if_missing(
            connection,
            "weekly_sales_items",
            "sold_quantity",
            "sold_quantity INTEGER NOT NULL DEFAULT 0 CHECK (sold_quantity >= 0)",
        )
        columns = _column_names(connection, "weekly_sales_items")
        if sold_quantity_added:
            if "quantity" in columns:
                connection.execute("UPDATE weekly_sales_items SET sold_quantity = quantity")
            elif connection.execute("SELECT 1 FROM weekly_sales_items LIMIT 1").fetchone():
                raise DatabaseMigrationError("Cannot migrate sales without recorded quantities.")
        _add_column_if_missing(
            connection,
            "weekly_sales_items",
            "replenishment_quantity",
            "replenishment_quantity INTEGER NOT NULL DEFAULT 0 CHECK (replenishment_quantity >= 0)",
        )
        _add_column_if_missing(
            connection,
            "weekly_sales_items",
            "remaining_quantity",
            "remaining_quantity INTEGER NOT NULL DEFAULT 0 CHECK (remaining_quantity >= 0)",
        )
        _add_column_if_missing(
            connection,
            "weekly_sales_items",
            "sales_amount",
            "sales_amount INTEGER NOT NULL DEFAULT 0 CHECK (sales_amount >= 0)",
        )
        _add_column_if_missing(
            connection,
            "weekly_sales_items",
            "sold_out_note",
            "sold_out_note TEXT",
        )
        _add_column_if_missing(connection, "weekly_sales_items", "note", "note TEXT")

    if _table_exists(connection, "inventory"):
        current_quantity_added = _add_column_if_missing(
            connection,
            "inventory",
            "current_quantity",
            "current_quantity INTEGER NOT NULL DEFAULT 0 CHECK (current_quantity >= 0)",
        )
        columns = _column_names(connection, "inventory")
        if current_quantity_added:
            if "quantity" in columns:
                connection.execute("UPDATE inventory SET current_quantity = quantity")
            elif connection.execute("SELECT 1 FROM inventory LIMIT 1").fetchone():
                raise DatabaseMigrationError("Cannot migrate inventory without recorded quantities.")
        timestamp_added = _add_column_if_missing(
            connection,
            "inventory",
            "last_updated_at",
            "last_updated_at TEXT NOT NULL DEFAULT ''",
        )
        if timestamp_added:
            if "updated_at" in columns:
                connection.execute("UPDATE inventory SET last_updated_at = updated_at")
            elif connection.execute("SELECT 1 FROM inventory LIMIT 1").fetchone():
                raise DatabaseMigrationError("Cannot infer inventory update timestamps.")


def _migrate_placement_and_confirmations(connection: sqlite3.Connection) -> None:
    _add_column_if_missing(connection, "products", "temperature",
                           "temperature TEXT CHECK (temperature IN ('HOT', 'ICE'))")
    _add_column_if_missing(connection, "products", "image_path", "image_path TEXT")
    for statement in EXTENSION_TABLE_STATEMENTS:
        connection.execute(statement)
    for row in connection.execute("SELECT id FROM vending_machines").fetchall():
        machine_id = int(row["id"])
        connection.executemany(
            "INSERT INTO internal_slots (vending_machine_id, cl_number) VALUES (?, ?)",
            [(machine_id, cl) for cl in range(1, 26)],
        )
        connection.executemany(
            "INSERT INTO display_slots (vending_machine_id, row_number, column_number) VALUES (?, ?, ?)",
            [(machine_id, r, c) for r in range(1, 4) for c in range(1, 11)],
        )


def _validate_database(connection: sqlite3.Connection) -> None:
    required_columns = {
        "products": {"id", "code", "name", "category", "capacity", "sale_price", "cost", "pack_size",
                     "display_order", "is_active", "note", "created_at", "updated_at",
                     "temperature", "image_path", "background_removal"},
        "vending_machines": {"id", "code", "name", "location", "is_active", "note",
                             "created_at", "updated_at"},
        "weekly_sales": {"id", "vending_machine_id", "target_year", "target_week",
                         "week_start_date", "week_end_date", "note", "created_at", "updated_at"},
        "weekly_sales_items": {"id", "weekly_sales_id", "product_id", "unit_price",
                               "sold_quantity", "replenishment_quantity", "remaining_quantity",
                               "sales_amount", "sold_out_note", "note", "created_at", "updated_at"},
        "inventory": {"id", "vending_machine_id", "product_id", "current_quantity", "last_updated_at"},
        "internal_slots": {"vending_machine_id", "cl_number", "product_id"},
        "display_slots": {"vending_machine_id", "row_number", "column_number", "cl_number"},
        "sales_confirmations": {"id", "vending_machine_id", "previous_checked_at", "checked_at",
                                "note", "layout_snapshot", "created_at"},
        "sales_confirmation_items": {"id", "sales_confirmation_id", "product_id", "product_name",
                                     "category", "capacity", "temperature", "image_path", "unit_price",
                                     "sold_quantity", "sales_amount", "cl_numbers", "display_positions"},
    }
    for table_name, required in required_columns.items():
        missing = required - _column_names(connection, table_name)
        if missing:
            raise DatabaseMigrationError(f"Missing columns in {table_name}: {sorted(missing)}")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise DatabaseMigrationError("Database contains foreign key violations.")
    if [row[0] for row in connection.execute("PRAGMA integrity_check")] != ["ok"]:
        raise DatabaseMigrationError("Database integrity check failed.")


def initialize_database(db_path: Path = DB_PATH) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        # Include CREATE/ALTER and the version marker in the same transaction.
        connection.execute("BEGIN IMMEDIATE")
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version not in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, SCHEMA_VERSION):
            raise DatabaseMigrationError(f"Unsupported database schema version: {version}")
        if version == 0:
            for statement in CREATE_TABLE_STATEMENTS:
                connection.execute(statement)
            _migrate_existing_tables(connection)
        if version < 2:
            _migrate_placement_and_confirmations(connection)
        if version < 3:
            _add_column_if_missing(
                connection, "products", "background_removal",
                "background_removal INTEGER NOT NULL DEFAULT 0 CHECK (background_removal IN (0, 1))",
            )
        from .analytics_storage import migrate as migrate_analytics
        migrate_analytics(connection)
        if version < 4:
            from .catalogue import migrate_schema
            migrate_schema(connection)
        from . import confirmation_history
        if version < 5:confirmation_history.migrate(connection)
        confirmation_history.validate(connection)
        from . import tobacco
        if version < 6:tobacco.migrate(connection)
        tobacco.validate(connection)
        from . import tobacco_front
        if version < 7:tobacco_front.migrate(connection)
        tobacco_front.validate(connection)
        from . import tobacco_internal
        if version < 8:tobacco_internal.migrate(connection)
        tobacco_internal.validate(connection)
        from . import tobacco_stock_config
        if version < 9:tobacco_stock_config.migrate(connection)
        tobacco_stock_config.validate(connection)
        if version < 10:
            connection.execute("ALTER TABLE products ADD COLUMN pack_size INTEGER CHECK(pack_size > 0)")
            connection.execute("""CREATE TABLE purchases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL REFERENCES products(id),
                purchased_on TEXT NOT NULL,
                pack_size INTEGER NOT NULL CHECK(pack_size > 0),
                price INTEGER NOT NULL CHECK(price >= 0)
            )""")
        if not {"id","product_id","purchased_on","pack_size","price"} <= _column_names(connection,"purchases"):
            raise DatabaseMigrationError("仕入履歴の構造を確認してください。")
        _validate_database(connection)
        if version < SCHEMA_VERSION:
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return db_path


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def connection_scope(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    connection = get_connection(db_path)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
