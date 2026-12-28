"""Side-effect-free import; CPU U2Net processing and explicit model setup."""

from io import BytesIO
import hashlib
import os
from pathlib import Path
import threading
from urllib.request import urlopen
from uuid import uuid4

from PIL import Image, ImageChops, ImageOps

from . import db


PIPELINE_VERSION = "u2net-whiteedge-alpha10-750x1000-pad2-v2"
PRESERVE_PIPELINE_VERSION = "keep-original-750x1000-pad2-v1"
CANVAS_SIZE = (750, 1000)
PADDING = 2
MODEL_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx"
MODEL_MD5 = "60024c5c889badc19c04ad937298a77b"
processing_lock = threading.Lock()
_session = None
_session_path = None


class ImageProcessingError(ValueError):
    pass


def model_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "md5").hexdigest()


def model_directory() -> Path:
    return db.DB_PATH.parent / "image-models"


def prepare_model(directory: Path) -> Path:
    """Explicit setup only; requests never download a missing model."""
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "u2net.onnx"
    if target.exists():
        if target.is_symlink() or model_digest(target) != MODEL_MD5:
            raise ImageProcessingError("既存モデルの検証に失敗しました。保存先を確認してください。")
        return target
    temporary = directory / (uuid4().hex + ".part")
    try:
        digest = hashlib.md5()
        with urlopen(MODEL_URL, timeout=60) as response, temporary.open("xb") as stream:
            while chunk := response.read(1024 * 1024):
                stream.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != MODEL_MD5:
            raise ImageProcessingError("モデルのチェックサムが一致しません。")
        # Never replace a model another setup process has just installed.
        if target.exists():
            return prepare_model(directory)
        temporary.rename(target)
        return target
    finally:
        temporary.unlink(missing_ok=True)


def get_session():
    global _session, _session_path
    path = model_directory().resolve() / "u2net.onnx"
    if _session is not None and _session_path == path:
        return _session
    if not path.is_file() or path.is_symlink():
        raise ImageProcessingError("画像加工モデルが未配置です。READMEの初期セットアップを確認してください。")
    if model_digest(path) != MODEL_MD5:
        raise ImageProcessingError("画像加工モデルの検証に失敗しました。")
    # Constrain rembg/Numba caches before importing them; no user-home cache writes.
    os.environ["U2NET_HOME"] = str(path.parent)
    cache = path.parent / "numba-cache"
    cache.mkdir(exist_ok=True)
    cache_name = str(cache.resolve())
    if os.name == "nt" and not cache_name.startswith("\\\\?\\"):
        cache_name = "\\\\?\\UNC\\"+cache_name[2:] if cache_name.startswith("\\\\") else "\\\\?\\"+cache_name
    os.environ["NUMBA_CACHE_DIR"] = cache_name
    try:
        import onnxruntime as ort
        from rembg import new_session
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        session = new_session("u2net", providers=["CPUExecutionProvider"], sess_opts=options)
    except Exception as exc:
        raise ImageProcessingError("画像加工モデルを読み込めませんでした。依存関係とモデルを確認してください。") from exc
    _session, _session_path = session, path
    return session


def remove_background(image: Image.Image) -> Image.Image:
    session = get_session()
    from rembg import remove
    return remove(image, session=session).convert("RGBA")


def refine_white_background(original: Image.Image, cutout: Image.Image) -> Image.Image:
    """Preserve reflective can surfaces using border-connected white background.

    Only use this cue when all corners are near-white, and a connected component
    agrees with U2Net's foreground. It never returns an unprocessed opaque image.
    """
    import numpy as np
    from scipy import ndimage
    rgb = np.asarray(original.convert("RGB"))
    corners = rgb[[0,0,-1,-1],[0,-1,0,-1]].astype(int)
    if np.any(corners.min(axis=1)<230) or np.any(np.ptp(corners,axis=1)>25):
        return cutout
    predicted = np.asarray(cutout.getchannel("A"))
    original_alpha = np.asarray(original.getchannel("A"))
    white = (rgb.min(axis=2)>=230) & (np.ptp(rgb,axis=2)<=25)
    traversable = white & (predicted<128)
    seeds = np.zeros(traversable.shape,dtype=bool)
    seeds[0,:]=traversable[0,:];seeds[-1,:]=traversable[-1,:]
    seeds[:,0]=traversable[:,0];seeds[:,-1]=traversable[:,-1]
    background = ndimage.binary_propagation(seeds,mask=traversable)
    labels, count = ndimage.label(~background & (original_alpha>10))
    if not count or not np.any(predicted>=128):
        return cutout
    overlap = np.bincount(labels[predicted>=128].ravel(),minlength=count+1)
    overlap[0]=0
    subject = ndimage.binary_fill_holes(labels==int(overlap.argmax())) & (original_alpha>10)
    ratio = np.count_nonzero(subject)/np.count_nonzero(predicted>=128)
    if not .8 <= ratio <= 1.6 or not np.any(~subject):
        return cutout
    result = original.copy()
    result.putalpha(Image.fromarray(np.where(subject,255,0).astype("uint8")))
    return result


def pipeline_version(background_removal: bool) -> str:
    return PIPELINE_VERSION if background_removal else PRESERVE_PIPELINE_VERSION


def normalize_image(content: bytes, background_removal: bool = True) -> tuple[bytes, dict]:
    """Called under processing_lock, before opening a DB write transaction."""
    try:
        with Image.open(BytesIO(content)) as source:
            original = ImageOps.exif_transpose(source).convert("RGBA")
        if not original.getchannel("A").getbbox():
            raise ImageProcessingError("画像に被写体がありません。別の画像を選択してください。")
        if background_removal:
            cutout = remove_background(original)
            if cutout.size != original.size:
                raise ImageProcessingError("背景除去結果の寸法が不正です。")
            cutout = refine_white_background(original, cutout)
            # Keep any transparency already supplied; never resurrect transparent pixels.
            cutout.putalpha(ImageChops.multiply(cutout.getchannel("A"), original.getchannel("A")))
            alpha = cutout.getchannel("A")
            bbox = alpha.point(lambda value: 255 if value > 10 else 0).getbbox()
            if bbox is None or alpha.getextrema()[0] == 255 or min(bbox[2]-bbox[0], bbox[3]-bbox[1]) < 2:
                raise ImageProcessingError("背景や被写体を正常に判別できませんでした。別の画像を選択してください。")
        else:
            # OFF preserves the complete source, including white background and transparent margins.
            # Neither the model nor foreground heuristics run on this path.
            cutout = original
            bbox = (0, 0, original.width, original.height)
        subject = cutout.crop(bbox)
        scale = min((CANVAS_SIZE[0]-2*PADDING)/subject.width,
                    (CANVAS_SIZE[1]-2*PADDING)/subject.height)
        size = (max(1, round(subject.width*scale)), max(1, round(subject.height*scale)))
        subject = subject.resize(size, Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", CANVAS_SIZE, (0,0,0,0))
        position = ((CANVAS_SIZE[0]-size[0])//2, (CANVAS_SIZE[1]-size[1])//2)
        canvas.alpha_composite(subject, position)
        output = BytesIO()
        canvas.save(output, format="PNG")
        return output.getvalue(), {"source_size":list(original.size), "crop_bbox":list(bbox),
                                   "subject_size":list(size), "position":list(position),
                                   "canvas_size":list(CANVAS_SIZE),
                                   "background_removal":background_removal}
    except ImageProcessingError:
        raise
    except Exception as exc:
        raise ImageProcessingError("画像加工に失敗しました。商品情報と既存画像は変更していません。") from exc


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="公式U2Netモデルの初期セットアップ")
    parser.add_argument("--download-model", action="store_true", required=True)
    parser.add_argument("--warmup", action="store_true")
    arguments = parser.parse_args()
    model = prepare_model(model_directory())
    print(model, flush=True)
    if arguments.warmup:
        with processing_lock:
            get_session()
        print("CPU U2Net model and compilation cache verified.", flush=True)
