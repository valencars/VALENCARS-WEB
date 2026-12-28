"""Run from repo root: PYTHONPATH=src python -m unittest discover -s tests."""
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

# No live database is used. On machines without mysqlclient's native library,
# stub only the extension constructor; model reads are patched below.
try:
    import flask_mysqldb
except ImportError:
    sys.modules["flask_mysqldb"] = types.SimpleNamespace(MySQL=lambda app: None)

os.environ.setdefault("JWT_KEY", "gallery-test-only")
import app as web
from utils.gallery_thumbnails import cached_thumbnail, source_photo


class GalleryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.uploads = self.root / "uploads"
        self.car_dir = self.uploads / "98"
        self.car_dir.mkdir(parents=True)
        self.disk_patch = patch.object(web, "DISCO_RENDER", str(self.root))
        self.disk_patch.start()
        self.addCleanup(self.disk_patch.stop)
        self.addCleanup(cached_thumbnail.cache_clear)
        web.app.config.update(TESTING=True, SECRET_KEY="gallery-test-only")
        self.client = web.app.test_client()

    def photo(self, name, color="blue"):
        p = self.car_dir / name
        image = Image.new("RGB", (1920, 1440), color)
        ImageDraw.Draw(image).text((40, 40), name, fill="white")
        image.save(p, quality=95)
        return p

    def test_derivative_and_conditional_cache_does_not_change_master(self):
        master = self.photo("angle one.jpg")
        original = master.read_bytes()
        url = "/miniaturas/98/angle%20one.jpg"
        first = self.client.get(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.mimetype, "image/jpeg")
        with Image.open(io.BytesIO(first.data)) as img:
            self.assertLessEqual(img.width, 336)
            self.assertLessEqual(img.height, 264)
        self.assertLess(len(first.data), len(original))
        self.assertEqual(master.read_bytes(), original)
        with self.client.get("/uploads/98/angle%20one.jpg") as response:
            self.assertEqual(response.data, original)
        second = self.client.get(url, headers={"If-None-Match": first.headers["ETag"]})
        self.assertEqual(second.status_code, 304)
        self.assertEqual(second.data, b"")
        self.assertGreaterEqual(cached_thumbnail.cache_info().hits, 1)
        self.photo("angle one.jpg", "red")
        changed = self.client.get(url, headers={"If-None-Match": first.headers["ETag"]})
        self.assertEqual(changed.status_code, 200)
        self.assertNotEqual(first.headers["ETag"], changed.headers["ETag"])

    def test_transparent_png_and_exif(self):
        p = self.car_dir / "alpha.png"
        Image.new("RGBA", (1000, 500), (10, 20, 30, 0)).save(p)
        with Image.open(io.BytesIO(self.client.get("/miniaturas/98/alpha.png").data)) as image:
            self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        p = self.car_dir / "rotated.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (1000, 500), "green").save(p, exif=exif)
        with Image.open(io.BytesIO(self.client.get("/miniaturas/98/rotated.jpg").data)) as image:
            self.assertGreater(image.height, image.width)

    def test_missing_unsafe_and_unsupported_paths(self):
        outside = self.root / "outside.jpg"
        outside.write_bytes(b"private")
        (self.car_dir / "symlink.jpg").symlink_to(outside)
        for filename in ("../outside.jpg", "98/symlink.jpg", "/etc/passwd", "98\\outside.jpg"):
            self.assertIsNone(source_photo(self.uploads, filename))
        self.assertEqual(self.client.get("/miniaturas/98/not-found.jpg").status_code, 404)
        self.assertEqual(self.client.get("/miniaturas/98/symlink.jpg").status_code, 404)
        (self.car_dir / "unsupported.txt").write_text("not an image")
        response = self.client.get("/miniaturas/98/unsupported.txt")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/uploads/98/unsupported.txt")

    def test_detail_renders_order_and_original_urls(self):
        values = {"id": 98, "marca": "Renault", "modelo": "Clio", "anio": 2026,
                  "kilometros": 22000, "combustible": "Gasolina",
                  "precio_contado": 16900, "precio_financiado": 16900}
        photos = [("98/second.jpg",), ("98/first.jpg",), (None,)]
        with patch.object(web.ModelUser, "obtener_coche", return_value=(list(values.values()), list(values))), \
             patch.object(web.ModelUser, "obtener_fotos", return_value=photos):
            html = self.client.get("/coche/98").get_data(as_text=True)
            self.assertIn('id="main-car-image" src="/uploads/98/second.jpg"', html)
            self.assertIn('data-full-src="/uploads/98/first.jpg"', html)
            self.assertLess(html.index('/miniaturas/98/second.jpg'), html.index('/miniaturas/98/first.jpg'))
            self.assertIn('loading="lazy"', html)
            self.assertIn('src=this.dataset.fullSrc', html)
            self.assertIn('data-full-src="/static/img/no_image.webp"', html)
        with patch.object(web.ModelUser, "obtener_coche", return_value=(list(values.values()), list(values))), \
             patch.object(web.ModelUser, "obtener_fotos", return_value=[]):
            html = self.client.get("/coche/98").get_data(as_text=True)
            self.assertIn('id="main-car-image" src="/static/img/no_image.webp"', html)
            self.assertNotIn('class="car-thumb"', html)


if __name__ == "__main__":
    unittest.main()
