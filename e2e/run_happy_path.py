import os, re, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
B = os.environ.get("E2E_BASE_URL", "http://localhost:5173")
E2E_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = Path(os.environ.get("E2E_OUTPUT_DIR", str(E2E_DIR / "artifacts")))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
GPAY = Path(os.environ.get("E2E_GPAY_PATH", str(E2E_DIR / "gpay.png")))
RECEIVE = Path(os.environ.get("E2E_RECEIVE_PATH", str(E2E_DIR / "receive.png")))
with sync_playwright() as p:
    br = p.chromium.launch(); ctx = br.new_context(accept_downloads=True, viewport={"width": 1366, "height": 900}); pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.goto(B)
    pg.get_by_role("button", name="Create the first account").click()
    pg.get_by_label("Your name").fill("Akhil"); pg.get_by_label("Workspace name").fill("Home Books")
    pg.get_by_label("Email").fill("akhil@example.com"); pg.get_by_label(re.compile("^Password")).fill("Sup3rSecret99")
    pg.get_by_role("button", name="Create account").click()
    expect(pg.get_by_role("heading", name="Dashboard")).to_be_visible()
    print("signup ok")
    pg.get_by_role("link", name="Accounts").click()
    pg.get_by_role("button", name="+ New account").click()
    pg.get_by_label("Name").fill("HDFC Savings"); pg.get_by_label("Opening balance", exact=True).fill("1000"); pg.get_by_label("Opening balance date").fill("2026-11-01")
    pg.get_by_role("button", name="Save").click()
    expect(pg.get_by_text("₹1,000.00").first).to_be_visible(); print("account ok")
    # upload two screenshots
    pg.get_by_role("link", name="Upload").first.click()
    pg.get_by_test_id("file-input").set_input_files([str(GPAY), str(RECEIVE)])
    pg.get_by_role("button", name=re.compile("Upload 2 files")).click()
    expect(pg.get_by_text("Uploaded").first).to_be_visible(timeout=30000)
    pg.screenshot(path=str(OUTPUT_DIR / "upload.png"))
    pg.get_by_role("link", name="Review", exact=True).first.click()
    # wait for extraction
    for _ in range(40):
        if pg.get_by_label(re.compile("^Amount")).count(): break
        time.sleep(1)
    expect(pg.get_by_label(re.compile("^Amount")).first).to_be_visible(timeout=5000)
    amt = pg.get_by_label(re.compile("^Amount")).first.input_value(); print("extracted amount", amt)
    pg.screenshot(path=str(OUTPUT_DIR / "review.png"), full_page=True)
    # confirm is blocked until direction confirmed
    btn = pg.get_by_role("button", name=re.compile("Confirm & post"))
    expect(btn).to_be_disabled()
    print("blockers:", pg.locator("text=To post:").inner_text())
    # Tick direction radio only if not set by OCR
    if not pg.get_by_label("Debit (money out)").is_checked() and not pg.get_by_label("Credit (money in)").is_checked():
        pg.get_by_label("Debit (money out)").check()
    pg.get_by_label(re.compile("I confirm this is a")).check()
    for cb in pg.get_by_label(re.compile(" is correct")).all(): cb.check()
    expect(btn).to_be_enabled(); btn.click()
    expect(pg.get_by_role("heading", name=re.compile("₹"))).to_be_visible(timeout=15000); print("confirm ok ->", pg.url)
    pg.screenshot(path=str(OUTPUT_DIR / "txn.png"), full_page=True)
    # ledger
    pg.get_by_role("link", name="Ledger").click()
    expect(pg.get_by_label("Ledger")).to_be_visible()
    rows = pg.get_by_label("Ledger").locator("tbody tr").all_inner_texts(); print(rows)
    pg.screenshot(path=str(OUTPUT_DIR / "ledger.png"), full_page=True)
    # export
    with pg.expect_download() as d: pg.get_by_role("button", name="Export Excel").click()
    d.value.save_as(str(OUTPUT_DIR / "ledger.xlsx")); print("export", d.value.suggested_filename)
    # reports
    pg.get_by_role("link", name="Reports").click()
    expect(pg.get_by_text("Period total")).to_be_visible(); pg.screenshot(path=str(OUTPUT_DIR / "report.png"), full_page=True)
    # mobile
    m = br.new_context(viewport={"width": 390, "height": 800}); mp = m.new_page(); mp.goto(B); print("mobile login visible", mp.get_by_role("button", name="Sign in").is_visible())
    print("console errors:", errors)
    br.close()
