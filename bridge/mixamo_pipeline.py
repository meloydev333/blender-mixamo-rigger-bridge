#!/usr/bin/env python3
"""Generic Mixamo auto-rigger pipeline (Playwright, persistent profile).
Usage:
  python mixamo_pipeline.py --inputs a.obj b.obj --outdir OUT --workdir WORK
                            [--headless] [--auto] [--profile DIR]
Stages per file: upload -> orientation Next -> marker auto-place (closed-loop
verify) -> Next -> rig wait -> download FBX with skin.
Progress: status.json + screenshots in workdir.
--auto: click Next automatically once markers verify OK (else wait for flag).
"""
import argparse, json, sys, time, re
from pathlib import Path

from joints import load_obj_verts, estimate_joints, normalize_obj


BLENDER_EXES = [
    r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.1\blender.exe",
]


def analysis_obj_for(src, workdir):
    """Return an OBJ path with verts to analyze. Non-OBJ inputs are converted
    via headless Blender (orientation-preserving roundtrip); the ORIGINAL file
    is what gets uploaded to Mixamo."""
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

MARKER_IDS = ["chin", "larm", "rarm", "lelbow", "relbow", "lknee", "rknee", "groin"]
# one side + center (symmetry mirrors partners)
PRIMARY = ["chin", "larm", "lelbow", "lknee", "groin"]
PARTNER = {"larm": "rarm", "lelbow": "relbow", "lknee": "rknee"}
COLORS = {
    "chin": (9, 215, 213), "larm": (174, 217, 90), "rarm": (174, 217, 90),
    "lelbow": (238, 219, 114), "relbow": (238, 219, 114),
    "lknee": (240, 159, 80), "rknee": (240, 159, 80),
    "groin": (249, 124, 153),
}
def viewport_rect(page):
    """Measure the visible marker-viewport rect from the DOM (CSS px)."""
    info = page.evaluate("""() => {
      const out = [];
      document.querySelectorAll('.autorig-overlay canvas, .autorig-holder canvas').forEach(c => {
        const r = c.getBoundingClientRect();
        const cs = getComputedStyle(c);
        out.push({box: [r.x, r.y, r.width, r.height],
                  visible: cs.display !== 'none' && r.width > 100 && r.height > 100});
      });
      const labels = Array.from(document.querySelectorAll('.autorig-overlay .marker-label')).map(e => {
        const r = e.getBoundingClientRect(); return [r.x, r.width];
      });
      return {canvas: out, labels};
    }""")
    cands = [c for c in info["canvas"] if c["visible"]]
    if not cands:
        raise RuntimeError("no visible marker canvas")
    # biggest visible canvas = placement viewport
    c = max(cands, key=lambda c: c["box"][2] * c["box"][3])
    x, y, w, h = c["box"]
    if info["labels"]:
        pal_right = max(lx + lw for lx, lw in info["labels"]) + 130  # palette chips column
        if pal_right > x:
            w -= (pal_right - x)
            x = pal_right
    return (int(x) + 4, int(y) + 4, int(x + w) - 4, int(y + h) - 4)


def silhouette_bbox(shot_path, rect):
    """Detect model bbox via bg-subtraction inside the measured viewport rect."""
    import numpy as np
    from PIL import Image
    x0, y0, x1, y1 = rect
    img = np.asarray(Image.open(shot_path).convert("RGB")).astype(int)
    crop = img[y0:y1, x0:x1]
    corners = np.concatenate([crop[:6, :, :].reshape(-1, 3), crop[-6:, :, :].reshape(-1, 3),
                              crop[:, :6, :].reshape(-1, 3), crop[:, -6:, :].reshape(-1, 3)])
    bg = np.median(corners, axis=0)
    diff = np.abs(crop - bg).sum(axis=2)
    mx, mn = crop.max(axis=2), crop.min(axis=2)
    sat = mx - mn
    mask = (diff > 84) & (sat < 90)
    h, w = mask.shape
    # remove full-height thin UI lines (viewport center axis): columns that
    # are filled top-to-bottom are chrome, never model (model always has gaps)
    colfill_full = mask.sum(axis=0) / h
    mask[:, colfill_full > 0.97] = False
    ys, xs = np.where(mask)
    if len(xs) < 200:
        raise RuntimeError(f"silhouette not found (n={len(xs)})")
    h, w = mask.shape
    colfill = mask.sum(axis=0) / h
    rowfill = mask.sum(axis=1) / w
    xok = np.where(colfill > 0.004)[0]
    yok = np.where(rowfill > 0.004)[0]
    L, T = x0 + int(xok.min()), y0 + int(yok.min())
    R, B = x0 + int(xok.max()), y0 + int(yok.max())
    # symmetry completion: shaded limbs can vanish from the mask. Use the
    # torso band (40-70% rows, reliably centered even with tilted hats) and
    # mirror the short side out. median (not mean) resists stray blobs.
    mid = mask[int(h * 0.40): int(h * 0.70), :]
    mys, mxs = np.where(mid)
    if len(mxs) > 200:
        cxh = x0 + float(np.median(mxs))
        L = min(L, int(round(2 * cxh - R)))
        R = max(R, int(round(2 * cxh - L)))
    L = max(L, x0)
    R = min(R, x1)
    return (L, T, R, B, mask)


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


def mask_runs(mask, y, half=8):
    """Merged bright runs of one row-band. y in mask-local coords."""
    h, w = mask.shape
    band = mask[max(0, y - half): y + half + 1, :]
    col = band.sum(axis=0) > 0
    runs = []
    s = None
    for i, v in enumerate(col):
        if v and s is None:
            s = i
        elif not v and s is not None:
            if i - s >= 6:
                runs.append([s, i])
            s = None
    if s is not None and w - s >= 6:
        runs.append([s, w - 1])
    # merge gaps < 8px (shading splits)
    merged = []
    for a, b in runs:
        if merged and a - merged[-1][1] < 8:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return merged


def anchor_targets(mask, x0, y0, sy):
    """Render-anchored x positions for each marker at given screen y's.
    sy: dict marker -> screen y. Returns dict marker -> screen x."""
    import numpy as np
    h, w = mask.shape
    ax = {}
    runs = {m: mask_runs(mask, int(np.clip(y - y0, 0, h - 1))) for m, y in sy.items()}
    R = {m: [(a + x0, b + x0) for a, b in r] for m, r in runs.items()}

    def widest(m):
        r = R[m]
        return max(r, key=lambda t: t[1] - t[0]) if r else None

    def groups(m):
        r = R[m]
        if not r:
            return []
        mid = sum((a + b) / 2 for a, b in r) / len(r)
        L = [t for t in r if (t[0] + t[1]) / 2 <= mid]
        G = [t for t in r if (t[0] + t[1]) / 2 > mid]
        return [L, G]

    def centroid(rs):
        tot = sum(b - a for a, b in rs)
        return sum((a + b) / 2 * (b - a) for a, b in rs) / tot if tot else None

    c = widest("chin")
    ax["chin"] = (c[0] + c[1]) / 2 if c else None
    g = widest("groin")
    ax["groin"] = (g[0] + g[1]) / 2 if g else None
    torso_cx = ax["groin"]  # torso centerline for elbow interpolation
    for side, wkey, ekey in (("l", "larm", "lelbow"), ("r", "rarm", "relbow")):
        r = R[wkey]
        if r and torso_cx:
            if side == "l":
                tip = r[0][0]
                ax[wkey] = tip + 35
                ax[ekey] = ax[wkey] + 0.32 * (torso_cx - ax[wkey])
            else:
                tip = r[-1][1]
                ax[wkey] = tip - 35
                ax[ekey] = ax[wkey] + 0.32 * (torso_cx - ax[wkey])
        else:
            ax[wkey] = ax[ekey] = None
    for side, kkey in (("l", "lknee"), ("r", "rknee")):
        gs = groups(kkey)
        if len(gs) == 2 and gs[0 if side == "l" else 1]:
            ax[kkey] = centroid(gs[0 if side == "l" else 1])
        elif R[kkey]:
            ax[kkey] = centroid(R[kkey]) + (-18 if side == "l" else 18)
        else:
            ax[kkey] = None
    return ax


def marker_box(page, mid):
    return page.evaluate(f"""() => {{
        const e = document.getElementById('{mid}');
        if (!e) return null;
        const r = e.getBoundingClientRect();
        return {{x:r.x, y:r.y, w:r.width, h:r.height}};
    }}""")


def marker_center(page, mid):
    b = marker_box(page, mid)
    if not b:
        return None
    return (b["x"] + b["w"] / 2, b["y"] + b["h"] / 2)


def drag(page, mid, tx, ty):
    c = marker_center(page, mid)
    if not c:
        return False
    page.mouse.move(c[0], c[1])
    page.mouse.down()
    page.mouse.move((c[0] + tx) / 2, (c[1] + ty) / 2, steps=12)
    time.sleep(0.15)
    page.mouse.move(tx, ty, steps=15)
    time.sleep(0.2)
    page.mouse.up()
    time.sleep(0.6)
    return True


def color_error(shot_path, mid, tx, ty):
    """Distance from marker color centroid to target. None if not found."""
    import numpy as np
    from PIL import Image
    img = np.asarray(Image.open(shot_path).convert("RGB")).astype(int)
    want = np.array(COLORS[mid])
    d = np.abs(img - want).sum(axis=2)
    ys, xs = np.where(d < 90)
    if len(xs) < 12:
        return None
    return float(np.hypot(xs.mean() - tx, ys.mean() - ty))


def wait_modal_gone(page, timeout, shots=None, name="run"):
    """Wait for the auto-rigger modal to close; periodic screenshots."""
    t0 = time.time()
    n = 0
    while time.time() - t0 < timeout:
        time.sleep(10)
        try:
            html = page.content()
        except Exception:
            continue
        n += 1
        if n % 12 == 0 and shots is not None:
            try:
                page.screenshot(path=str(shots / f"{name}_rigwait_{n//12}.png"))
                print(f"[{name}] still rigging... ({int((time.time()-t0)//60)} min)", flush=True)
            except Exception:
                pass
        if "autorig-modal" not in html:
            return html
    try:
        if shots is not None:
            page.screenshot(path=str(shots / f"{name}_rig_timeout.png"))
    except Exception:
        pass
    return None


def rig_one(page, upsrc, ansrc, out_fbx, work, shots, auto, headless=False):
    from bs4 import BeautifulSoup
    from PIL import Image, ImageDraw
    name = Path(upsrc).stem
    set_status(work, stage=f"upload:{name}")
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
    # wait for marker review, auto-confirm orientation/change screens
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
    set_status(work, stage=f"markers:{name}")
    # joints in model space
    j, meta = estimate_joints(load_obj_verts(ansrc))
    minx, maxx, miny, maxy = meta["bbox"]
    # silhouette
    pre = shots / f"{name}_markers_before.png"
    page.screenshot(path=str(pre))
    rect = viewport_rect(page)
    print(f"[{name}] viewport rect {rect}", flush=True)
    L, T, R, B, mask = silhouette_bbox(pre, rect)
    print(f"[{name}] silhouette L={L} R={R} T={T} B={B}", flush=True)

    # y from model proportions (validated); x anchored to rendered mask runs
    def to_y(my):
        return B - (my - miny) / (maxy - miny) * (B - T)

    sy = {k: to_y(v[1]) for k, v in j.items()}
    x0, y0 = rect[0], rect[1]
    ax = anchor_targets(mask, x0, y0, sy)
    print(f"[{name}] anchored x: " + json.dumps({k: round(v, 1) if v else None for k, v in ax.items()}), flush=True)
    targets = {}
    for k, y in sy.items():
        if ax.get(k) is None:
            # fallback: uniform x-mapping
            mx = j[k][0]
            targets[k] = (L + (mx - minx) / (maxx - minx) * (R - L), y)
        else:
            targets[k] = (ax[k], y)
    # degeneracy guard: adjacent limb markers must stay >=45px apart on
    # screen or Mixamo raycasts them onto nearly the same mesh point and
    # rejects the rig (zero-length bone). Push the proximal joint inboard.
    import math as _math
    for wkey, ekey in (("larm", "lelbow"), ("rarm", "relbow")):
        wx, wy = targets[wkey]
        ex, ey = targets[ekey]
        d = _math.hypot(ex - wx, ey - wy)
        if d < 45:
            # push elbow toward torso center x, slightly down
            cx = targets["groin"][0]
            inboard = 1 if cx > ex else -1
            need = 45 - d
            targets[ekey] = (ex + inboard * need, ey + need * 0.3)
            print(f"[{name}] degeneracy guard pushed {ekey} by {need:.0f}px", flush=True)
    ov = Image.open(pre).convert("RGB")
    d = ImageDraw.Draw(ov)
    d.rectangle([L, T, R, B], outline=(255, 0, 0), width=2)
    for k, (sx, sy) in targets.items():
        d.ellipse([sx - 8, sy - 8, sx + 8, sy + 8], outline=(0, 255, 0), width=2)
        d.text((sx + 10, sy - 6), k, fill=(0, 255, 0))
    ov.save(shots / f"{name}_targets.png")
    # symmetry OFF: Mixamo mirrors drops about the canvas center, which fights
    # our per-side anchored targets. Placing all 8 independently is exact.
    try:
        page.evaluate("""() => {
          document.querySelectorAll('.autorig-modal input[type=checkbox]').forEach(e => {
            if (e.checked) e.click();
          });
        }""")
        print(f"[{name}] symmetry unchecked", flush=True)
    except Exception as e:
        print(f"[{name}] symmetry uncheck failed: {e}", flush=True)
    time.sleep(1)
    # closed-loop placement: Mixamo's own DOM marker positions vs targets
    # (exact, no color matching). Retry outliers, then verify-gate Next.
    import math
    ALL_IDS = ["chin", "larm", "rarm", "lelbow", "relbow", "lknee", "rknee", "groin"]
    for rnd in range(3):
        for mid in ALL_IDS:
            drag(page, mid, *targets[mid])
        page.mouse.move(80, 200)  # park mouse away so no tooltip covers markers
        time.sleep(1)
        shot = shots / f"{name}_markers_r{rnd}.png"
        page.screenshot(path=str(shot))
        errs = {}
        for mid, (sx, sy) in targets.items():
            c = marker_center(page, mid)
            errs[mid] = round(math.hypot(c[0] - sx, c[1] - sy), 1) if c else None
        print(f"[{name}] round{rnd} dom-errors: {errs}", flush=True)
        bad = [m for m, e in errs.items() if e is None or e > 60]
        if not bad:
            print(f"[{name}] markers verified (DOM)", flush=True)
            break
        for mid in bad:
            drag(page, mid, *targets[mid])
    else:
        print(f"[{name}] WARNING: markers may be off, continuing", flush=True)
    page.mouse.move(80, 200)
    time.sleep(0.5)
    page.screenshot(path=str(shots / f"{name}_markers_final.png"))
    set_status(work, stage=f"markers_placed:{name}")
    # verify-gate: auto-Next when placement is within Mixamo tolerance
    # (at most one marker beyond 60px, none beyond 110px)
    bad = [m for m, e in errs.items() if e is None or e > 60]
    terrible = [m for m, e in errs.items() if e is None or e > 110]
    auto_ok = auto and len(bad) <= 1 and not terrible
    next_clicked = False
    if auto_ok:
        print(f"[{name}] markers verified - clicking Next", flush=True)
        page.click(".modal-footer button.btn-primary")
        next_clicked = True
        time.sleep(3)
    else:
        print(f"[{name}] MANUAL STEP: nudge markers in the browser if needed, then click NEXT.", flush=True)
        print(f"[{name}] (auto-verify {'off' if not auto else 'failed'}) - waiting for modal to close...", flush=True)
        set_status(work, stage=f"need_manual_next:{name}")
    # post-marker flow: rigging -> REVIEW screen (2nd Next) -> modal closes
    # capture console + failed responses to diagnose server-side rig failures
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
    while True:
        if "autorig-modal" not in html:
            break
        if time.time() - t0 > 1500:
            rig_timed_out = True
            break
        time.sleep(10)
        try:
            html = page.content()
        except Exception:
            continue
        n += 1
        if "autorig-modal" not in html:
            break
        # review screen: confirm text present -> click Next (confirm rig)
        if "confirm your Auto-Rigged character" in html or "confirm your auto-rigged character" in html.lower():
            if not reviewed:
                print(f"[{name}] rig done - confirming review (2nd Next)", flush=True)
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
        # headless fallback: nobody can nudge/click, so auto-click Next
        # once placement had its chance (3 min) instead of waiting forever
        if (not next_clicked and headless and time.time() - t0 > 240
                and modal_state(html) == "markers_review"):
            print(f"[{name}] headless fallback: clicking Next", flush=True)
            try:
                page.click(".modal-footer button.btn-primary")
                next_clicked = True
            except Exception as e:
                print(f"[{name}] fallback click failed: {e}", flush=True)
            time.sleep(5)
            continue
        # bounced/stuck at marker screen long after our Next click
        # (Mixamo silently refused to advance) -> fail fast with evidence
        if next_clicked and modal_state(html) == "markers_review" and time.time() - t0 > 420:
            try:
                page.screenshot(path=str(shots / f"{name}_markers_stuck.png"))
            except Exception:
                pass
            print(f"[{name}] stuck at marker screen after Next - Mixamo refused to advance", flush=True)
            bounced = True
            break
        if n % 6 == 0:
            try:
                page.screenshot(path=str(shots / f"{name}_rigwait_{n//6}.png"))
                print(f"[{name}] still rigging... ({int((time.time()-t0)//60)} min)", flush=True)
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
        set_status(work, stage=f"failed:{name}")
        return False
    soup = BeautifulSoup(html, "html.parser")
    h2 = soup.select_one(".product-nav h2")
    print(f"[{name}] RIG DONE character='{h2.get_text(' ', strip=True) if h2 else ''}'", flush=True)
    page.screenshot(path=str(shots / f"{name}_rigged.png"))
    # download with skin
    set_status(work, stage=f"download:{name}")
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
    set_status(work, stage=f"done:{name}", last_fbx=str(out_fbx))
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inputs", nargs="*", default=[])
    ap.add_argument("--outdir", default=".")
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--login-only", action="store_true",
                    help="open browser for login, then exit (used by Blender addon)")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    work = Path(a.workdir)
    shots = work / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    set_status(work, stage="start")
    pw = sync_playwright().start()
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(Path(a.profile)), headless=a.headless,
        viewport={"width": 1440, "height": 900}, accept_downloads=True)
    page = ctx.new_page() if not ctx.pages else ctx.pages[0]
    page.goto("https://www.mixamo.com", wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=30000)
    except Exception:
        pass
    if not is_logged_in(page.evaluate("window.location.href"), page.content()):
        print("NOT LOGGED IN — log in now (10 min window)", flush=True)
        set_status(work, stage="need_login")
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
        print("LOGIN OK — leaving browser open for 60s, then closing", flush=True)
        set_status(work, stage="login_ok")
        time.sleep(60)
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
            upsrc, ansrc = src, src
        else:
            upsrc = str(src)
            ansrc = analysis_obj_for(upsrc, work)
            print(f"analysis obj: {ansrc} (uploading original {upsrc})", flush=True)
        base = re.sub(r"_\d{6}_norm$", "", Path(upsrc).stem)
        out = outdir / (base + "_mixamo_rigged.fbx")
        try:
            if not rig_one(page, upsrc, ansrc, out, work, shots, a.auto, a.headless):
                ok_all = False
        except Exception as e:
            print(f"[{src}] FAILED: {e}", flush=True)
            import traceback; traceback.print_exc()
            ok_all = False
    print("ALL DONE" if ok_all else "DONE WITH FAILURES", flush=True)
    set_status(work, stage="all_done" if ok_all else "done_with_failures")
    ctx.close(); pw.stop()
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
