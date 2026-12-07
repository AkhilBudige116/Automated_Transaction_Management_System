"""Tesseract OCR with image normalization; PDFs use the text layer first and OCR the rendered page otherwise."""
from __future__ import annotations

import io
import re
from collections import defaultdict

import pypdfium2 as pdfium
import pytesseract
from PIL import Image, ImageChops, ImageOps, ImageStat

from app.config import get_settings
from app.ocr import OCRDocument, OCRError, OCRLine, OCRPage, OCRProvider, UnreadableFile

MIN_WIDTH = 1100  # upscale smaller screenshots for better recognition
MAX_SIDE = 3600


class TesseractOCR(OCRProvider):
    name = "tesseract"

    def __init__(self) -> None:
        s = get_settings()
        if s.tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = s.tesseract_cmd
        self.langs = s.ocr_languages
        self.dpi = s.ocr_dpi
        try:
            self.version = str(pytesseract.get_tesseract_version())
        except Exception as e:  # noqa: BLE001
            raise OCRError("Tesseract is not installed or not on PATH (set TESSERACT_CMD)") from e

    # ---- image normalization ------------------------------------------
    @staticmethod
    def normalize(img: Image.Image) -> Image.Image:
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[3])
            img = bg
        gray = img.convert("L")
        # Remove only a demonstrably uniform border. Keep a small safety margin
        # so text close to an edge is never clipped.
        corner = gray.getpixel((0, 0))
        diff = ImageChops.difference(gray, Image.new("L", gray.size, corner)).point(lambda p: 255 if p > 8 else 0)
        bbox = diff.getbbox()
        if bbox:
            left, top, right, bottom = bbox
            margin = max(8, min(gray.size) // 100)
            box = (max(0, left - margin), max(0, top - margin), min(gray.width, right + margin), min(gray.height, bottom + margin))
            if box != (0, 0, gray.width, gray.height) and (box[2] - box[0]) >= gray.width * 0.9 and (box[3] - box[1]) >= gray.height * 0.9:
                gray = gray.crop(box)
        if ImageStat.Stat(gray).mean[0] < 110:  # dark-mode screenshot: light text on dark background
            gray = ImageOps.invert(gray)
        w, h = gray.size
        scale = 1.0
        if w < MIN_WIDTH:
            scale = MIN_WIDTH / w
        if max(w, h) * scale > MAX_SIDE:
            scale = MAX_SIDE / max(w, h)
        if abs(scale - 1.0) > 0.05:
            gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        return ImageOps.autocontrast(gray, cutoff=1)

    def _run(self, img: Image.Image, psm: int) -> tuple[list[OCRLine], float | None, float]:
        try:
            d = pytesseract.image_to_data(img, lang=self.langs, config=f"--psm {psm}", output_type=pytesseract.Output.DICT, timeout=60)
        except RuntimeError as e:  # tesseract timeout
            raise OCRError(f"OCR timed out: {e}") from e
        except pytesseract.TesseractError as e:
            raise OCRError(f"OCR engine error: {e}") from e
        groups: dict[tuple[int, int, int], list[int]] = defaultdict(list)
        for i, txt in enumerate(d["text"]):
            if txt and txt.strip() and float(d["conf"][i]) >= 0:
                groups[(d["block_num"][i], d["par_num"][i], d["line_num"][i])].append(i)
        lines: list[OCRLine] = []
        confs: list[float] = []
        words = 0.0
        for idxs in sorted(groups.values(), key=lambda ix: (min(d["top"][i] for i in ix), min(d["left"][i] for i in ix))):
            text = " ".join(d["text"][i].strip() for i in sorted(idxs, key=lambda i: d["left"][i]))
            c = [float(d["conf"][i]) for i in idxs]
            confs.extend(c)
            words += sum(1 for x in c if x >= 60)  # "confident word mass": robust against garbage orientation
            lines.append(OCRLine(text=text, conf=sum(c) / len(c), top=min(d["top"][i] for i in idxs), left=min(d["left"][i] for i in idxs), height=max(d["height"][i] for i in idxs)))
        mean = sum(confs) / len(confs) if confs else None
        return lines, mean, words

    @staticmethod
    def _merge(primary: list[OCRLine], extra: list[OCRLine]) -> list[OCRLine]:
        """Merge alternate segmentation results without losing separate amount columns."""
        norm = lambda t: "".join(ch for ch in t.lower() if ch.isalnum())  # noqa: E731
        out = list(primary)
        for ln in extra:
            n = norm(ln.text)
            if not n or not any(ch.isdigit() for ch in n):
                continue
            duplicate = False
            for old in out:
                h = norm(old.text)
                if not h or not (n == h or n in h or h in n):
                    continue
                if None in (ln.top, old.top, ln.left, old.left):
                    duplicate = True
                    break
                same_row = abs(ln.top - old.top) <= max(ln.height or 24, old.height or 24) * 1.5
                nearby_column = abs(ln.left - old.left) <= max(ln.height or 24, old.height or 24) * 3
                # A standalone right-aligned amount can be in the same OCR
                # line as a name. Keep it when its horizontal position differs.
                if same_row and nearby_column:
                    duplicate = True
                    break
            if not duplicate:
                out.append(ln)
        out.sort(key=lambda ln: (ln.top or 0, ln.left or 0))
        return out

    def ocr_image(self, img: Image.Image, number: int = 1) -> OCRPage:
        gray = self.normalize(img)
        # psm 4 (single column, variable sizes) copes best with payment screenshots that mix a huge amount with small labels
        lines, mean, mass = self._run(gray, 4)
        rotation = 0
        warnings: list[str] = []
        if mean is None or mean < 55 or mass < 6:
            # rotated / sideways screenshot? try the other orientations and keep the best
            best = (self._score(mean, mass), lines, mean, 0, mass)
            for angle in (90, 180, 270):
                l2, m2, w2 = self._run(gray.rotate(angle, expand=True), 4)
                if self._score(m2, w2) > best[0]:
                    best = (self._score(m2, w2), l2, m2, angle, w2)
            _, lines, mean, rotation, mass = best
            gray = gray.rotate(rotation, expand=True) if rotation else gray
        # Receipt headers are small and often missed by the single-column
        # pass. OCR the top band separately so a date can survive even when
        # the rest of the screenshot has high overall OCR confidence.
        w, h = gray.size
        header, _, _ = self._run(gray.crop((0, 0, w, max(1, int(h * 0.14)))), 11)
        lines = self._merge(lines, header)

        # When OCR joins a person's name and a right-aligned amount, sparse
        # segmentation can separate the two. Limit this pass to the upper
        # payment block and run it only when that merged-text pattern appears.
        anchor = re.compile(r"\b(paid\s+to|received\s+from|sent\s+to|payment\s+(?:to|from)|money\s+(?:sent|received))\b", re.I)
        payment_lines = [i for i, ln in enumerate(lines) if anchor.search(ln.text)]
        needs_payment_pass = any(
            re.search(r"[A-Za-z].*\d|\d.*[A-Za-z]", lines[j].text)
            for i in payment_lines for j in range(i, min(len(lines), i + 4))
        )
        if needs_payment_pass:
            payment, _, _ = self._run(gray.crop((0, 0, w, max(1, int(h * 0.35)))), 11)
            lines = self._merge(lines, payment)
        # PSM 11 is useful for sparse/irregular receipts, but doubles OCR time
        # on the common single-column payment screenshot. Only run it when the
        # primary pass did not produce enough confident text.
        if mass < 8 or len(lines) < 4:
            extra, _, _ = self._run(gray, 11)
            lines = self._merge(lines, extra)
        if mass < 2 or (mean is not None and mean < 45):
            warnings.append("The image is blurry, cropped or hard to read. Please upload a clearer screenshot.")
        elif mean is not None and mean < 65:
            warnings.append("Image quality is low; double-check every extracted value against the original.")
        if rotation:
            warnings.append(f"The image appeared rotated and was auto-corrected ({rotation}°).")
        return OCRPage(number=number, lines=lines, mean_conf=mean, source="ocr", rotation=rotation, warnings=warnings)

    @staticmethod
    def _score(mean: float | None, mass: float) -> float:
        return mass

    def extract(self, data: bytes, mime: str, max_pages: int) -> OCRDocument:
        pages: list[OCRPage] = []
        if mime == "application/pdf":
            try:
                pdf = pdfium.PdfDocument(data)
            except pdfium.PdfiumError as e:
                raise UnreadableFile("The PDF could not be opened") from e
            try:
                import pdfplumber

                with pdfplumber.open(io.BytesIO(data)) as plumber:
                    for i in range(min(len(pdf), max_pages)):
                        text = (plumber.pages[i].extract_text() or "").strip()
                        if len(text) >= 20:
                            lines = [OCRLine(text=ln.strip(), conf=99.0) for ln in text.splitlines() if ln.strip()]
                            pages.append(OCRPage(number=i + 1, lines=lines, mean_conf=99.0, source="text-layer"))
                        else:
                            img = pdf[i].render(scale=self.dpi / 72).to_pil()
                            pages.append(self.ocr_image(img, number=i + 1))
            finally:
                pdf.close()
        else:
            try:
                with Image.open(io.BytesIO(data)) as im:
                    im.load()
                    pages.append(self.ocr_image(im.copy(), number=1))
            except (OSError, ValueError) as e:
                raise UnreadableFile("The image could not be opened") from e
        return OCRDocument(pages=pages, provider=self.name, version=self.version)
