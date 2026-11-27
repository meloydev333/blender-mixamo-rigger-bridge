"""Pose-based screen landmarks for Mixamo markers (MediaPipe).
Maps: nose->chin(below nose), wrists, elbows, knees, hip-mid->groin.
Falls back to None when landmarks are missing/low-confidence.
"""
LANDMARK_NAMES = ["nose", "larm", "rarm", "lelbow", "relbow", "lknee", "rknee", "groin"]

_MP_MAP = {  # mediapipe pose landmark index -> our marker
    0: "nose",
    15: "larm", 16: "rarm",   # 15 = LEFT wrist (subject left), 16 = RIGHT wrist
    13: "lelbow", 14: "relbow",
    25: "lknee", 26: "rknee",
    23: "lhip", 24: "rhip",
    11: "lsh", 12: "rsh",
}


def detect(shot_path, min_vis=0.5):
    """Returns dict marker -> (x, y) in image pixels, plus debug info."""
    import numpy as np
    from PIL import Image
    import mediapipe as mp
    img = np.asarray(Image.open(shot_path).convert("RGB"))
    h, w = img.shape[:2]
    with mp.solutions.pose.Pose(static_image_mode=True,
                                model_complexity=2,
                                min_detection_confidence=0.3) as pose:
        res = pose.process(img)
    if not res.pose_landmarks:
        return {}, {"ok": False, "reason": "no pose"}
    lm = res.pose_landmarks.landmark
    pts = {}
    for idx, name in _MP_MAP.items():
        p = lm[idx]
        pts[name] = (p.x * w, p.y * h, p.visibility)
    dbg = {"ok": True, "vis": {k: round(v[2], 2) for k, v in pts.items()}}
    # facing check: subject-left shoulder should appear right of subject-right
    # shoulder when facing the camera; else swap L/R (back view / yaw)
    if pts["lsh"][0] < pts["rsh"][0]:
        swap = {"larm": "rarm", "lelbow": "relbow", "lknee": "rknee"}
        pts = {swap.get(k, k): v for k, v in pts.items()}
        dbg["swapped"] = True
    out = {}
    need = {"nose": 0.3, "larm": min_vis, "rarm": min_vis, "lelbow": min_vis,
            "relbow": min_vis, "lknee": min_vis, "rknee": min_vis,
            "lhip": min_vis, "rhip": min_vis}
    if any(pts[k][2] < v for k, v in need.items()):
        dbg["ok"] = False
        dbg["reason"] = "low visibility"
        return {}, dbg
    nx, ny, _ = pts["nose"]
    # Mixamo chin marker goes on the jaw: below the nose tip
    out["chin"] = (nx, ny + 0.035 * h)
    out["larm"] = pts["larm"][:2]
    out["rarm"] = pts["rarm"][:2]
    out["lelbow"] = pts["lelbow"][:2]
    out["relbow"] = pts["relbow"][:2]
    out["lknee"] = pts["lknee"][:2]
    out["rknee"] = pts["rknee"][:2]
    out["groin"] = ((pts["lhip"][0] + pts["rhip"][0]) / 2,
                    (pts["lhip"][1] + pts["rhip"][1]) / 2)
    return out, dbg


if __name__ == "__main__":
    import sys, json
    for p in sys.argv[1:]:
        pts, dbg = detect(p)
        print(f"== {p}\n  dbg={json.dumps(dbg)}")
        for k, v in pts.items():
            print(f"  {k:7s} x={v[0]:7.1f} y={v[1]:7.1f}")
