"""Картинка «Паспорт выжившего» 1080×680, в стиле pasport-primer.png."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).parent / "fonts"
W, H = 1080, 680

PAPER = (226, 214, 184)
PAPER_LINE = (216, 203, 170)
INK = (35, 28, 20)
LABEL = (110, 90, 65)
RULE = (170, 148, 110)
FRAME = (62, 50, 38)
PHOTO = (196, 182, 150)
SILHOUETTE = (90, 78, 62)
STAMP = (178, 48, 38)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)


def _hex(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def _fit(draw: ImageDraw.ImageDraw, text: str, max_w: int, size: int, bold=True, min_size=18):
    """Подбирает размер шрифта, чтобы строка влезла; длинное режет с многоточием."""
    while size > min_size:
        f = _font(size, bold)
        if draw.textlength(text, font=f) <= max_w:
            return f, text
        size -= 2
    f = _font(min_size, bold)
    while text and draw.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return f, text + "…"


def _stamp(size: int = 220) -> Image.Image:
    st = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(st)
    c = (*STAMP, 215)
    d.ellipse((6, 6, size - 6, size - 6), outline=c, width=7)
    d.ellipse((26, 26, size - 26, size - 26), outline=c, width=3)
    f1, f2 = _font(44, True), _font(22, True)
    for text, font, y in (("ШТАБ", f1, size // 2 - 40), ("ПРОВЕРЕН", f2, size // 2 + 16)):
        w = d.textlength(text, font=font)
        d.text(((size - w) / 2, y), text, font=font, fill=c)
    return st.rotate(-14, resample=Image.BICUBIC)


def render_passport(f: dict) -> bytes:
    """f — словарь из core.passport_fields. Возвращает PNG байтами."""
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    for y in range(124, H, 9):  # линовка бумаги
        d.line((0, y, W, y), fill=PAPER_LINE, width=1)

    # шапка цвета лагеря
    color = _hex(f["color"])
    d.rectangle((0, 0, W, 120), fill=color)
    title = "ПАСПОРТ ВЫЖИВШЕГО"
    tf = _font(48, True)
    d.text(((W - d.textlength(title, font=tf)) / 2, 22), title, font=tf, fill="white")
    sub = f"Последний лагерь · лагерь {f['camp_name'].upper()}"
    sf = _font(25)
    d.text(((W - d.textlength(sub, font=sf)) / 2, 82), sub, font=sf, fill=(232, 238, 248))

    # фото-силуэт, печать, адрес
    d.rounded_rectangle((52, 162, 330, 500), radius=14, fill=PHOTO, outline=FRAME, width=3)
    d.ellipse((140, 210, 242, 312), fill=SILHOUETTE)
    d.pieslice((100, 312, 282, 520), 180, 360, fill=SILHOUETTE)
    d.rectangle((100, 415, 282, 416), fill=SILHOUETTE)
    img.paste(_stamp(), (104, 312), _stamp())
    af, addr = _fit(d, f["address"], 290, 30)
    d.text((191 - d.textlength(addr, font=af) / 2, 520), addr, font=af, fill=FRAME)
    nf = _font(20)
    num = f"житель № {f['number']}"
    d.text((191 - d.textlength(num, font=nf) / 2, 562), num, font=nf, fill=LABEL)

    # поля
    rows = [
        ("НИК", f["nick"]),
        ("АДРЕС", f["address_long"]),
        ("РОЛЬ, РАНГ", f["role_rank"]),
        ("В ЛАГЕРЕ С", f["since"]),
        ("МОЙ ДЕНЬ", f["my_day"]),
        ("В КАДРЕ", f["last_shown"]),
        ("ЗАЯВКИ", f["requests"]),
    ]
    lf = _font(21)
    y = 158
    for label, value in rows:
        d.text((380, y + 6), label, font=lf, fill=LABEL)
        vf, val = _fit(d, str(value), 1020 - 560, 27)
        d.text((560, y), val, font=vf, fill=INK)
        d.line((380, y + 43, 1020, y + 43), fill=RULE, width=2)
        y += 58

    foot = "Найти себя: бот штаба · ник = твой пропуск"
    d.text((50, 620), foot, font=_font(21), fill=LABEL)
    d.rectangle((15, 15, W - 15, H - 15), outline=FRAME, width=4)

    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
