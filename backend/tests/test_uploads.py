"""Upload hardening (FR-004, section 14): content sniffing, size/page limits, active content, malware signature."""
import io

from PIL import Image

from tests import factories
from app.services.uploads import EICAR


def up(o, account, name, data, ctype="application/octet-stream"):
    r = o.post("/api/v1/evidence/upload", data={"account_id": account["id"]}, files=[("files", (name, data, ctype))])
    assert r.status_code == 200, r.text
    return r.json()["items"][0]


def rejected(item, fragment=None):
    assert item["evidence"] is None and item["job"] is None and item["error"]["code"] == "file_rejected", item
    if fragment:
        assert fragment.lower() in item["error"]["message"].lower(), item["error"]["message"]


def test_executables_and_scripts_rejected(owner, account):
    rejected(up(owner, account, "setup.exe", b"MZ\x90\x00" + b"\x00" * 100))
    rejected(up(owner, account, "invoice.png.exe", factories.payment_screenshot()), "executable")
    rejected(up(owner, account, "evil.png", b"MZ\x90\x00" + b"\x00" * 100), "executable")
    rejected(up(owner, account, "run.sh", b"#!/bin/sh\nrm -rf /\n"))
    rejected(up(owner, account, "page.html", b"<script>alert(1)</script>"))
    rejected(up(owner, account, "vector.svg", b"<svg onload=alert(1)></svg>"))


def test_extension_must_match_content(owner, account):
    rejected(up(owner, account, "shot.jpg", factories.payment_screenshot(fmt="PNG")), "does not match")
    rejected(up(owner, account, "notes.pdf", factories.payment_screenshot(fmt="PNG")), "does not match")
    rejected(up(owner, account, "x.png", b"plain text pretending to be an image"), "not a supported")


def test_valid_types_accepted(owner, account):
    for fmt, ext in (("PNG", "png"), ("JPEG", "jpg"), ("JPEG", "jpeg"), ("WEBP", "webp")):
        item = up(owner, account, f"ok.{ext}", factories.payment_screenshot(fmt=fmt))
        assert item["error"] is None and item["evidence"]["sha256"], (fmt, item)
    assert up(owner, account, "ok.pdf", factories.text_pdf([["Paid to X", "Rs 5"]]))["error"] is None


def test_size_limit(owner, account):
    big = b"\x89PNG\r\n\x1a\n" + b"0" * (3 * 1024 * 1024)  # MAX_UPLOAD_MB=2 in tests
    rejected(up(owner, account, "big.png", big), "larger")


def test_empty_corrupt_and_tiny_files(owner, account):
    rejected(up(owner, account, "empty.png", b""))
    rejected(up(owner, account, "corrupt.png", b"\x89PNG\r\n\x1a\n" + b"garbage" * 50), "corrupted")
    buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, "PNG")
    rejected(up(owner, account, "tiny.png", buf.getvalue()), "too small")


def test_malware_signature_and_pdf_active_content(owner, account):
    rejected(up(owner, account, "eicar.png", factories.payment_screenshot() + EICAR), "malware")
    js_pdf = factories.text_pdf([["hello"]]).replace(b"/Type /Catalog", b"/Type /Catalog /OpenAction << /S /JavaScript /JS (app.alert(1)) >>")
    rejected(up(owner, account, "active.pdf", js_pdf), "scripts")


def test_pdf_page_limit(owner, account):
    pdf = factories.text_pdf([[f"Page {i}"] for i in range(6)])  # MAX_PDF_PAGES=5 in tests
    rejected(up(owner, account, "long.pdf", pdf), "pages")


def test_encrypted_or_broken_pdf(owner, account):
    rejected(up(owner, account, "broken.pdf", b"%PDF-1.4\nthis is not a real pdf\n%%EOF"))


def test_one_bad_file_does_not_fail_the_batch(owner, account):
    r = owner.post("/api/v1/evidence/upload", data={"account_id": account["id"]},
                   files=[("files", ("good.png", factories.payment_screenshot(), "image/png")), ("files", ("bad.exe", b"MZ" + b"0" * 50, "application/x-msdownload"))])
    items = r.json()["items"]
    assert items[0]["error"] is None and items[1]["error"]["code"] == "file_rejected"


def test_hostile_filename_is_sanitised(owner, account):
    item = up(owner, account, "../../etc/passwd\x00.png", factories.payment_screenshot())
    assert item["error"] is None and "/" not in item["evidence"]["original_name"] and "\x00" not in item["evidence"]["original_name"]
