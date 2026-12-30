"""Small, read-only gallery derivatives. The source upload is never changed."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

THUMBNAIL_SIZE = (336, 264)
# Card photos are larger than detail-strip thumbnails, including HiDPI screens.
CARD_PHOTO_SIZE = (1280, 960)
CARD_PHOTO_QUALITY = 88
# Limit work on unusual uploads. JPEG draft decoding reduces large photos
# before allocating the full raster. Unsupported inputs retain the original.
MAX_DECODE_PIXELS = 24_000_000


def source_photo(upload_root, filename):
    """Resolve only existing files contained inside the upload directory."""
    root = Path(upload_root).resolve()
    try:
        # Backslashes are not valid directory separators in a public URL.
        if "\\" in filename or "\x00" in filename:
            return None
        path = (root / filename).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            return None
        return path
    except (OSError, RuntimeError, ValueError):
        return None


@lru_cache(maxsize=256)
def cached_thumbnail(path, mtime_ns, size):
    """Return small JPEG bytes, cached in bounded worker memory.

    Modification time and source size are part of the key so replacing a
    file does not leave its old derivative in use. No Render disk writes.
    """
    return _jpeg_derivative(path, THUMBNAIL_SIZE, 82)


@lru_cache(maxsize=96)
def cached_card_photo(path, mtime_ns, size):
    """High-quality card JPEG, or None when the original is preferable.

    Separate bounded cache: browsing cards cannot evict detail thumbnails.
    Keep transparency/animation and don't send a derivative larger than its source.
    """
    data = _jpeg_derivative(path, CARD_PHOTO_SIZE, CARD_PHOTO_QUALITY,
                            preserve_card_appearance=True)
    return data if data is not None and len(data) < size else None


def _jpeg_derivative(path, bounds, quality, *, preserve_card_appearance=False):
    with Image.open(path) as original:
        if preserve_card_appearance and (getattr(original, "is_animated", False)
                or "A" in original.getbands() or "transparency" in original.info
                or original.mode not in ("RGB", "L")):
            return None
        original.draft("RGB", (bounds[0] * 2, bounds[1] * 2))
        if original.width * original.height > MAX_DECODE_PIXELS:
            raise OSError("Image too large for thumbnail")
        photo = ImageOps.exif_transpose(original)
        photo.thumbnail(bounds, Image.Resampling.LANCZOS)
        icc_profile = photo.info.get("icc_profile") if preserve_card_appearance and photo.mode == "RGB" else None
        if photo.mode in ("RGBA", "LA") or "transparency" in photo.info:
            rgba = photo.convert("RGBA")
            background = Image.new("RGB", rgba.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            photo = background
        elif photo.mode != "RGB":
            photo = photo.convert("RGB")
        out = BytesIO()
        options = {"quality": quality, "optimize": True}
        if icc_profile:
            options["icc_profile"] = icc_profile
        photo.save(out, format="JPEG", **options)
        return out.getvalue()
