"""Current machine placement and immutable confirmation-period sales."""
from datetime import datetime, timezone
import json
import sqlite3
from typing import Optional

from .db import connection_scope
from .analytics_storage import capture as capture_analysis_snapshot
from . import catalogue, confirmation_history as history
from .analytics import TOKYO
from .timestamps import utc_text, SALES_DATE_LABELS
from .schemas import (
    DisplaySlotRead, DisplaySlotUpdate, InternalSlotRead, InternalSlotUpdate,
    SalesConfirmationCreate, SalesConfirmationDetail, SalesConfirmationItemRead,
    SalesConfirmationRead,
)
from .services import (
    calculate_sales_amount, get_product, get_vending_machine, list_products,
)


class ConfirmationNotFoundError(ValueError):
    pass


class ConfirmationConflictError(ValueError):
    pass


class SlotConflictError(ValueError):
    pass


def list_vending_machines(connection=None):
    if connection is None:
        with connection_scope() as scoped:
            return list_vending_machines(scoped)
    return [
        get_vending_machine(int(row["id"]), connection)
        for row in connection.execute("SELECT id FROM vending_machines ORDER BY id")
    ]


def list_internal_slots(machine_id: int, connection=None) -> list[InternalSlotRead]:
    if connection is None:
        with connection_scope() as scoped:
            return list_internal_slots(machine_id, scoped)
    get_vending_machine(machine_id, connection)
    products = {product.id: product for product in list_products(connection)}
    return [
        InternalSlotRead(
            vending_machine_id=machine_id, cl_number=row["cl_number"],
            product=(products[row["product_id"]].model_copy(update={"temperature":row["temperature"]}) if row["product_id"] in products else None),
            temperature=row["temperature"],
        )
        for row in connection.execute(
            "SELECT cl_number, product_id, temperature FROM internal_slots "
            "WHERE vending_machine_id=? ORDER BY cl_number", (machine_id,)
        )
    ]


def update_internal_slot(machine_id: int, cl_number: int, update: InternalSlotUpdate,
                         connection=None) -> InternalSlotRead:
    if connection is None:
        with connection_scope() as scoped:
            return update_internal_slot(machine_id, cl_number, update, scoped)
    if not connection.in_transaction:connection.execute("BEGIN IMMEDIATE")
    if get_vending_machine(machine_id, connection).machine_type!='beverage':raise ValueError('たばこ機は銘柄・実在庫で管理します。')
    if not 1 <= cl_number <= 25:
        raise ValueError("CL番号は1〜25で指定してください。")
    if update.product_id is not None:
        if get_product(update.product_id, connection).quantity_unit!='bottle':raise ValueError('たばこ銘柄は飲料CLに配置できません。')
    old=connection.execute("SELECT product_id,temperature FROM internal_slots WHERE vending_machine_id=? AND cl_number=?",(machine_id,cl_number)).fetchone()
    if old is None:raise ValueError("CLスロットが初期化されていません。")
    if update.expected is not None and tuple(old)!=(update.expected.product_id,update.expected.temperature):
        raise SlotConflictError("このCLは別の画面で変更されています。入力内容を確認し、再読み込みしてください。")
    temp=update.temperature if "temperature" in update.model_fields_set else old["temperature"]
    if update.product_id is not None and temp is None:
        raise ValueError("商品を配置するCLの温度（HOT／ICE）を指定してください。")
    cursor = connection.execute(
        "UPDATE internal_slots SET product_id=?,temperature=? WHERE vending_machine_id=? AND cl_number=?",
        (update.product_id,temp, machine_id, cl_number),
    )
    if cursor.rowcount != 1:
        raise ValueError("CLスロットが初期化されていません。")
    return next(slot for slot in list_internal_slots(machine_id, connection)
                if slot.cl_number == cl_number)


def list_display_slots(machine_id: int, connection=None) -> list[DisplaySlotRead]:
    if connection is None:
        with connection_scope() as scoped:
            return list_display_slots(machine_id, scoped)
    internal = {slot.cl_number: slot for slot in list_internal_slots(machine_id, connection)}
    return [
        DisplaySlotRead(
            vending_machine_id=machine_id, row_number=row["row_number"],
            column_number=row["column_number"], cl_number=row["cl_number"],
            product=internal[row["cl_number"]].product if row["cl_number"] is not None else None,
            temperature=internal[row["cl_number"]].temperature if row["cl_number"] is not None else None,
        )
        for row in connection.execute(
            "SELECT row_number, column_number, cl_number FROM display_slots "
            "WHERE vending_machine_id=? ORDER BY row_number, column_number", (machine_id,)
        )
    ]


def update_display_slot(machine_id: int, row: int, column: int, update: DisplaySlotUpdate,
                        connection=None) -> DisplaySlotRead:
    if connection is None:
        with connection_scope() as scoped:
            return update_display_slot(machine_id, row, column, update, scoped)
    if not connection.in_transaction:connection.execute("BEGIN IMMEDIATE")
    if get_vending_machine(machine_id, connection).machine_type!='beverage':raise ValueError('たばこ機は銘柄・実在庫で管理します。')
    if not (1 <= row <= 3 and 1 <= column <= 10):
        raise ValueError("表示位置は1〜3行、1〜10列で指定してください。")
    old=connection.execute("SELECT cl_number FROM display_slots WHERE vending_machine_id=? AND row_number=? AND column_number=?",(machine_id,row,column)).fetchone()
    if old is None:raise ValueError("外側表示スロットが初期化されていません。")
    if update.expected is not None and old["cl_number"]!=update.expected.cl_number:
        raise SlotConflictError("この外側配置は別の画面で変更されています。入力内容を確認し、再読み込みしてください。")
    if update.cl_number is not None and not connection.execute(
        "SELECT 1 FROM internal_slots WHERE vending_machine_id=? AND cl_number=?",
        (machine_id, update.cl_number),
    ).fetchone():
        raise ValueError("紐づけ先のCLがありません。")
    cursor = connection.execute(
        "UPDATE display_slots SET cl_number=? "
        "WHERE vending_machine_id=? AND row_number=? AND column_number=?",
        (update.cl_number, machine_id, row, column),
    )
    if cursor.rowcount != 1:
        raise ValueError("外側表示スロットが初期化されていません。")
    return next(slot for slot in list_display_slots(machine_id, connection)
                if slot.row_number == row and slot.column_number == column)


def _timestamp(value: datetime, label=SALES_DATE_LABELS["generic"]) -> str:
    return utc_text(value, naive_message=f"{label}にはタイムゾーンを指定してください。")


def previous_confirmation(machine_id: int, connection=None) -> dict:
    if connection is None:
        with connection_scope() as scoped:
            return previous_confirmation(machine_id, scoped)
    get_vending_machine(machine_id, connection)
    records=connection.execute('SELECT id,previous_checked_at,checked_at FROM sales_confirmations WHERE vending_machine_id=? AND canceled_at IS NULL',(machine_id,)).fetchall()
    valid=[r for r in records if _saved_time(r['previous_checked_at'])<_saved_time(r['checked_at'])]
    row=max(valid,key=lambda r:(_saved_time(r['checked_at']),r['id']),default=None)
    return {'vending_machine_id':machine_id,'previous_confirmation_id':row['id'] if row else None,
            'previous_checked_at':_timestamp(_saved_time(row['checked_at']), SALES_DATE_LABELS['previous']) if row else None}


def _saved_time(value):
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    return datetime.fromisoformat(_timestamp(parsed))


def _check_overlap(connection,machine_id,start,current,exclude_id=None):
    left,right=_saved_time(start),_saved_time(current)
    overlaps=[]
    for row in connection.execute('SELECT previous_checked_at,checked_at FROM sales_confirmations WHERE vending_machine_id=? AND canceled_at IS NULL AND (? IS NULL OR id<>?) ORDER BY checked_at,id',(machine_id,exclude_id,exclude_id)):
        a,b=map(_saved_time,row)
        if a<b and left<b and right>a:
            show=lambda value:value.astimezone(TOKYO).strftime('%Y/%m/%d %H:%M:%S')+'（日本時間）'
            overlaps.append(show(a)+' ～ '+show(b))
    if overlaps:raise ConfirmationConflictError('登録期間が既存の売上期間と重なっています：'+'、'.join(overlaps))



def _product_snapshot(product) -> Optional[dict]:
    if product is None:
        return None
    return {
        "product_id": product.id, "product_name": product.name, "category": product.category,
        "temperature": product.temperature, "image_path": product.image_path,
        "capacity": product.capacity, "unit_price": product.sale_price,
    }


def _layout_snapshot(internal, display) -> dict:
    return {
        "schema_version": 1,
        "internal_slots": [
            {"cl_number": slot.cl_number, "product": _product_snapshot(slot.product)}
            for slot in internal
        ],
        "display_slots": [
            {"row_number": slot.row_number, "column_number": slot.column_number,
             "cl_number": slot.cl_number, "product": _product_snapshot(slot.product)}
            for slot in display
        ],
    }


def create_sales_confirmation(request: SalesConfirmationCreate, connection=None) -> SalesConfirmationDetail:
    if connection is None:
        with connection_scope() as scoped:
            return create_sales_confirmation(request, scoped)
    # Serialize previous-period lookup and insertion so concurrent saves cannot overlap.
    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    if get_vending_machine(request.vending_machine_id, connection).machine_type!='beverage':raise ValueError('たばこ機は実在庫から売上を登録してください。')
    previous = previous_confirmation(request.vending_machine_id, connection)
    current = _timestamp(request.checked_at, SALES_DATE_LABELS["current"])
    supplied_previous = (_timestamp(request.previous_checked_at, SALES_DATE_LABELS["previous"])
                         if request.previous_checked_at is not None else None)
    latest = previous["previous_checked_at"]
    if request.historical:
        if supplied_previous is None:raise ValueError('過去入力は開始日時と終了日時を指定してください。')
        start=supplied_previous
    else:
        if latest is None and supplied_previous is None:
            raise ValueError('最初の登録は開始日時を指定してください。')
        start=supplied_previous or latest
    if current <= start:
        raise ValueError(f"{SALES_DATE_LABELS['current']}は{SALES_DATE_LABELS['previous']}より後にしてください。")
    _check_overlap(connection,request.vending_machine_id,start,current)
    if not request.historical and latest is not None and start!=latest:
        raise ConfirmationConflictError(f"{SALES_DATE_LABELS['previous']}が更新されています。過去の売上は「過去の売上を登録」で開始・終了日時を指定してください。")
    if request.historical and any(item.unit_price is None or 'temperature' not in item.model_fields_set for item in request.items):
        raise ValueError('過去入力は各商品の当時の単価と温度（不明／HOT／ICE）を指定してください。')
    if request.historical:
        for item in request.items:
            if any(value is not None and not value.strip() for value in (item.product_name,item.capacity)):
                raise ValueError('当時の商品名・容量を空白だけにしないでください。')
    product_ids = [item.product_id for item in request.items]
    products = {product_id: get_product(product_id, connection) for product_id in product_ids}
    if any(p.quantity_unit!='bottle' for p in products.values()):raise ValueError('たばこ銘柄は実在庫の入力を使用してください。')
    internal = list_internal_slots(request.vending_machine_id, connection)
    display = list_display_slots(request.vending_machine_id, connection)
    temperatures=[];source_groups=[]
    for item in request.items:
        supplied_source=bool({'source_temperature','source_cl_numbers'} & item.model_fields_set)
        if request.historical and supplied_source:
            raise ValueError('過去入力では現在のCL配置を販売時の配置として指定できません。')
        if not request.historical and 'unit_price' in item.model_fields_set and item.unit_price is None:
            raise ValueError('今回の単価を0以上の整数で入力してください。')
        temp=item.temperature
        unknown_unplaced=(supplied_source and item.source_cl_numbers==[] and item.source_temperature is None and not any(s.product and s.product.id==products[item.product_id].id for s in internal))
        if not request.historical and 'temperature' in item.model_fields_set and temp is None and not unknown_unplaced:
            raise ValueError('今回の温度（HOT／ICE）を選択してください。')
        if temp is None and not request.historical:
            assigned={s.temperature for s in internal if s.product and s.product.id==products[item.product_id].id and s.temperature}
            if len(assigned)==1:temp=assigned.pop()
        if temp is None and not request.historical and not unknown_unplaced:raise ValueError("販売時の温度（HOT／ICE）を商品ごとに指定してください。")
        temperatures.append(temp)
        origin=item.source_temperature if supplied_source else temp
        source=[s.cl_number for s in internal if s.product and s.product.id==products[item.product_id].id and s.temperature==origin]
        if supplied_source and (item.source_temperature is None and not unknown_unplaced or item.source_cl_numbers is None):
            raise ValueError('入力元の温度とCL番号を両方指定してください。')
        if supplied_source and sorted(item.source_cl_numbers)!=source:
            raise ConfirmationConflictError(products[item.product_id].name+'の入力元CL配置が変更されています。入力値は保持しています。配置を確認してください。')
        source_groups.append([] if request.historical else source)
    identities=list(zip([products[pid].id for pid in product_ids],temperatures))
    if len(set(identities))!=len(identities):raise ValueError("同じ商品・温度が複数行に重なっています。現在の保存仕様では区別できないため、温度を選び分けてください。黙って合算はしません。")
    layout=(_layout_snapshot(internal,display) if not request.historical else
            {'schema_version':2,'source':'historical_manual','placement_known':False,
             'internal_slots':[],'display_slots':[],
             'sales_targets':[{'product_id':pid,'temperature':temp} for pid,temp in identities]})
    if not request.historical:
        confirmed=[{'product_id':products[item.product_id].id,'temperature':temp} for item,temp,source in zip(request.items,temperatures,source_groups)
                   if source and 'source_temperature' in item.model_fields_set and temp!=item.source_temperature]
        if confirmed:layout['confirmed_sales_targets']=confirmed
    cursor = connection.execute(
        "INSERT INTO sales_confirmations "
        "(vending_machine_id, previous_checked_at, checked_at, note, layout_snapshot) "
        "VALUES (?, ?, ?, ?, ?)",
        (request.vending_machine_id, start, current, request.note,
         json.dumps(layout, ensure_ascii=False)),
    )
    confirmation_id = int(cursor.lastrowid)
    for item,temp,source in zip(request.items,temperatures,source_groups):
        product = products[item.product_id]
        cl_numbers = source
        positions = [
            {"row_number": slot.row_number, "column_number": slot.column_number,
             "cl_number": slot.cl_number}
            for slot in display if not request.historical and slot.cl_number in source
        ]
        price=item.unit_price if item.unit_price is not None else product.sale_price
        name=(item.product_name if item.product_name is not None else product.name) if request.historical else product.name
        category=(item.category if item.category is not None else product.category) if request.historical else product.category
        capacity=(item.capacity if item.capacity is not None else product.capacity) if request.historical else product.capacity
        item_cursor = connection.execute(
            """INSERT INTO sales_confirmation_items
               (sales_confirmation_id, product_id, product_name, category, capacity, temperature,
                image_path, unit_price, sold_quantity, sales_amount, cl_numbers, display_positions,original_product_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (confirmation_id, product.id, name, category, capacity, temp,
             None if request.historical else product.image_path, price, item.sold_quantity,
             calculate_sales_amount(item.sold_quantity, price),
             json.dumps(cl_numbers), json.dumps(positions),product.id),
        )
        if request.historical:
            from .analytics_storage import legacy_upper
            connection.execute('INSERT INTO analysis_item_snapshots(item_id,upper_category,brand) VALUES(?,?,?)',
                               (int(item_cursor.lastrowid),legacy_upper(category),''))
        else:capture_analysis_snapshot(connection, int(item_cursor.lastrowid), product)
    return get_sales_confirmation(confirmation_id, connection)


def list_sales_confirmations(machine_id: Optional[int] = None, connection=None) -> list[SalesConfirmationRead]:
    if connection is None:
        with connection_scope() as scoped:
            return list_sales_confirmations(machine_id, scoped)
    if machine_id is not None:
        get_vending_machine(machine_id, connection)
    rows = connection.execute(
        """SELECT s.id, s.vending_machine_id, s.previous_checked_at, s.checked_at, s.note, s.version,s.canceled_at,s.last_changed_at,(s.canceled_at IS NOT NULL) AS canceled,
                  s.created_at, COALESCE(SUM(i.sold_quantity),0) AS total_sold_quantity,
                  COALESCE(SUM(i.sales_amount),0) AS total_sales_amount
           FROM sales_confirmations s
           LEFT JOIN sales_confirmation_items i ON i.sales_confirmation_id=s.id AND NOT EXISTS (SELECT 1 FROM sales_confirmation_item_removals x WHERE x.item_id=i.id)
           WHERE (? IS NULL OR s.vending_machine_id=?)
           GROUP BY s.id ORDER BY s.checked_at DESC, s.id DESC""",
        (machine_id, machine_id),
    ).fetchall()
    return [SalesConfirmationRead(**dict(row)) for row in rows]


def get_sales_confirmation(confirmation_id: int, connection=None) -> SalesConfirmationDetail:
    if connection is None:
        with connection_scope() as scoped:
            return get_sales_confirmation(confirmation_id, scoped)
    if not connection.in_transaction:connection.execute("BEGIN")
    row = connection.execute(
        "SELECT * FROM sales_confirmations WHERE id=?", (confirmation_id,)
    ).fetchone()
    if row is None:
        raise ConfirmationNotFoundError("売上確認履歴が見つかりません。")
    items = []
    for item in history.current_items(connection,confirmation_id):
        data = dict(item)
        data["cl_numbers"] = json.loads(data["cl_numbers"])
        data["display_positions"] = json.loads(data["display_positions"])
        data.pop("sales_confirmation_id")
        data["placement_known"]=not (json.loads(row["layout_snapshot"]).get("placement_known") is False or not data["cl_numbers"] and any(t.get("product_id")==data["product_id"] and t.get("temperature")==data["temperature"] for t in json.loads(row["layout_snapshot"]).get("confirmed_sales_targets",[])))
        items.append(SalesConfirmationItemRead(**data))
    layout=json.loads(row["layout_snapshot"])
    for group in ("internal_slots","display_slots"):
        for slot in layout.get(group,[]):
            if slot.get("product"):
                p=slot["product"];p["canonical_product_id"]=catalogue.resolve(connection,p["product_id"])
    return SalesConfirmationDetail(
        version=row["version"],canceled=row["canceled_at"] is not None,canceled_at=row["canceled_at"],last_changed_at=row["last_changed_at"],
        id=row["id"], vending_machine_id=row["vending_machine_id"],
        previous_checked_at=row["previous_checked_at"], checked_at=row["checked_at"],
        note=row["note"], created_at=row["created_at"],
        layout_snapshot=layout, items=items,
        total_sold_quantity=sum(item.sold_quantity for item in items),
        total_sales_amount=sum(item.sales_amount for item in items),
    )




def _editable(connection,confirmation_id,version):
    if not connection.in_transaction:connection.execute('BEGIN IMMEDIATE')
    row=connection.execute('SELECT * FROM sales_confirmations WHERE id=?',(confirmation_id,)).fetchone()
    if row is None:raise ConfirmationNotFoundError('売上確認履歴が見つかりません。')
    if row['version']!=version:raise ConfirmationConflictError('この売上は別の操作で変更されています。履歴を再読み込みして確認してください。入力内容は保持しています。')
    if row['canceled_at'] is not None:raise ConfirmationConflictError('この売上は取消済みです。編集・再取消はできません。')
    return dict(row)


def update_sales_confirmation(confirmation_id,request,connection=None):
    if connection is None:
        with connection_scope() as scoped:return update_sales_confirmation(confirmation_id,request,scoped)
    header=_editable(connection,confirmation_id,request.version)
    start=header['previous_checked_at'];end=header['checked_at']
    for field,label_key in (('previous_checked_at','previous'),('checked_at','current')):
        if field in request.model_fields_set and getattr(request,field) is None:raise ValueError(f"{SALES_DATE_LABELS[label_key]}を空にできません。")
    if 'previous_checked_at' in request.model_fields_set:start=_timestamp(request.previous_checked_at, SALES_DATE_LABELS["previous"])
    if 'checked_at' in request.model_fields_set:end=_timestamp(request.checked_at, SALES_DATE_LABELS["current"])
    if _saved_time(start)>=_saved_time(end):raise ValueError(f"{SALES_DATE_LABELS['current']}は{SALES_DATE_LABELS['previous']}より後にしてください。")
    _check_overlap(connection,header['vending_machine_id'],start,end,confirmation_id)
    current=history.current_items(connection,confirmation_id);by_id={i['id']:i for i in current};seen=set();prepared=[]
    for patch in request.items:
        changes=patch.model_dump(exclude_unset=True);item_id=changes.pop('id',None)
        if any(value is None and key!='temperature' for key,value in changes.items()):
            raise ValueError('商品・本数・単価・商品情報を空にできません。')
        old=by_id.get(item_id) if item_id is not None else None
        if item_id is not None and (old is None or item_id in seen):raise ValueError('明細のIDがこの売上と一致しないか、重複しています。')
        if item_id is not None:seen.add(item_id)
        if old:
            item=dict(old)
            for key,value in changes.items():
                if value is None and key!='temperature':raise ValueError('商品・本数・単価・商品情報を空にできません。')
                item[key]=value
            item['product_id']=get_product(item['product_id'],connection).id
            replaced=item['product_id']!=old['product_id'] or item['temperature']!=old['temperature']
        else:
            if any(key not in changes for key in ('product_id','temperature','sold_quantity','unit_price')):raise ValueError('追加明細は商品・温度・本数・当時単価を指定してください。')
            if any(changes[key] is None for key in ('product_id','sold_quantity','unit_price')):raise ValueError('追加明細の商品・本数・当時単価を指定してください。')
            p=get_product(changes['product_id'],connection)
            item={'product_id':p.id,'product_name':p.name,'category':p.category,'capacity':p.capacity,'temperature':changes['temperature'],
                  'image_path':None,'unit_price':changes['unit_price'],'sold_quantity':changes['sold_quantity'],'cl_numbers':'[]','display_positions':'[]','original_product_id':p.id}
            item.update(changes);item['product_id']=p.id;replaced=True
        if any(not item[key].strip() and (old is None or key in changes) for key in ('product_name','capacity')):
            raise ValueError('商品名・容量を空白だけにしないでください。')
        if get_product(item['product_id'],connection).quantity_unit!='bottle':raise ValueError('たばこ銘柄は実在庫の履歴から訂正してください。')
        item['sales_amount']=calculate_sales_amount(item['sold_quantity'],item['unit_price'])
        # Changing identity retains the row's historical placement/image facts.
        # The retired physical row protects the prior product reference as well.
        prepared.append((old,item,replaced))
    now=_timestamp(datetime.now(timezone.utc));history.archive(connection,header,current,'edit',now)
    layout=json.loads(header['layout_snapshot']);targets=list(layout.get('confirmed_sales_targets',[]));changed_layout=False
    for old,item,replaced in prepared:
        if old is not None and not replaced:
            keys=('product_id','product_name','category','capacity','temperature','image_path','unit_price','sold_quantity','sales_amount','cl_numbers','display_positions','original_product_id')
            connection.execute('UPDATE sales_confirmation_items SET '+','.join(k+'=?' for k in keys)+' WHERE id=?',tuple(item[k] for k in keys)+(old['id'],))
            if item['category']!=old['category']:
                from .analytics_storage import legacy_upper
                connection.execute('UPDATE analysis_item_snapshots SET upper_category=? WHERE item_id=?',(legacy_upper(item['category']),old['id']))
        else:
            if old is not None:connection.execute('INSERT INTO sales_confirmation_item_removals(item_id,removed_at) VALUES(?,?)',(old['id'],now))
            keys=('product_id','product_name','category','capacity','temperature','image_path','unit_price','sold_quantity','sales_amount','cl_numbers','display_positions','original_product_id')
            cursor=connection.execute('INSERT INTO sales_confirmation_items(sales_confirmation_id,'+','.join(keys)+') VALUES('+','.join('?' for _ in range(len(keys)+1))+')',(confirmation_id,)+tuple(item[k] for k in keys))
            from .analytics_storage import legacy_upper
            connection.execute('INSERT INTO analysis_item_snapshots(item_id,upper_category,brand) VALUES(?,?,?)',(cursor.lastrowid,legacy_upper(item['category']),''))
            target={'product_id':item['product_id'],'temperature':item['temperature']}
            if target not in targets:targets.append(target)
            changed_layout=True
    for item in current:
        if item['id'] not in seen:connection.execute('INSERT INTO sales_confirmation_item_removals(item_id,removed_at) VALUES(?,?)',(item['id'],now))
    if changed_layout:layout['confirmed_sales_targets']=targets
    encoded=json.dumps(layout,ensure_ascii=False) if changed_layout else header['layout_snapshot']
    note=request.note if 'note' in request.model_fields_set else header['note']
    connection.execute('UPDATE sales_confirmations SET previous_checked_at=?,checked_at=?,note=?,layout_snapshot=?,version=version+1,last_changed_at=? WHERE id=? AND version=?',
                       (start,end,note,encoded,now,confirmation_id,request.version))
    return get_sales_confirmation(confirmation_id,connection)


def cancel_sales_confirmation(confirmation_id,request,connection=None):
    if connection is None:
        with connection_scope() as scoped:return cancel_sales_confirmation(confirmation_id,request,scoped)
    header=_editable(connection,confirmation_id,request.version);now=_timestamp(datetime.now(timezone.utc))
    history.archive(connection,header,history.current_items(connection,confirmation_id),'cancel',now)
    connection.execute('UPDATE sales_confirmations SET canceled_at=?,last_changed_at=?,version=version+1 WHERE id=? AND version=?',(now,now,confirmation_id,request.version))
    return get_sales_confirmation(confirmation_id,connection)


def confirmation_revisions(confirmation_id,connection=None):
    if connection is None:
        with connection_scope() as scoped:return confirmation_revisions(confirmation_id,scoped)
    if not connection.in_transaction:connection.execute('BEGIN')
    if connection.execute('SELECT 1 FROM sales_confirmations WHERE id=?',(confirmation_id,)).fetchone() is None:raise ConfirmationNotFoundError('売上確認履歴が見つかりません。')
    return history.revisions(connection,confirmation_id)
