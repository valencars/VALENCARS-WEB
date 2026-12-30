"""Run from repo root: PYTHONPATH=src python -m unittest discover -s tests."""
import io
import json
from contextlib import ExitStack
from html.parser import HTMLParser
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageCms, ImageDraw

# No live database is used. On machines without mysqlclient's native library,
# stub only the extension constructor; model reads are patched below.
try:
    import flask_mysqldb
except ImportError:
    sys.modules["flask_mysqldb"] = types.SimpleNamespace(MySQL=lambda app: None)

os.environ.setdefault("JWT_KEY", "gallery-test-only")
import app as web
from utils.gallery_thumbnails import cached_card_photo, cached_thumbnail, source_photo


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
        self.addCleanup(cached_card_photo.cache_clear)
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

    def test_card_derivative_cache_and_master(self):
        master = self.photo("card angle.jpg")
        original = master.read_bytes()
        url = "/fotos-tarjeta/98/card%20angle.jpg"
        first = self.client.get(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.mimetype, "image/jpeg")
        with Image.open(io.BytesIO(first.data)) as img:
            self.assertEqual(img.size, (1280, 960))
        self.assertLess(len(first.data), len(original))
        self.assertEqual(master.read_bytes(), original)
        with self.client.get("/uploads/98/card%20angle.jpg") as response:
            self.assertEqual(response.data, original)
        second = self.client.get(url, headers={"If-None-Match": first.headers["ETag"]})
        self.assertEqual(second.status_code, 304)
        self.assertEqual(second.data, b"")
        self.assertGreaterEqual(cached_card_photo.cache_info().hits, 1)
        self.assertEqual(cached_thumbnail.cache_info().currsize, 0)
        self.photo("card angle.jpg", "red")
        changed = self.client.get(url, headers={"If-None-Match": first.headers["ETag"]})
        self.assertEqual(changed.status_code, 200)
        self.assertNotEqual(first.headers["ETag"], changed.headers["ETag"])

    def test_card_portrait_and_original_fallback(self):
        portrait = self.car_dir / "portrait.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (1920, 1440), "green").save(portrait, quality=95, exif=exif)
        with Image.open(io.BytesIO(self.client.get("/fotos-tarjeta/98/portrait.jpg").data)) as image:
            self.assertEqual(image.size, (720, 960))
            self.assertIsNone(image.getexif().get(274))
        # Keep the RGB color profile in a representative compressed photo.
        rgb = self.car_dir / "profile.jpg"
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        Image.new("RGB", (1920, 1440), "blue").save(rgb, quality=95, icc_profile=icc)
        with Image.open(io.BytesIO(self.client.get("/fotos-tarjeta/98/profile.jpg").data)) as image:
            self.assertEqual(image.info["icc_profile"], icc)
            self.assertEqual(image.size, (1280, 960))

        # Already-light WebP files and transparent photos should not grow or change.
        for name, mode, color in (("small.webp", "RGB", "blue"),
                                  ("alpha.png", "RGBA", (12, 34, 56, 90))):
            path = self.car_dir / name
            Image.new(mode, (100, 80), color).save(path)
            with self.client.get("/fotos-tarjeta/98/" + name) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data, path.read_bytes())
        animated = self.car_dir / "animated.gif"
        Image.new("RGB", (100, 80), "blue").save(
            animated, save_all=True, append_images=[Image.new("RGB", (100, 80), "red")],
            duration=100, loop=0)
        with self.client.get("/fotos-tarjeta/98/animated.gif") as response:
            self.assertEqual(response.data, animated.read_bytes())

    def test_card_route_missing_unsafe_and_unsupported(self):
        outside = self.root / "outside.jpg"
        outside.write_bytes(b"private")
        (self.car_dir / "symlink.jpg").symlink_to(outside)
        for name in ("not-found.jpg", "symlink.jpg", "..%2f..%2foutside.jpg"):
            self.assertEqual(self.client.get("/fotos-tarjeta/98/" + name).status_code, 404)
        unsupported = self.car_dir / "unknown.jpg"
        unsupported.write_bytes(b"unsupported data")
        with self.client.get("/fotos-tarjeta/98/unknown.jpg") as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data, unsupported.read_bytes())

    def test_catalogue_and_featured_card_urls_order_and_pagination(self):
        cars = [
            (98, "Renault", "Clio", 16900, 2026, "Gasolina", "98/second.jpg", 22000, "Manual"),
            (99, "Seat", "Ibiza", 9900, 2020, "Gasolina", None, 45000, "Manual"),
            (100, "Ford", "Transit", 19900, 2021, "Diesel", r"100\legacy.jpg", 35000, "Manual"),
            (101, "Audi", "Q3", 17900, 2018, "Diesel", "101/sole.jpg", 150000, "Automatico"),
        ]
        rows = [(98, r"98\second angle.jpg"), (98, "98/first.jpg"),
                (98, None), (101, "101/sole.jpg")]
        cursor = Mock()
        cursor.fetchall.return_value = rows
        db = Mock()
        db.connection.cursor.return_value = cursor
        result = {"coches": cars, "total_pages": 2, "total_count": 19}
        expected = [
            ["/fotos-tarjeta/98/second%20angle.jpg", "/fotos-tarjeta/98/first.jpg"],
            ["/static/img/no_image.webp"],
            ["/fotos-tarjeta/100/legacy.jpg"],
            ["/fotos-tarjeta/101/sole.jpg"],
        ]

        class CardMarkup(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls = []
                self.sources = []
                self.arrows = []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if "data-gallery" in attrs:
                    self.urls.append(json.loads(attrs["data-images"]))
                if tag == "img" and attrs.get("src", "").startswith(("/fotos-tarjeta/", "/static/img/no_image.webp")):
                    self.sources.append((attrs["src"], attrs.get("loading"), attrs.get("decoding")))
                if tag == "button" and "gallery-arrow" in attrs.get("class", ""):
                    self.arrows.append(attrs["class"])

        with ExitStack() as stack:
            stack.enter_context(patch.object(web, "db", db))
            query = stack.enter_context(patch.object(
                web.ModelUser, "obtener_coches_con_foto_principal_paginados", return_value=result))
            for method in ("obtener_marcas_unicas", "obtener_combustibles_unicos",
                           "obtener_tipos_unicos", "obtener_cambios_unicos"):
                stack.enter_context(patch.object(web.ModelUser, method, return_value=[]))
            for endpoint, per_page in (("/catalogo?page=2&marca=Renault", 15), ("/", 4)):
                cursor.reset_mock()
                response = self.client.get(endpoint)
                self.assertEqual(response.status_code, 200)
                kwargs = query.call_args.kwargs
                self.assertEqual(kwargs["per_page"], per_page)
                if per_page == 15:
                    self.assertEqual(kwargs["page"], 2)
                    self.assertEqual(kwargs["marca"], "Renault")
                else:
                    self.assertEqual(kwargs["page"], 1)
                    self.assertIn("random_seed", kwargs)
                sql, ids = cursor.execute.call_args.args
                self.assertIn("ORDER BY coche_id, orden ASC, id ASC", sql)
                self.assertEqual(ids, [98, 99, 100, 101])
                self.assertEqual(cursor.execute.call_count, 1)

                html = response.get_data(as_text=True)
                parser = CardMarkup()
                parser.feed(html)
                self.assertEqual(parser.urls, expected)
                self.assertEqual(parser.sources, [(urls[0], "lazy", "async") for urls in expected])
                self.assertEqual(parser.arrows, ["gallery-arrow gallery-prev", "gallery-arrow gallery-next"])
                self.assertIn("1 / 2", html)
                self.assertIn("image.src=images[current]", html)
                self.assertIn("current=(index+images.length)%images.length", html)
                self.assertIn("touchend", html)
                self.assertNotIn("/uploads/", html)
                self.assertNotIn("/miniaturas/", html)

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
