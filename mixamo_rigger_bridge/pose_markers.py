"""Screen-space joint detection for Mixamo marker placement (small vision model).

Backend: YOLO11-nano pose as plain ONNX, run with onnxruntime on CPU
(~12 MB weights, downloaded once to <work>/models, then cached offline).
No torch needed. Works with the numpy 2.x stack already used by the bridge.
Fallback backend: MediaPipe Pose, if installed.
Final fallback: no detections -> the pipeline uses its geometry path.

Public API (unchanged):
    detect(shot_path, min_vis=0.35, model_path=None)
        -> (dict marker -> (x, y), dbg dict)
Markers: chin, larm, rarm, lelbow, relbow, lknee, rknee, groin.
Coordinates are screenshot pixels (same space the pipeline drags in).
"""
LANDMARK_NAMES = ["chin", "larm", "rarm", "lelbow", "relbow", "lknee", "rknee", "groin"]

MODEL_URL = ("https://github.com/ultralytics/assets/releases/"
             "download/v8.3.0/yolo11n-pose.onnx")
MODEL_NAME = "yolo11n-pose.onnx"

# COCO keypoint indices in the YOLO pose output.
_KPT = {"nose": 0,
        "lsh": 5, "rsh": 6,
        "lelbow": 7, "relbow": 8,
        "larm": 9, "rarm": 10,
        "lhip": 11, "rhip": 12,
        "lknee": 13, "rknee": 14}

_SESSION = None
_SESSION_PATH = None


def default_model_path(workdir=None):
    """Cache location for the weights: <work>/models/yolov8n-pose.onnx."""
    import os
    from pathlib import Path
    if workdir:
        return str(Path(workdir) / "models" / MODEL_NAME)
    root = os.environ.get("MIXAMO_POSE_MODEL")
    if root:
        return root
    home = Path.home() / "MixamoBridge" / "models" / MODEL_NAME
    return str(home)


def ensure_model(model_path=None, workdir=None, timeout=120):
    """Download weights once if missing. Returns path, raises on failure."""
    from pathlib import Path
    import urllib.request
    p = Path(model_path or default_model_path(workdir))
    if p.is_file() and p.stat().st_size > 1_000_000:
        return str(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    req = urllib.request.Request(MODEL_URL, headers={"User-Agent": "mixamo-bridge"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    tmp.replace(p)
    if p.stat().st_size < 1_000_000:
        raise RuntimeError(f"downloaded model too small ({p.stat().st_size} bytes)")
    return str(p)


def _session(model_path):
    global _SESSION, _SESSION_PATH
    if _SESSION is None or _SESSION_PATH != model_path:
        import onnxruntime as ort
        _SESSION = ort.InferenceSession(model_path,
                                       providers=["CPUExecutionProvider"])
        _SESSION_PATH = model_path
    return _SESSION


def _detect_yolo(shot_path, min_vis, model_path):
    import numpy as np
    from PIL import Image
    img = np.asarray(Image.open(shot_path).convert("RGB"))
    h, w = img.shape[:2]
    # letterbox to 640
    s = min(640.0 / w, 640.0 / h)
    nw, nh = int(round(w * s)), int(round(h * s))
    dw, dh = (640 - nw) / 2.0, (640 - nh) / 2.0
    from PIL import Image as _I
    canvas = np.full((640, 640, 3), 114, np.uint8)
    canvas[int(dh):int(dh) + nh, int(dw):int(dw) + nw] = np.asarray(
        _I.fromarray(img).resize((nw, nh)))
    inp = (canvas.transpose(2, 0, 1)[None].astype(np.float32) / 255.0)
    sess = _session(model_path)
    out = sess.run(None, {sess.get_inputs()[0].name: inp})[0]  # [1,56,8400]
    det = out[0].T  # [8400,56]: cx,cy,bw,bh,score,kpt(17*3)
    scores = det[:, 4]
    keep = scores > 0.25
    if not np.any(keep):
        return {}, {"ok": False, "reason": "no person", "backend": "yolo-onnx"}
    det = det[keep]
    boxes = det[:, :4].copy()
    boxes[:, 0] -= boxes[:, 2] / 2
    boxes[:, 1] -= boxes[:, 3] / 2
    boxes[:, 2] += boxes[:, 0]
    boxes[:, 3] += boxes[:, 1]
    # NMS (single class): keep best, suppress IoU > 0.5
    import cv2
    idxs = cv2.dnn.NMSBoxes(boxes.tolist(), det[:, 4].tolist(), 0.25, 0.5)
    if len(idxs) == 0:
        return {}, {"ok": False, "reason": "nms empty", "backend": "yolo-onnx"}
    idxs = np.asarray(idxs).flatten()
    # Biggest box = the character in the auto-rigger viewport (page
    # thumbnails around it are much smaller).
    areas = (boxes[idxs, 2] - boxes[idxs, 0]) * (boxes[idxs, 3] - boxes[idxs, 1])
    best = det[idxs[int(np.argmax(areas))]]
    raw = best[5:].reshape(17, 3)
    pts = {}
    for name, i in _KPT.items():
        x, y, c = (float(v) for v in raw[i])
        pts[name] = ((x - dw) / s, (y - dh) / s, c)
    dbg = {"ok": True, "backend": "yolo-onnx",
           "conf": {k: round(v[2], 2) for k, v in pts.items()}}
    # Back-view guard: subject-left shoulder should appear screen-RIGHT when
    # the character faces the camera; else swap L/R.
    if pts["lsh"][0] < pts["rsh"][0]:
        swap = {"larm": "rarm", "lelbow": "relbow", "lknee": "rknee"}
        pts = {swap.get(k, k): v for k, v in pts.items()}
        dbg["swapped"] = True
    need = {"nose": 0.25, "larm": min_vis, "rarm": min_vis, "lelbow": min_vis,
            "relbow": min_vis, "lknee": min_vis, "rknee": min_vis,
            "lhip": min_vis, "rhip": min_vis}
    if any(pts[k][2] < v for k, v in need.items()):
        dbg["ok"] = False
        dbg["reason"] = "low confidence"
        return {}, dbg
    nx, ny, _ = pts["nose"]
    # Mixamo chin marker goes on the jaw: just below the nose tip.
    out = {"chin": (nx, ny + 0.035 * h)}
    for m in ("larm", "rarm", "lelbow", "relbow", "lknee", "rknee"):
        out[m] = pts[m][:2]
    out["groin"] = ((pts["lhip"][0] + pts["rhip"][0]) / 2,
                    (pts["lhip"][1] + pts["rhip"][1]) / 2)
    return out, dbg


_MP_MAP = {  # mediapipe pose landmark index -> our marker
    0: "nose",
    15: "larm", 16: "rarm",   # 15 = LEFT wrist (subject left), 16 = RIGHT wrist
    13: "lelbow", 14: "relbow",
    25: "lknee", 26: "rknee",
    23: "lhip", 24: "rhip",
    11: "lsh", 12: "rsh",
}


def _detect_mediapipe(shot_path, min_vis):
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
        return {}, {"ok": False, "reason": "no pose", "backend": "mediapipe"}
    lm = res.pose_landmarks.landmark
    pts = {}
    for idx, name in _MP_MAP.items():
        p = lm[idx]
        pts[name] = (p.x * w, p.y * h, p.visibility)
    dbg = {"ok": True, "backend": "mediapipe",
           "vis": {k: round(v[2], 2) for k, v in pts.items()}}
    # facing check: subject-left shoulder should appear right of subject-right
    # shoulder when facing the camera; else swap L/R (back view / yaw)
    if pts["lsh"][0] < pts["rsh"][0]:
        swap = {"larm": "rarm", "lelbow": "relbow", "lknee": "rknee"}
        pts = {swap.get(k, k): v for k, v in pts.items()}
        dbg["swapped"] = True
    need = {"nose": 0.3, "larm": min_vis, "rarm": min_vis, "lelbow": min_vis,
            "relbow": min_vis, "lknee": min_vis, "rknee": min_vis,
            "lhip": min_vis, "rhip": min_vis}
    if any(pts[k][2] < v for k, v in need.items()):
        dbg["ok"] = False
        dbg["reason"] = "low visibility"
        return {}, dbg
    nx, ny, _ = pts["nose"]
    # Mixamo chin marker goes on the jaw: below the nose tip
    out = {"chin": (nx, ny + 0.035 * h)}
    for m in ("larm", "rarm", "lelbow", "relbow", "lknee", "rknee"):
        out[m] = pts[m][:2]
    out["groin"] = ((pts["lhip"][0] + pts["rhip"][0]) / 2,
                    (pts["lhip"][1] + pts["rhip"][1]) / 2)
    return out, dbg


def detect(shot_path, min_vis=0.35, model_path=None, workdir=None):
    """Returns dict marker -> (x, y) in image pixels, plus debug info."""
    try:
        mp = model_path or ensure_model(workdir=workdir)
        return _detect_yolo(shot_path, min_vis, mp)
    except Exception as e:
        yolo_err = f"{type(e).__name__}: {e}"
    try:
        out, dbg = _detect_mediapipe(shot_path, min_vis=0.5)
        dbg["yolo_error"] = yolo_err
        return out, dbg
    except Exception as e:
        return {}, {"ok": False, "reason": "no backend",
                    "yolo_error": yolo_err,
                    "mediapipe_error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import sys, json
    for p in sys.argv[1:]:
        pts, dbg = detect(p)
        print(f"== {p}\n  dbg={json.dumps(dbg)}")
        for k, v in pts.items():
            print(f"  {k:7s} x={v[0]:7.1f} y={v[1]:7.1f}")
