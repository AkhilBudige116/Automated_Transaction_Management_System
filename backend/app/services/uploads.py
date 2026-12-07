"""Upload validation (PRD FR-004 / section 14): content-sniffed type, size, page and pixel limits,
executable/active-content rejection, malware scanning hook, and fingerprints for duplicate detection."""
from __future__ import annotations

import io
import os
import re
import socket
import struct
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import get_settings
from app.errors import AppError

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
ALLOWED_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".pdf": "application/pdf"}
_EXEC_MAGIC = [(b"MZ", "Windows executable"), (b"\x7fELF", "Linux executable"), (b"#!", "script"), (b"PK\x03\x04", "archive/Office/JAR"), (b"\xcf\xfa\xed\xfe", "macOS executable"), (b"\xca\xfe\xba\xbe", "Java/Mach-O binary")]
_PDF_ACTIVE = re.compile(rb"/(JavaScript|JS|Launch|EmbeddedFiles?|RichMedia)\b")
_DANGEROUS_EXT = {".exe", ".dll", ".bat", ".cmd", ".com", ".scr", ".msi", ".js", ".vbs", ".ps1", ".sh", ".jar", ".apk", ".php", ".py", ".html", ".htm", ".svg"}


@dataclass
class UploadInfo:
    original_name: str
    mime: str
    size: int
    page_count: int
    sha256: str
    phash: str | None


def reject(message: str, status: int = 400, code: str = "file_rejected") -> AppError:
    return AppError(code, message, status)


def sanitize_filename(name: str | None) -> str:
    name = unicodedata.normalize("NFKC", os.path.basename((name or "upload").replace("\\", "/")))
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip().strip(".")
    return (name or "upload")[:200]


def sniff_mime(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if b"%PDF-" in data[:1024]:
        return "application/pdf"
    return None


def dhash(img: Image.Image) -> str:
    g = ImageOps.exif_transpose(img).convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    px = list(g.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if px[row * 9 + col] > px[row * 9 + col + 1] else 0)
    return f"{bits:016x}"


def clamav_scan(data: bytes) -> None:
    s = get_settings()
    try:
        with socket.create_connection((s.clamav_host, s.clamav_port), timeout=10) as sock:
            sock.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 8192):
                chunk = data[i : i + 8192]
                sock.sendall(struct.pack("!I", len(chunk)) + chunk)
            sock.sendall(struct.pack("!I", 0))
            resp = sock.recv(4096).decode(errors="replace")
    except OSError as e:
        raise AppError("server_error", "Malware scanner is unavailable; upload was not accepted", 503) from e
    if "FOUND" in resp:
        raise reject("The file was flagged by the malware scanner and was rejected")
    if "OK" not in resp:
        raise AppError("server_error", "Malware scan failed; upload was not accepted", 503)


def validate_upload(filename: str | None, data: bytes) -> UploadInfo:
    s = get_settings()
    name = sanitize_filename(filename)
    ext = os.path.splitext(name)[1].lower()
    if not data:
        raise reject("The file is empty")
    if len(data) > s.max_upload_bytes:
        raise reject(f"The file is larger than the {s.max_upload_mb} MB limit", 413)
    stem_ext = {e for e in re.findall(r"\.[A-Za-z0-9]{1,5}", name.lower())}
    if stem_ext & _DANGEROUS_EXT:
        raise reject("Executable, script and web files are not accepted")
    for magic, label in _EXEC_MAGIC:
        if data.startswith(magic):
            raise reject(f"This looks like a {label}; only JPG, PNG, WEBP and PDF files are accepted", 415)
    if ext not in ALLOWED_EXT:
        raise reject("Unsupported file type. Allowed: JPG, JPEG, PNG, WEBP, PDF", 415)
    mime = sniff_mime(data)
    if mime is None:
        raise reject("The file content is not a supported image or PDF", 415)
    if mime != ALLOWED_EXT[ext]:
        raise reject("The file extension does not match its content", 415)
    if EICAR in data:
        raise reject("The file was flagged as malware and was rejected")
    if s.clamav_enabled:
        clamav_scan(data)

    phash: str | None = None
    pages = 1
    if mime == "application/pdf":
        if _PDF_ACTIVE.search(data):
            raise reject("PDFs with scripts, launch actions or embedded files are not accepted")
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError:
            raise reject("The PDF is corrupted, encrypted or password protected") from None
        try:
            pages = len(pdf)
            if pages < 1:
                raise reject("The PDF has no pages")
            if pages > s.max_pdf_pages:
                raise reject(f"The PDF has {pages} pages; the limit is {s.max_pdf_pages}")
            w, h = pdf[0].get_size()
            if w * h > 20000 * 20000:
                raise reject("The PDF page size is too large")
            phash = dhash(pdf[0].render(scale=0.5).to_pil())
        finally:
            pdf.close()
    else:
        Image.MAX_IMAGE_PIXELS = s.max_image_pixels
        try:
            with Image.open(io.BytesIO(data)) as im:
                im.verify()
            with Image.open(io.BytesIO(data)) as im:
                w, h = im.size
                if w * h > s.max_image_pixels:
                    raise reject("The image dimensions are too large")
                if w < 40 or h < 40:
                    raise reject("The image is too small to contain readable text")
                im.load()
                phash = dhash(im)
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError):
            raise reject("The image file is corrupted or unreadable") from None
    import hashlib

    return UploadInfo(name, mime, len(data), pages, hashlib.sha256(data).hexdigest(), phash)


def storage_key(workspace_id: uuid.UUID, mime: str) -> str:
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "application/pdf": ".pdf"}[mime]
    now = datetime.now(timezone.utc)
    return f"{workspace_id}/{now:%Y/%m}/{uuid.uuid4().hex}{ext}"  # random: no user-controlled path parts
