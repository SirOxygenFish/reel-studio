"""reel-tool gaze <job> [--fps 10]: numeric eye-contact track of the cut (no images to look at), on the built pieces
(the same 9:16 framing as the Reel; run reel-tool pieces first).

Per frame: YuNet face -> head yaw / pitch proxies from the 5 landmarks, the iris (darkest blob) offset inside each eye crop
and eye openness. Baseline = the median over every face frame of the cut (a speaker looks at the lens most of the time). A
frame is AWAY when yaw, pitch or iris deviate more than 3.5 MAD from it, the lids drop under 55 % of their usual opening,
or the face is gone (turned to a board, out of frame). Runs of >= 0.2 s are kept, in Reel seconds, in gaze.json together
with the eye line per frame (for the title check).

What to do with them (the gate checks it): in a hybrid, every look-away run must sit inside an animation segment (move a
segment boundary to a sentence boundary that covers it, or give that sentence its own scene); otherwise take another take,
or name the words as worth re-recording and record it: reel-tool mark <job> gaze "...". Titles never sit on the eyes:
the gate compares the title box with the eye line while the title shows.
"""
import subprocess, sys
from pathlib import Path

import numpy as np

import common as C

W, H = 540, 960
MIN_RUN = 0.2


def track(files_offs, fps):
    """[(t, row|None)] for every frame of every piece; row = (yaw, pitch, iris, open, eye_y, face_w, chin_y) in 1080x1920"""
    import cv2
    det = cv2.FaceDetectorYN.create(C.yunet(), "", (W, H), 0.8)
    rows = []
    for f, off, dur in files_offs:
        raw = subprocess.run([C.FF, "-v", "error", "-i", str(f), "-t", f"{dur:.3f}", "-vf", f"fps={fps},scale={W}:{H}", "-pix_fmt", "bgr24",
                              "-f", "rawvideo", "-"], capture_output=True).stdout
        fr = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)
        for i, im in enumerate(fr):
            t = round(off + i / fps, 3)
            _, fs = det.detect(np.ascontiguousarray(im))
            if fs is None or not len(fs):
                rows.append((t, None)); continue
            b = max(fs, key=lambda r: r[2] * r[3]); x, y, w, h = b[:4]; re_, le, no = b[4:6], b[6:8], b[8:10]
            if w < W * 0.18:                                    # a small face is a picture in the frame, not the speaker
                rows.append((t, None)); continue
            iod = float(np.linalg.norm(le - re_)) or 1.0; mid = (le + re_) / 2
            yaw = (no[0] - mid[0]) / iod; pitch = (no[1] - mid[1]) / iod
            g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY); dx, op = [], []
            for c in (re_, le):
                r = int(iod * 0.32); x0, y0 = int(c[0] - r), int(c[1] - r * 0.6)
                crop = g[max(0, y0):y0 + int(r * 1.2), max(0, x0):x0 + 2 * r]
                if crop.size == 0:
                    continue
                m = crop <= np.percentile(crop, 12); ys, xs = np.nonzero(m)
                if len(xs) < 5:
                    continue
                dx.append((xs.mean() - crop.shape[1] / 2) / r); op.append((ys.max() - ys.min() + 1) / crop.shape[0])
            rows.append((t, (float(yaw), float(pitch), float(np.mean(dx)) if dx else np.nan, float(np.mean(op)) if op else np.nan,
                             float(mid[1] * 2), float(w * 2), float((y + h) * 2))))
    return rows


def away_runs(rows, fps):
    F = np.array([r for _, r in rows if r is not None])
    if not len(F):
        return [], None
    med = np.nanmedian(F[:, :4], 0); mad = np.nanmedian(np.abs(F[:, :4] - med), 0) + 1e-6
    flags = []
    for t, r in rows:
        if r is None:
            flags.append((t, {"no face"})); continue
        z = np.abs((np.array(r[:3]) - med[:3]) / mad[:3])
        why = {n for n, v in zip(("head turned", "head down/up", "eyes off the lens"), z) if v > 3.5}
        if r[3] < med[3] * 0.55:
            why.add("lids down")
        flags.append((t, why))
    runs, cur = [], None
    for t, why in flags:
        if why and cur and t - cur[1] <= 1.5 / fps:
            cur[1] = t; cur[2] |= why
        elif why:
            cur and runs.append(cur); cur = [t, t, set(why)]
    cur and runs.append(cur)
    out = [[round(a, 2), round(b + 1 / fps, 2), sorted(w)] for a, b, w in runs if b + 1 / fps - a >= MIN_RUN - 1e-6]
    return out, med


def main(argv):
    job = C.job_dir(argv[0]).resolve()
    fps = float(argv[argv.index("--fps") + 1]) if "--fps" in argv else 10.0
    import checks
    from autocut import out_time_map
    cut = C.load_json(job / "cut.json") or C.fail("no cut.json: run reel-tool analyze")
    P = cut["pieces"]; offs, total = out_time_map(P)
    files = [checks.piece_file(job, p) for p in P]
    if not all(f.exists() for f in files):
        C.fail("pieces not built yet: run reel-tool pieces " + job.name)
    rows = track([(f, o, p["b"] - p["a"]) for f, o, p in zip(files, offs, P)], fps)
    runs, med = away_runs(rows, fps)
    face = sum(r is not None for _, r in rows)
    C.save_json(job / "gaze.json", {"fps": fps, "frames": len(rows), "face_frames": face, "away": runs,
                                    "eyes": [[t, round(r[4]), round(r[5]), round(r[6])] if r else [t, None, None, None] for t, r in rows],
                                    "baseline": None if med is None else [round(float(v), 3) for v in med]})
    print(f"face in {face} of {len(rows)} frames at {fps:g} fps ({total:.1f} s)")
    if med is not None:
        print(f"baseline: yaw {med[0]:.2f}, pitch {med[1]:.2f}, iris {med[2]:.2f}, lids {med[3]:.2f}")
    for a, b, w in runs:
        print(f"AWAY {a:6.2f}-{b:6.2f} s  ({', '.join(w)})")
    print(f"{len(runs)} look-away runs" + (": cover them with animation, or another take, or name them for re-recording" if runs else ""))


if __name__ == "__main__":
    main(sys.argv[1:])
