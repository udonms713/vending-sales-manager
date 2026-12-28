"""Two inside faces, independent of the saved front and brand stock settings."""
from . import db, tobacco_layouts, tobacco_stock_config, tobacco

POSITIONS = tuple((face, row, position) for face, counts in
                  ((1, (12, 12, 12, 11)), (2, (4, 11)))
                  for row, count in enumerate(counts, 1) for position in range(1, count+1))
HEADER = 'tobacco_internal_layouts'
TABLE = 'tobacco_internal_slots'
COORDINATES = ('face_number', 'row_number', 'position_number')

SQL = (
    """CREATE TABLE tobacco_internal_layouts (
        machine_id INTEGER PRIMARY KEY REFERENCES vending_machines(id) ON DELETE RESTRICT,
        version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0))""",
    """CREATE TABLE tobacco_internal_slots (
        machine_id INTEGER NOT NULL REFERENCES tobacco_internal_layouts(machine_id) ON DELETE RESTRICT,
        face_number INTEGER NOT NULL,
        row_number INTEGER NOT NULL,
        position_number INTEGER NOT NULL,
        product_id INTEGER REFERENCES products(id) ON DELETE RESTRICT,
        CHECK ((face_number=1 AND ((row_number BETWEEN 1 AND 3 AND position_number BETWEEN 1 AND 12)
                                  OR (row_number=4 AND position_number BETWEEN 1 AND 11)))
            OR (face_number=2 AND ((row_number=1 AND position_number BETWEEN 1 AND 4)
                                  OR (row_number=2 AND position_number BETWEEN 1 AND 11)))),
        PRIMARY KEY (machine_id, face_number, row_number, position_number))""",
    """CREATE TRIGGER tobacco_internal_machine_guard BEFORE INSERT ON tobacco_internal_layouts
        WHEN (SELECT machine_type FROM vending_machines WHERE id=NEW.machine_id) <> 'tobacco'
        BEGIN SELECT RAISE(ABORT, 'Inside layout requires a tobacco machine'); END""",
    """CREATE TRIGGER tobacco_internal_product_insert BEFORE INSERT ON tobacco_internal_slots
        WHEN NEW.product_id IS NOT NULL AND (SELECT quantity_unit FROM products WHERE id=NEW.product_id) <> 'box'
        BEGIN SELECT RAISE(ABORT, 'Inside slot requires a tobacco product'); END""",
    """CREATE TRIGGER tobacco_internal_product_update BEFORE UPDATE OF product_id ON tobacco_internal_slots
        WHEN NEW.product_id IS NOT NULL AND (SELECT quantity_unit FROM products WHERE id=NEW.product_id) <> 'box'
        BEGIN SELECT RAISE(ABORT, 'Inside slot requires a tobacco product'); END""",
)


def migrate(connection):
    for statement in SQL:
        connection.execute(statement)
    connection.execute("""CREATE TRIGGER initialize_tobacco_internal AFTER INSERT ON vending_machines
        WHEN NEW.machine_type='tobacco' BEGIN
        INSERT INTO tobacco_internal_layouts(machine_id) VALUES(NEW.id);
        INSERT INTO tobacco_internal_slots(machine_id,face_number,row_number,position_number) VALUES """ +
        ','.join(f'(NEW.id,{face},{row},{position})' for face, row, position in POSITIONS) + '; END')
    for (mid,) in connection.execute("SELECT id FROM vending_machines WHERE machine_type='tobacco'").fetchall():
        connection.execute(f'INSERT INTO {HEADER}(machine_id) VALUES(?)', (mid,))
        connection.executemany(f'INSERT INTO {TABLE}(machine_id,face_number,row_number,position_number) VALUES(?,?,?,?)',
                               [(mid, *position) for position in POSITIONS])


def validate(connection):
    for table, columns in ((HEADER, {'machine_id', 'version'}), (TABLE, {'machine_id', 'product_id', *COORDINATES})):
        if not columns <= {r[1] for r in connection.execute('PRAGMA table_info(' + table + ')')}:
            raise db.DatabaseMigrationError('たばこ内部配置のDB構造が不完全です：' + table)
    for name in ('initialize_tobacco_internal', 'tobacco_internal_machine_guard',
                 'tobacco_internal_product_insert', 'tobacco_internal_product_update'):
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?", (name,)).fetchone():
            raise db.DatabaseMigrationError('たばこ内部配置の制約がありません：' + name)
    machines = {r[0] for r in connection.execute("SELECT id FROM vending_machines WHERE machine_type='tobacco'")}
    if machines != {r[0] for r in connection.execute(f'SELECT machine_id FROM {HEADER}')}:
        raise db.DatabaseMigrationError('たばこ内部配置の対象自販機が一致しません。')
    for mid in machines:
        if set(POSITIONS) != {tuple(r) for r in connection.execute(
                f'SELECT face_number,row_number,position_number FROM {TABLE} WHERE machine_id=?', (mid,))}:
            raise db.DatabaseMigrationError('たばこ内部配置の62枠が一致しません。')


def read(connection, mid):
    if not connection.in_transaction:connection.execute('BEGIN')
    result=tobacco_layouts.read(connection, mid, HEADER, TABLE, COORDINATES, '内部配置',('usual_stock',))
    result['stock_version']=tobacco.machine(connection,mid)['stock_version']
    result['stock_sources']=tobacco_stock_config.sources(connection,mid)
    return result


def save(connection, mid, data):
    current,_=tobacco_layouts.validate_save(connection,mid,data,HEADER,TABLE,COORDINATES,POSITIONS,'内部配置',('usual_stock',))
    tobacco.lock(connection,mid,data.stock_version)
    for slot in data.slots:
        if slot.product_id is None and slot.usual_stock is not None:
            raise tobacco.StockError('未割当枠には通常箱数を保存できません。',position=tuple(getattr(slot,k) for k in COORDINATES))
    old={tuple(s[k] for k in COORDINATES):(s['product_id'],s['usual_stock']) for s in current['slots']}
    new={tuple(getattr(s,k) for k in COORDINATES):(s.product_id,s.usual_stock) for s in data.slots}
    if old==new:return read(connection,mid)
    tobacco_stock_config.reconcile(connection,mid,current['slots'],data.slots)
    connection.executemany('UPDATE tobacco_internal_slots SET product_id=?,usual_stock=? WHERE machine_id=? AND face_number=? AND row_number=? AND position_number=?',
        [(s.product_id,s.usual_stock,mid,s.face_number,s.row_number,s.position_number) for s in data.slots])
    connection.execute('UPDATE tobacco_internal_layouts SET version=version+1 WHERE machine_id=?',(mid,))
    connection.execute('UPDATE vending_machines SET stock_version=stock_version+1 WHERE id=?',(mid,))
    return read(connection,mid)
