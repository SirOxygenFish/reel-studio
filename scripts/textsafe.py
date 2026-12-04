"""reel-tool textsafe <job> [--fit]: the hard safe-box check for the burned-in title and subtitles.

Every Dialogue of subs.ass is drawn ALONE by libass (the same ffmpeg `ass` filter the render burns with) on a flat grey
1080x1920 frame, in its FINAL animation state (\\t(...) targets applied, so the 110 % highlighted word counts; fades removed).
Every pixel that differs from the grey (fill, outline, shadow) is measured: the box includes outline and shadow, it is not a
font-size estimate. The box rules are common.SAFE_BOX (config safe_box): x 70..1010 everywhere, y >= 100, y <= 1720, and in the
rows of Instagram's right-side buttons (1270..1800) nothing right of x 950.

--fit shrinks the font of every line (all events of one line together) and of the title until they fit, then rewrites subs.ass.
`reel-tool subs` runs the fit itself; `reel-tool render` refuses a subs.ass that fails (--no-safe-check skips it); the gate
checks it again. Exit 0 PASS, 3 FAIL.
"""
import os, re, shutil, subprocess, sys
from pathlib import Path

import numpy as np

import common as C

GREY = 128


def _final_state(txt):
    txt = re.sub(r"\\fade?\([^)]*\)", "", txt)
    while True:                                                    # \t(a,b,TAGS) / \t(TAGS) / \t(a,b,accel,TAGS) -> TAGS
        m = re.search(r"\\t\(", txt)
        if not m:
            break
        d, j = 1, m.end()
        while d and j < len(txt):
            d += {"(": 1, ")": -1}.get(txt[j], 0); j += 1
        inner = txt[m.end():j - 1]
        txt = txt[:m.start()] + (inner[inner.index("\\"):] if "\\" in inner else "") + txt[j:]
    return txt


def _ts(t):
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def _secs(s):
    h, m, x = s.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(x)


def fonts_dir(job) -> str:
    """the subtitle font copied next to subs.ass (as the render does), so libass finds exactly that font"""
    J = C.load_json(Path(job) / "job.json", {}) or {}
    _, ttf = C.sub_font(C.brand(J.get("brand"))["subs"])
    d = Path(job) / "_fonts"; d.mkdir(exist_ok=True)
    if ttf and not (d / Path(ttf).name).exists():
        shutil.copy(ttf, d / Path(ttf).name)
    return str(d)


def read(ass):
    head, evs = [], []
    for ln in Path(ass).read_text(encoding="utf-8-sig").splitlines():
        if ln.startswith("Dialogue:"):
            evs.append(ln[len("Dialogue:"):].split(",", 9))
        elif not ln.startswith("Comment:"):
            head.append(ln)
    return head, evs


def measure(ass, fontsdir):
    """[{i, style, start, text, box (x0, y0, x1, y1) | None, cols: x max inside the button rows | None}]"""
    head, evs = read(ass)
    if not evs:
        return []
    hj = "\n".join(head)
    W = int(re.search(r"PlayResX:\s*(\d+)", hj).group(1)); H = int(re.search(r"PlayResY:\s*(\d+)", hj).group(1))
    body = []
    for i, p in enumerate(evs):                                    # event i alone on frame i+1 (10 fps)
        q = list(p); q[1], q[2] = _ts((i + 1) * 0.1 - 0.04), _ts((i + 1) * 0.1 + 0.04); q[9] = _final_state(p[9])
        body.append("Dialogue:" + ",".join(q))
    probe = Path(ass).parent / "_safeprobe.ass"
    probe.write_text("\n".join(head).rstrip() + "\n" + "\n".join(body) + "\n", encoding="utf-8-sig")
    n = len(evs) + 1
    sb = C.safe_box(); ya, yb, _ = sb.get("buttons") or (0, 0, 0)
    cmd = [C.FF, "-v", "error", "-f", "lavfi", "-i", f"color=c=0x808080:s={W}x{H}:r=10:d={n / 10 + 0.05}",
           "-vf", f"ass={probe.name}:fontsdir={os.path.relpath(fontsdir, probe.parent)},format=gray", "-frames:v", str(n), "-f", "rawvideo", "-"]
    pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(probe.parent))
    out, k = [], 0
    try:
        while k < n:
            raw = pr.stdout.read(W * H)
            if len(raw) < W * H:
                break
            if k:
                p = evs[k - 1]; m = np.abs(np.frombuffer(raw, np.uint8).reshape(H, W).astype(np.int16) - GREY) > 6
                ys, xs = np.nonzero(m)
                box = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())) if len(xs) else None
                bx = np.nonzero(m[ya:yb].any(axis=0))[0] if box and yb > ya else []
                out.append(dict(i=k - 1, style=p[3].strip(), start=_secs(p[1]), end=_secs(p[2]), box=box,
                                cols=int(bx.max()) if len(bx) else None, text=re.sub(r"\{[^}]*\}", "", p[9]).replace("\\N", " / ")))
            k += 1
    finally:
        err = pr.stderr.read().decode("utf-8", "replace"); pr.wait(); probe.unlink(missing_ok=True)
    if len(out) != len(evs):
        C.fail("textsafe: libass did not draw every line (" + err[-300:] + ")")
    return out


def violations(e, sb=None):
    sb = sb or C.safe_box(); b = e["box"]
    if b is None:
        return []
    (x0, x1), bad = sb["x"], []
    if b[0] < x0: bad.append(f"left {b[0]} < {x0}")
    if b[2] > x1: bad.append(f"right {b[2]} > {x1}")
    if b[1] < sb["top"]: bad.append(f"top {b[1]} < {sb['top']}")
    if b[3] > sb["bottom"]: bad.append(f"bottom {b[3]} > {sb['bottom']}")
    if sb.get("buttons") and e["cols"] is not None and e["cols"] > sb["buttons"][2]:
        bad.append(f"under the right-side buttons: x {e['cols']} > {sb['buttons'][2]} in rows {sb['buttons'][0]}-{sb['buttons'][1]}")
    return bad


def check(ass, fontsdir, verbose=True):
    evs = measure(ass, fontsdir); fails = [(e, v) for e in evs for v in [violations(e)] if v]
    if verbose:
        for st in ("Title", None):
            bx = [e["box"] for e in evs if e["box"] and ((e["style"] == st) if st else e["style"] != "Title")]
            if bx:
                print(f"textsafe: {'title' if st else 'subs '} x {min(b[0] for b in bx)}..{max(b[2] for b in bx)}  "
                      f"y {min(b[1] for b in bx)}..{max(b[3] for b in bx)}  ({len(bx)} events)")
        for e, v in fails[:30]:
            print(f"  FAIL {e['style']} {e['start']:.2f} s «{e['text']}»: " + "; ".join(v))
        print(f"textsafe: {'PASS' if not fails else 'FAIL'} ({len(evs)} events, {len(fails)} outside the safe box)")
    return fails, evs


def _style_sizes(head):
    out = {}
    for ln in head:
        if ln.startswith("Style:"):
            f = ln[6:].split(",")
            out[f[0].strip()] = float(f[2])
    return out


def _scale_fs(txt, f, base):
    """multiply the first \\fs of the line by f (insert one from the style size when there is none)"""
    m = re.search(r"\\fs(\d+(?:\.\d+)?)", txt)
    if m:
        return txt[:m.start()] + f"\\fs{max(20, float(m.group(1)) * f):.0f}" + txt[m.end():]
    tag = f"\\fs{max(20, base * f):.0f}"
    return "{" + tag + txt[1:] if txt.startswith("{") else "{" + tag + "}" + txt


def fit(ass, fontsdir, passes=5, verbose=True):
    """shrink what does not fit (a whole line at a time) until PASS or no further gain; rewrites subs.ass"""
    for k in range(passes):
        fails, evs = check(ass, fontsdir, verbose=False)
        if not fails:
            break
        head, raw = read(ass); sizes = _style_sizes(head); sb = C.safe_box(); x0, x1 = sb["x"]
        need = {}
        for e, v in fails:
            b = e["box"]; cx = (b[0] + b[2]) / 2; w = b[2] - b[0] + 1
            right = x1 if e["cols"] is None or not sb.get("buttons") else min(x1, sb["buttons"][2])
            room = 2 * max(1.0, min(cx - x0, right - cx))
            f = min(0.97, room / w * 0.98) if any(s.startswith(("left", "right", "under")) for s in v) else 0.93
            key = (e["style"], re.sub(r"\{[^}]*\}", "", raw[e["i"]][9]))   # every event of one line shrinks together
            need[key] = min(need.get(key, 1.0), max(0.5, f))
        for p in raw:
            key = (p[3].strip(), re.sub(r"\{[^}]*\}", "", p[9]))
            if key in need:
                p[9] = _scale_fs(p[9], need[key], sizes.get(p[3].strip(), 100))
        Path(ass).write_text("\n".join(head).rstrip() + "\n" + "\n".join("Dialogue:" + ",".join(p) for p in raw) + "\n", encoding="utf-8-sig")
        if verbose:
            print(f"textsafe fit pass {k + 1}: {len(need)} line(s) made smaller")
    return check(ass, fontsdir, verbose=verbose)


def main(argv):
    job = C.job_dir(argv[0]).resolve() if argv and not argv[0].startswith("--") else Path.cwd()
    ass = job / "subs.ass"
    if not ass.exists():
        C.fail("no subs.ass: run reel-tool subs first")
    fd = fonts_dir(job)
    fails, _ = fit(ass, fd) if "--fit" in argv else check(ass, fd)
    sys.exit(3 if fails else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
