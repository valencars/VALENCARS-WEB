"""Generate the public commercial vehicle sheet directly from the listing."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
import logging
import re
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo
from PIL import Image, ImageOps
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Paragraph
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.graphics import renderPDF

LOG = logging.getLogger(__name__)
W, H = A4
M = 38
WIDTH = W - 2*M
BLACK = '#141414'
GRAY = '#62666A'
GOLD = '#9D7E40'

def text(c, value, x, y, size=10, bold=False, color=BLACK, right=False):
    c.setFillColor(HexColor(color))
    c.setFont('Helvetica-Bold' if bold else 'Helvetica', size)
    (c.drawRightString if right else c.drawString)(x, y, str(value))

def rect(c, x, y, w, h, fill, border=None):
    c.setFillColor(HexColor(fill))
    c.setStrokeColor(HexColor(border or fill))
    c.rect(x, y, w, h, fill=1, stroke=bool(border))

def line(c, y, color='#DDDDDA'):
    c.setStrokeColor(HexColor(color))
    c.setLineWidth(.7)
    c.line(M, y, W-M, y)

def value(v):
    return str(v).strip() if v is not None and str(v).strip() else 'No indicado'

def number(v, unit=''):
    try:
        n = Decimal(str(v))
        if not n.is_finite():
            raise InvalidOperation
        result = format(n, ',.0f' if n == n.to_integral_value() else ',.2f')
        return result.replace(',', '_').replace('.', ',').replace('_', '.') + unit
    except (InvalidOperation, ValueError, TypeError):
        return 'No indicado'

def paragraph(content, size=10, leading=14, bold=False, color=BLACK):
    safe = escape(str(content)).replace('\r\n', '\n').replace('\r', '\n').replace('\n', '<br/>')
    return Paragraph(safe, ParagraphStyle('p', fontName='Helvetica-Bold' if bold else 'Helvetica',
                       fontSize=size, leading=leading, textColor=HexColor(color),
                       splitLongWords=True))

def image_for_pdf(path):
    if not path or not Path(path).is_file():
        return None
    try:
        with Image.open(path) as source:
            im = ImageOps.exif_transpose(source)
            im.thumbnail((1800, 1800))
            return ImageReader(im.copy())
    except (OSError, ValueError, Image.DecompressionBombError):
        LOG.warning('No se pudo leer una imagen para una ficha comercial')
        return None

def draw_image(c, im, x, y, w, h):
    iw, ih = im.getSize()
    scale = min(w/iw, h/ih)
    dw, dh = iw*scale, ih*scale
    c.drawImage(im, x+(w-dw)/2, y+(h-dh)/2, dw, dh, mask='auto')

def photo_for_listing(photos, uploads_dir):
    root = Path(uploads_dir).resolve()
    for entry in photos:
        if not entry or not entry[0]:
            continue
        rel = str(entry[0]).replace('\\', '/')
        path = (root / rel).resolve()
        if path.is_relative_to(root):
            im = image_for_pdf(path)
            if im is not None:
                return im
    return None

def create_vehicle_pdf(data, photos, uploads_dir, logo_path, no_image_path):
    result = BytesIO()
    c = canvas.Canvas(result, pagesize=A4)
    title = ' '.join(str(data.get(k) or '').strip() for k in ('marca','modelo')).strip() or 'Vehículo'
    c.setTitle('Ficha comercial | ' + title + ' | VALENCARS')
    c.setAuthor('VALENCARS 2000 S.L.')
    emitted = datetime.now(ZoneInfo('Europe/Madrid')).strftime('%d/%m/%Y')
    ref = str(data['id'])
    url = 'https://www.valencars.net/coche/' + ref
    logo = image_for_pdf(logo_path)
    page = 1

    def header():
        rect(c, 0, H-8, W, 8, BLACK)
        if logo:
            rect(c, M, H-50, 35, 35, BLACK)
            draw_image(c, logo, M+2, H-48, 31, 31)
        text(c, 'VALENCARS', M+(44 if logo else 0), H-39, 23, True)
        text(c, 'FICHA COMERCIAL DEL VEHÍCULO', W-M, H-27, 9, True, right=True)
        text(c, emitted + '  |  Ref. ' + ref, W-M, H-42, 9, color=GRAY, right=True)
        line(c, H-58, GOLD)

    def footer():
        line(c, 39)
        text(c, 'Ficha informativa. Precio, disponibilidad y condiciones sujetos a confirmación.', M, 23, 7.5, color=GRAY)
        text(c, str(page), W-M, 23, 8, color=GRAY, right=True)

    def next_page():
        nonlocal page
        footer()
        c.showPage()
        page += 1
        header()

    def contact(y):
        text(c, 'VALENCARS 2000 S.L.', M, y, 11, True)
        text(c, 'Av. de Ecuador 56 · Benicalap, Valencia', M, y-15, 9, color=GRAY)
        text(c, '608 40 30 84  ·  admin@valencars.net', M, y-30, 9, color=GRAY)
        text(c, 'www.valencars.net', M, y-45, 9, True)
        code = qr.QrCodeWidget(url)
        b = code.getBounds()
        s = 60
        d = Drawing(s, s, transform=[s/(b[2]-b[0]), 0, 0, s/(b[3]-b[1]), 0, 0])
        d.add(code)
        renderPDF.draw(d, c, W-M-s, y-43)
        c.linkURL(url, (W-M-s, y-43, W-M, y+17), relative=0)
        text(c, 'Ver anuncio', W-M, y-53, 8, color=GRAY, right=True)

    header()
    name = paragraph(title, 24, 27, True)
    _, nh = name.wrap(WIDTH, H)
    name.drawOn(c, M, H-75-nh)
    y = H-75-nh-18
    subtitle = paragraph(value(data.get('anio'))+'  ·  Vehículo de ocasión', 10, 12, color=GRAY)
    _, sh = subtitle.wrap(WIDTH, H)
    subtitle.drawOn(c, M, y-sh)
    y -= sh+12
    main = photo_for_listing(photos, uploads_dir)
    if main is None:
        main = image_for_pdf(no_image_path)
    # Keep portrait and landscape photos fully visible without stretching or cropping.
    description = str(data.get('descripcion') or '').strip()
    photo_h = min(250 if description else 320, max(150, y-335))
    if main is None:
        photo_h = min(photo_h, 150)
    if main:
        rect(c, M, y-photo_h, WIDTH, photo_h, '#F5F5F3')
        draw_image(c, main, M, y-photo_h, WIDTH, photo_h)
    else:
        rect(c, M, y-photo_h, WIDTH, photo_h, '#F5F5F3')
        text(c, 'Fotografía no disponible', M+15, y-photo_h/2, 11, color=GRAY)
    y -= photo_h+12
    tax_text = title + ' ' + description
    # Listings have no structured tax field: only carry over explicit "sin IVA" wording.
    plus_tax = bool(re.search(r'\+\s*(?:el\s+)?i\.?v\.?a\.?\b|\bsin\s+i\.?v\.?a\.?\b|\biva\s+no\s+incluido\b|\biva\s+aparte\b', tax_text, re.I))
    price_h = 78
    rect(c, M, y-price_h, WIDTH, price_h, BLACK)
    text(c, 'PRECIO AL CONTADO', M+16, y-22, 9, True, '#D6C18F')
    text(c, number(data.get('precio_contado'), ' €'), M+16, y-52, 28, True, '#FFFFFF')
    c.setStrokeColor(HexColor('#4C4C4C'))
    c.line(M+WIDTH*.56, y-13, M+WIDTH*.56, y-65)
    text(c, 'PRECIO FINANCIADO', M+WIDTH*.61, y-22, 9, True, '#D6C18F')
    text(c, number(data.get('precio_financiado'), ' €'), M+WIDTH*.61, y-50, 19, True, '#FFFFFF')
    if plus_tax:
        text(c, 'El anuncio indica precio sin IVA; consultar desglose y total.', M+16, y-68, 8, False, '#FFFFFF')
    y -= price_h+24
    text(c, 'Características del vehículo', M, y, 14, True)
    y -= 14
    specs = [('Año', value(data.get('anio'))), ('Kilometraje', number(data.get('kilometros'), ' km')),
             ('Potencia', number(data.get('motor'), ' CV')), ('Combustible', value(data.get('combustible'))),
             ('Cambio', value(data.get('cambio'))), ('Puertas', value(data.get('puertas'))),
             ('Plazas', value(data.get('plazas'))), ('Estado', value(data.get('estado')))]
    cellw = WIDTH/4
    for start in range(0, len(specs), 4):
        content = [paragraph(v, 10, 12, True) for _,v in specs[start:start+4]]
        heights = [p.wrap(cellw-20, H)[1] for p in content]
        rowh = max(46, max(heights)+31)
        for i, ((label, _), p, ph) in enumerate(zip(specs[start:start+4], content, heights)):
            x = M+i*cellw
            rect(c, x, y-rowh, cellw, rowh, '#F7F7F5', '#DFDFDB')
            text(c, label.upper(), x+10, y-15, 8, color=GRAY)
            p.drawOn(c, x+10, y-25-ph)
        y -= rowh
    y -= 28
    if y < 112:
        next_page()
        y = H-90
    contact(y)
    y -= 73
    if description:
        remaining = paragraph(description, 10, 14)
        # Preserve long descriptions with automatic continuation pages.
        while remaining:
            if y < 105:
                next_page()
                y = H-85
            text(c, 'Descripción' if page == 1 else 'Descripción del vehículo', M, y, 14, True)
            y -= 18
            _, ph = remaining.wrap(WIDTH, H)
            if ph <= y-54:
                remaining.drawOn(c, M, y-ph)
                break
            parts = remaining.split(WIDTH, y-54)
            if not parts:
                next_page()
                y = H-85
                continue
            first = parts[0]
            _, fh = first.wrap(WIDTH, H)
            first.drawOn(c, M, y-fh)
            remaining = parts[1] if len(parts)>1 else None
            if remaining:
                next_page()
                y = H-85
    footer()
    c.save()
    result.seek(0)
    return result
