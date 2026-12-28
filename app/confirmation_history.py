"""Transactional v5 history storage; old facts and identifiers survive migration."""
import json,re
from . import db

REVISION_SQL='''CREATE TABLE sales_confirmation_revisions (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 sales_confirmation_id INTEGER NOT NULL REFERENCES sales_confirmations(id) ON DELETE RESTRICT,
 version INTEGER NOT NULL CHECK(version>=1),
 action TEXT NOT NULL CHECK(action IN ('edit','cancel')),
 changed_at TEXT NOT NULL,
 snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)),
 UNIQUE(sales_confirmation_id,version))'''
REMOVAL_SQL='''CREATE TABLE sales_confirmation_item_removals (
 item_id INTEGER PRIMARY KEY REFERENCES sales_confirmation_items(id) ON DELETE RESTRICT,
 removed_at TEXT NOT NULL)'''


def migrate(connection):
    """Called in initialize_database's write transaction before user_version=5."""
    # Preserve dependent rows before rebuilding the parent. Unknown child triggers
    # could change business data during restoration, so never guess their effects.
    for table in ('sales_confirmation_items','analysis_item_snapshots'):
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name=?",(table,)).fetchone():
            raise db.DatabaseMigrationError('売上明細に独自トリガーがあるため、自動移行を中止しました。')
    items=[dict(r) for r in connection.execute('SELECT * FROM sales_confirmation_items ORDER BY id')]
    analysis=[dict(r) for r in connection.execute('SELECT * FROM analysis_item_snapshots ORDER BY item_id')]
    headers=[dict(r) for r in connection.execute('SELECT * FROM sales_confirmations ORDER BY id')]
    source=connection.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='sales_confirmations'").fetchone()[0]
    sql,count=re.subn(r',\s*UNIQUE\s*\(\s*vending_machine_id\s*,\s*checked_at\s*\)','',source,flags=re.I)
    if count!=1:raise db.DatabaseMigrationError('売上期間の旧一意制約を安全に移行できません。')
    sql=re.sub(r'CREATE TABLE\s+(?:IF NOT EXISTS\s+)?(?:"sales_confirmations"|sales_confirmations)', 'CREATE TABLE __history_sales_confirmations',sql,count=1,flags=re.I)
    sql,changed=re.subn(r',\s*CHECK\s*\(previous_checked_at\s*<\s*checked_at\)',
                        ', version INTEGER NOT NULL DEFAULT 1 CHECK(version>=1), canceled_at TEXT, last_changed_at TEXT, CHECK (previous_checked_at < checked_at)',sql,count=1,flags=re.I)
    if changed!=1:raise db.DatabaseMigrationError('売上期間の検査制約を安全に移行できません。')
    extra=[r[0] for r in connection.execute("SELECT sql FROM sqlite_master WHERE tbl_name='sales_confirmations' AND type IN ('index','trigger') AND sql IS NOT NULL")]
    sequences=[tuple(r) for r in connection.execute("SELECT name,seq FROM sqlite_sequence WHERE name IN ('sales_confirmations','sales_confirmation_items')")]
    connection.execute('DELETE FROM analysis_item_snapshots')
    connection.execute('DELETE FROM sales_confirmation_items')
    connection.execute(sql)
    def insert(table,rows):
        for r in rows:connection.execute('INSERT INTO "'+table+'" ('+','.join('"'+k+'"' for k in r)+') VALUES ('+','.join('?' for _ in r)+')',tuple(r.values()))
    insert('__history_sales_confirmations',headers)
    connection.execute('DROP TABLE sales_confirmations')
    connection.execute('ALTER TABLE __history_sales_confirmations RENAME TO sales_confirmations')
    insert('sales_confirmation_items',items);insert('analysis_item_snapshots',analysis)
    for statement in extra:connection.execute(statement)
    for name,seq in sequences:
        connection.execute('DELETE FROM sqlite_sequence WHERE name=?',(name,));connection.execute('INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)',(name,seq))
    connection.execute('CREATE UNIQUE INDEX active_confirmation_end ON sales_confirmations(vending_machine_id,checked_at) WHERE canceled_at IS NULL')
    connection.execute(REVISION_SQL);connection.execute(REMOVAL_SQL)
    now=[dict(r) for r in connection.execute('SELECT * FROM sales_confirmations ORDER BY id')]
    if (now!=[{**r,'version':1,'canceled_at':None,'last_changed_at':None} for r in headers]
        or [dict(r) for r in connection.execute('SELECT * FROM sales_confirmation_items ORDER BY id')]!=items
        or [dict(r) for r in connection.execute('SELECT * FROM analysis_item_snapshots ORDER BY item_id')]!=analysis):
        raise db.DatabaseMigrationError('移行前後の売上データが一致しないため、移行を取り消しました。')


def validate(connection):
    for table,columns in {'sales_confirmations':{'version','canceled_at','last_changed_at'},
                          'sales_confirmation_revisions':{'id','sales_confirmation_id','version','action','changed_at','snapshot_json'},
                          'sales_confirmation_item_removals':{'item_id','removed_at'}}.items():
        actual={r[1] for r in connection.execute('PRAGMA table_info("'+table+'")')}
        if not columns<=actual:raise db.DatabaseMigrationError('訂正・取消用のDB構造が不完全です：'+table)
    index=connection.execute("SELECT sql FROM sqlite_master WHERE name='active_confirmation_end' AND type='index'").fetchone()
    if index is None or 'WHERE canceled_at IS NULL' not in index[0]:raise db.DatabaseMigrationError('有効な売上期間の一意制約が不完全です。')


def current_items(connection,confirmation_id):
    return [dict(r) for r in connection.execute('''SELECT i.* FROM sales_confirmation_items i
      WHERE i.sales_confirmation_id=? AND NOT EXISTS
      (SELECT 1 FROM sales_confirmation_item_removals x WHERE x.item_id=i.id) ORDER BY i.id''',(confirmation_id,))]


def archive(connection,header,items,action,changed_at):
    analysis=[dict(r) for r in connection.execute('SELECT a.* FROM analysis_item_snapshots a JOIN sales_confirmation_items i ON i.id=a.item_id WHERE i.sales_confirmation_id=? AND NOT EXISTS (SELECT 1 FROM sales_confirmation_item_removals x WHERE x.item_id=i.id) ORDER BY a.item_id',(header['id'],))]
    snapshot={'header':dict(header),'items':items,'analysis':analysis}
    connection.execute('INSERT INTO sales_confirmation_revisions(sales_confirmation_id,version,action,changed_at,snapshot_json) VALUES(?,?,?,?,?)',
                       (header['id'],header['version'],action,changed_at,json.dumps(snapshot,ensure_ascii=False)))


def revisions(connection,confirmation_id):
    return [{'version':r['version'],'action':r['action'],'changed_at':r['changed_at'],'snapshot':json.loads(r['snapshot_json'])}
            for r in connection.execute('SELECT * FROM sales_confirmation_revisions WHERE sales_confirmation_id=? ORDER BY version DESC',(confirmation_id,))]
