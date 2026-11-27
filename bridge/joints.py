"""Generic joint estimator for Mixamo marker placement.
Assumptions: single upright humanoid mesh, Y-up, feet near y=0, facing +Z,
arms spread (T/A-pose). Returns model-space (x, y) per marker + bbox meta.
Uses measured extremes + front-profile analysis, not fixed ratios, so it
adapts to other characters (tall/short, big heads, hats, boots).
"""
from pathlib import Path

import numpy as np


def load_obj_verts(path):
    verts = []
    with open(path, "r", errors="ignore") as fh:
        for line in fh:
            if line.startswith("v "):
                p = line.split()
                try:
                    verts.append((float(p[1]), float(p[2]), float(p[3])))
                except (ValueError, IndexError):
                    pass
    a = np.asarray(verts, dtype=float)
    if a.size == 0:
        raise ValueError(f"no verts parsed: {path}")
    return a


def estimate_joints(a):
    """a: (N,3) verts, Y-up, facing +Z. Returns (dict marker -> (x, y), meta)."""
    xs, ys = a[:, 0], a[:, 1]
    minx, maxx = float(xs.min()), float(xs.max())
    miny, maxy = float(ys.min()), float(ys.max())
    W, H = maxx - minx, maxy - miny
    cx = (minx + maxx) / 2
    j = {}

    # ---- wrists: extreme-x verts (hands), inset toward body ----
    iL, iR = int(np.argmin(xs)), int(np.argmax(xs))
    wrist_y = float((ys[iL] + ys[iR]) / 2)
    j["rarm"] = (minx + 0.045 * W, wrist_y)   # screen-left  = char-right
    j["larm"] = (maxx - 0.045 * W, wrist_y)   # screen-right = char-left

    # ---- elbows: ~60% out from center to wrist, just above wrist height ----
    j["relbow"] = (0.60 * (minx + 0.045 * W) + 0.40 * cx, wrist_y + 0.010 * H)
    j["lelbow"] = (0.60 * (maxx - 0.045 * W) + 0.40 * cx, wrist_y + 0.010 * H)

    # ---- groin: gap detection on dense meshes, else proportion ----
    # (sparse meshes have empty bands everywhere, so detection misfires)
    scan_ys = np.arange(miny + 0.58 * H, miny + 0.28 * H, -0.01 * H)
    densities = [int(np.sum(np.abs(ys - y) < 0.008 * H)) for y in scan_ys]
    groin_y = None
    if float(np.median(densities)) >= 15:
        for y in scan_ys:
            band = a[np.abs(ys - y) < 0.008 * H]
            if len(band) < 8:
                continue
            near = band[np.abs(band[:, 0] - cx) < 0.015 * W]
            if len(near) == 0:
                groin_y = float(y)
                break
    if groin_y is None:
        groin_y = float(miny + 0.47 * H)
    # plausibility: groin always sits in [0.42H, 0.55H] (reject garment artifacts)
    if not (miny + 0.42 * H <= groin_y <= miny + 0.55 * H):
        groin_y = float(miny + 0.47 * H)
    j["groin"] = (cx, groin_y)

    # ---- knees: leg centers measured in band below groin ----
    knee_y = float(groin_y - 0.21 * H)
    band = a[np.abs(ys - knee_y) < 0.02 * H]
    if len(band) > 4:
        left, right = band[band[:, 0] < cx], band[band[:, 0] >= cx]
        kx_l = float(left[:, 0].mean()) if len(left) else cx + 0.07 * W
        kx_r = float(right[:, 0].mean()) if len(right) else cx - 0.07 * W
    else:
        kx_l, kx_r = cx + 0.07 * W, cx - 0.07 * W
    j["lknee"] = (kx_l if kx_l > cx else cx + 0.07 * W, knee_y)
    j["rknee"] = (kx_r if kx_r < cx else cx - 0.07 * W, knee_y)

    # ---- chin: nose = max-z vert in a TIGHT face column (xc +/- 0.05W),
    # searched in [0.70H, 0.865H]: tight column rejects ties/wide mustaches,
    # the 0.865H cap rejects hat brims; chin sits just below the nose ----
    face = a[np.abs(a[:, 0] - cx) < 0.05 * W]
    fy, fz = face[:, 1], face[:, 2]
    flo, fhi = miny + 0.70 * H, miny + 0.865 * H
    cand = face[(fy >= flo) & (fy <= fhi)]
    if len(cand) == 0:
        cand = face[(fy >= miny + 0.60 * H)]
    ni = int(np.argmax(cand[:, 2]))
    nose_y, nose_z = float(cand[ni, 1]), float(cand[ni, 2])
    chin_y = nose_y - 0.08 * H
    y = nose_y
    while y > flo:
        y -= 0.01 * H
        slab = face[np.abs(fy - y) < 0.008 * H]
        if len(slab) == 0:
            continue
        if float(slab[:, 2].max()) < nose_z - 0.10:
            chin_y = float(y)
            break
    chin_y = float(max(chin_y, nose_y - 0.07 * H))  # recession can undershoot on sparse meshes
    chin_y = float(np.clip(chin_y, miny + 0.60 * H, miny + 0.88 * H))
    chin_x = float(np.clip(float(np.median(face[(fy >= chin_y - 0.05 * H) & (fy <= chin_y + 0.10 * H), 0])),
                                cx - 0.05 * W, cx + 0.05 * W)) if np.any((fy >= chin_y - 0.05 * H) & (fy <= chin_y + 0.10 * H)) else cx
    j["chin"] = (chin_x, chin_y)

    meta = {"bbox": (minx, maxx, miny, maxy), "W": W, "H": H, "cx": cx}
    return j, meta


def normalize_obj(src, dst):
    """Normalize an OBJ for Mixamo: face +Z, feet at y=0. Returns dst path.
    Detects facing via head-band protrusion (nose/brim sticks out front)."""
    a = load_obj_verts(src)
    xs, ys, zs = a[:, 0], a[:, 1], a[:, 2]
    miny, maxy = float(ys.min()), float(ys.max())
    H = maxy - miny
    head = a[ys > miny + 0.80 * H]
    if len(head) == 0:
        head = a
    fwd = float(head[:, 2].max())   # front protrusion (+Z)
    bwd = float(-head[:, 2].min())  # back protrusion (-Z)
    flip = bwd > fwd
    lines = []
    with open(src, "r", errors="ignore") as fh:
        for line in fh:
            if line.startswith("v "):
                p = line.split()
                x, y, z = float(p[1]), float(p[2]) - miny, float(p[3])
                if flip:
                    x, z = -x, -z
                lines.append(f"v {x:.6f} {y:.6f} {z:.6f}\n")
            elif line.startswith("mtllib"):
                continue  # drop material refs (Mixamo ignores them anyway)
            else:
                lines.append(line)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "w") as fh:
        fh.writelines(lines)
    return str(dst)


if __name__ == "__main__":
    import sys
    from pathlib import Path
    _args = [p for p in sys.argv[1:] if not p.startswith("--")]
    if "--normalize" in sys.argv:
        i = sys.argv.index("--normalize")
        print(normalize_obj(sys.argv[i + 1], sys.argv[i + 2]))
        sys.exit(0)
    for p in _args:
        a = load_obj_verts(p)
        j, m = estimate_joints(a)
        print(f"== {p}  W={m['W']:.2f} H={m['H']:.2f} cx={m['cx']:.3f}")
        for k, v in j.items():
            print(f"  {k:7s} x={v[0]:+.3f} y={v[1]:+.3f}")
