"""Checks the analytics app of the demo in a real browser (headless Chromium): the DEMO DATA banner, the charts and tables
with demo data, the XLSX download (its Notice sheet and its demo column) and the comments download.

    uv run --with playwright==1.63.0 python check_analytics.py --url http://127.0.0.1:18080/analytics/ --user spot --password ... [--map status.test.local=127.0.0.1:18080]

--map makes the browser resolve a test name to the stand-in front door on 127.0.0.1. Prints one line per check; exit 1 if any failed."""

import argparse
import sys
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

parser = argparse.ArgumentParser()
parser.add_argument("--url", required=True)
parser.add_argument("--user", required=True)
parser.add_argument("--password", required=True)
parser.add_argument("--map", default="", help="NAME=IP:PORT: resolve a test name to the stand-in front door, for example status.test.local=127.0.0.1:18080")
parser.add_argument("--out", default="/tmp/check_analytics")
args = parser.parse_args()
out = Path(args.out)
out.mkdir(parents=True, exist_ok=True)
failed = []


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name} {detail}")
    if not ok:
        failed.append(name)


with sync_playwright() as p:
    rule = ["--ignore-certificate-errors", f"--host-resolver-rules=MAP {args.map.split('=')[0]} {args.map.split('=')[1]}"] if args.map else []
    browser = p.chromium.launch(args=rule)
    context = browser.new_context(http_credentials={"username": args.user, "password": args.password}, accept_downloads=True)
    page = context.new_page()
    page.goto(args.url, wait_until="networkidle", timeout=60000)
    page.wait_for_selector("text=Users Over Time", timeout=30000)
    banner = page.locator("[role=note]").first
    banner.wait_for(timeout=15000)
    check("the DEMO DATA banner", "DEMO DATA" in banner.inner_text(), banner.inner_text()[:60])
    page.wait_for_selector("table tbody tr", timeout=30000)
    check("the agreements card shows given and declined", page.get_by_text("Agreements to store what users type").count() == 1
          and "declined" in page.inner_text("body"))
    check("the comments carry the DEMO DATA tag", page.get_by_text("[DEMO DATA]").count() > 0)
    page.screenshot(path=str(out / "analytics.png"), full_page=True)
    with page.expect_download(timeout=60000) as info:
        page.get_by_role("button", name="Export XLSX").click()
    xlsx = out / "export.xlsx"
    info.value.save_as(xlsx)
    with zipfile.ZipFile(xlsx) as z:
        names = z.read("xl/workbook.xml").decode()
        shared = "".join(z.read(n).decode() for n in z.namelist() if n.startswith("xl/") and n.endswith(".xml") and "worksheets" in n or n.endswith("sharedStrings.xml"))
    check("the XLSX has a Notice sheet first", 'name="Notice"' in names and names.index("Notice") < names.index("Export"), f"{xlsx.stat().st_size} bytes")
    check("the XLSX says DEMO DATA and has the demo column", "DEMO DATA" in shared and ">demo<" in shared)
    with page.expect_download(timeout=30000) as info:
        page.locator("section", has_text="Text Feedback").get_by_role("button", name="CSV").click()
    csv = out / "comments.csv"
    info.value.save_as(csv)
    text = csv.read_text()
    check("the comments download has rows marked DEMO DATA", text.count("DEMO DATA") > 3, f"{len(text.splitlines())} lines")
    # the two tabs link both ways (analytics -> status -> analytics)
    status_link = page.get_by_role("link", name="Status")
    check("the Analytics page links to Status", status_link.count() == 1, status_link.get_attribute("href") or "")
    status_link.click()
    page.wait_for_selector("text=SPOT status", timeout=30000)
    check("the Status page opens", page.url.rstrip("/").endswith(args.url.split("/analytics")[0].rstrip("/").split("//")[-1]) or "analytics" not in page.url, page.url)
    analytics_link = page.get_by_role("link", name="Analytics")
    check("the Status page links to Analytics", analytics_link.count() == 1, analytics_link.get_attribute("href") or "")
    analytics_link.click()
    page.wait_for_selector("text=Users Over Time", timeout=30000)
    check("and back to the Analytics page", "/analytics" in page.url, page.url)
    browser.close()
sys.exit(1 if failed else 0)
