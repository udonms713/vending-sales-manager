"""Shared, versioned position assignments; never writes stock or sales."""
from . import tobacco


def read(connection, mid, header, table, coordinates, label, fields=()):
    tobacco.machine(connection, mid)
    version = connection.execute(f'SELECT version FROM {header} WHERE machine_id=?', (mid,)).fetchone()
    if version is None:
        raise tobacco.StockError(label + 'の初期化が完了していません。')
    slots = []
    for r in connection.execute(f'''SELECT s.*,p.name,p.sale_price,p.image_path,p.is_active
            FROM {table} s LEFT JOIN products p ON p.id=s.product_id
            WHERE s.machine_id=? ORDER BY {','.join('s.'+c for c in coordinates)}''', (mid,)):
        product = None if r['product_id'] is None else {
            'id': r['product_id'], 'name': r['name'], 'sale_price': r['sale_price'],
            'image_path': r['image_path'], 'is_active': bool(r['is_active'])}
        slots.append({**{key: r[key] for key in (*coordinates,*fields)}, 'product_id': r['product_id'], 'product': product})
    return {'machine_id': mid, 'version': version['version'], 'slots': slots}


def validate_save(connection, mid, data, header, table, coordinates, positions, label, fields=()):
    if not connection.in_transaction:
        connection.execute('BEGIN IMMEDIATE')
    current = read(connection, mid, header, table, coordinates, label, fields)
    if data.version != current['version']:
        raise tobacco.StockError('別の操作で' + label + 'が更新されました。入力を保持しています。再読み込みして確認してください。', conflict=True)
    keys = [tuple(getattr(slot, key) for key in coordinates) for slot in data.slots]
    if len(keys) != len(positions) or set(keys) != set(positions):
        raise tobacco.StockError(f'{label}の商品枠{len(positions)}か所を重複なく指定してください。機器スペースや余白には配置できません。')
    products = {s.product_id for s in data.slots if s.product_id is not None}
    known = {r[0] for r in connection.execute("SELECT id FROM products WHERE quantity_unit='box'")}
    if not products <= known:
        raise tobacco.StockError('商品マスタに登録済みのたばこ銘柄を選択してください。')
    values = {key: slot.product_id for key, slot in zip(keys, data.slots)}
    return current, values


def save(connection, mid, data, header, table, coordinates, positions, label):
    current,values=validate_save(connection,mid,data,header,table,coordinates,positions,label)
    if values == {tuple(slot[key] for key in coordinates): slot['product_id'] for slot in current['slots']}:
        return current
    connection.executemany(f'UPDATE {table} SET product_id=? WHERE machine_id=? AND ' +
                           ' AND '.join(key+'=?' for key in coordinates),
                           [(values[key], mid, *key) for key in positions])
    connection.execute(f'UPDATE {header} SET version=version+1 WHERE machine_id=?', (mid,))
    return read(connection, mid, header, table, coordinates, label)
