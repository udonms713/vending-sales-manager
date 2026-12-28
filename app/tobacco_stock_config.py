"""Position stock targets and explicit, one-way migration from brand totals.

Legacy rows are retained as historical migration input. A slots source is a
tombstone too: removing its final position must never reactivate the old total.
"""
from . import db

TABLE='tobacco_stock_sources'


def migrate(c):
    c.execute('ALTER TABLE tobacco_internal_slots ADD COLUMN usual_stock INTEGER CHECK(usual_stock IS NULL OR usual_stock>=0)')
    c.execute('''CREATE TABLE tobacco_stock_sources(
        machine_id INTEGER NOT NULL REFERENCES vending_machines(id) ON DELETE RESTRICT,
        product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        source TEXT NOT NULL CHECK(source IN('legacy','slots')),
        display_order INTEGER NOT NULL CHECK(display_order>=0),
        PRIMARY KEY(machine_id,product_id))''')
    c.execute('''INSERT INTO tobacco_stock_sources(machine_id,product_id,source,display_order)
        SELECT machine_id,product_id,'legacy',display_order FROM tobacco_brands''')
    for b in c.execute('SELECT * FROM tobacco_brands').fetchall():
        count=c.execute('SELECT count(*) FROM tobacco_internal_slots WHERE machine_id=? AND product_id=?',(b['machine_id'],b['product_id'])).fetchone()[0]
        if count==1:
            c.execute('UPDATE tobacco_internal_slots SET usual_stock=? WHERE machine_id=? AND product_id=?',(b['usual_stock'],b['machine_id'],b['product_id']))
            c.execute("UPDATE tobacco_stock_sources SET source='slots' WHERE machine_id=? AND product_id=?",(b['machine_id'],b['product_id']))
    # Existing positions without an old brand setting have no known target.
    # Keep NULL, never infer a box count from price, stock or exterior positions.
    for mid,pid in c.execute('SELECT DISTINCT machine_id,product_id FROM tobacco_internal_slots WHERE product_id IS NOT NULL ORDER BY machine_id,face_number,row_number,position_number').fetchall():
        if not c.execute('SELECT 1 FROM tobacco_stock_sources WHERE machine_id=? AND product_id=?',(mid,pid)).fetchone():
            order=c.execute('SELECT coalesce(max(display_order),-1)+1 FROM tobacco_stock_sources WHERE machine_id=?',(mid,)).fetchone()[0]
            c.execute("INSERT INTO tobacco_stock_sources VALUES(?,?,'slots',?)",(mid,pid,order))


def validate(c):
    if 'usual_stock' not in {r[1] for r in c.execute('pragma table_info(tobacco_internal_slots)')}:
        raise db.DatabaseMigrationError('内部CLごとの通常箱数がありません。')
    if not {'machine_id','product_id','source','display_order'}<={r[1] for r in c.execute('pragma table_info(tobacco_stock_sources)')}:
        raise db.DatabaseMigrationError('通常箱数の移行状態が不完全です。')
    if c.execute("SELECT 1 FROM tobacco_stock_sources s JOIN vending_machines m ON m.id=s.machine_id JOIN products p ON p.id=s.product_id WHERE m.machine_type<>'tobacco' OR p.quantity_unit<>'box'").fetchone():
        raise db.DatabaseMigrationError('通常箱数の自販機・銘柄が一致しません。')
    if c.execute('SELECT 1 FROM tobacco_internal_slots WHERE product_id IS NULL AND usual_stock IS NOT NULL').fetchone():
        raise db.DatabaseMigrationError('未割当枠に通常箱数が残っています。')


def sources(c,mid):
    old={r['product_id']:dict(r) for r in c.execute('SELECT * FROM tobacco_brands WHERE machine_id=?',(mid,))}
    metadata={r['product_id']:dict(r) for r in c.execute('SELECT * FROM tobacco_stock_sources WHERE machine_id=?',(mid,))}
    slots={}
    for r in c.execute('SELECT * FROM tobacco_internal_slots WHERE machine_id=? AND product_id IS NOT NULL ORDER BY face_number,row_number,position_number',(mid,)):
        slots.setdefault(r['product_id'],[]).append(dict(r))
    result=[]
    for pid in old.keys()|metadata.keys()|slots.keys():
        legacy=old.get(pid);meta=metadata.get(pid);positions=slots.get(pid,[])
        source=meta['source'] if meta else ('legacy' if legacy else 'slots')
        result.append({'product_id':pid,'source':source,
            'display_order':meta['display_order'] if meta else legacy['display_order'] if legacy else 0,
            'legacy_usual_stock':legacy['usual_stock'] if legacy and source=='legacy' else None,
            'is_active':bool(positions) or bool(source=='legacy' and legacy and legacy['is_active']),
            'usual_stock':legacy['usual_stock'] if source=='legacy' and legacy else
                (None if any(s['usual_stock'] is None for s in positions) else sum(s['usual_stock'] for s in positions)),
            'slot_count':len(positions),'unresolved':bool(positions and any(s['usual_stock'] is None for s in positions))})
    return sorted(result,key=lambda b:(b['display_order'],b['product_id']))


def effective(c,mid,*,master_order=False):
    # Reuse the catalogue's ordering, including its ID tie-breaker. Placement
    # metadata keeps its own order for migration and non-input consumers.
    from .tobacco import catalog
    products={p['id']:p for p in catalog(c,editor_metadata=False)}
    brands=sources(c,mid)
    if master_order:
        positions={pid:index for index,pid in enumerate(products)}
        brands.sort(key=lambda b:positions[b['product_id']])
    return [{'machine_id':mid,'product_id':b['product_id'],'usual_stock':b['usual_stock'],
        'display_order':b['display_order'],'is_active':int(b['is_active']),
        'name':products[b['product_id']]['name'],'sale_price':products[b['product_id']]['sale_price'],
        'image_path':products[b['product_id']]['image_path'],'product_active':products[b['product_id']]['is_active']}
        for b in brands]


def reconcile(c,mid,previous,current):
    """Called in the same write transaction as all 62 positions and counts."""
    from .tobacco import StockError
    known={b['product_id']:b for b in sources(c,mid)}
    old_ids={s['product_id'] for s in previous if s['product_id'] is not None}
    new_ids={s.product_id for s in current if s.product_id is not None}
    next_order=c.execute('SELECT coalesce(max(display_order),-1)+1 FROM tobacco_stock_sources WHERE machine_id=?',(mid,)).fetchone()[0]
    for pid in sorted(old_ids|new_ids,key=lambda p:next((i for i,s in enumerate(current) if s.product_id==p),len(current))):
        meta=known.get(pid);positions=[s for s in current if s.product_id==pid]
        missing=[s for s in positions if s.usual_stock is None]
        # Only an explicitly retained legacy total may bridge unknown breakdowns.
        # Existing, unchanged unknown v8 positions remain readable until corrected.
        if missing and not (meta and meta['source']=='legacy'):
            for slot in missing:
                key=tuple(getattr(slot,k) for k in ('face_number','row_number','position_number'))
                old=next((s for s in previous if tuple(s[k] for k in ('face_number','row_number','position_number'))==key),None)
                if old is None or old['product_id']!=pid or old['usual_stock'] is not None:
                    raise StockError('この枠の通常箱数を0以上の整数で入力してください。',pid,position=key)
        source='legacy' if missing and meta and meta['source']=='legacy' else 'slots'
        if meta:
            c.execute('UPDATE tobacco_stock_sources SET source=? WHERE machine_id=? AND product_id=?',(source,mid,pid))
            if not c.execute('SELECT 1 FROM tobacco_stock_sources WHERE machine_id=? AND product_id=?',(mid,pid)).fetchone():
                c.execute('INSERT INTO tobacco_stock_sources VALUES(?,?,?,?)',(mid,pid,source,meta['display_order']))
        else:
            c.execute('INSERT INTO tobacco_stock_sources VALUES(?,?,?,?)',(mid,pid,source,next_order));next_order+=1
