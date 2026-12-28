"""Counted cigarette stock, immutable sale prices and transactional stock chains."""
import json
from datetime import datetime,timezone
from . import db
from .timestamps import utc_text, SALES_DATE_LABELS


class StockError(ValueError):
    def __init__(self,message,product_id=None,conflict=False,position=None):
        super().__init__(message);self.product_id=product_id;self.conflict=conflict;self.position=position


SQL=(
'''CREATE TABLE tobacco_brands(machine_id INTEGER NOT NULL REFERENCES vending_machines(id),
 product_id INTEGER NOT NULL REFERENCES products(id), usual_stock INTEGER NOT NULL CHECK(usual_stock>=0),
 display_order INTEGER NOT NULL CHECK(display_order>=0),is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN(0,1)),
 PRIMARY KEY(machine_id,product_id))''',
'''CREATE TABLE tobacco_checks(id INTEGER PRIMARY KEY AUTOINCREMENT,machine_id INTEGER NOT NULL REFERENCES vending_machines(id),
 checked_at TEXT NOT NULL,note TEXT,version INTEGER NOT NULL DEFAULT 1 CHECK(version>=1),canceled_at TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''',
'''CREATE UNIQUE INDEX active_tobacco_check_time ON tobacco_checks(machine_id,checked_at) WHERE canceled_at IS NULL''',
'''CREATE TABLE tobacco_stock_items(id INTEGER PRIMARY KEY AUTOINCREMENT,check_id INTEGER NOT NULL REFERENCES tobacco_checks(id),
 product_id INTEGER NOT NULL REFERENCES products(id),product_name TEXT NOT NULL,unit_price INTEGER NOT NULL CHECK(unit_price>=0),
 before_quantity INTEGER CHECK(before_quantity IS NULL OR before_quantity>=0),after_quantity INTEGER NOT NULL CHECK(after_quantity>=0),
 interim_added INTEGER NOT NULL DEFAULT 0 CHECK(interim_added>=0),removed INTEGER NOT NULL DEFAULT 0 CHECK(removed>=0),
 previous_item_id INTEGER REFERENCES tobacco_stock_items(id),previous_checked_at TEXT,previous_after INTEGER,
 sold_quantity INTEGER CHECK(sold_quantity IS NULL OR sold_quantity>=0),sales_amount INTEGER,
 CHECK((sold_quantity IS NULL AND sales_amount IS NULL) OR sales_amount=sold_quantity*unit_price),UNIQUE(check_id,product_id))''',
'''CREATE TABLE tobacco_revisions(id INTEGER PRIMARY KEY AUTOINCREMENT,machine_id INTEGER NOT NULL REFERENCES vending_machines(id),
 check_id INTEGER NOT NULL REFERENCES tobacco_checks(id),action TEXT NOT NULL CHECK(action IN('edit','cancel')),
 changed_at TEXT NOT NULL,snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)))''')


def migrate(c):
    c.execute("ALTER TABLE vending_machines ADD COLUMN machine_type TEXT NOT NULL DEFAULT 'beverage' CHECK(machine_type IN ('beverage','tobacco'))")
    c.execute('ALTER TABLE vending_machines ADD COLUMN stock_version INTEGER NOT NULL DEFAULT 0 CHECK(stock_version>=0)')
    c.execute("ALTER TABLE products ADD COLUMN quantity_unit TEXT NOT NULL DEFAULT 'bottle' CHECK(quantity_unit IN ('bottle','box'))")
    trigger=c.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='initialize_machine_slots'").fetchone()
    if trigger is None:raise db.DatabaseMigrationError('配置初期化トリガーがありません。')
    c.execute('DROP TRIGGER initialize_machine_slots')
    statement=trigger[0].replace('AFTER INSERT ON vending_machines','AFTER INSERT ON vending_machines\nWHEN NEW.machine_type=\'beverage\'')
    if "WHEN NEW.machine_type='beverage'" not in statement:raise db.DatabaseMigrationError('配置初期化の形式が一致しません。')
    c.execute(statement)
    for statement in SQL:c.execute(statement)


def validate(c):
    for table,required in [('vending_machines',{'machine_type','stock_version'}),('products',{'quantity_unit'})]:
        if not required<={r[1] for r in c.execute('PRAGMA table_info('+table+')')}:raise db.DatabaseMigrationError('たばこ機種・単位のDB構造が不完全です。')
    for table in ('tobacco_brands','tobacco_checks','tobacco_stock_items','tobacco_revisions'):
        if not c.execute('SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=?',(table,)).fetchone():raise db.DatabaseMigrationError('たばこ在庫用テーブルがありません：'+table)
    if c.execute("SELECT 1 FROM internal_slots s JOIN vending_machines m ON m.id=s.vending_machine_id WHERE m.machine_type='tobacco' UNION ALL SELECT 1 FROM display_slots s JOIN vending_machines m ON m.id=s.vending_machine_id WHERE m.machine_type='tobacco'").fetchone():raise db.DatabaseMigrationError('たばこ機に飲料用配置が存在します。')


def machine(c,mid):
    m=c.execute('SELECT * FROM vending_machines WHERE id=?',(mid,)).fetchone()
    if m is None or m['machine_type']!='tobacco':raise StockError('たばこ自販機を選択してください。')
    return dict(m)


def lock(c,mid,expected):
    if not c.in_transaction:c.execute('BEGIN IMMEDIATE')
    m=machine(c,mid)
    if expected!=m['stock_version']:raise StockError('別の操作で在庫・銘柄が更新されました。入力を保持しています。最新の記録を確認してください。',conflict=True)
    return m


def time_text(value, label=SALES_DATE_LABELS["generic"]):
    if isinstance(value,str):value=datetime.fromisoformat(value.replace('Z','+00:00'))
    return utc_text(value,naive_error=StockError,naive_message=f"{label}は日本時間で入力してください。")


def state(c,mid):
    from . import tobacco_stock_config
    if not c.in_transaction:c.execute('BEGIN')
    m=machine(c,mid);brands=[]
    for r in tobacco_stock_config.effective(c,mid,master_order=True):
        brand=dict(r);last=c.execute('SELECT i.*,h.checked_at FROM tobacco_stock_items i JOIN tobacco_checks h ON h.id=i.check_id WHERE h.machine_id=? AND i.product_id=? AND h.canceled_at IS NULL ORDER BY h.checked_at DESC,h.id DESC LIMIT 1',(mid,r['product_id'])).fetchone()
        brand['previous']=dict(last) if last else None;brands.append(brand)
    return {'machine':m,'version':m['stock_version'],'brands':brands}


def catalog(c,*,editor_metadata=True):
    # Stock/analysis consumers keep their existing minimal projection and query
    # contract; editor metadata is read in the same single catalogue request.
    columns=("id,name,capacity,quantity_unit,pack_size,sale_price,note,image_path,display_order,background_removal,is_active,updated_at"
             if editor_metadata else "id,name,sale_price,image_path,display_order,background_removal,is_active,updated_at")
    return [dict(r) for r in c.execute("SELECT "+columns+" FROM products WHERE quantity_unit='box' ORDER BY display_order,id")]


def save_product(c,data,pid=None,*,image_path=None):
    if not c.in_transaction:c.execute('BEGIN IMMEDIATE')
    from . import services,catalogue
    from .schemas import ProductCreate
    name=data.name.strip()
    if not name:raise StockError('銘柄名を入力してください。')
    if any(r['id']!=pid and catalogue.key(r['name'],r['capacity'])==catalogue.key(name,'1箱') for r in c.execute('SELECT id,name,capacity FROM products')):raise StockError('同じ銘柄は登録済みです。商品マスタの既存商品を配置してください。')
    if pid is None:
        product=services.create_product(ProductCreate(pack_size=data.pack_size,name=name,category='その他',capacity='1箱',sale_price=data.sale_price,is_active=data.is_active,note=data.note,image_path=image_path,display_order=data.display_order,background_removal=data.background_removal),c)
        pid=product.id;c.execute("UPDATE products SET quantity_unit='box' WHERE id=?",(pid,))
    else:
        old=c.execute("SELECT name,sale_price,is_active FROM products WHERE id=? AND quantity_unit='box'",(pid,)).fetchone()
        if old is None:raise StockError('対象のたばこ商品がありません。')
        active=int(data.is_active) if 'is_active' in data.model_fields_set else old['is_active']
        c.execute('UPDATE products SET name=?,sale_price=?,is_active=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(name,data.sale_price,active,pid))
        if 'pack_size' in data.model_fields_set:
            c.execute('UPDATE products SET pack_size=? WHERE id=?',(data.pack_size,pid))
        if 'note' in data.model_fields_set:c.execute('UPDATE products SET note=? WHERE id=?',(services.normalize_note(data.note),pid))
        if image_path is not None:c.execute('UPDATE products SET image_path=? WHERE id=?',(services.validate_image_path(image_path),pid))
        for key in ('display_order','background_removal'):
            if key in data.model_fields_set:c.execute('UPDATE products SET '+key+'=? WHERE id=?',(int(getattr(data,key)),pid))
        if (old['name'],old['sale_price'],old['is_active'])!=(name,data.sale_price,active):
            services.invalidate_tobacco_stock(c,pid)
    return next(p for p in catalog(c) if p['id']==pid)


def save_image(c,data,url,pid):
    """Reprocessing changes only this tobacco product's image and image setting."""
    from . import services
    if not c.execute("SELECT 1 FROM products WHERE id=? AND quantity_unit='box'",(pid,)).fetchone():raise StockError('対象のたばこ商品がありません。')
    fields=data.model_dump(exclude_unset=True)
    if set(fields)-{'background_removal'}:raise StockError('画像の再加工では商品情報を変更できません。')
    c.execute('UPDATE products SET image_path=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(services.validate_image_path(url),pid))
    if 'background_removal' in fields:c.execute('UPDATE products SET background_removal=? WHERE id=?',(int(fields['background_removal']),pid))
    return services.get_product(pid,c)






def history(c,mid,check_id=None):
    machine(c,mid);result=[]
    for h in c.execute('SELECT * FROM tobacco_checks WHERE machine_id=?'+(' AND id=?' if check_id is not None else '')+' ORDER BY checked_at DESC,id DESC',(mid,check_id) if check_id is not None else (mid,)):
        d=dict(h);d['items']=[dict(i) for i in c.execute('SELECT * FROM tobacco_stock_items WHERE check_id=? ORDER BY id',(h['id'],))]
        d['total_boxes']=sum(i['sold_quantity'] or 0 for i in d['items']);d['total_amount']=sum(i['sales_amount'] or 0 for i in d['items']);result.append(d)
    return result


def history_summary(c,mid):
    machine(c,mid)
    return [{**dict(r),'initial_inventory':r['sale_items']==0} for r in c.execute('''
        SELECT h.*,COALESCE(SUM(i.sold_quantity),0) AS total_boxes,
          COALESCE(SUM(i.sales_amount),0) AS total_amount,COUNT(i.id) AS item_count,
          COUNT(i.sold_quantity) AS sale_items
        FROM tobacco_checks h LEFT JOIN tobacco_stock_items i ON i.check_id=h.id
        WHERE h.machine_id=? GROUP BY h.id ORDER BY h.checked_at DESC,h.id DESC''',(mid,))]


def rebuild(c,mid):
    previous={};changed=set()
    for r in c.execute('SELECT i.*,h.checked_at FROM tobacco_stock_items i JOIN tobacco_checks h ON h.id=i.check_id WHERE h.machine_id=? AND h.canceled_at IS NULL ORDER BY h.checked_at,h.id,i.id',(mid,)).fetchall():
        old=dict(r);p=previous.get(r['product_id']);sold=None
        if p:
            if r['checked_at']<=p['checked_at']:raise StockError(f"同じ銘柄の{SALES_DATE_LABELS['generic']}が重なっています。",r['product_id'])
            if r['before_quantity'] is None:raise StockError(r['product_name']+'：後続の確認には補充前残数が必要です。基準の順番を確認してください。',r['product_id'])
            sold=p['after_quantity']+r['interim_added']-r['removed']-r['before_quantity']
            if sold<0:raise StockError(r['product_name']+'：販売箱数が負数です。前回補充後＋途中補充－抜き取り－補充前残数を確認してください。',r['product_id'])
        elif r['interim_added'] or r['removed']:raise StockError(r['product_name']+'：初回は実際の補充後在庫だけを基準登録してください。',r['product_id'])
        values={'previous_item_id':p['id'] if p else None,'previous_checked_at':p['checked_at'] if p else None,'previous_after':p['after_quantity'] if p else None,'sold_quantity':sold,'sales_amount':sold*r['unit_price'] if sold is not None else None}
        if any(old[k]!=v for k,v in values.items()):
            c.execute('UPDATE tobacco_stock_items SET '+','.join(k+'=?' for k in values)+' WHERE id=?',(*values.values(),r['id']));changed.add(r['check_id'])
        previous[r['product_id']]=old
    return changed


def new_after_quantity(item,previous):
    """Convert a new restock input to the existing absolute stock storage.

    Explicit legacy after_quantity remains absolute, including in saved history
    and its editor; it is never reinterpreted as a quantity added.
    """
    restock_mode='restock_quantity' in item.model_fields_set
    restock=getattr(item,'restock_quantity',None)
    before=item.before_quantity;after=item.after_quantity
    if not previous:
        if restock is not None:raise StockError('初回は補充数ではなく、実際の在庫を登録してください。',item.product_id)
        if after is None and before is not None:raise StockError('初回の実在庫を入力してください。',item.product_id)
        return after
    if restock_mode:
        if after is not None:raise StockError('補充数と補充後在庫は同時に指定できません。',item.product_id)
        if before is None and restock is None:return None
        if before is None:raise StockError('補充前残数を入力してください。',item.product_id)
        if restock is None:raise StockError('補充数を入力してください。補充しなかった場合は0を入力します。',item.product_id)
        after=before+restock
        if after>9223372036854775807:raise StockError('補充後在庫が保存可能な範囲を超えています。',item.product_id)
        return after
    # Compatibility for callers that explicitly provide an absolute after stock.
    # No value is ever filled from usual_stock on either path.
    # Old clients sent a default absolute after stock even for an uncounted SKU.
    # Retain that legacy skip rule without applying it to new restock inputs.
    if before is None:return None
    if after is None:raise StockError('実際の補充後在庫を入力してください。',item.product_id)
    return after


def save_check(c,mid,data,check_id=None,cancel=False):
    lock(c,mid,data.version);before=history(c,mid);old=next((h for h in before if h['id']==check_id),None)
    if check_id is not None and (old is None or old['canceled_at']):raise StockError('取消済み、または対象が存在しません。',conflict=True)
    if not cancel:
        if len({i.product_id for i in data.items})!=len(data.items):raise StockError('銘柄が重複しています。')
        if old:
            for item in data.items:
                if 'unit_price' in item.model_fields_set and item.unit_price is None:raise StockError('箱単価を0以上の整数で入力してください。',item.product_id)
    now=time_text(datetime.now(timezone.utc))
    if old:
        if cancel:c.execute('UPDATE tobacco_checks SET canceled_at=? WHERE id=?',(now,check_id))
        else:
            checked=time_text(data.checked_at, SALES_DATE_LABELS["current"])
            if c.execute('SELECT 1 FROM tobacco_checks WHERE machine_id=? AND checked_at=? AND id<>? AND canceled_at IS NULL',(mid,checked,check_id)).fetchone():raise StockError(f"同じ{SALES_DATE_LABELS['current']}が登録済みです。",conflict=True)
            c.execute('UPDATE tobacco_checks SET checked_at=?,note=? WHERE id=?',(checked,data.note,check_id))
            originals={i['product_id']:i for i in old['items']}
            if {i.product_id for i in data.items}!=set(originals):raise StockError('在庫履歴の銘柄は変更できません。新銘柄は初回在庫から登録してください。')
            for item in data.items:
                saved=originals[item.product_id]
                if item.after_quantity is None:raise StockError('実際の補充後在庫を入力してください。',item.product_id)
                c.execute('UPDATE tobacco_stock_items SET before_quantity=?,after_quantity=?,interim_added=?,removed=?,unit_price=? WHERE id=?',(item.before_quantity,item.after_quantity,item.interim_added,item.removed,item.unit_price if item.unit_price is not None else saved['unit_price'],saved['id']))
    else:
        checked=time_text(data.checked_at, SALES_DATE_LABELS["current"]);snapshot=state(c,mid);brands={b['product_id']:b for b in snapshot['brands']};rows=[]
        if len({i.product_id for i in data.items})!=len(data.items):raise StockError('銘柄が重複しています。')
        for item in data.items:
            brand=brands.get(item.product_id)
            if brand is None or not brand['is_active']:raise StockError('配置・設定中の銘柄を選択してください。',item.product_id)
            after=new_after_quantity(item,brand['previous'])
            if after is None:continue
            if 'unit_price' in item.model_fields_set and item.unit_price is None:raise StockError('箱単価を0以上の整数で入力してください。',item.product_id)
            if brand['previous']:
                if checked<=brand['previous']['checked_at']:raise StockError(f"{SALES_DATE_LABELS['current']}はこの銘柄の{SALES_DATE_LABELS['previous']}より後にしてください。",item.product_id)
            rows.append((item,brand,after))
        if not rows:raise StockError('数えた銘柄の実在庫を入力してください。空欄は未確認です。')
        if c.execute('SELECT 1 FROM tobacco_checks WHERE machine_id=? AND checked_at=? AND canceled_at IS NULL',(mid,checked)).fetchone():raise StockError(f"同じ{SALES_DATE_LABELS['current']}が登録済みです。",conflict=True)
        check_id=c.execute('INSERT INTO tobacco_checks(machine_id,checked_at,note) VALUES(?,?,?)',(mid,checked,data.note)).lastrowid
        for item,brand,after in rows:
            c.execute('INSERT INTO tobacco_stock_items(check_id,product_id,product_name,unit_price,before_quantity,after_quantity,interim_added,removed) VALUES(?,?,?,?,?,?,?,?)',(check_id,item.product_id,brand['name'],item.unit_price if item.unit_price is not None else brand['sale_price'],item.before_quantity,after,item.interim_added,item.removed))
    changed=rebuild(c,mid)
    if old:
        changed.add(check_id)
        c.execute('INSERT INTO tobacco_revisions(machine_id,check_id,action,changed_at,snapshot_json) VALUES(?,?,?,?,?)',(mid,check_id,'cancel' if cancel else 'edit',now,json.dumps({'checks':before},ensure_ascii=False)))
        for cid in changed:c.execute('UPDATE tobacco_checks SET version=version+1,updated_at=? WHERE id=?',(now,cid))
    c.execute('UPDATE vending_machines SET stock_version=stock_version+1 WHERE id=?',(mid,))
    return {'version':machine(c,mid)['stock_version'],'check':next(h for h in history(c,mid) if h['id']==check_id),'affected_checks':sorted(changed)}


def analysis_rows(c,machine_id=None):
    # Negative IDs are a disjoint internal namespace for read-only analysis sources.
    headers={};rows=[]
    for r in c.execute('SELECT i.*,h.machine_id,h.checked_at,h.note FROM tobacco_stock_items i JOIN tobacco_checks h ON h.id=i.check_id WHERE h.canceled_at IS NULL AND i.sold_quantity IS NOT NULL AND (? IS NULL OR h.machine_id=?) ORDER BY h.checked_at,i.id',(machine_id,machine_id)):
        item=dict(r);key=-item['id'];header={'id':key,'vending_machine_id':item['machine_id'],'previous_checked_at':item['previous_checked_at'],'checked_at':item['checked_at'],'note':item['note'],'layout_snapshot':json.dumps({'source':'tobacco_inventory','sales_targets':[{'product_id':item['product_id'],'temperature':None}],'placement_known':False})}
        headers[key]=header
        rows.append({**item,'id':key,'sales_confirmation_id':key,'category':'たばこ','capacity':'1箱','temperature':None,'quantity_unit':'box','cl_numbers':'[]','display_positions':'[]','analysis_upper':'tobacco'})
    return headers,rows
