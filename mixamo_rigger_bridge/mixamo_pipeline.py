#!/usr/bin/env python3
"""Manual Mixamo auto-rigger bridge (Playwright, persistent profile).
Usage:
  python mixamo_pipeline.py --inputs a.obj b.obj --outdir OUT --workdir WORK
                            --profile DIR
Flow per file: upload -> auto-confirm orientation -> WAIT for the user to
place markers in the (visible) browser and click NEXT -> auto-confirm review
-> download FBX with skin -> browser closes when everything is done.
Progress: status.json + screenshots in workdir. One click in Blender, place
markers yourself, get the rigged character back. No auto-placement.
"""
import argparse, json, sys, time, re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.resolve()))
try:
    from joints import normalize_obj
except ImportError:  # installed as mixamo_rigger_bridge.joints
    from mixamo_rigger_bridge.joints import normalize_obj


BLENDER_EXES = [
    r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.1\blender.exe",
]


def analysis_obj_for(src, workdir):
    """Convert non-OBJ inputs to OBJ via headless Blender (orientation-
    preserving roundtrip); the ORIGINAL file is what gets uploaded to Mixamo."""
    from pathlib import Path as P
    import subprocess
    src = P(src)
    if src.suffix.lower() == ".obj":
        return str(src)
    out = P(workdir) / "normalized" / (src.stem + "_analysis.obj")
    if out.exists():
        return str(out)
    exe = next((p for p in BLENDER_EXES if P(p).exists()), None)
    if not exe:
        raise RuntimeError("no Blender found for conversion")
    out.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "import bpy, sys\n"
        "bpy.ops.object.select_all(action='SELECT')\n"
        "bpy.ops.object.delete(use_global=False)\n"
        f"imp = r'''{src}'''\n"
        "ext = imp.lower().rsplit('.',1)[-1]\n"
        "print('IMPORT', imp, flush=True)\n"
        "import os\n"
        "os.makedirs(r'''" + str(out.parent) + "''', exist_ok=True)\n"
        "ok = False\n"
        "try:\n"
        "    exc = {'fbx': bpy.ops.import_scene.fbx, 'glb': bpy.ops.import_scene.gltf, 'gltf': bpy.ops.import_scene.gltf}.get(ext)\n"
        "    if exc is None: raise RuntimeError('unsupported: '+ext)\n"
        "    exc(filepath=imp)\n"
        "    bpy.ops.object.select_all(action='SELECT')\n"
        f"    bpy.ops.wm.obj_export(filepath=r'''{out}''', export_selected_objects=True, forward_axis='NEGATIVE_Z', up_axis='Y', export_materials=False)\n"
        "    ok = True\n"
        "except Exception as e:\n"
        "    print('CONVERT FAIL', e, flush=True)\n"
        "print('CONVERT_DONE', ok, flush=True)\n"
    )
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(script)
        sp = f.name
    r = subprocess.run([exe, "--factory-startup", "--background", "--python", sp],
                       capture_output=True, text=True, timeout=300)
    print(r.stdout[-800:], flush=True)
    if not out.exists():
        raise RuntimeError(f"conversion failed: {r.stdout[-500:]} {r.stderr[-500:]}")
    return str(out)


def modal_state(html):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    if soup.find(class_="autorig-uploading"):
        return "processing"
    if soup.find(class_="autorig-holder") or soup.find(class_="autorig-overlay"):
        return "markers_review"
    if soup.find(string=re.compile("unable to map your existing skeleton")):
        return "error"
    title = soup.find(class_="modal-title")
    if title and title.get_text(strip=True) == "Change Character":
        return "change_character"
    if soup.find(class_="autorig-upload"):
        return "idle"
    return None


def is_logged_in(url, html):
    return (url.startswith("https://www.mixamo.com") or url.startswith("https://mixamo.com")) \
        and '>Log in<' not in html and '>Sign up<' not in html


def set_status(work, **kw):
    p = work / "status.json"
    try:
        cur = json.loads(p.read_text()) if p.exists() else {}
    except Exception:
        cur = {}
    cur.update(kw)
    p.write_text(json.dumps(cur, indent=1))


TOTAL_STEPS = 5


def report(work, step, label, **kw):
    """Step-numbered progress for the Blender panel (Step step/5 + bar)."""
    kw.setdefault("stage", label)
    kw.update(step=step, total=TOTAL_STEPS,
              pct=max(0, min(100, int(round(step / TOTAL_STEPS * 100)))),
              label=label)
    set_status(work, **kw)


_MARKER_ERR_RES = None


def marker_error_text(html):
    """Mixamo's marker-validation complaint, or ''.

    Normal instructions ("Place markers on your model...") must NOT match -
    only real rejections: error-styled elements mentioning markers, or the
    explicit 'place all markers on the character' text."""
    import re
    global _MARKER_ERR_RES
    if _MARKER_ERR_RES is None:
        _MARKER_ERR_RES = [re.compile(p, re.I) for p in
                           (r"place all markers on", r"markers on the character",
                            r"missing markers?", r"invalid markers?",
                            r"markers? (?:must|need to) be (?:on|placed)")]
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for el in soup.find_all(class_=re.compile(r"toast|error|alert|warning|invalid", re.I)):
        t = el.get_text(" ", strip=True)
        if t and "marker" in t.lower() and "place markers on your model" not in t.lower():
            return t[:220]
    low = soup.get_text(" ", strip=True).lower()
    if "place markers on your model" in low:
        low = low.replace("place markers on your model", "")
    for r in _MARKER_ERR_RES:
        m = r.search(low)
        if m:
            return m.group(0)
    return ""


def rig_one(page, upsrc, out_fbx, work, shots):
    from bs4 import BeautifulSoup
    name = Path(upsrc).stem
    report(work, 1, f"Uploading {name} (1/5)", stage=f"upload:{name}")
    page.goto("https://www.mixamo.com/#/?page=1&type=Motion%2CMotionPack", wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=30000)
    except Exception:
        pass
    html = page.content()
    if "autorig-modal" not in html:
        page.click('button:has-text("Upload Character")')
        page.wait_for_selector('a:has-text("Select character file")', timeout=15000)
    with page.expect_file_chooser() as fc:
        page.click('a:has-text("Select character file")')
    fc.value.set_files(str(upsrc))
    print(f"[{name}] upload started", flush=True)
    # auto-confirm orientation / change-character screens, then hand over
    t0 = time.time()
    oriented = False
    while time.time() - t0 < 900:
        time.sleep(3)
        html = page.content()
        if "autorig-modal" not in html:
            continue
        st = modal_state(html)
        if st == "processing":
            continue
        if st == "change_character":
            page.click(".modal-footer button.btn-primary")
        elif st == "markers_review" and not oriented:
            page.click(".modal-footer button.btn-primary")  # orientation -> placement
            oriented = True
            time.sleep(6)
            break
    # ---- manual step: the user places markers in the visible browser ----
    report(work, 2, f"Place markers on {name}, then click NEXT (2/5)",
           stage=f"manual_markers:{name}")
    print(f"[{name}] MANUAL STEP: place markers in the browser, then click NEXT.", flush=True)
    page.screenshot(path=str(shots / f"{name}_waiting_markers.png"))
    t1 = time.time()
    n = 0
    closed_strikes = 0
    next_clicked = True  # user advances the wizard themselves from here
    while time.time() - t1 < 1800:
        time.sleep(5)
        try:
            html = page.content()
            closed_strikes = 0
        except Exception:
            # browser probably closed by the user - confirm a few times,
            # then bail out with a clear message instead of hanging
            closed_strikes += 1
            if closed_strikes >= 3:
                print(f"[{name}] browser was closed, stopping", flush=True)
                set_status(work, stage=f"browser_closed:{name}",
                           label="Browser was closed - hit Rig Selected to retry")
                return "closed"
            continue
        n += 1
        if "autorig-modal" not in html:
            break
        if modal_state(html) != "markers_review":
            break  # user clicked NEXT, rigging started
        _merr = marker_error_text(html)
        if _merr:
            print(f"[{name}] MARKER REJECTED by Mixamo: {_merr}", flush=True)
            try:
                page.screenshot(path=str(shots / f"{name}_markers_rejected.png"))
            except Exception:
                pass
            set_status(work, stage=f"markers_rejected:{name}",
                       label=f"Mixamo marker check: {_merr} - fix markers, re-run")
            return False
        if n % 12 == 0:
            try:
                page.screenshot(path=str(shots / f"{name}_waiting_{n//12}.png"))
            except Exception:
                pass
            report(work, 2, f"Still waiting: place markers on {name}, click NEXT (2/5)",
                   stage=f"manual_markers:{name}")
    else:
        print(f"[{name}] timed out waiting for manual marker placement", flush=True)
        try:
            page.screenshot(path=str(shots / f"{name}_markers_timeout.png"))
        except Exception:
            pass
        set_status(work, stage=f"failed:{name}",
                   label=f"Timed out waiting for markers on {name} - re-run")
        return False
    # ---- automated again: rigging -> REVIEW screen (2nd Next) -> download ----
    netlog = []
    try:
        page.on("console", lambda m: netlog.append(f"CONSOLE {m.type}: {m.text[:300]}") if m.type in ("error", "warning") else None)
        page.on("response", lambda r: netlog.append(f"RESP {r.status} {r.url[:160]}") if r.status >= 400 else None)
    except Exception:
        pass
    t0 = time.time()
    n = 0
    html = page.content()
    reviewed = False
    rig_timed_out = False
    bounced = False
    err_text = ""
    closed_strikes = 0
    while True:
        if "autorig-modal" not in html:
            break
        if time.time() - t0 > 1500:
            rig_timed_out = True
            break
        time.sleep(10)
        try:
            html = page.content()
            closed_strikes = 0
        except Exception:
            closed_strikes += 1
            if closed_strikes >= 3:
                print(f"[{name}] browser was closed during rigging, stopping", flush=True)
                set_status(work, stage=f"browser_closed:{name}",
                           label="Browser was closed - hit Rig Selected to retry")
                return "closed"
            continue
        n += 1
        if "autorig-modal" not in html:
            break
        # review screen: confirm text present -> click Next (confirm rig)
        if "confirm your Auto-Rigged character" in html or "confirm your auto-rigged character" in html.lower():
            if not reviewed:
                print(f"[{name}] rig done - confirming review (2nd Next)", flush=True)
                report(work, 3, f"Reviewing {name} (3/5)", stage=f"review:{name}")
                page.screenshot(path=str(shots / f"{name}_review.png"))
            try:
                page.click(".modal-footer button.btn-primary")
                reviewed = True
            except Exception as e:
                print(f"[{name}] review click failed: {e}", flush=True)
            time.sleep(5)
            continue
        # change-character intercept (stale character slot) -> suppress + Next
        if "Proceed with this new character" in html:
            print(f"[{name}] change-character screen - confirming + suppressing", flush=True)
            try:
                box = page.query_selector(".autorig-modal input[type=checkbox]")
                if box and not box.is_checked():
                    box.check()
            except Exception:
                pass
            try:
                page.click(".modal-footer button.btn-primary")
            except Exception as e:
                print(f"[{name}] change-character click failed: {e}", flush=True)
            time.sleep(5)
            continue
        # explicit rig error -> fail fast (screenshot tells why)
        if "unable to map" in html.lower() or "rigging failed" in html.lower():
            err_text = "Mixamo reported an error"
            break
        if modal_state(html) == "markers_review":
            _merr = marker_error_text(html)
            if _merr:
                print(f"[{name}] MARKER REJECTED by Mixamo: {_merr}", flush=True)
                report(work, 2, f"Mixamo rejected markers - fix and re-run (2/5)",
                       stage=f"markers_rejected:{name}")
                try:
                    page.screenshot(path=str(shots / f"{name}_markers_rejected.png"))
                except Exception:
                    pass
                err_text = f"Mixamo marker check: {_merr}"
                break
        # bounced back to the marker screen after NEXT (Mixamo silently refused
        # to advance) -> fail fast with evidence
        if modal_state(html) == "markers_review" and time.time() - t0 > 420:
            try:
                page.screenshot(path=str(shots / f"{name}_markers_stuck.png"))
            except Exception:
                pass
            print(f"[{name}] stuck at marker screen after Next - Mixamo refused to advance", flush=True)
            bounced = True
            break
        if n % 12 == 0:
            try:
                page.screenshot(path=str(shots / f"{name}_rigwait_{n//12}.png"))
                print(f"[{name}] still rigging... ({int((time.time()-t0)//60)} min)", flush=True)
                report(work, 3, f"Rigging {name}... ({int((time.time()-t0)//60)} min, 3/5)",
                       stage=f"rigging:{name}")
            except Exception:
                pass
    if rig_timed_out or bounced or err_text or "autorig-modal" in html:
        try:
            page.screenshot(path=str(shots / f"{name}_rig_failed.png"))
        except Exception:
            pass
        print(f"[{name}] RIG FAILED (timeout={rig_timed_out} bounced={bounced} err={err_text})", flush=True)
        try:
            (shots / f"{name}_netlog.txt").write_text(
                "\n".join(netlog[-60:])
                + "\n---modal text---\n"
                + BeautifulSoup(html, "html.parser").get_text(" ", strip=True)[:2000])
            print(f"[{name}] netlog saved", flush=True)
        except Exception as e:
            print(f"[{name}] netlog save failed: {e}", flush=True)
        set_status(work, stage=f"failed:{name}",
                   label=(f"Failed on {name}: {err_text} - see screenshots"
                           if err_text else f"Failed on {name} - see screenshots"))
        return False
    soup = BeautifulSoup(html, "html.parser")
    h2 = soup.select_one(".product-nav h2")
    print(f"[{name}] RIG DONE character='{h2.get_text(' ', strip=True) if h2 else ''}'", flush=True)
    page.screenshot(path=str(shots / f"{name}_rigged.png"))
    # download with skin
    report(work, 4, f"Downloading {name} FBX (4/5)", stage=f"download:{name}")
    time.sleep(2)
    if "asset-download-modal" not in page.content():
        page.click(".sidebar-header button:has-text('DOWNLOAD')")
        page.wait_for_selector(".modal-footer button.btn-default", timeout=15000)

    def set_select(i, val):
        page.evaluate(f"""() => {{
            const sel = document.querySelectorAll('.asset-download-modal select')[{i}];
            const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
            setter.call(sel, '{val}');
            sel.dispatchEvent(new Event('change', {{ bubbles: true }}));
        }}""")
    set_select(0, "fbx7_unity")
    set_select(1, "true")
    try:
        set_select(2, "30")
    except Exception:
        pass
    out_fbx.parent.mkdir(parents=True, exist_ok=True)
    with page.expect_download(timeout=120000) as dl:
        page.click(".modal-footer button.btn-primary")
    dl.value.save_as(str(out_fbx))
    print(f"[{name}] SAVED {out_fbx} ({out_fbx.stat().st_size/1024:.0f} KB)", flush=True)
    report(work, 4, f"Downloaded {name} (4/5)", stage=f"done:{name}", last_fbx=str(out_fbx))
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inputs", nargs="*", default=[])
    ap.add_argument("--outdir", default=".")
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--headless", action="store_true",
                    help="(deprecated, ignored: the browser is always visible for manual placement)")
    ap.add_argument("--auto", action="store_true",
                    help="(deprecated, ignored: markers are placed manually)")
    ap.add_argument("--login-only", action="store_true",
                    help="open browser for login, then exit (used by Blender addon)")
    ap.add_argument("--nudge-x", type=int, default=0,
                    help="(deprecated, ignored)")
    ap.add_argument("--nudge-y", type=int, default=0,
                    help="(deprecated, ignored)")
    ap.add_argument("--pose-snap", action="store_true",
                    help="(deprecated, ignored: no auto-placement)")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    work = Path(a.workdir)
    shots = work / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    report(work, 1, "Starting pipeline (1/5)", stage="start")
    pw = sync_playwright().start()
    try:
        # Manual placement needs a visible browser - always headed.
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(Path(a.profile)), headless=False,
            viewport={"width": 1440, "height": 900}, accept_downloads=True)
    except Exception as e:
        # Another run (e.g. the Login browser) still holds the profile lock.
        msg = (f"Browser profile is busy - close the other Mixamo browser window, "
               f"then retry. ({e})")
        print(msg, flush=True)
        report(work, 1, "Profile busy - close other browser, retry (1/5)",
               stage="profile_busy")
        pw.stop()
        return 3
    page = ctx.new_page() if not ctx.pages else ctx.pages[0]
    page.goto("https://www.mixamo.com", wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=30000)
    except Exception:
        pass
    if not is_logged_in(page.evaluate("window.location.href"), page.content()):
        print("NOT LOGGED IN — log in now (10 min window)", flush=True)
        report(work, 1, "Waiting for Mixamo login (1/5)", stage="need_login")
        t0 = time.time()
        ok = False
        while time.time() - t0 < 600:
            time.sleep(5)
            try:
                if is_logged_in(page.evaluate("window.location.href"), page.content()):
                    ok = True
                    break
            except Exception:
                pass
        if not ok:
            print("LOGIN TIMEOUT", flush=True)
            return 2
    else:
        print("Session active (already logged in)", flush=True)
    if a.login_only:
        print("LOGIN OK - closing browser in a few seconds so Rig Selected can run.", flush=True)
        report(work, 1, "Logged in - browser closing, hit Rig Selected (1/5)",
               stage="login_ok")
        time.sleep(8)
        ctx.close(); pw.stop()
        return 0
    ok_all = True
    normdir = work / "normalized"
    import datetime
    run_id = datetime.datetime.now().strftime("%H%M%S")
    for src in a.inputs:
        # joints are analyzed on an OBJ; the ORIGINAL file gets uploaded.
        # .obj copies are normalized (face +Z, feet at y=0) with a unique name
        # per run (avoids Mixamo server-side collisions on repeated uploads).
        suffix = Path(src).suffix.lower()
        if suffix == ".obj":
            nsrc = normdir / (Path(src).stem + f"_{run_id}_norm.obj")
            try:
                src = normalize_obj(src, nsrc)
                print(f"normalized: {src}", flush=True)
            except Exception as e:
                print(f"normalize failed ({e}), uploading as-is", flush=True)
            upsrc = src
        else:
            upsrc = str(src)
        base = re.sub(r"_\d{6}_norm$", "", Path(upsrc).stem)
        out = outdir / (base + "_mixamo_rigged.fbx")
        try:
            res = rig_one(page, upsrc, out, work, shots)
            if res == "closed":
                print("BROWSER CLOSED - stopping", flush=True)
                ctx.close(); pw.stop()
                return 4
            if not res:
                ok_all = False
        except Exception as e:
            print(f"[{src}] FAILED: {e}", flush=True)
            import traceback; traceback.print_exc()
            ok_all = False
    print("ALL DONE" if ok_all else "DONE WITH FAILURES", flush=True)
    if ok_all:
        report(work, 5, "Done - importing back in Blender (5/5)", stage="all_done")
    else:
        set_status(work, stage="done_with_failures",
                   label="Done with failures - see screenshots")
    ctx.close(); pw.stop()
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
