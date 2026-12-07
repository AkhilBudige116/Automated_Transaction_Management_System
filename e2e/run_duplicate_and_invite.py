import os, re, time
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
B = os.environ.get("E2E_BASE_URL", "http://localhost:5173")
E2E_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = Path(os.environ.get("E2E_OUTPUT_DIR", str(E2E_DIR / "artifacts")))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
GPAY = Path(os.environ.get("E2E_GPAY_PATH", str(E2E_DIR / "gpay.png")))
with sync_playwright() as p:
    br = p.chromium.launch(); ctx = br.new_context(accept_downloads=True, viewport={"width": 1366, "height": 900}); pg = ctx.new_page()
    pg.goto(B); pg.get_by_label("Email").fill("akhil@example.com"); pg.get_by_label("Password").fill("Sup3rSecret99"); pg.get_by_role("button", name="Sign in").click()
    expect(pg.get_by_role("heading", name="Dashboard")).to_be_visible()
    print("menu button hidden on desktop:", not pg.get_by_role("button", name="Toggle menu").is_visible())
    # re-upload the already-posted screenshot -> duplicate must be flagged, never silently dropped
    pg.get_by_role("link", name="Upload").first.click()
    pg.get_by_test_id("file-input").set_input_files([str(GPAY)]); pg.get_by_role("button", name=re.compile("Upload 1 file")).click()
    expect(pg.get_by_text("Duplicate file")).to_be_visible(timeout=30000)
    pg.get_by_role("link", name="Review", exact=True).first.click()
    expect(pg.get_by_text("Possible duplicates")).to_be_visible(timeout=30000); print("duplicate shown")
    expect(pg.get_by_role("button", name="Confirm & post")).to_be_disabled()
    pg.screenshot(path=str(OUTPUT_DIR / "dup.png"), full_page=True)
    pg.get_by_role("button", name="Reject").click(); pg.get_by_role("dialog").get_by_role("button", name="Reject").click()
    expect(pg.get_by_role("heading", name="Review queue")).to_be_visible(); print("reject ok")
    # invite viewer
    pg.get_by_role("link", name="Settings").click(); pg.get_by_role("tab", name="Members").click(); pg.get_by_role("button", name="Invite member").click()
    pg.get_by_label("Full name").fill("View Er"); pg.get_by_role("dialog").get_by_label("Email").fill("viewer@example.com"); pg.get_by_role("dialog").get_by_label("Role").select_option("viewer")
    pg.get_by_role("button", name="Create invitation").click()
    link = pg.get_by_label("Invitation link").input_value(); print("invite link", link[:50])
    pg.get_by_role("button", name="Done").click()
    c2 = br.new_context(viewport={"width": 1366, "height": 900}); v = c2.new_page(); v.goto(link)
    v.get_by_label(re.compile("^Password")).fill("Vi3werPass99"); v.get_by_role("button", name="Join workspace").click()
    expect(v.get_by_role("heading", name="Dashboard")).to_be_visible()
    v.get_by_role("link", name="Ledger").click(); expect(v.get_by_label("Ledger")).to_be_visible()
    print("viewer sees add/export:", v.get_by_role("button", name="+ Add transaction").count(), v.get_by_role("button", name="Export Excel").count())
    v.get_by_role("link", name="Upload").click(); print("viewer upload msg:", v.get_by_text(re.compile("read-only")).is_visible())
    v.get_by_role("link", name="Accounts").click(); print("viewer new account btn:", v.get_by_role("button", name="+ New account").count())
    # API-level: viewer cannot post
    r = v.evaluate("""async () => { const rt = localStorage.getItem('atms.refresh'); const t = await (await fetch('/api/v1/auth/refresh',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({refresh_token:rt})})).json();
      const r = await fetch('/api/v1/transactions',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+t.access_token,'X-Workspace-Id':localStorage.getItem('atms.workspace')},body:'{}'}); return r.status }""")
    print("viewer POST /transactions status", r)
    br.close()
