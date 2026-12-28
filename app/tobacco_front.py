"""Front-panel positions only. Never modifies counted stock or sales."""
from . import db, tobacco_layouts

POSITIONS = tuple((row, column) for row in range(1, 6) for column in range(1, 13)
                  if row != 1 or column <= 10)

SQL = (
    """CREATE TABLE tobacco_front_layouts (
        machine_id INTEGER PRIMARY KEY REFERENCES vending_machines(id) ON DELETE RESTRICT,
        version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0))""",
    """CREATE TABLE tobacco_front_slots (
        machine_id INTEGER NOT NULL REFERENCES tobacco_front_layouts(machine_id) ON DELETE RESTRICT,
        row_number INTEGER NOT NULL CHECK (row_number BETWEEN 1 AND 5),
        column_number INTEGER NOT NULL CHECK (column_number BETWEEN 1 AND 12),
        product_id INTEGER REFERENCES products(id) ON DELETE RESTRICT,
        CHECK (row_number <> 1 OR column_number <= 10),
        PRIMARY KEY (machine_id, row_number, column_number))""",
    """CREATE TRIGGER tobacco_front_machine_guard BEFORE INSERT ON tobacco_front_layouts
        WHEN (SELECT machine_type FROM vending_machines WHERE id=NEW.machine_id) <> 'tobacco'
        BEGIN SELECT RAISE(ABORT, 'Front layout requires a tobacco machine'); END""",
    """CREATE TRIGGER tobacco_front_product_insert BEFORE INSERT ON tobacco_front_slots
        WHEN NEW.product_id IS NOT NULL AND
             (SELECT quantity_unit FROM products WHERE id=NEW.product_id) <> 'box'
        BEGIN SELECT RAISE(ABORT, 'Front slot requires a tobacco product'); END""",
    """CREATE TRIGGER tobacco_front_product_update BEFORE UPDATE OF product_id ON tobacco_front_slots
        WHEN NEW.product_id IS NOT NULL AND
             (SELECT quantity_unit FROM products WHERE id=NEW.product_id) <> 'box'
        BEGIN SELECT RAISE(ABORT, 'Front slot requires a tobacco product'); END""",
)


def migrate(connection):
    for statement in SQL:
        connection.execute(statement)
    connection.execute("""CREATE TRIGGER initialize_tobacco_front AFTER INSERT ON vending_machines
        WHEN NEW.machine_type='tobacco' BEGIN
        INSERT INTO tobacco_front_layouts(machine_id) VALUES(NEW.id);
        INSERT INTO tobacco_front_slots(machine_id,row_number,column_number) VALUES """ +
        ','.join(f'(NEW.id,{row},{column})' for row, column in POSITIONS) + '; END')
    for (mid,) in connection.execute("SELECT id FROM vending_machines WHERE machine_type='tobacco'").fetchall():
        connection.execute('INSERT INTO tobacco_front_layouts(machine_id) VALUES(?)', (mid,))
        connection.executemany('INSERT INTO tobacco_front_slots(machine_id,row_number,column_number) VALUES(?,?,?)',
                               [(mid, row, column) for row, column in POSITIONS])


def validate(connection):
    for table, columns in (('tobacco_front_layouts', {'machine_id', 'version'}),
                           ('tobacco_front_slots', {'machine_id', 'row_number', 'column_number', 'product_id'})):
        if not columns <= {r[1] for r in connection.execute('PRAGMA table_info(' + table + ')')}:
            raise db.DatabaseMigrationError('たばこ正面配置のDB構造が不完全です：' + table)
    for name in ('initialize_tobacco_front', 'tobacco_front_machine_guard',
                 'tobacco_front_product_insert', 'tobacco_front_product_update'):
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?", (name,)).fetchone():
            raise db.DatabaseMigrationError('たばこ正面配置の制約がありません：' + name)
    machines = {r[0] for r in connection.execute("SELECT id FROM vending_machines WHERE machine_type='tobacco'")}
    if machines != {r[0] for r in connection.execute('SELECT machine_id FROM tobacco_front_layouts')}:
        raise db.DatabaseMigrationError('たばこ正面配置の対象自販機が一致しません。')
    for mid in machines:
        if set(POSITIONS) != {tuple(r) for r in connection.execute(
                'SELECT row_number,column_number FROM tobacco_front_slots WHERE machine_id=?', (mid,))}:
            raise db.DatabaseMigrationError('たばこ正面配置の58枠が一致しません。')


def read(connection, mid):
    return tobacco_layouts.read(connection, mid, 'tobacco_front_layouts', 'tobacco_front_slots',
                               ('row_number', 'column_number'), '正面配置')


def save(connection, mid, data):
    return tobacco_layouts.save(connection, mid, data, 'tobacco_front_layouts', 'tobacco_front_slots',
                               ('row_number', 'column_number'), POSITIONS, '正面配置')
