from pathlib import Path
from contextlib import contextmanager

import asyncio

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from .db import connection_scope, initialize_database
from . import operations, product_images
from .analytics_api import router as analytics_router
from .tobacco_api import router as tobacco_router
from .web_assets import render_index
from .schemas import (
    DisplaySlotRead,
    DisplaySlotPatch,
    InternalSlotRead,
    InternalSlotPatch,
    SalesConfirmationUpdate, SalesConfirmationCancel,
    SalesConfirmationCreate,
    SalesConfirmationDetail,
    SalesConfirmationRead,
    VendingMachineRead,
    ProductCreate,
    ProductDeleteRequest,
    ProductRead,
    ProductUpdate,
)
from .services import (
    ProductNotFoundError,
    VendingMachineNotFoundError,
    create_product,
    deactivate_product,
    delete_product,
    ProductInUseError,
    export_products_csv,
    list_products,
    register_initial_vending_machine,
    update_product,
)


APP_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = APP_DIR / "templates"
STATIC_DIR = APP_DIR / "static"

app = FastAPI(title="Vending Sales", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
from . import purchases
app.include_router(purchases.router)
app.include_router(product_images.router)
app.include_router(analytics_router)
app.include_router(tobacco_router)


@app.on_event("startup")
def prepare_storage() -> None:
    initialize_database()
    register_initial_vending_machine()
    app.state.product_image_gate = asyncio.Semaphore(1)


@app.get("/")
def read_root() -> HTMLResponse:
    return HTMLResponse(render_index(APP_DIR), headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def read_health() -> dict[str, str]:
    with connection_scope() as connection:
        connection.execute("SELECT 1 FROM vending_machines LIMIT 1").fetchone()
    return {"status": "ok"}


@app.get("/api/products", response_model=list[ProductRead])
def read_products(active_only: bool = Query(default=False)) -> list[ProductRead]:
    return list_products(active_only=active_only)


@app.get("/api/products/csv")
def read_products_csv() -> Response:
    return Response(
        content=export_products_csv(),
        media_type="text/csv; charset=utf-8",
    )


@app.post(
    "/api/products",
    response_model=ProductRead,
    status_code=status.HTTP_201_CREATED,
)
def create_product_endpoint(product: ProductCreate) -> ProductRead:
    try:
        return create_product(product)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.patch("/api/products/{product_id}", response_model=ProductRead)
def update_product_endpoint(product_id: int, product: ProductUpdate) -> ProductRead:
    try:
        return update_product(product_id, product)
    except ProductNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@app.get("/api/products/{product_id}",response_model=ProductRead)
def get_product_endpoint(product_id:int):
    from . import db,catalogue,services
    with db.connection_scope() as connection:
        try:return services.get_product(catalogue.resolve(connection,product_id),connection)
        except ProductNotFoundError as exc:raise HTTPException(404,"商品が見つかりません。") from exc


@app.delete("/api/products/{product_id}")
def delete_product_endpoint(product_id:int,confirmation:ProductDeleteRequest):
    try:return delete_product(product_id,confirmation)
    except ProductNotFoundError as exc:raise HTTPException(404,"商品が見つかりません。") from exc
    except ProductInUseError as exc:raise HTTPException(409,str(exc)) from exc


@app.patch("/api/products/{product_id}/deactivate", response_model=ProductRead)
def deactivate_product_endpoint(product_id: int) -> ProductRead:
    try:
        return deactivate_product(product_id)
    except ProductNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@contextmanager
def operation_errors():
    try:
        yield
    except (ProductNotFoundError, VendingMachineNotFoundError, operations.ConfirmationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (operations.ConfirmationConflictError, operations.SlotConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/vending-machines", response_model=list[VendingMachineRead])
def read_vending_machines():
    return operations.list_vending_machines()


@app.get("/api/vending-machines/{machine_id}/internal-slots", response_model=list[InternalSlotRead])
def read_internal_slots(machine_id: int):
    with operation_errors():
        return operations.list_internal_slots(machine_id)


@app.patch("/api/vending-machines/{machine_id}/internal-slots/{cl_number}", response_model=InternalSlotRead)
def patch_internal_slot(machine_id: int, cl_number: int, update: InternalSlotPatch):
    with operation_errors():
        return operations.update_internal_slot(machine_id, cl_number, update)


@app.get("/api/vending-machines/{machine_id}/display-slots", response_model=list[DisplaySlotRead])
def read_display_slots(machine_id: int):
    with operation_errors():
        return operations.list_display_slots(machine_id)


@app.patch("/api/vending-machines/{machine_id}/display-slots/{row}/{column}", response_model=DisplaySlotRead)
def patch_display_slot(machine_id: int, row: int, column: int, update: DisplaySlotPatch):
    with operation_errors():
        return operations.update_display_slot(machine_id, row, column, update)


@app.get("/api/sales-confirmations/previous")
def read_previous_confirmation(vending_machine_id: int = Query(..., ge=1)):
    with operation_errors():
        return operations.previous_confirmation(vending_machine_id)


@app.post("/api/sales-confirmations", response_model=SalesConfirmationDetail, status_code=201)
def post_sales_confirmation(request: SalesConfirmationCreate):
    with operation_errors():
        return operations.create_sales_confirmation(request)


@app.get("/api/sales-confirmations", response_model=list[SalesConfirmationRead])
def read_sales_confirmations(vending_machine_id: int | None = Query(default=None, ge=1)):
    with operation_errors():
        return operations.list_sales_confirmations(vending_machine_id)


@app.get("/api/sales-confirmations/{confirmation_id}", response_model=SalesConfirmationDetail)
def read_sales_confirmation(confirmation_id: int):
    with operation_errors():
        return operations.get_sales_confirmation(confirmation_id)


@app.patch('/api/sales-confirmations/{confirmation_id}',response_model=SalesConfirmationDetail)
def patch_sales_confirmation(confirmation_id:int,request:SalesConfirmationUpdate):
    with operation_errors():return operations.update_sales_confirmation(confirmation_id,request)


@app.post('/api/sales-confirmations/{confirmation_id}/cancel',response_model=SalesConfirmationDetail)
def cancel_sales_confirmation(confirmation_id:int,request:SalesConfirmationCancel):
    with operation_errors():return operations.cancel_sales_confirmation(confirmation_id,request)


@app.get('/api/sales-confirmations/{confirmation_id}/revisions')
def read_confirmation_revisions(confirmation_id:int):
    with operation_errors():return operations.confirmation_revisions(confirmation_id)
