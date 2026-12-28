"""Transactional catalogue identity changes; saved facts and image files stay intact."""
import hashlib
import json
import re
import sqlite3
import unicodedata


def key(name, capacity):
    normalize=lambda s:re.sub(r"\s+", "", unicodedata.normalize("NFKC",str(s))).casefold()
    size=normalize(capacity)
    if re.fullmatch(r"\d+(?:\.\d+)?(?:ml)?",size):size=size.removesuffix("ml")
    return normalize(name),size


def resolve(connection, product_id):
    row=connection.execute("SELECT product_id FROM product_id_aliases WHERE old_product_id=?",(product_id,)).fetchone()
    return int(row[0]) if row and row[0] is not None else product_id


def _remove_unique(connection, table, parent):
    indexes=connection.execute(f'PRAGMA index_list("{table}")').fetchall()
    found=[r for r in indexes if r["unique"] and [x["name"] for x in connection.execute(f'PRAGMA index_info("{r["name"]}")')]==[parent,"product_id"]]
    if not found:return
    sql=connection.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()[0]
    sql,count=re.subn(r',\s*UNIQUE\s*\(\s*'+parent+r'\s*,\s*product_id\s*\)', '',sql,flags=re.I)
    if count!=1:raise ValueError("旧明細の一意制約を安全に移行できません: "+table)
    replacement="__catalogue_"+table
    sql=re.sub(r'CREATE TABLE\s+(?:IF NOT EXISTS\s+)?(?:"'+table+r'"|'+table+r')',"CREATE TABLE "+replacement,sql,count=1,flags=re.I)
    objects=[r[0] for r in connection.execute("SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL",(table,))]
    # Remove and restore the dependent analysis rows inside the same transaction.
    child=[]
    if table=="sales_confirmation_items":
        child=[dict(r) for r in connection.execute("SELECT * FROM analysis_item_snapshots")]
        connection.execute("DELETE FROM analysis_item_snapshots")
    sequence=connection.execute("SELECT seq FROM sqlite_sequence WHERE name=?",(table,)).fetchone()
    connection.execute(sql)
    connection.execute(f'INSERT INTO "{replacement}" SELECT * FROM "{table}"')
    connection.execute(f'DROP TABLE "{table}"')
    connection.execute(f'ALTER TABLE "{replacement}" RENAME TO "{table}"')
    connection.execute("DELETE FROM sqlite_sequence WHERE name=?",(table,))
    if sequence is not None:connection.execute("INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)",(table,sequence[0]))
    for statement in objects:connection.execute(statement)
    for row in child:
        connection.execute('INSERT INTO analysis_item_snapshots ('+','.join(row)+') VALUES ('+','.join('?' for _ in row)+')',tuple(row.values()))


def migrate_schema(connection):
    """Called once by user_version, never by testing whether a value is zero."""
    connection.execute("CREATE TABLE IF NOT EXISTS catalogue_migrations (marker TEXT PRIMARY KEY,payload TEXT NOT NULL CHECK(json_valid(payload)),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    connection.execute("CREATE TABLE IF NOT EXISTS product_id_aliases (old_product_id INTEGER PRIMARY KEY CHECK(old_product_id>0),product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,original_product TEXT NOT NULL CHECK(json_valid(original_product)))")
    legacy=[dict(r) for r in connection.execute("SELECT * FROM products ORDER BY id")]
    connection.execute("INSERT INTO catalogue_migrations(marker,payload) VALUES('schema-v4',?)",(json.dumps({"legacy_products":legacy},ensure_ascii=False),))
    columns={r["name"] for r in connection.execute("PRAGMA table_info(internal_slots)")}
    if "temperature" not in columns:
        connection.execute("ALTER TABLE internal_slots ADD COLUMN temperature TEXT CHECK(temperature IN ('HOT','ICE'))")
    connection.execute("UPDATE internal_slots SET temperature=(SELECT temperature FROM products WHERE products.id=internal_slots.product_id) WHERE product_id IS NOT NULL AND temperature IS NULL")
    for table,parent in [("sales_confirmation_items","sales_confirmation_id"),("weekly_sales_items","weekly_sales_id")]:
        columns={r["name"] for r in connection.execute(f'PRAGMA table_info("{table}")')}
        if "original_product_id" not in columns:connection.execute(f'ALTER TABLE "{table}" ADD COLUMN original_product_id INTEGER')
        connection.execute(f'UPDATE "{table}" SET original_product_id=product_id WHERE original_product_id IS NULL')
        if table=="weekly_sales_items" and "product_name" not in columns:
            connection.execute("ALTER TABLE weekly_sales_items ADD COLUMN product_name TEXT")
            connection.execute("UPDATE weekly_sales_items SET product_name=(SELECT name FROM products WHERE products.id=weekly_sales_items.product_id)")
        _remove_unique(connection,table,parent)
    # The old column is retained for old file compatibility, but is no longer a setting.
    connection.execute("UPDATE products SET temperature=NULL")


def snapshot_ids(layout):
    if not isinstance(layout,dict):raise ValueError("配置履歴の形式を確認できません。")
    for group in ("internal_slots","display_slots"):
        for slot in layout.get(group,[]):
            product=slot.get("product")
            if product is not None:yield product["product_id"]


def references(connection, product_id):
    """Count live and historical references, including cancelled/revised snapshots.

    Called inside delete_product's IMMEDIATE transaction. Alias tombstones are
    reserved identifiers, while retained old analysis settings are references.
    Neither old stock settings nor cancelled sales are discarded as unused.
    """
    result={}
    ids={product_id,*(r[0] for r in connection.execute(
        'SELECT old_product_id FROM product_id_aliases WHERE product_id=?',(product_id,)))}
    placeholders=','.join('?' for _ in ids)
    tables={r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in sorted(tables-{'products','product_id_aliases'}):
        quoted='"'+table.replace('"','""')+'"'
        columns={r['name'] for r in connection.execute('PRAGMA table_info('+quoted+')')}
        keys=columns&{'product_id','original_product_id'}
        if not keys:continue
        where=' OR '.join('"'+key+'" IN ('+placeholders+')' for key in sorted(keys))
        count=connection.execute('SELECT COUNT(*) FROM '+quoted+' WHERE '+where,tuple(ids)*len(keys)).fetchone()[0]
        if count:result[table]=count

    def contains_product(value):
        if isinstance(value,list):return any(contains_product(item) for item in value)
        if not isinstance(value,dict):return False
        for key,item in value.items():
            if key in ('product_id','original_product_id'):
                if item is not None and (isinstance(item,bool) or not isinstance(item,int)):
                    raise ValueError('履歴の商品ID形式を確認できません。')
                if item in ids:return True
            elif key=='layout_snapshot' and isinstance(item,str):
                layout=json.loads(item)
                if not isinstance(layout,dict):raise ValueError('配置履歴の形式を確認できません。')
                if contains_product(layout):return True
            elif isinstance(item,(dict,list)) and contains_product(item):return True
        return False

    for table,column,label in (
            ('sales_confirmations','layout_snapshot','layout_history'),
            ('sales_confirmation_revisions','snapshot_json','sales_confirmation_revisions'),
            ('tobacco_revisions','snapshot_json','tobacco_revisions')):
        if table not in tables:continue
        count=0
        for row in connection.execute('SELECT "'+column+'" FROM "'+table+'"'):
            snapshot=json.loads(row[0])
            if not isinstance(snapshot,dict):raise ValueError('履歴の形式を確認できません。')
            count+=contains_product(snapshot)
        if count:result[label]=result.get(label,0)+count
    return result


def reserved_ids(connection):
    result={r[0] for r in connection.execute("SELECT id FROM products")}
    result.update(r[0] for r in connection.execute("SELECT old_product_id FROM product_id_aliases"))
    for table in ("sales_confirmation_items","weekly_sales_items"):
        for row in connection.execute(f'SELECT product_id,original_product_id FROM "{table}"'):
            result.update(x for x in row if x is not None)
    for row in connection.execute("SELECT layout_snapshot FROM sales_confirmations"):
        result.update(snapshot_ids(json.loads(row[0])))
    seq=connection.execute("SELECT seq FROM sqlite_sequence WHERE name='products'").fetchone()
    if seq:result.add(seq[0])
    return result


def apply_plan(connection,plan,fail_after=None):
    """Plan is explicit; no name guessing, automatic grouping, or resaving sales."""
    payload=json.dumps(plan,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    marker="merge-"+hashlib.sha256(payload.encode()).hexdigest()
    if connection.execute("SELECT 1 FROM catalogue_migrations WHERE marker=?",(marker,)).fetchone():return {"already_applied":True}
    if not connection.in_transaction:raise ValueError("商品統合には書き込みトランザクションが必要です。")
    products={r["id"]:dict(r) for r in connection.execute("SELECT * FROM products")}
    mapping={};targets=set();used=reserved_ids(connection);high=max(used,default=0)
    original_items=[dict(r) for r in connection.execute("SELECT * FROM sales_confirmation_items ORDER BY id")]
    original_layouts=[tuple(r) for r in connection.execute("SELECT id,layout_snapshot FROM sales_confirmations ORDER BY id")]
    for group in plan["groups"]:
        ids=group["old_ids"];target=group["canonical_id"];base=group["base_id"]
        if target<=0 or target%10 or target in targets or base not in ids or any(i not in products or i in mapping for i in ids):raise ValueError("商品統合のID対応表が不正です。")
        if target not in ids and (target in used or target<=high):raise ValueError("新しい正式IDには使用・参照履歴のない番号が必要です。")
        multiples=[i for i in ids if i%10==0]
        if multiples and target not in multiples:raise ValueError("既存の10の倍数IDを優先してください。")
        old_products={p["id"]:p for p in group["products"]}
        for pid in ids:
            for field in ("name","capacity","category","sale_price","cost","is_active","image_path","background_removal","display_order","note"):
                if products[pid][field]!=old_products[pid][field]:raise ValueError("対応表作成後に商品が変更されています。再照合してください。")
        if len({products[i]["sale_price"] for i in ids})!=1:raise ValueError("現在の販売価格が異なるため、統合後の価格の判断が必要です。")
        settings=[dict(r) for i in ids for r in connection.execute("SELECT * FROM analysis_product_settings WHERE product_id=?",(i,))]
        # Explicit historical ID migration preserves opaque legacy settings;
        # these values are never used for runtime grouping or new-sale capture.
        if len({(s['upper_category'],s['brand'],s['group_id']) for s in settings})>1:raise ValueError("保存済みの分析設定が競合しています。")
        counts={}
        for pid in ids:
            for row in connection.execute("SELECT vending_machine_id FROM inventory WHERE product_id=?",(pid,)):
                counts[row[0]]=counts.get(row[0],0)+1
        if any(n>1 for n in counts.values()):raise ValueError("同じ自販機に統合対象の在庫が複数あります。合算方法の確認が必要です。")
        mapping.update({i:target for i in ids});targets.add(target)
    connection.execute("PRAGMA defer_foreign_keys=ON")
    for index,group in enumerate(plan["groups"],1):
        ids=group["old_ids"];target=group["canonical_id"];base=group["base_id"]
        if target not in ids:connection.execute("UPDATE products SET id=? WHERE id=?",(target,base))
        connection.execute("UPDATE products SET display_order=?,temperature=NULL WHERE id=?",(min(products[i]["display_order"] for i in ids),target))
        for pid in ids:
            for table in ("internal_slots","sales_confirmation_items","weekly_sales_items","inventory"):
                connection.execute(f'UPDATE "{table}" SET product_id=? WHERE product_id=?',(target,pid))
            connection.execute("UPDATE product_id_aliases SET product_id=? WHERE product_id=?",(target,pid))
        settings=[dict(r) for pid in ids for r in connection.execute("SELECT * FROM analysis_product_settings WHERE product_id=?",(pid,))]
        for pid in ids:connection.execute("DELETE FROM analysis_product_settings WHERE product_id=?",(pid,))
        if settings:
            s=settings[0];connection.execute("INSERT INTO analysis_product_settings VALUES(?,?,?,?)",(target,s['upper_category'],s['brand'],s['group_id']))
        for pid in ids:
            connection.execute("INSERT OR IGNORE INTO product_id_aliases(old_product_id,product_id,original_product) VALUES(?,?,?)",(pid,target,json.dumps(next(p for p in group['products'] if p['id']==pid),ensure_ascii=False)))
        connection.execute("INSERT OR IGNORE INTO product_id_aliases(old_product_id,product_id,original_product) VALUES(?,?,?)",(target,target,json.dumps(products[base],ensure_ascii=False)))
        for pid in ids:
            if pid!=target and not (pid==base and target not in ids):connection.execute("DELETE FROM products WHERE id=?",(pid,))
        if fail_after==index:raise RuntimeError("injected catalogue migration failure")
    connection.execute("UPDATE sqlite_sequence SET seq=MAX(seq,?) WHERE name='products'",(max(targets,default=0),))
    now=[dict(r) for r in connection.execute("SELECT * FROM sales_confirmation_items ORDER BY id")]
    expected=[{**row,"product_id":mapping.get(row['product_id'],row['product_id'])} for row in original_items]
    if now!=expected or [tuple(r) for r in connection.execute("SELECT id,layout_snapshot FROM sales_confirmations ORDER BY id")]!=original_layouts:raise ValueError("保存明細・配置履歴の保全確認に失敗しました。")
    if connection.execute("PRAGMA foreign_key_check").fetchall():raise ValueError("商品統合後の外部キーが不正です。")
    if connection.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("商品統合後のDB整合性検査に失敗しました。")
    connection.execute("INSERT INTO catalogue_migrations(marker,payload) VALUES(?,?)",(marker,payload))
    return {"already_applied":False,"mapping":mapping}
