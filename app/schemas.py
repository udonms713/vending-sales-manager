from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, StrictBool


NonNegativeInt = Annotated[int, Field(ge=0, strict=True)]
PositiveInt = Annotated[int, Field(ge=1, strict=True)]
Temperature = Literal["HOT", "ICE"]
ClNumber = Annotated[int, Field(ge=1, le=25, strict=True)]
ProductCategory = Literal[
    "ビール",
    "発泡酒",
    "チューハイ",
    "ハイボール",
    "日本酒",
    "焼酎",
    "ワイン",
    "その他",
]


class ProductCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    category: ProductCategory
    capacity: str = Field(..., min_length=1, max_length=100)
    sale_price: NonNegativeInt
    pack_size: PositiveInt | None = None
    cost: Optional[NonNegativeInt] = None
    display_order: NonNegativeInt = 0
    is_active: bool = True
    note: Optional[str] = Field(default=None, max_length=1000)
    temperature: Optional[Temperature] = None
    image_path: Optional[str] = Field(default=None, max_length=2048)
    background_removal: StrictBool = False


class ProductUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    category: Optional[ProductCategory] = None
    capacity: Optional[str] = Field(default=None, min_length=1, max_length=100)
    sale_price: Optional[NonNegativeInt] = None
    pack_size: PositiveInt | None = None
    cost: Optional[NonNegativeInt] = None
    display_order: Optional[NonNegativeInt] = None
    note: Optional[str] = Field(default=None, max_length=1000)
    temperature: Optional[Temperature] = None
    image_path: Optional[str] = Field(default=None, max_length=2048)
    background_removal: StrictBool = False


class ProductRead(BaseModel):
    quantity_unit: Literal["bottle","box"] = "bottle"
    id: int
    name: str
    category: str
    capacity: str
    sale_price: int
    pack_size: PositiveInt | None = None
    cost: Optional[int] = None
    display_order: int
    is_active: bool
    note: Optional[str] = None
    created_at: str
    updated_at: str
    temperature: Optional[Temperature] = None
    image_path: Optional[str] = None
    background_removal: bool = False


class ImageReprocessOptions(BaseModel):
    background_removal: StrictBool = False


class VendingMachineCreate(BaseModel):
    machine_type: Literal["beverage","tobacco"] = "beverage"
    name: str = Field(..., min_length=1, max_length=255)
    location: Optional[str] = Field(default=None, max_length=255)
    is_active: bool = True
    note: Optional[str] = Field(default=None, max_length=1000)


class VendingMachineRead(VendingMachineCreate):
    id: int
    created_at: str
    updated_at: str


class InternalSlotExpected(BaseModel):
    product_id: Optional[PositiveInt]
    temperature: Optional[Temperature]


class InternalSlotUpdate(BaseModel):
    product_id: Optional[PositiveInt]
    temperature: Optional[Temperature] = None
    # Optional only for trusted in-process construction; HTTP PATCH requires it.
    expected: Optional[InternalSlotExpected] = None


class InternalSlotPatch(InternalSlotUpdate):
    expected: InternalSlotExpected


class ProductDeleteConfirmation(BaseModel):
    id: PositiveInt
    name: str
    capacity: str
    quantity_unit: Optional[Literal["bottle", "box"]] = None


class ProductDeleteRequest(ProductDeleteConfirmation):
    quantity_unit: Literal["bottle", "box"]


class DisplaySlotExpected(BaseModel):
    cl_number: Optional[ClNumber]


class DisplaySlotUpdate(BaseModel):
    cl_number: Optional[ClNumber]
    expected: Optional[DisplaySlotExpected] = None


class DisplaySlotPatch(DisplaySlotUpdate):
    expected: DisplaySlotExpected


class InternalSlotRead(BaseModel):
    vending_machine_id: int
    cl_number: int
    product: Optional[ProductRead] = None
    temperature: Optional[Temperature] = None


class DisplaySlotRead(BaseModel):
    vending_machine_id: int
    row_number: int
    column_number: int
    cl_number: Optional[int] = None
    product: Optional[ProductRead] = None
    temperature: Optional[Temperature] = None


class ConfirmationItemInput(BaseModel):
    product_id: PositiveInt
    sold_quantity: NonNegativeInt
    temperature: Optional[Temperature] = None
    unit_price: Optional[NonNegativeInt] = None
    source_temperature: Optional[Temperature] = None
    source_cl_numbers: Optional[list[ClNumber]] = Field(default=None, max_length=25)
    product_name: Optional[str] = Field(default=None,min_length=1,max_length=255)
    category: Optional[str] = Field(default=None,max_length=255)
    capacity: Optional[str] = Field(default=None,min_length=1,max_length=100)


class SalesConfirmationCreate(BaseModel):
    historical: StrictBool = False
    vending_machine_id: PositiveInt
    previous_checked_at: Optional[datetime] = None
    checked_at: datetime
    items: list[ConfirmationItemInput] = Field(..., min_length=1)
    note: Optional[str] = Field(default=None, max_length=1000)


class SalesConfirmationItemRead(BaseModel):
    placement_known: bool = True
    id: int
    product_id: int
    original_product_id: Optional[int] = None
    product_name: str
    category: str
    capacity: str
    temperature: Optional[Temperature] = None
    image_path: Optional[str] = None
    unit_price: int
    sold_quantity: int
    sales_amount: int
    cl_numbers: list[int]
    display_positions: list[dict[str, int]]


class SalesConfirmationRead(BaseModel):
    version: PositiveInt = 1
    canceled: bool = False
    canceled_at: Optional[datetime] = None
    last_changed_at: Optional[datetime] = None
    id: int
    vending_machine_id: int
    previous_checked_at: datetime
    checked_at: datetime
    note: Optional[str] = None
    created_at: str
    total_sold_quantity: int
    total_sales_amount: int


class SalesConfirmationDetail(SalesConfirmationRead):
    layout_snapshot: dict
    items: list[SalesConfirmationItemRead]


class ConfirmationItemCorrection(BaseModel):
    id: Optional[PositiveInt] = None
    product_id: Optional[PositiveInt] = None
    temperature: Optional[Temperature] = None
    sold_quantity: Optional[NonNegativeInt] = None
    unit_price: Optional[NonNegativeInt] = None
    product_name: Optional[str] = Field(default=None,min_length=1,max_length=255)
    category: Optional[str] = Field(default=None,max_length=255)
    capacity: Optional[str] = Field(default=None,min_length=1,max_length=100)


class SalesConfirmationUpdate(BaseModel):
    version: PositiveInt
    previous_checked_at: Optional[datetime] = None
    checked_at: Optional[datetime] = None
    note: Optional[str] = Field(default=None,max_length=1000)
    items: list[ConfirmationItemCorrection] = Field(min_length=1)


class SalesConfirmationCancel(BaseModel):
    version: PositiveInt
