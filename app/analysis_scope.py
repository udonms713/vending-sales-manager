"""Read-only machine identity and candidate scope shared by analytics endpoints."""
from datetime import timedelta


def machine(connection,machine_id):
    row=connection.execute('SELECT id,name,machine_type FROM vending_machines WHERE id=?',(machine_id,)).fetchone()
    if row is None:raise ValueError('対象の自販機が見つかりません。上段の自販機を選び直してください。')
    return dict(row)


def options(connection,machine_id):
    from . import analytics,analytics_storage
    selected=machine(connection,machine_id)
    headers,rows=analytics._load(connection,'all','all',None,None,machine_id=machine_id)
    ids={r['product_id'] for r in rows}
    if selected['machine_type']=='tobacco':
        ids.update(r[0] for r in connection.execute('SELECT product_id FROM tobacco_brands WHERE machine_id=?',(machine_id,)))
        ids.update(current_products(connection,machine_id,selected))
    else:
        ids.update(r[0] for r in connection.execute('SELECT product_id FROM internal_slots WHERE vending_machine_id=? AND product_id IS NOT NULL',(machine_id,)))
    result=analytics_storage.metadata(connection)
    result['products']=[p for p in result['products'] if p['id'] in ids]
    current=current_products(connection,machine_id,selected)
    by_id={p['id']:p for p in result['products']}
    result['comparison_products']=[by_id[pid] for pid in current if pid in by_id]
    if selected['machine_type']=='tobacco':
        for p in result['products']:p.update(category='たばこ',upper_category='tobacco',temperature=None)
    result['categories']=sorted({p['category'] for p in result['products']}|{r['category'] for r in rows})
    result['detail_categories']=sorted({r['category'] for r in rows})
    periods=[(h['previous_day'],h['current_day']) for h in headers.values()]
    result.update(machine=selected,machine_id=machine_id,
        min_date=min((a+timedelta(days=1) if b>a else b for a,b in periods),default=None),
        max_date=max((b for a,b in periods),default=None),data_notice='',
        snapshot_policy='過去の明細は保存時の商品情報・温度・単価を使用します。')
    return result


def current_products(connection,machine_id,selected=None):
    selected=selected or machine(connection,machine_id)
    if selected['machine_type']=='tobacco':
        from . import tobacco_stock_config
        return [b['product_id'] for b in tobacco_stock_config.effective(connection,machine_id) if b['is_active']]
    else:
        rows=connection.execute('SELECT product_id FROM internal_slots WHERE vending_machine_id=? AND product_id IS NOT NULL ORDER BY cl_number',(machine_id,))
    return list(dict.fromkeys(r[0] for r in rows))


def box_values(value):
    """Every value, including missing/zero periods, keeps its machine's unit."""
    if isinstance(value,dict):
        if {'amount','quantity','quantity_exact'}<=value.keys():value.update(quantity_unit='box',quantities={'bottle':'0','box':value['quantity']})
        for child in list(value.values()):box_values(child)
    elif isinstance(value,list):
        for child in value:box_values(child)
