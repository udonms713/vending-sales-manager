"""Typed machine/brand/stock APIs; previews and commits share the same validation."""
from contextlib import contextmanager
from datetime import datetime
from pydantic import BaseModel,Field,ConfigDict,StrictBool
from fastapi import APIRouter,HTTPException,Request
import sqlite3,json,uuid
from typing import Literal
from . import db,tobacco,tobacco_front,tobacco_internal,services,product_images
from .schemas import VendingMachineCreate,NonNegativeInt,PositiveInt

router=APIRouter(tags=['machines and counted stock'])


class MachineRegistration(VendingMachineCreate):
    model_config=ConfigDict(extra='forbid')
    machine_type:Literal['beverage','tobacco']


class TobaccoProduct(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=255)
    pack_size:PositiveInt|None=None
    sale_price:NonNegativeInt
    is_active:StrictBool=True
    display_order:NonNegativeInt=0
    background_removal:StrictBool=False
    note:str|None=Field(default=None,max_length=1000)




class Count(BaseModel):
    model_config=ConfigDict(extra='forbid')
    product_id:PositiveInt
    before_quantity:NonNegativeInt|None=None
    after_quantity:NonNegativeInt|None=None
    interim_added:NonNegativeInt=0
    removed:NonNegativeInt=0
    unit_price:NonNegativeInt|None=None


class Check(BaseModel):
    model_config=ConfigDict(extra='forbid')
    version:NonNegativeInt
    checked_at:datetime
    note:str|None=Field(default=None,max_length=1000)
    items:list[Count]=Field(min_length=1,max_length=500)


class NewCount(Count):
    restock_quantity:NonNegativeInt|None=None


class NewCheck(Check):
    items:list[NewCount]=Field(min_length=1,max_length=500)


class Cancel(BaseModel):
    model_config=ConfigDict(extra='forbid')
    version:NonNegativeInt


class FrontSlot(BaseModel):
    model_config=ConfigDict(extra='forbid')
    row_number:PositiveInt=Field(le=5)
    column_number:PositiveInt=Field(le=12)
    product_id:PositiveInt|None=None


class FrontLayout(BaseModel):
    model_config=ConfigDict(extra='forbid')
    version:NonNegativeInt
    slots:list[FrontSlot]=Field(min_length=58,max_length=58)


class InternalPosition(BaseModel):
    model_config=ConfigDict(extra='forbid')
    face_number:PositiveInt=Field(le=2)
    row_number:PositiveInt=Field(le=4)
    position_number:PositiveInt=Field(le=12)
    product_id:PositiveInt|None=None
    usual_stock:NonNegativeInt|None=None


class InternalLayout(BaseModel):
    model_config=ConfigDict(extra='forbid')
    version:NonNegativeInt
    stock_version:NonNegativeInt
    slots:list[InternalPosition]=Field(min_length=62,max_length=62)


@contextmanager
def errors():
    try:yield
    except tobacco.StockError as exc:
        detail={'message':str(exc),'product_id':exc.product_id}
        if exc.position is not None:detail['position']=list(exc.position)
        raise HTTPException(409 if exc.conflict else 422,detail) from exc
    except (ValueError,sqlite3.IntegrityError) as exc:raise HTTPException(422,str(exc)) from exc


@router.post('/api/vending-machines',status_code=201)
def add_machine(data:MachineRegistration):
    with errors(),db.connection_scope() as c:
        c.execute('BEGIN IMMEDIATE')
        name=data.name.strip()
        if not name:raise ValueError('機器名を入力してください。')
        if c.execute('SELECT 1 FROM vending_machines WHERE name=?',(name,)).fetchone():raise ValueError('同じ機器名が登録済みです。')
        mid=c.execute('INSERT INTO vending_machines(code,name,location,note,is_active,machine_type) VALUES(?,?,?,?,?,?)',('VM-'+uuid.uuid4().hex,name,data.location,data.note,int(data.is_active),data.machine_type)).lastrowid
        return services.get_vending_machine(mid,c)


@router.get('/api/tobacco/products')
def read_products():
    with errors(),db.connection_scope() as c:return tobacco.catalog(c)


@router.post('/api/tobacco/products',status_code=201)
def create_product(data:TobaccoProduct):
    with errors(),db.connection_scope() as c:return tobacco.save_product(c,data)


@router.put('/api/tobacco/products/{pid}')
def update_product(pid:int,data:TobaccoProduct):
    with errors(),db.connection_scope() as c:return tobacco.save_product(c,data,pid)


def write_image_product(connection,data,url,pid):
    saved=tobacco.save_product(connection,data,pid,image_path=url)
    return services.get_product(saved['id'],connection)


@router.post('/api/tobacco/products/with-image',status_code=201)
async def create_product_with_image(request:Request):
    return await product_images.uploaded_product(request,TobaccoProduct,writer=write_image_product)


@router.put('/api/tobacco/products/{pid}/with-image')
async def update_product_with_image(pid:int,request:Request):
    return await product_images.uploaded_product(request,TobaccoProduct,pid,writer=write_image_product)


@router.get('/api/tobacco/{mid}/state')
def read_state(mid:int):
    with errors(),db.connection_scope() as c:return tobacco.state(c,mid)


@router.get('/api/tobacco/{mid}/front-layout')
def read_front(mid:int):
    with errors(),db.connection_scope() as c:return tobacco_front.read(c,mid)


@router.put('/api/tobacco/{mid}/front-layout')
def save_front(mid:int,data:FrontLayout):
    with errors(),db.connection_scope() as c:return tobacco_front.save(c,mid,data)


@router.get('/api/tobacco/{mid}/internal-layout')
def read_internal(mid:int):
    with errors(),db.connection_scope() as c:return tobacco_internal.read(c,mid)


@router.put('/api/tobacco/{mid}/internal-layout')
def save_internal(mid:int,data:InternalLayout):
    with errors(),db.connection_scope() as c:return tobacco_internal.save(c,mid,data)








@router.get('/api/tobacco/{mid}/checks')
def read_checks(mid:int,summary:bool=False):
    with errors(),db.connection_scope() as c:return {'version':tobacco.machine(c,mid)['stock_version'],'checks':tobacco.history_summary(c,mid) if summary else tobacco.history(c,mid)}


@router.get('/api/tobacco/{mid}/checks/{cid}')
def read_check(mid:int,cid:int):
    with errors(),db.connection_scope() as c:
        checks=tobacco.history(c,mid,cid)
        if not checks:raise HTTPException(404,'この自販機の在庫確認が見つかりません。')
        return checks[0]


@router.post('/api/tobacco/{mid}/checks',status_code=201)
def create_check(mid:int,data:NewCheck):
    with errors(),db.connection_scope() as c:return tobacco.save_check(c,mid,data)


@router.put('/api/tobacco/{mid}/checks/{cid}')
def edit_check(mid:int,cid:int,data:Check,preview:bool=False):
    with errors(),db.connection_scope() as c:
        result=tobacco.save_check(c,mid,data,check_id=cid)
        if preview:result['checks']=tobacco.history(c,mid);c.rollback()
        return result


@router.post('/api/tobacco/{mid}/checks/{cid}/cancel')
def cancel_check(mid:int,cid:int,data:Cancel,preview:bool=False):
    with errors(),db.connection_scope() as c:
        result=tobacco.save_check(c,mid,data,check_id=cid,cancel=True)
        if preview:result['checks']=tobacco.history(c,mid);c.rollback()
        return result


@router.get('/api/tobacco/{mid}/revisions')
def read_revisions(mid:int):
    with errors(),db.connection_scope() as c:
        tobacco.machine(c,mid)
        return [{**dict(r),'snapshot':json.loads(r['snapshot_json'])} for r in c.execute('SELECT * FROM tobacco_revisions WHERE machine_id=? ORDER BY id DESC',(mid,))]
