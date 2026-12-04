"""reel-tool bgphoto <job> <image> [--clean X0,Y0,X1,Y1 ...] [--text-only] [--blur 3] [--dim 0.82] [--focus X,Y]

Prepares a photo to stand BEHIND the speaker ("bgswap" in visuals.json): covers 1080x1920 (crop around --focus, 0..1 of the
photo, default the centre), a light blur and a little darkening so the speaker and the subtitles stay readable, and paints out
what must not be shown (someone else's burned-in title or subtitle, a player icon): --clean boxes are pixels of the ORIGINAL
photo; with --text-only only the bright or dark text strokes inside each box are painted out (less smear on a busy photo).
Writes <job>/bg_photo.png and prints the visuals.json entry. Then look at bg_photo.png yourself before rendering.
"""
import sys
from pathlib import Path

import cv2
import numpy as np

import common as C


def main(argv):
    if len(argv) < 2:
        C.fail("usage: reel-tool bgphoto <job> <image> [--clean X0,Y0,X1,Y1 ...] [--text-only] [--blur 3] [--dim 0.82] [--focus X,Y]")
    job = C.job_dir(argv[0]); src = Path(argv[1])
    if not src.is_absolute() and not src.exists():
        src = C.PROJECT / src
    img = cv2.imdecode(np.fromfile(str(src), np.uint8), cv2.IMREAD_COLOR) if src.exists() else None
    if img is None:
        C.fail(f"cannot read the photo {src}")
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    boxes = [tuple(int(float(v)) for v in argv[i + 1].split(",")) for i, a in enumerate(argv) if a == "--clean"]
    if boxes:
        mask = np.zeros(img.shape[:2], np.uint8); g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        for x0, y0, x1, y1 in boxes:
            if "--text-only" in argv:
                sub = g[y0:y1, x0:x1]; mask[y0:y1, x0:x1] = ((sub > 200) | (sub < 40)).astype(np.uint8) * 255
            else:
                mask[y0:y1, x0:x1] = 255
        mask = cv2.dilate(mask, np.ones((7, 7), np.uint8))
        img = cv2.inpaint(img, mask, 7, cv2.INPAINT_TELEA)
    h, w = img.shape[:2]; s = max(1080 / w, 1920 / h); nw, nh = int(round(w * s)), int(round(h * s))
    img = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LANCZOS4 if s > 1 else cv2.INTER_AREA)
    fx, fy = (float(v) for v in (opt("--focus") or "0.5,0.5").split(","))
    x = int(min(max(fx * nw - 540, 0), nw - 1080)); y = int(min(max(fy * nh - 960, 0), nh - 1920))
    img = img[y:y + 1920, x:x + 1080]
    b = float(opt("--blur", "3"))
    if b > 0:
        img = cv2.GaussianBlur(img, (0, 0), b)
    img = np.clip(img.astype(np.float32) * float(opt("--dim", "0.82")), 0, 255).astype(np.uint8)
    out = job / "bg_photo.png"; cv2.imencode(".png", img)[1].tofile(str(out))
    print(f"{out}: 1080x1920 from {w}x{h}" + (f", {len(boxes)} area(s) painted out" if boxes else ""))
    print('visuals.json: "bgswap": {"t0": 0, "t1": <end of the hook line>, "image": "bg_photo.png", "fade": 0.4}  (macOS)')


if __name__ == "__main__":
    main(sys.argv[1:])
