"""Product saves with a validated image; existing JSON product APIs stay unchanged."""

from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from . import db, image_processing, services
from .schemas import ImageReprocessOptions, ProductCreate, ProductRead, ProductUpdate


router = APIRouter()
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_REQUEST_BYTES = MAX_IMAGE_BYTES + 64 * 1024
MAX_IMAGE_PIXELS = 20_000_000
IMAGE_NAME = re.compile(r"[a-f0-9]{32}\.(jpg|png|webp)")
FORMATS = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"),
           "WEBP": ("webp", "image/webp")}


def image_directory() -> Path:
    return db.DB_PATH.parent / "product-images"


def validate_image(content: bytes, filename: str) -> str:
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "画像は空でない5MB以下のファイルを選択してください。")
    if re.search(r"[/\\:\x00]", filename):
        raise HTTPException(422, "画像ファイル名にパスを指定できません。")
    extension = Path(filename).suffix.lower().removeprefix(".")
    if extension not in {"jpg", "jpeg", "png", "webp"}:
        raise HTTPException(422, "JPG・JPEG・PNG・WebPの画像を選択してください。")
    try:
        with Image.open(BytesIO(content)) as image:
            image_format = image.format
            if image_format not in FORMATS:
                raise HTTPException(422, "対応していない画像形式です。")
            expected = "jpg" if extension == "jpeg" else extension
            if FORMATS[image_format][0] != expected:
                raise HTTPException(422, "画像の拡張子と実際の形式が一致しません。")
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise HTTPException(422, "画像は2000万画素以下を選択してください。")
            image.verify()
        # verify() alone does not decode JPEG pixels or every animated WebP frame.
        with Image.open(BytesIO(content)) as image:
            frames = getattr(image, "n_frames", 1)
            if image.width * image.height * frames > MAX_IMAGE_PIXELS:
                raise HTTPException(422, "画像の総画素数が上限を超えています。")
            for index in range(frames):
                image.seek(index)
                image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "画像ファイルが破損しているか、画像として読み込めません。") from exc
    return FORMATS[image_format][0]


async def read_image_form(request: Request, model):
    # Bound the entire multipart body, including chunked requests and form fields.
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_REQUEST_BYTES:
            raise HTTPException(413, "アップロードが大きすぎます。画像は5MB以下にしてください。")
        content.extend(chunk)

    async def receive():
        return {"type": "http.request", "body": bytes(content), "more_body": False}

    bounded = Request(request.scope, receive=receive)
    async with bounded.form(max_files=1, max_fields=1) as form:
        if len(form.multi_items()) != 2 or set(form) != {"product", "image"}:
            raise HTTPException(422, "商品情報と画像を1件ずつ送信してください。")
        upload = form["image"]
        if not isinstance(upload, UploadFile) or not isinstance(form["product"], str):
            raise HTTPException(422, "画像ファイルと商品情報を指定してください。")
        # Reject path-bearing names in the original header as well as the parsed name.
        original_name = re.search(r'filename\*?\s*=\s*("[^"]*"|[^;]*)',
                                  upload.headers.get("content-disposition", ""), re.IGNORECASE)
        if original_name and re.search(r"[/\\:]", unquote(original_name[1])):
            raise HTTPException(422, "画像ファイル名にパスを指定できません。")
        try:
            product = model.model_validate_json(form["product"])
        except ValidationError as exc:
            raise RequestValidationError(exc.errors()) from exc
        image_content = await upload.read(MAX_IMAGE_BYTES + 1)
        return product, image_content, upload.filename or ""


def managed_name(url: str | None) -> str:
    prefix = "/media/product-images/"
    if not url or not url.startswith(prefix) or not IMAGE_NAME.fullmatch(url[len(prefix):]):
        raise HTTPException(422, "この画像は再加工できません。画像ファイルを選び直してください。")
    return url[len(prefix):]


def safe_file(directory: Path, name: str) -> Path:
    root = image_directory().resolve()
    path = directory / name
    if (directory.is_symlink() or not directory.resolve().is_relative_to(root)
            or path.is_symlink() or path.resolve().parent != directory.resolve()):
        raise HTTPException(422, "安全に参照できない画像です。画像を選び直してください。")
    return path


def _metadata_owner(product_id):
    from .catalogue import resolve
    with db.connection_scope() as connection:return resolve(connection,product_id)


def read_metadata(name: str, product_id: int):
    path = safe_file(image_directory()/".metadata", Path(name).stem+".json")
    if not path.exists():
        return None
    try:
        if path.stat().st_size > 16384:
            raise ValueError("oversized metadata")
        data = json.loads(path.read_text(encoding="utf-8"))
        if (_metadata_owner(data["product_id"]) != product_id or data["output_name"] != name
                or not IMAGE_NAME.fullmatch(data["source_name"])
                or any(not re.fullmatch(r"[a-f0-9]{64}", data[key])
                       for key in ("source_sha256", "output_sha256"))):
            raise ValueError("invalid ownership or metadata")
        return data
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, "画像の管理情報を確認できません。画像を選び直してください。") from exc


def read_bounded_image(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
        raise HTTPException(422, "元画像が見つからないか大きすぎます。画像を選び直してください。")
    with path.open("rb") as stream:
        content = stream.read(MAX_IMAGE_BYTES+1)
    if len(content) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "画像が大きすぎます。")
    return content


def reprocess_source(product_id: int):
    with services.connection_scope() as connection:
        product = services.get_product(product_id, connection)
        name = managed_name(product.image_path)
        owners = [row[0] for row in connection.execute(
            "SELECT id FROM products WHERE image_path=?", (product.image_path,))]
        if owners != [product_id]:
            raise HTTPException(422, "この画像の所有商品を確認できません。画像を選び直してください。")
    metadata = read_metadata(name, product_id)
    if metadata:
        path = safe_file(image_directory()/".sources", metadata["source_name"])
        content = read_bounded_image(path)
        if hashlib.sha256(content).hexdigest() != metadata["source_sha256"]:
            raise HTTPException(422, "元画像の検証に失敗しました。画像を選び直してください。")
        return product, content, metadata["source_name"]
    if product.quantity_unit == "box":
        raise HTTPException(422, "保存済みの元画像がありません。この銘柄の画像を選び直して保存してください。")
    return product, read_bounded_image(safe_file(image_directory(), name)), name


def checked_reusable_url(product_id: int, digest: str, background_removal: bool):
    with services.connection_scope() as connection:
        current = services.get_product(product_id, connection)
    try:
        name = managed_name(current.image_path)
    except HTTPException:
        return None  # A newly selected upload may replace a legacy/external URL.
    metadata = read_metadata(name, product_id)
    if (not metadata or metadata.get("pipeline") != image_processing.pipeline_version(background_removal)
            or digest not in (metadata["source_sha256"], metadata["output_sha256"])):
        return None
    output = read_bounded_image(safe_file(image_directory(), name))
    original = read_bounded_image(safe_file(image_directory()/".sources", metadata["source_name"]))
    if (hashlib.sha256(output).hexdigest() != metadata["output_sha256"]
            or hashlib.sha256(original).hexdigest() != metadata["source_sha256"]):
        raise HTTPException(422, "保存済み画像の検証に失敗しました。")
    return current.image_path


def reusable_url(product_id: int, digest: str, background_removal: bool):
    try:
        return checked_reusable_url(product_id, digest, background_removal)
    except HTTPException as exc:
        if exc.status_code not in (413,422):
            raise
        # An invalid old cache cannot be reused. A newly selected, validated file
        # can still replace it. Explicit reprocessing reads its source strictly.
        return None


def save_with_image(product, content: bytes, filename: str, product_id: int | None = None,
                    expected_path: str | None = None, writer=None):
    extension = validate_image(content, filename)
    digest = hashlib.sha256(content).hexdigest()
    # Serialize image work only. Other APIs can run while inference is in progress.
    with image_processing.processing_lock:
        fields = product.model_dump(exclude_unset=True)
        previous_setting = False
        if product_id is not None:
            with services.connection_scope() as connection:
                previous_setting = services.get_product(product_id, connection).background_removal
        background_removal = fields.get("background_removal", previous_setting)
        url = reusable_url(product_id, digest, background_removal) if product_id is not None else None
        processed = metrics = None
        if url is None:
            processed, metrics = image_processing.normalize_image(content, background_removal)
            validate_image(processed, "processed.png")
            stem = uuid4().hex
            name, source_name = stem+".png", stem+"."+extension
            url = "/media/product-images/"+name
        payload = product.model_copy(update={"image_path": url})
        created = []
        def write_new(path, data):
            path.parent.mkdir(parents=True, exist_ok=True)
            safe_file(path.parent, path.name)
            with path.open("xb") as stream:
                created.append(path)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        try:
            with services.connection_scope() as connection:
                connection.execute("BEGIN IMMEDIATE")
                if product_id is not None:
                    current = services.get_product(product_id, connection)
                    if expected_path is not None and current.image_path != expected_path:
                        raise HTTPException(409, "画像が更新されています。再読み込みしてから操作してください。")
                    if "background_removal" not in fields and current.background_removal != previous_setting:
                        raise HTTPException(409, "背景除去設定が更新されています。再読み込みしてから操作してください。")
                if processed is not None:
                    write_new(image_directory()/name, processed)
                    write_new(image_directory()/".sources"/source_name, content)
                if (product_id is not None and expected_path is not None
                        and current.image_path == url
                        and (not fields or fields == {"background_removal": current.background_removal})):
                    result = current
                elif writer is not None:
                    result = writer(connection, product, url, product_id)
                elif product_id is None:
                    result = services.create_product(payload, connection)
                else:
                    result = services.update_product(product_id, payload, connection)
                if processed is not None:
                    metadata = {"product_id":result.id,"pipeline":image_processing.pipeline_version(background_removal),
                                "background_removal":background_removal,
                                "output_name":name,"source_name":source_name,"source_sha256":digest,
                                "output_sha256":hashlib.sha256(processed).hexdigest(),"metrics":metrics}
                    write_new(image_directory()/".metadata"/(stem+".json"),
                              json.dumps(metadata, ensure_ascii=False).encode("utf-8"))
            return result
        except BaseException:
            for path in reversed(created):
                path.unlink(missing_ok=True)
            raise


async def queued_image_work(request: Request, function, *args):
    # Wait before borrowing a shared Web worker, so queued images cannot starve GET APIs.
    async with request.app.state.product_image_gate:
        return await run_in_threadpool(function, *args)


async def uploaded_product(request: Request, model, product_id=None, writer=None):
    product, content, filename = await read_image_form(request, model)
    try:
        return await queued_image_work(request, save_with_image, product, content, filename, product_id, None, writer)
    except services.ProductNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(507, "画像を保存できませんでした。保存先の空き容量と権限を確認してください。") from exc


@router.post("/api/products/with-image", response_model=ProductRead, status_code=201)
async def create_product_with_image(request: Request):
    return await uploaded_product(request, ProductCreate)


@router.patch("/api/products/{product_id}/with-image", response_model=ProductRead)
async def update_product_with_image(product_id: int, request: Request):
    return await uploaded_product(request, ProductUpdate, product_id)


@router.post("/api/products/{product_id}/reprocess-image", response_model=ProductRead)
async def reprocess_product_image(product_id: int, request: Request,
                                  options: ImageReprocessOptions | None = None):
    def reprocess():
        product, content, filename = reprocess_source(product_id)
        fields = options.model_dump(exclude_unset=True) if options is not None else {}
        writer = None
        if product.quantity_unit == "box":
            from .tobacco import save_image
            writer = save_image
        return save_with_image(ProductUpdate(**fields), content, filename, product_id, product.image_path, writer)
    try:
        return await queued_image_work(request, reprocess)
    except services.ProductNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(507, "画像を再加工できませんでした。保存先と元画像を確認してください。") from exc


@router.get("/media/product-images/previews/v1/{filename}.webp")
def read_product_preview(filename: str):
    from .image_previews import preview_file
    return FileResponse(preview_file(filename), media_type="image/webp",
                        headers={"X-Content-Type-Options": "nosniff",
                                 "Cache-Control": "public, max-age=31536000, immutable"})


@router.get("/media/product-images/{filename}")
def read_product_image(filename: str):
    if not IMAGE_NAME.fullmatch(filename):
        raise HTTPException(404, "画像が見つかりません。")
    directory = image_directory().resolve()
    path = (directory / filename).resolve()
    if path.parent != directory or not path.is_file():
        raise HTTPException(404, "画像が見つかりません。")
    media_type = {value[0]: value[1] for value in FORMATS.values()}[path.suffix[1:]]
    return FileResponse(path, media_type=media_type, filename=filename,
                        content_disposition_type="inline",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=31536000, immutable"})
