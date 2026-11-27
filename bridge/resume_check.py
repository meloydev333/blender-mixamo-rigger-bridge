#!/usr/bin/env python3
"""Resume check: open Mixamo, see if THEALLEYAVANGER (or any char) is rigged; download if so."""
import time
from pathlib import Path
from bs4 import BeautifulSoup

WORKDIR = Path(r"C:\Users\Csabi\Desktop\Addons\blender-mixamo-rigger-bridge\work_alley7")
PROFILE = Path(r"C:\Users\Csabi\Desktop\Addons\mixamo_profile")
OUT = Path(r"C:\Users\Csabi\Desktop\Addons\blender-mixamo-rigger-bridge\rigged\TheAlleyAvanger_mixamo_rigged.fbx")

def main():
    from playwright.sync_api import sync_playwright
    WORKDIR.mkdir(parents=True, exist_ok=True)
    pw = sync_playwright().start()
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE), headless=False,
        viewport={"width": 1440, "height": 900}, accept_downloads=True)
    page = ctx.new_page() if not ctx.pages else ctx.pages[0]
    page.goto("https://www.mixamo.com/#/?page=1&type=Motion%2CMotionPack", wait_until="domcontentloaded")
    try: page.wait_for_load_state("networkidle", timeout=30000)
    except Exception: pass
    time.sleep(5)
    html = page.content()
    soup = BeautifulSoup(html, "html.parser")
    h2 = soup.select_one(".product-nav h2")
    print("CHAR:", h2.get_text(" ", strip=True) if h2 else None, flush=True)
    print("has_character_controls:", bool(soup.find(class_="character-controls")), flush=True)
    print("has_animation_settings:", bool(soup.find(class_="animation-settings")), flush=True)
    print("has_autorig_modal:", "autorig-modal" in html, flush=True)
    page.screenshot(path=str(WORKDIR / "resume_state.png"))
    rigged = bool(soup.find(class_="character-controls"))
    if rigged and "autorig-modal" not in html:
        print("RIGGED - downloading", flush=True)
        if "asset-download-modal" not in html:
            page.click(".sidebar-header button:has-text('DOWNLOAD')")
            page.wait_for_selector(".modal-footer button.btn-default", timeout=15000)
        def set_select(i, val):
            page.evaluate(f"""() => {{
                const sel = document.querySelectorAll('.asset-download-modal select')[{i}];
                const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
                setter.call(sel, '{val}');
                sel.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }}""")
        set_select(0, "fbx7_unity"); set_select(1, "true")
        try: set_select(2, "30")
        except Exception: pass
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with page.expect_download(timeout=120000) as dl:
            page.click(".modal-footer button.btn-primary")
        dl.value.save_as(str(OUT))
        print(f"SAVED {OUT} ({OUT.stat().st_size/1024:.0f} KB)", flush=True)
    else:
        print("NOT rigged (or modal open) - browser left open 5 min for inspection", flush=True)
        time.sleep(300)
    ctx.close(); pw.stop()

if __name__ == "__main__":
    main()
