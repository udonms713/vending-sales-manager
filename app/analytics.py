"""Exact, snapshot-only sales reporting. Currency never uses floating point."""
from calendar import monthrange
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from zoneinfo import ZoneInfo
import json

from . import db
from .analytics_storage import UPPER_LABELS, legacy_upper
from . import monthly_average
from .timestamps import SALES_DATE_LABELS

with (Path(__file__).parent/"timezones/Asia_Tokyo.tzif").open("rb") as _tzfile:
    TOKYO = ZoneInfo.from_file(_tzfile, key="Asia/Tokyo")

def tokyo_date(value):
    parsed=datetime.fromisoformat(value.replace("Z","+00:00")) if isinstance(value,str) else value
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{SALES_DATE_LABELS['generic']}にタイムゾーンがありません。推測による日付補完は行いません。")
    return parsed.astimezone(TOKYO).date()

def decimal_text(value, places=6):
    value=Fraction(value);scale=10**places
    n=abs(value.numerator)*scale;q,r=divmod(n,value.denominator)
    if r*2>=value.denominator:q+=1
    whole,fraction=divmod(q,scale)
    text=str(whole)+(("." + str(fraction).zfill(places)).rstrip("0") if fraction else "")
    return ("-" if value<0 and q else "")+text

def values(amount=0,quantity=0):
    quantity=Fraction(quantity)
    return {"amount":str(amount),"quantity":decimal_text(quantity),
            "quantity_exact":{"numerator":str(quantity.numerator),"denominator":str(quantity.denominator)}}

def daily_slice(amount,quantity,previous_day,current_day,start,end,*,unit_price):
    """Slice the fixed, earliest-date-first integer bottle allocation."""
    if any(type(value) is not int or value<0 for value in (amount,quantity,unit_price)):
        raise ValueError("保存明細の販売本数・単価・売上金額は非負の整数である必要があります。")
    if amount!=quantity*unit_price:
        raise ValueError(f"保存金額{amount}円と販売本数{quantity}本×保存単価{unit_price}円が一致しません。保存値を変更せず、推計を中止しました。")
    n=(current_day-previous_day).days
    if n<=0:return 0,0
    first=previous_day.toordinal()+1;last=current_day.toordinal()
    left=max(first,start.toordinal());right=min(last,end.toordinal())
    if left>right:return 0,0
    count=right-left+1;offset=left-first
    quotient,remainder=divmod(quantity,n)
    extra=max(0,min(right-first+1,remainder)-offset)
    allocated=quotient*count+extra
    return allocated*unit_price,allocated

def item_slice(row,start,end):
    """One entry point for summary, groups, and source details."""
    h=row["header"]
    try:
        return daily_slice(row["sales_amount"],row["sold_quantity"],h["previous_day"],h["current_day"],start,end,
                           unit_price=row["unit_price"])
    except ValueError as exc:
        raise ValueError(f"売上明細ID {row['id']}：{exc}") from exc

def _load(connection,temperature,upper_category,detail_category,product_id,machine_id=None):
    headers={}
    for row in connection.execute("SELECT * FROM sales_confirmations WHERE canceled_at IS NULL"+(" AND vending_machine_id=?" if machine_id is not None else "")+" ORDER BY checked_at,id",(machine_id,) if machine_id is not None else ()):
        header=dict(row);header["previous_day"]=tokyo_date(row["previous_checked_at"]);header["current_day"]=tokyo_date(row["checked_at"])
        header["days"]=(header["current_day"]-header["previous_day"]).days
        headers[header["id"]]=header
    aliases={}
    for row in connection.execute("SELECT old_product_id,product_id FROM product_id_aliases WHERE product_id IS NOT NULL"):
        aliases.setdefault(row[1],set()).add(row[0])
    from . import tobacco
    extra_headers,extra_rows=tobacco.analysis_rows(connection,machine_id)
    for key,header in extra_headers.items():
        header['previous_day']=tokyo_date(header['previous_checked_at']);header['current_day']=tokyo_date(header['checked_at']);header['days']=(header['current_day']-header['previous_day']).days;headers[key]=header
    rows=[];all_item_headers=set();scoped_headers=set()
    saved_items=connection.execute("""SELECT i.*,a.upper_category AS analysis_upper
        FROM sales_confirmation_items i JOIN sales_confirmations h ON h.id=i.sales_confirmation_id LEFT JOIN analysis_item_snapshots a ON a.item_id=i.id WHERE h.canceled_at IS NULL AND (? IS NULL OR h.vending_machine_id=?) AND NOT EXISTS (SELECT 1 FROM sales_confirmation_item_removals x WHERE x.item_id=i.id) ORDER BY i.id""",(machine_id,machine_id)).fetchall()
    for row in list(saved_items)+extra_rows:
        item=dict(row);cid=item["sales_confirmation_id"]
        if cid not in headers:continue
        all_item_headers.add(cid)
        item["upper"]=item["analysis_upper"] or legacy_upper(item["category"])
        if upper_category!="all" and item["upper"]!=upper_category:continue
        if detail_category is not None and item["category"]!=detail_category:continue
        if product_id is not None and item["product_id"]!=product_id:continue
        scoped_headers.add(cid)
        if temperature!="all" and item["temperature"]!=temperature:continue
        item["header"]=headers[cid];item["source_product_ids"]=aliases.get(item["product_id"],set())|{item["product_id"]};rows.append(item)
    relevant={r["sales_confirmation_id"] for r in rows}
    if product_id is not None:relevant|=scoped_headers
    if temperature=="all" and upper_category=="all" and detail_category is None and product_id is None:
        relevant|=set(headers)-all_item_headers
    return {cid:h for cid,h in headers.items() if cid in relevant},rows

def _sum(rows,start,end):
    amount=0;quantity=0
    for row in rows:
        a,q=item_slice(row,start,end)
        amount+=a;quantity+=q
    return amount,quantity


def unit_values(rows,start,end):
    result=values(*_sum(rows,start,end))
    present=[r for r in rows if r['header']['days']>0 and r['header']['current_day']>=start and r['header']['previous_day']<end]
    if any(r.get('quantity_unit')=='box' for r in present):
        result['quantities']={unit:str(sum(item_slice(r,start,end)[1] for r in rows if r.get('quantity_unit','bottle')==unit)) for unit in ('bottle','box')}
        result['quantity_unit']='mixed' if any(r.get('quantity_unit','bottle')=='bottle' for r in present) else 'box'
    return result


def _offered(row):
    """Evidence belongs to this saved product/temperature, never today's layout."""
    if row.get("quantity_unit")=="box":return True
    if row["sold_quantity"]>0:
        return True
    try:
        layout=json.loads(row["header"]["layout_snapshot"])
        if any(t.get('product_id') in row.get('source_product_ids',{row['product_id']}) and t.get('temperature')==row['temperature'] for t in layout.get('confirmed_sales_targets',[])):return True
        if layout.get('source')=='historical_manual' and layout.get('placement_known') is False:
            return any(t.get('product_id') in row.get('source_product_ids',{row['product_id']}) and t.get('temperature')==row['temperature'] for t in layout.get('sales_targets',[]))
        numbers=json.loads(row["cl_numbers"])
        if not isinstance(numbers,list) or not numbers or any(type(n) is not int or not 1<=n<=25 for n in numbers):
            return False
        layout=json.loads(row["header"]["layout_snapshot"])
        slots=layout["internal_slots"]
        return any(slot.get("cl_number") in numbers and isinstance(slot.get("product"),dict)
                   and slot["product"].get("product_id") in row.get("source_product_ids",{row["product_id"]})
                   and slot["product"].get("temperature")==row["temperature"] for slot in slots)
    except (ValueError,TypeError,KeyError,AttributeError):
        # Missing/invalid historical placement is not evidence of a zero seller.
        return False

def _periods(start,end,granularity):
    cursor=start;count=0
    while cursor<=end:
        if granularity=="month":
            full_start=date(cursor.year,cursor.month,1);full_end=date(cursor.year,cursor.month,monthrange(cursor.year,cursor.month)[1])
            label=full_start.strftime("%Y-%m")
        elif granularity=="year":
            full_start=date(cursor.year,1,1);full_end=date(cursor.year,12,31)
            label=str(cursor.year)
        else:
            full_start=date.fromordinal(max(1,cursor.toordinal()-(cursor.weekday()+1)%7))
            full_end=date.fromordinal(min(date.max.toordinal(),full_start.toordinal()+6))
            label=full_start.isoformat()+"～"+full_end.isoformat()
        left=max(start,full_start);right=min(end,full_end)
        yield label,left,right,full_start,full_end
        count+=1
        if count>6000:raise ValueError("表示区間が多すぎます。期間を短くするか、月別・年別を選んでください。")
        if right==date.max:break
        cursor=right+timedelta(days=1)


def _period_state(rows,headers,start,end):
    """Availability is evidence in saved sales/layouts, not the current CL setting."""
    overlapping=lambda h:h["days"]>0 and h["current_day"]>=start and h["previous_day"]<end
    if any(overlapping(row["header"]) and _offered(row) for row in rows):return "recorded"
    return "not_offered" if any(overlapping(h) for h in headers.values()) else "none"


def _temperature_timeline(rows,headers,timeline,temperature):
    series=[]
    temperatures=[temperature] if temperature!="all" else [t for t in ("HOT","ICE",None) if any(row["temperature"]==t for row in rows)]
    for temp in temperatures:
        matching=[row for row in rows if row["temperature"]==temp];points=[]
        for period in timeline:
            start,end=date.fromisoformat(period["start"]),date.fromisoformat(period["end"])
            status=_period_state(matching,headers,start,end)
            points.append({**period,"temperature":temp,"record_state":status,
                           **(unit_values(matching,start,end) if status=="recorded" else
                              {"amount":None,"quantity":None,"quantity_exact":None})})
        series.append({"temperature":temp,"label":temp or ("たばこ（箱）" if matching and all(r.get("quantity_unit")=="box" for r in matching) else "温度未設定"),"points":points})
    return series

def statistics(start=None,end=None,granularity="week",temperature="all",upper_category="all",
               detail_category=None,product_id=None,product_mode="combined",metric="quantity",connection=None,ranking_order="desc",machine_id=None):
    if connection is None:
        conn=db.get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            return statistics(start,end,granularity,temperature,upper_category,detail_category,product_id,product_mode,metric,conn,ranking_order,machine_id)
        finally:conn.close()
    selected_machine=None
    if machine_id is not None:
        from . import analysis_scope
        selected_machine=analysis_scope.machine(connection,machine_id)
        if selected_machine['machine_type']=='tobacco':temperature='all';product_mode='combined'
    if granularity not in ("week","month","year") or temperature not in ("all","HOT","ICE") or upper_category not in ("all",*UPPER_LABELS):
        raise ValueError("集計条件が不正です。")
    if product_mode not in ("separate","combined") or metric not in ("amount","quantity"):raise ValueError("表示条件が不正です。")
    if temperature!="all":product_mode="combined"
    if ranking_order not in ("desc","asc"):raise ValueError("並び順が不正です。")
    headers,rows=_load(connection,temperature,upper_category,detail_category,product_id,machine_id)
    today=datetime.now(TOKYO).date()
    start=start or min((date.fromordinal(min(date.max.toordinal(),h["previous_day"].toordinal()+1)) if h["days"]>0 else h["current_day"] for h in headers.values()),default=today-timedelta(days=89))
    end=end or max((h["current_day"] for h in headers.values()),default=today)
    if start>end:raise ValueError("開始日は終了日以前にしてください。")
    basis="estimate"
    selected_ids={cid for cid,h in headers.items() if h["days"]>0 and h["current_day"]>=start and h["previous_day"]<end}
    active=[r for r in rows if r["sales_confirmation_id"] in selected_ids]
    selected=_sum(rows,start,end)
    selected_metric=selected[0] if metric=="amount" else selected[1]
    def pack_group(groups,ascending=False):
        result=[]
        for key,data in groups.items():
            result.append({"id":str(key),"label":data["label"],**values(data["amount"],data["quantity"])})
        for item in result:
            data=groups[next(k for k in groups if str(k)==item['id'])]
            if 'box' in data.get('units',{}):item.update(quantities={u:str(data['units'].get(u,0)) for u in ('bottle','box')},quantity_unit='box' if 'bottle' not in data['units'] else 'mixed')
        result.sort(key=lambda r:((1 if ascending else -1)*(int(r["amount"]) if metric=="amount" else Fraction(int(r["quantity_exact"]["numerator"]),int(r["quantity_exact"]["denominator"]))),r["id"]))
        for rank,item in enumerate(result,1):
            q=Fraction(int(item["quantity_exact"]["numerator"]),int(item["quantity_exact"]["denominator"]))
            current=int(item["amount"]) if metric=="amount" else q
            denominator=selected_metric
            if metric=='quantity' and any(r.get('quantity_unit')=='box' for r in rows):
                unit=item.get('quantity_unit','bottle');denominator=sum(item_slice(r,start,end)[1] for r in rows if r.get('quantity_unit','bottle')==unit)
            item["rank"]=rank;item["share_percentage"]=decimal_text(Fraction(current,denominator)*100,2) if denominator else None
        return result
    categories={};details={};products={};ranking={};temperatures={};recorded_months=set();selected_units={}
    def add(target,key,label,a,q,unit):
        if key not in target:target[key]={"label":label,"amount":0,"quantity":Fraction(0)}
        target[key]["amount"]+=a;target[key]["quantity"]+=q
        units=target[key].setdefault("units",{});units[unit]=units.get(unit,0)+q
    for row in active:
        a,q=item_slice(row,start,end)
        unit=row.get('quantity_unit','bottle');selected_units[unit]=selected_units.get(unit,0)+q
        add(categories,row["upper"],UPPER_LABELS[row["upper"]],a,q,row.get("quantity_unit","bottle"))
        add(details,row["category"],row["category"] or "未分類",a,q,row.get("quantity_unit","bottle"))
        temp=row["temperature"] or "未設定";add(temperatures,temp,temp,a,q,row.get("quantity_unit","bottle"))
        key=["product",row["product_id"]];label=row["product_name"]+" / "+row["capacity"]+" [ID:"+str(row["product_id"])+"]"
        if product_mode=="separate":key.append(temp);label+=" / "+temp
        key=json.dumps(key,ensure_ascii=False)
        add(products,key,label,a,q,row.get("quantity_unit","bottle"))
        if _offered(row):
            add(ranking,key,label,a,q,row.get("quantity_unit","bottle"))
            header=row['header']
            recorded_months.update(monthly_average.month_numbers(
                max(start,header['previous_day']+timedelta(days=1)),min(end,header['current_day'])))
    confirmations=[]
    for cid,h in headers.items():
        if cid not in selected_ids:continue
        confirmations.append({"id":cid,"previous_checked_at":h["previous_checked_at"],"checked_at":h["checked_at"],"days":h["days"]})
    confirmations.sort(key=lambda r:(r["checked_at"],r["id"]))
    timeline=[]
    if selected_ids:
        for label,left,right,full_start,full_end in _periods(start,end,granularity):
            timeline.append({"label":label,"start":left.isoformat(),"end":right.isoformat(),"basis":"estimate",**unit_values(rows,left,right),
                             "partial":left!=full_start or right!=full_end})
    product_scope=product_id is not None
    if product_scope:
        for period in timeline:
            period["record_state"]=_period_state(rows,headers,date.fromisoformat(period["start"]),date.fromisoformat(period["end"]))
    timeline_series=(_temperature_timeline(rows,headers,timeline,temperature)
                     if product_scope and (temperature!="all" or product_mode=="separate") else [])
    warnings=[]
    zero_ids=[cid for cid,h in headers.items() if h["days"]<=0]
    for cid in zero_ids:
        h=headers[cid]
        if start<=h["current_day"]<=end:
            affected=[r for r in rows if r["sales_confirmation_id"]==cid]
            warnings.append({"confirmation_id":cid,"message":"同じ日本日付の確認です。実績を保持し、日付按分から除外しました。",
                             **values(sum(r["sales_amount"] for r in affected),sum(r["sold_quantity"] for r in affected))})
    unit_series=[]
    if metric=='quantity' and any(r.get('quantity_unit')=='box' for r in active) and any(r.get('quantity_unit','bottle')=='bottle' for r in active):
        for unit,label in [('bottle','飲料（本）'),('box','たばこ（箱）')]:
            matching=[r for r in rows if r.get('quantity_unit','bottle')==unit];points=[]
            for period in timeline:
                left,right=date.fromisoformat(period['start']),date.fromisoformat(period['end']);status=_period_state(matching,headers,left,right)
                points.append({**period,**unit_values(matching,left,right),'quantity_unit':unit,'record_state':status})
            unit_series.append({'label':label,'quantity_unit':unit,'temperature':None,'points':points})
    for warning in warnings:
        affected=[r for r in rows if r['sales_confirmation_id']==warning['confirmation_id']]
        if any(r.get('quantity_unit')=='box' for r in affected):warning.update(quantity_unit='box',quantities={'bottle':'0','box':warning['quantity']})
    result={"basis":basis,"timezone":"Asia/Tokyo","start":start.isoformat(),"end":end.isoformat(),"granularity":granularity,
        "metric":metric,"temperature":temperature,"product_mode":product_mode,"has_data":bool(selected_ids),
        "ranking_order":ranking_order,"summary":{"selected":unit_values(rows,start,end)},
        "timeline":timeline,"timeline_series":timeline_series,"categories":pack_group(categories),"detail_categories":pack_group(details),
        "products":pack_group(products),"ranking":pack_group(ranking,ascending=ranking_order=="asc"),"temperatures":pack_group(temperatures),
        "confirmations":confirmations,"warnings":warnings,"legacy_item_count":sum(r["analysis_upper"] is None for r in active),
        "notes":["全自販機の保存済み明細を集計します。前回日を除き今回日を含む日付按分の推計です。",
                 "推計は明細ごとの整数本数を早い日付から配分し、保存単価を掛けて集計します。quantity_exactは互換用の分母1です。",
                 "ランキングの0本候補は、その商品・温度が販売対象だったと保存記録から確認できる明細に限ります。"]}

    if product_id is not None:
        p=connection.execute('SELECT quantity_unit FROM products WHERE id=?',(product_id,)).fetchone()
        box_scope=p and p[0]=='box'
    else:box_scope=upper_category=='tobacco' or detail_category=='たばこ'
    if box_scope and 'quantities' not in result['summary']['selected']:result['summary']['selected'].update(quantity_unit='box',quantities={'bottle':'0','box':result['summary']['selected']['quantity']})
    if any(r.get('quantity_unit')=='box' for r in rows):result['notes'][1]='推計は飲料を本、たばこを箱の整数で早い日付から配分し、保存単価を掛けます。数量は単位別、金額は円で合算します。'
    if unit_series:result['unit_series']=unit_series
    if selected_machine is not None:
        result.update(machine_id=machine_id,machine=selected_machine)
        result['notes'][0]='選択した自販機の保存済み明細を集計します。前回日を除き今回日を含む日付按分の推計です。'
        if selected_machine['machine_type']=='tobacco':
            analysis_scope.box_values(result);result['temperatures']=[];result['timeline_series']=[]
    result['monthly_average']=monthly_average.values(*selected,start,end,recorded_months,
        quantities={unit:selected_units.get(unit,0) for unit in ('bottle','box')} if 'quantities' in result['summary']['selected'] else None)
    return result
