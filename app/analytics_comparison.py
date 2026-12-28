"""Align existing single-product reports on one readonly database snapshot."""
from datetime import date
from . import analytics,analysis_scope,monthly_average


def comparison(connection,machine_id,start=None,end=None,granularity='week',temperature='all',metric='quantity',product_ids=None):
    machine=analysis_scope.machine(connection,machine_id)
    available=analysis_scope.current_products(connection,machine_id,machine)
    selected=available if product_ids is None else list(dict.fromkeys(product_ids))
    if any(pid<=0 or pid not in available for pid in selected):raise ValueError('選択中の自販機に現在配置されている商品を選んでください。')
    # The canonical engine validates conditions and supplies the existing default period.
    base=analytics.statistics(start,end,granularity,temperature,product_mode='combined',metric=metric,connection=connection,machine_id=machine_id)
    start,end=date.fromisoformat(base['start']),date.fromisoformat(base['end'])
    periods=[{'label':label,'start':left.isoformat(),'end':right.isoformat(),'partial':left!=full_start or right!=full_end,'basis':'estimate'} for label,left,right,full_start,full_end in analytics._periods(start,end,granularity)]
    series=[];warnings=[];amount=quantity=0;recorded_months=set()
    for pid in selected:
        report=analytics.statistics(start,end,granularity,temperature,product_id=pid,product_mode='combined',metric=metric,connection=connection,machine_id=machine_id)
        product=connection.execute('SELECT name,capacity FROM products WHERE id=?',(pid,)).fetchone()
        label=product['name']+(' / '+product['capacity'] if product['capacity'] else '')
        saved={p['label']:p for p in report['timeline']};points=[]
        for period in periods:
            point=saved.get(period['label']);status=point['record_state'] if point else 'none'
            points.append({**period,**(point if status=='recorded' else {'amount':None,'quantity':None,'quantity_exact':None,'record_state':status}), 'quantity_unit':'box' if machine['machine_type']=='tobacco' else 'bottle'})
        series.append({'product_id':pid,'label':label,'points':points})
        amount+=int(report['summary']['selected']['amount']);quantity+=int(report['summary']['selected']['quantity'])
        recorded_months.update(report['monthly_average']['record_months'])
        warnings.extend({**warning,'product_id':pid,'product_label':label} for warning in report['warnings'])
    totals={**analytics.values(amount,quantity),'quantity_unit':'box' if machine['machine_type']=='tobacco' else 'bottle'}
    timeline=[]
    for i,period in enumerate(periods):
        matching=[s['points'][i] for s in series if s['points'][i]['record_state']=='recorded']
        timeline.append({**period,**analytics.values(sum(int(p['amount']) for p in matching),sum(int(p['quantity']) for p in matching)),'record_state':'recorded' if matching else 'none'})
    return {'comparison':True,'machine_id':machine_id,'machine':machine,'start':start.isoformat(),'end':end.isoformat(),'granularity':granularity,'temperature':base['temperature'],'metric':metric,'basis':'estimate','product_mode':'combined','has_data':any(p['record_state']=='recorded' for s in series for p in s['points']),'summary':{'selected':totals},'timeline':timeline,'comparison_series':series,'warnings':warnings,'legacy_item_count':0,'monthly_average':monthly_average.values(amount,quantity,start,end,recorded_months)}
