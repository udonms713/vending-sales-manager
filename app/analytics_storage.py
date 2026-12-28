"""Versioned analytics extension; existing business tables/values remain intact."""
import sqlite3
from . import db

VERSION = 1
UPPER_LABELS = {"alcohol":"酒類","beverage":"飲料","other":"その他・未分類","tobacco":"たばこ"}
# Frozen v1 fallback uses the saved detailed category, never the current master.
ALCOHOL_V1 = frozenset(("酒類","ビール","発泡酒","チューハイ","ハイボール","日本酒","焼酎","ワイン"))
BEVERAGE_V1 = frozenset(("飲料","清涼飲料水","ソフトドリンク","水","お茶","コーヒー"))
# Frozen v1 storage retains obsolete fields for old databases and audit snapshots.
# Runtime registration, options and aggregation do not use group information.
STATEMENTS = (
 """CREATE TABLE analysis_schema (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL)""",
 """CREATE TABLE analysis_product_groups (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL CHECK(length(trim(name))>0),
 brand TEXT NOT NULL CHECK(length(trim(brand))>0),
 capacity TEXT NOT NULL CHECK(length(trim(capacity))>0),
 UNIQUE(name,brand,capacity))""",
 """CREATE TABLE analysis_product_settings (
 product_id INTEGER PRIMARY KEY REFERENCES products(id) ON DELETE RESTRICT,
 upper_category TEXT NOT NULL CHECK(upper_category IN ('alcohol','beverage','other')),
 brand TEXT NOT NULL DEFAULT '',
 group_id INTEGER REFERENCES analysis_product_groups(id) ON DELETE RESTRICT)""",
 """CREATE TABLE analysis_item_snapshots (
 item_id INTEGER PRIMARY KEY REFERENCES sales_confirmation_items(id) ON DELETE RESTRICT,
 upper_category TEXT NOT NULL CHECK(upper_category IN ('alcohol','beverage','other')),
 brand TEXT NOT NULL,
 group_id INTEGER,
 group_name TEXT,
 group_capacity TEXT)""",
)
REQUIRED = {
 "analysis_schema":{"id","version"},
 "analysis_product_groups":{"id","name","brand","capacity"},
 "analysis_product_settings":{"product_id","upper_category","brand","group_id"},
 "analysis_item_snapshots":{"item_id","upper_category","brand","group_id","group_name","group_capacity"},
}

def migrate(connection):
    present={r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "analysis_schema" not in present:
        if present & REQUIRED.keys():
            raise db.DatabaseMigrationError("Incomplete analytics schema without version marker.")
        for statement in STATEMENTS:
            connection.execute(statement)
        connection.execute("INSERT INTO analysis_schema(id,version) VALUES(1,?)",(VERSION,))
    markers=[tuple(r) for r in connection.execute("SELECT id,version FROM analysis_schema")]
    if markers != [(1,VERSION)]:
        raise db.DatabaseMigrationError("Unsupported analytics schema version.")
    for table,required in REQUIRED.items():
        columns={r[1] for r in connection.execute('PRAGMA table_info("'+table+'")')}
        if not required<=columns:
            raise db.DatabaseMigrationError("Incomplete analytics table: "+table)

def legacy_upper(category):
    return "alcohol" if category in ALCOHOL_V1 else "beverage" if category in BEVERAGE_V1 else "other"

def _product(connection,product_id):
    row=connection.execute("SELECT id,name,category,capacity,temperature,is_active FROM products WHERE id=?",(product_id,)).fetchone()
    if row is None:
        raise ValueError("対象の商品が見つかりません。")
    return dict(row)

def metadata(connection):
    result=[]
    for row in connection.execute("SELECT id FROM products ORDER BY display_order,id"):
        product=_product(connection,row["id"])
        setting=connection.execute("SELECT upper_category,brand FROM analysis_product_settings WHERE product_id=?",(row["id"],)).fetchone()
        product.update({"upper_category":legacy_upper(product["category"]),"brand":"","setting_source":"saved-detail-v1"})
        if setting:
            product.update(dict(setting));product["setting_source"]="explicit"
        result.append(product)
    return {"products":result,"upper_categories":UPPER_LABELS}


def capture(connection,item_id,product):
    """Freeze classification only; retired group settings never attach to a sale."""
    setting=connection.execute("SELECT upper_category,brand FROM analysis_product_settings WHERE product_id=?",(product.id,)).fetchone()
    upper=setting['upper_category'] if setting else legacy_upper(product.category)
    brand=setting['brand'] if setting else ''
    connection.execute('INSERT INTO analysis_item_snapshots(item_id,upper_category,brand) VALUES(?,?,?)',(item_id,upper,brand))
