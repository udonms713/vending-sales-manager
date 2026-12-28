"""Small analytics API; calculation is shared by charts and numeric tables."""
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Literal
from fastapi import APIRouter, HTTPException, Query, Request
from . import db, analytics, analytics_details

router=APIRouter(prefix="/api/analysis",tags=["analysis"])

@contextmanager
def errors():
    try:yield
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc

@router.get("/statistics")
def statistics(request:Request,machine_id:int=Query(...,ge=1),start:date|None=None,end:date|None=None,
               granularity:Literal["week","month","year"]="week",
               temperature:Literal["all","HOT","ICE"]="all",
               upper_category:Literal["all","alcohol","beverage","other","tobacco"]="all",
               detail_category:str|None=None,product_id:int|None=Query(None,ge=1),
               product_mode:Literal["separate","combined"]="combined",
               metric:Literal["amount","quantity"]="quantity",category:str|None=None,
               include_sources:bool=False,ranking_order:Literal["desc","asc"]="desc"):
    with errors():
        if 'group_id' in request.query_params:
            raise ValueError('同一商品グループによる集計は廃止しました。商品を選択してください。')
        if category is not None:
            if detail_category is not None and detail_category!=category:
                raise ValueError("区分と旧詳細分類に異なる条件は指定できません。")
            if upper_category!="all":
                raise ValueError("区分と旧分析用区分は同時に指定できません。")
            detail_category=category
        if include_sources:
            connection=db.get_connection()
            try:
                connection.execute("PRAGMA query_only=ON")
                connection.execute("BEGIN")
                report=analytics.statistics(start,end,granularity,temperature,upper_category,detail_category,product_id,product_mode,metric,connection,ranking_order,machine_id=machine_id)
                report["detail"]=analytics_details.details(connection,report,temperature=report["temperature"],
                    upper_category=upper_category,detail_category=detail_category,product_id=product_id,machine_id=machine_id)
                return report
            finally:connection.close()
        return analytics.statistics(start,end,granularity,temperature,upper_category,detail_category,product_id,product_mode,metric,ranking_order=ranking_order,machine_id=machine_id)

@router.get("/options")
def options(machine_id:int=Query(...,ge=1)):
    from . import analysis_scope
    with errors(),db.connection_scope() as connection:
        connection.execute('PRAGMA query_only=ON');connection.execute('BEGIN')
        return analysis_scope.options(connection,machine_id)


@router.get('/comparison')
def comparison(machine_id:int=Query(...,ge=1),start:date|None=None,end:date|None=None,
               granularity:Literal['week','month','year']='week',temperature:Literal['all','HOT','ICE']='all',
               metric:Literal['amount','quantity']='quantity',product_ids:list[int]|None=Query(None)):
    from . import analytics_comparison
    with errors(),db.connection_scope() as connection:
        connection.execute('PRAGMA query_only=ON');connection.execute('BEGIN')
        return analytics_comparison.comparison(connection,machine_id,start,end,granularity,temperature,metric,product_ids)
