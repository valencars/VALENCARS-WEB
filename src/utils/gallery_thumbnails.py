"""Small, read-only gallery derivatives. The source upload is never changed."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

THUMBNAIL_SIZE = (336, 264)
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
    with Image.open(path) as original:
        original.draft("RGB", (THUMBNAIL_SIZE[0] * 2, THUMBNAIL_SIZE[1] * 2))
        if original.width * original.height > MAX_DECODE_PIXELS:
            raise OSError("Image too large for thumbnail")
        photo = ImageOps.exif_transpose(original)
        photo.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
        if photo.mode in ("RGBA", "LA") or "transparency" in photo.info:
            rgba = photo.convert("RGBA")
            background = Image.new("RGB", rgba.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            photo = background
        elif photo.mode != "RGB":
            photo = photo.convert("RGB")
        out = BytesIO()
        photo.save(out, format="JPEG", quality=82, optimize=True)
        return out.getvalue()
