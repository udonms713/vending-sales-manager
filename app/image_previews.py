"""Versioned, disk-cached list images. Managed originals have immutable UUID URLs."""
from io import BytesIO
import os
import threading
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image, ImageOps

VERSION = 'v1'
# The largest list slot is about 80 CSS px: retain detail at 3x phone density.
SIZE = (240, 320)
_locks = [threading.Lock() for _ in range(64)]


def preview_file(filename):
    from .product_images import IMAGE_NAME, image_directory, safe_file
    if not IMAGE_NAME.fullmatch(filename):
        raise HTTPException(404, '画像が見つかりません。')
    directory = image_directory()
    source = safe_file(directory, filename)
    if not source.is_file():
        raise HTTPException(404, '画像が見つかりません。')
    cache = directory / '.previews' / VERSION
    target = safe_file(cache, filename + '.webp')
    with _locks[int(filename[:8], 16) % len(_locks)]:
        if target.is_file():
            return target
        # Only the first request for a version/UUID decodes and resizes. Upload
        # and background reprocessing issue a new UUID, hence a new preview URL.
        with Image.open(source) as image:
            image = ImageOps.exif_transpose(image).convert('RGBA')
            image.thumbnail(SIZE, Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, 'WEBP', quality=85, method=4, exact=True)
        cache.mkdir(parents=True, exist_ok=True)
        safe_file(cache, target.name)
        temporary = safe_file(cache, uuid4().hex + '.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(output.getvalue());stream.flush();os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return target
