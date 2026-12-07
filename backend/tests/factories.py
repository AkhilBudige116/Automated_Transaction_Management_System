"""Generates synthetic payment screenshots / PDFs for tests (no real payment data is used)."""
from __future__ import annotations

import io
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

_FONT_DIR = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")
FONT = next((p for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", os.path.join(_FONT_DIR, "arial.ttf")) if os.path.exists(p)), "")
FONT_BOLD = next((p for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", os.path.join(_FONT_DIR, "arialbd.ttf")) if os.path.exists(p)), "")


def _f(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD if bold else FONT, size)


def payment_screenshot(
    *,
    amount: str = "460",
    party: str = "Bisleri",
    date_line: str = "2 Nov 2026, 2:30 pm",
    label: str = "Paid to",
    app: str = "Google Pay",
    ref: str | None = "412345678901",
    status: str | None = "Payment successful",
    dark: bool = False,
    extra_lines: list[str] | None = None,
    fmt: str = "PNG",
    width: int = 720,
    angle: int = 0,
    blur: float = 0.0,
    rupee: str = "₹",
    header_date: str | None = None,
    inline_amount: bool = False,
) -> bytes:
    bg, fg, muted = ((18, 18, 24), (240, 240, 245), (170, 170, 180)) if dark else ((255, 255, 255), (20, 20, 25), (90, 90, 100))
    img = Image.new("RGB", (width, 1280), bg)
    d = ImageDraw.Draw(img)
    y = 80
    if header_date:
        d.rectangle((0, 0, width, 145), fill=(0, 125, 50))
        d.text((40, 18), "Transaction Successful", font=_f(25, True), fill=(255, 255, 255))
        d.text((40, 58), header_date, font=_f(20), fill=(255, 255, 255))
        y = 185
    if inline_amount:
        d.text((40, y), f"{label} {party}", font=_f(34, True), fill=fg)
        d.text((width - 180, y), f"{rupee}{amount}", font=_f(34, True), fill=fg)
        y += 90
    else:
        d.text((40, y), f"{label} {party}", font=_f(34, True), fill=fg)
        y += 90
        d.text((40, y), f"{rupee}{amount}", font=_f(96, True), fill=fg)
        y += 150
    if status:
        d.text((40, y), status, font=_f(30), fill=(20, 140, 60) if not dark else (90, 220, 130))
        y += 55
    d.text((40, y), date_line, font=_f(28), fill=muted)
    y += 80
    if ref:
        d.text((40, y), "UPI transaction ID", font=_f(26), fill=muted)
        y += 40
        d.text((40, y), ref, font=_f(30), fill=fg)
        y += 70
    d.text((40, y), f"Paid via {app}" if app else "", font=_f(26), fill=muted)
    y += 60
    for line in extra_lines or []:
        d.text((40, y), line, font=_f(26), fill=muted)
        y += 44
    img = img.crop((0, 0, width, y + 80))
    if angle:
        img = img.rotate(angle, expand=True, fillcolor=bg)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def blank_image(fmt: str = "PNG", size: tuple[int, int] = (600, 800)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (255, 255, 255)).save(buf, format=fmt)
    return buf.getvalue()


def text_pdf(pages: list[list[str]]) -> bytes:
    """Minimal valid PDF with a real text layer (Helvetica), one list of lines per page."""
    objs: list[bytes] = []

    def add(b: bytes) -> int:
        objs.append(b)
        return len(objs)

    add(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    add(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, lines in enumerate(pages):
        content = "BT /F1 14 Tf 50 780 Td 20 TL\n" + "\n".join(f"({ln.replace('(', '[').replace(')', ']')}) Tj T*" for ln in lines) + "\nET"
        add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode())
        add(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream".encode())
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def image_pdf(images: list[bytes]) -> bytes:
    """Scanned-style PDF (no text layer): pages are raster images."""
    pil = [Image.open(io.BytesIO(b)).convert("RGB") for b in images]
    buf = io.BytesIO()
    pil[0].save(buf, format="PDF", save_all=True, append_images=pil[1:], resolution=150)
    return buf.getvalue()
