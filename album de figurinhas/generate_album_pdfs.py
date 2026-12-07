"""Generate the printable iClass sticker album and sticker sheets."""
import io
import sqlite3
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parent
PAGE_W, PAGE_H = 595.276, 841.89  # A4, points
MM = 72 / 25.4
# Four portrait stickers fit across an A4 sheet with printable side margins.
CARD_W, CARD_H = 45 * MM, 45 * 80.6 / 58 * MM
INK = (0.09, 0.16, 0.29)
TEAL = (0.08, 0.65, 0.65)
GRAY = (0.43, 0.49, 0.57)


def pdf_text(value):
    value = unicodedata.normalize("NFC", str(value))
    raw = value.encode("cp1252", errors="replace")
    return "(" + "".join("\\%03o" % b if b < 32 or b > 126 else "\\" + chr(b) if chr(b) in "()\\" else chr(b) for b in raw) + ")"


def rgb(color, stroke=False):
    return "%.3f %.3f %.3f %s" % (*color, "RG" if stroke else "rg")


def rect(x, y, w, h, color, stroke=None, line=1):
    s = f"{line} w\n{rgb(color)}\n{x:.2f} {y:.2f} {w:.2f} {h:.2f} re f\n"
    if stroke:
        s += f"{rgb(stroke, True)}\n{x:.2f} {y:.2f} {w:.2f} {h:.2f} re S\n"
    return s


def txt(x, y, value, size=10, color=INK, font="F1"):
    return f"BT /{font} {size:.2f} Tf {rgb(color)} 1 0 0 1 {x:.2f} {y:.2f} Tm {pdf_text(value)} Tj ET\n"


def centered(x, y, value, size=10, color=INK, font="F1"):
    # Approximate Helvetica width for centered labels.
    return txt(x - len(str(value)) * size * .25, y, value, size, color, font)


def load_cards():
    db = sqlite3.connect(ROOT / "db.sqlite3")
    db.row_factory = sqlite3.Row
    packs = {r["id"]: r["name"] for r in db.execute("SELECT id,name FROM plataforma_cardpack WHERE id<>3")}
    groups = {"Coleção iClass": []}
    for name in packs.values():
        groups[name] = []
    for row in db.execute("SELECT * FROM plataforma_carddefinition WHERE pack_id IS NULL OR pack_id<>3 ORDER BY pack_id,id"):
        img = row["uploaded_image"] or row["image"]
        path = ROOT / "media" / img
        if not path.is_file() and not row["uploaded_image"]:
            path = ROOT / "plataforma" / "static" / img
        if not path.is_file():
            print(f"Imagem ausente: carta {row['id']} ({row['name']})")
            continue
        source = Image.open(path).convert("RGB")
        source.thumbnail((600, 850))
        out = io.BytesIO()
        source.save(out, "JPEG", quality=88, optimize=True)
        card = {"id": row["id"], "name": row["name"], "rarity": row["rarity"], "image": out.getvalue()}
        (groups[packs[row["pack_id"]]] if row["pack_id"] else groups["Coleção iClass"]).append(card)
    db.close()
    order = ["Coleção iClass"] + list(packs.values())
    return [(name, groups[name]) for name in order if groups[name]]


def font_file(bold=False):
    path = Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf")
    if path.is_file():
        return str(path)
    return None


def cover_art(groups):
    width, height = 1240, 1754
    image = Image.new("RGB", (width, height))
    pix = image.load()
    top, bottom = (21, 35, 88), (12, 164, 174)
    for y in range(height):
        t = y / height
        color = tuple(int(top[i] * (1-t) + bottom[i] * t) for i in range(3))
        ImageDraw.Draw(image).line((0, y, width, y), fill=color)
    deco = Image.new("RGBA", image.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(deco)
    d.ellipse((-260, 420, 360, 1040), fill=(241, 102, 168, 95))
    d.ellipse((880, 270, 1510, 900), fill=(255, 193, 82, 90))
    d.ellipse((320, 1150, 980, 1810), fill=(93, 222, 197, 70))
    for i in range(45):
        x = (i * 191 + 73) % width
        y = (i * 293 + 41) % height
        r = 4 + i % 8
        d.regular_polygon((x, y, r), 4, rotation=45, fill=(255, 255, 255, 105))
    image = Image.alpha_composite(image.convert("RGBA"), deco)

    # Compose a small, rotated collage from the actual collection artwork.
    featured = [items[0] for _, items in groups if items]
    if featured:
        positions = [(-14, 65), (1025, 70), (30, 1320), (985, 1320), (435, 1430)]
        sizes = [(215, 300), (205, 286), (210, 292), (205, 286), (185, 258)]
        angles = [-13, 12, -10, 11, -5]
        for idx, card in enumerate(featured[:len(positions)]):
            art = Image.open(io.BytesIO(card["image"])).convert("RGB")
            art = art.resize(sizes[idx], Image.Resampling.LANCZOS).convert("RGBA")
            mask = Image.new("L", art.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, art.width-1, art.height-1), radius=18, fill=255)
            art.putalpha(mask)
            art = art.rotate(angles[idx], expand=True, resample=Image.Resampling.BICUBIC)
            shadow = Image.new("RGBA", art.size, (5, 12, 36, 130))
            shadow.putalpha(art.getchannel("A").filter(ImageFilter.GaussianBlur(15)))
            x, y = positions[idx]
            image.alpha_composite(shadow, (x+13, y+18))
            image.alpha_composite(art, (x, y))

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle((78, 535, 1162, 1150), radius=54, fill=(12, 23, 58, 185), outline=(255,255,255,90), width=3)
    image = Image.alpha_composite(image, overlay)
    draw = ImageDraw.Draw(image)
    title_font = ImageFont.truetype(font_file(True), 104) if font_file(True) else ImageFont.load_default()
    heading_font = ImageFont.truetype(font_file(True), 39) if font_file(True) else ImageFont.load_default()
    body_font = ImageFont.truetype(font_file(False), 32) if font_file(False) else ImageFont.load_default()
    author_font = ImageFont.truetype(font_file(True), 43) if font_file(True) else ImageFont.load_default()
    draw.text((620, 675), "iClass", font=title_font, fill=(255,255,255), anchor="mm", stroke_width=2, stroke_fill=(12,36,75))
    draw.rounded_rectangle((490, 766, 750, 777), radius=5, fill=(91,237,207))
    draw.text((620, 855), "ÁLBUM DE FIGURINHAS", font=heading_font, fill=(255,218,112), anchor="mm")
    draw.text((620, 930), "Aprender · criar · colecionar", font=body_font, fill=(226,243,255), anchor="mm")
    draw.text((620, 1040), "PROJETO AUTORAL", font=body_font, fill=(148,226,224), anchor="mm")
    draw.text((620, 1090), "Stefan Lucas", font=author_font, fill=(255,255,255), anchor="mm")
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=91, optimize=True)
    return out.getvalue(), width, height


def faded_card(card, opacity=0.20):
    art = Image.open(io.BytesIO(card["image"])).convert("RGB")
    white = Image.new("RGB", art.size, (255, 255, 255))
    pale = Image.blend(white, art, opacity)
    out = io.BytesIO()
    pale.save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue(), pale.width, pale.height


class PDF:
    def __init__(self):
        self.pages = []

    def add(self, content, images=()):
        self.pages.append((content, list(images)))

    def save(self, path):
        # Reserve the catalog, page tree and the two built-in fonts.
        out_objects = [None, b"<< /Type /Catalog /Pages 2 0 R >>", None,
                       b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                       b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
        kids = []
        for content, images in self.pages:
            image_refs = []
            for idx, (blob, width, height) in enumerate(images, 1):
                iid = len(out_objects)
                out_objects.append(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % (width, height, len(blob)) + blob + b"\nendstream")
                image_refs.append(f"/Im{idx} {iid} 0 R")
            page_id = len(out_objects)
            kids.append(f"{page_id} 0 R")
            stream_id = page_id + 1
            data = content.encode("cp1252", errors="replace")
            out_objects.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W:.2f} {PAGE_H:.2f}] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> /XObject << {' '.join(image_refs)} >> >> /Contents {stream_id} 0 R >>").encode())
            out_objects.append(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
        out_objects[2] = ("<< /Type /Pages /Kids [" + " ".join(kids) + f"] /Count {len(kids)} >>").encode()
        buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for i, obj in enumerate(out_objects[1:], 1):
            offsets.append(len(buf)); buf.extend(f"{i} 0 obj\n".encode()); buf.extend(obj); buf.extend(b"\nendobj\n")
        xref = len(buf)
        buf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
        for offset in offsets[1:]:
            buf.extend(f"{offset:010d} 00000 n \n".encode())
        buf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
        Path(path).write_bytes(buf)


def image_info(card):
    im = Image.open(io.BytesIO(card["image"]))
    return card["image"], im.width, im.height


def cover_page(groups):
    blob, width, height = cover_art(groups)
    return f"q {PAGE_W:.2f} 0 0 {PAGE_H:.2f} 0 0 cm /Im1 Do Q\n", [(blob, width, height)]


def album_slot_page(group, cards, start):
    s = rect(0, PAGE_H - 5, PAGE_W, 5, INK)
    s += rect(0, PAGE_H - 5, 175, 5, TEAL)
    label = group
    s += txt(34, PAGE_H - 42, "COLEÇÃO", 8, TEAL, "F2")
    s += txt(34, PAGE_H - 67, label, 19, INK, "F2")
    s += txt(465, PAGE_H - 44, "iClass", 13, TEAL, "F2")
    s += txt(456, PAGE_H - 57, "STEFAN LUCAS", 6, GRAY, "F2")
    s += f"0.82 0.86 0.90 RG 34 {PAGE_H-76:.2f} m 561 {PAGE_H-76:.2f} l S\n"
    images = []
    cols = 4
    left, top = 24, PAGE_H - 96
    cell_w, cell_h = (PAGE_W - 48) / cols, 245
    for i, card in enumerate(cards):
        row, col = divmod(i, cols)
        x = left + col * cell_w + (cell_w - CARD_W) / 2
        ytop = top - row * cell_h
        y = ytop - CARD_H
        images.append(faded_card(card))
        s += f"q {CARD_W:.2f} 0 0 {CARD_H:.2f} {x:.2f} {y:.2f} cm /Im{i+1} Do Q\n"
        s += f"0.73 0.79 0.85 RG 0.8 w [{2} {2}] 0 d {x:.2f} {y:.2f} {CARD_W:.2f} {CARD_H:.2f} re S [] 0 d\n"
        s += centered(x + CARD_W / 2, y + CARD_H / 2 - 2, "COLE AQUI", 6, (0.70, 0.75, 0.80), "F2")
        s += txt(x + 3, y + CARD_H - 12, f"{start+i:02d}", 7, INK, "F2")
        s += txt(x + CARD_W - 15, y + CARD_H - 12, card["rarity"], 7, TEAL, "F2")
        s += centered(x + CARD_W / 2, y - 13, card["name"], 7.2, INK, "F2")
    s += f"0.86 0.89 0.92 RG 34 30 m 561 30 l S\n"
    s += txt(34, 16, "iClass · Stefan Lucas", 7, GRAY)
    s += txt(490, 16, f"{start:02d}–{start+len(cards)-1:02d}", 7, GRAY)
    return s, images


def sticker_page(cards, start, total):
    s = txt(34, PAGE_H - 38, "iClass", 17, TEAL, "F2")
    s += txt(213, PAGE_H - 35, f"ADESIVOS · {start:02d}–{start+len(cards)-1:02d} / {total:02d}", 8, GRAY, "F2")
    s += txt(490, PAGE_H - 35, "Stefan Lucas", 7, GRAY)
    images = []
    page_top = PAGE_H - 52
    bottom = 44
    row_gap = (page_top - bottom - 4 * CARD_H) / 3
    col_gap = (PAGE_W - 4 * CARD_W) / 5
    for i, card in enumerate(cards):
        row, col = divmod(i, 4)
        x = col_gap + col * (CARD_W + col_gap)
        y = page_top - CARD_H - row * (CARD_H + row_gap)
        images.append(image_info(card))
        s += f"q {CARD_W:.2f} 0 0 {CARD_H:.2f} {x:.2f} {y:.2f} cm /Im{i+1} Do Q\n"
        s += f"0.38 0.38 0.38 RG 0.35 w [{1.5} {1.5}] 0 d {x:.2f} {y:.2f} {CARD_W:.2f} {CARD_H:.2f} re S [] 0 d\n"
    s += centered(PAGE_W / 2, 24, "A4 · imprima em tamanho real (100%) · cada adesivo mede 45 × 62,5 mm", 7, GRAY)
    return s, images


def main():
    groups = load_cards()
    cards = [card for _, items in groups for card in items]
    print(f"{len(cards)} figurinhas em {len(groups)} coleções")
    album = PDF()
    cover_content, cover_images = cover_page(groups)
    album.add(cover_content, cover_images)
    intro = rect(0, 0, PAGE_W, PAGE_H, (0.96, 0.98, 0.99))
    intro += txt(68, PAGE_H - 162, "BEM-VINDO AO", 10, TEAL, "F2")
    intro += txt(68, PAGE_H - 210, "Álbum iClass", 32, INK, "F2")
    lines = ["Este álbum reúne as cartas cadastradas no iClass, organizadas por coleção.", "Encontre cada adesivo pelo número e raridade e complete os espaços na ordem indicada."]
    intro += txt(68, PAGE_H - 257, lines[0], 12, GRAY)
    intro += txt(68, PAGE_H - 278, lines[1], 12, GRAY)
    intro += txt(68, PAGE_H - 390, str(len(cards)), 38, TEAL, "F2")
    intro += txt(68, PAGE_H - 416, "FIGURINHAS", 9, GRAY, "F2")
    intro += txt(235, PAGE_H - 390, str(len(groups)), 38, TEAL, "F2")
    intro += txt(235, PAGE_H - 416, "COLEÇÕES", 9, GRAY, "F2")
    album.add(intro)
    number = 1
    for group, items in groups:
        for offset in range(0, len(items), 12):
            subset = items[offset:offset+12]
            content, images = album_slot_page(group, subset, number)
            album.add(content, images)
            number += len(subset)
    album.save(ROOT / "Album_iClass_Stefan_Lucas.pdf")
    sheets = PDF()
    for offset in range(0, len(cards), 16):
        content, images = sticker_page(cards[offset:offset+16], offset+1, len(cards))
        sheets.add(content, images)
    sheets.save(ROOT / "Adesivos_iClass_Stefan_Lucas.pdf")
    print("PDFs gerados.")


if __name__ == "__main__":
    main()
