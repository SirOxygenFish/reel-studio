"""Audio checks of the cut, measured on the SOURCE audio of every piece (cut.json):

reel-tool joins <job> [--fix]
    The join gate. Every join must be cut in room noise: the level AT the cut is at or below the room noise of that clip,
    with at least 80 ms of it on BOTH sides of the join (inside the end of the piece before, inside the start of the piece
    after). Room noise = the 90th percentile of the clip's own long pauses (>= 0.5 s under -46 dB).
    --fix moves every failing edge into room noise (a start goes back, an end goes forward, at most 0.6 s, never across
    sound and never into a neighbouring piece of the same clip). Where no such pause is in reach, the edge goes to the
    QUIETEST point outside the word, and that side gets its own short fade that ends before the word starts (a start) or
    starts after the word ends (an end): piece "fade_in"/"fade_out" seconds, marked "soft_in"/"soft_out". Writes joins.json.
reel-tool clicks <job> [--mute]
    Mouth clicks and ticks inside pauses: a 2 ms transient >= 14 dB above its +-50 ms surroundings while those are at room
    level. --mute silences the isolated ones (piece "mutes", source seconds, applied by render); a click that sits on a word
    onset (speech within 40 ms after it) is listed and left alone, muting it would eat the word. Writes clicks.json.
reel-tool sound <job> T [T ...]
    A stray sound at Reel second T: lists, in this order, the sound effects (sfx_events.json from the last render) and the
    animation transitions near T, then the joins, clicks and fades near T. Check effects and transitions BEFORE blaming
    the speech or a join.
"""
import hashlib, json, sys
from pathlib import Path

import numpy as np

import common as C
from autocut import derive, out_time_map

SR, HOP = 16000, 0.01
MIN_SIL, REACH, PAUSE_DB, SOUND_DB, SPEECH_ABOVE = 0.08, 0.6, -46.0, -50.0, 10.0
_AUD, _LV = {}, {}


def audio(f):
    """16 kHz mono float32 of a source clip (decoded once per run)"""
    if f not in _AUD:
        from autoedit import audio as A
        _AUD[f] = A.load(f)
    return _AUD[f]


def levels(f):
    """(dB per 10 ms frame, room-noise threshold) of a source clip, cached in the job folder"""
    if f in _LV:
        return _LV[f]
    st = Path(f).stat(); key = hashlib.sha1(f"{f}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8")).hexdigest()[:12]
    cache = Path("_levels") / f"{key}.npy"
    if cache.exists():
        db = np.load(cache)
    else:
        x = audio(f); n = len(x) // 160 * 160
        db = 20 * np.log10(np.sqrt((x[:n].reshape(-1, 160).astype(np.float64) ** 2).mean(1)) + 1e-9)
        cache.parent.mkdir(exist_ok=True); np.save(cache, db)
    m = np.zeros(len(db), bool); q = db < PAUSE_DB; i = 0
    while i < len(q):                                       # long pauses (>= 0.5 s) = the room-noise reference
        if q[i]:
            j = i
            while j < len(q) and q[j]:
                j += 1
            if j - i >= 50:
                m[i:j] = True
            i = j
        else:
            i += 1
    thr = float(np.percentile(db[m], 90)) if m.sum() >= 20 else float(min(np.percentile(db, 10) + 4, PAUSE_DB))
    _LV[f] = (db, thr)
    return _LV[f]


def fr(t):
    return int(round(t / HOP))


def run_in(db, thr, t, d):
    """ms of room noise from the cut into the piece (d=-1 backwards from an end, +1 forwards from a start)"""
    i = fr(t) + (-1 if d < 0 else 0); n = 0
    while 0 <= i < len(db) and db[i] <= thr:
        n += 1; i += d
    return n * 10


def word_db(db, thr):
    """the level where a word starts: room noise + 10 dB, but never under the speaker's speech level (p90) - 25 dB, so a
    breath or a reverb tail in a very quiet room is not taken for a word"""
    return max(thr + SPEECH_ABOVE, float(np.percentile(db, 90)) - 25)


_MASK = {}


def words_mask(db, thr):
    """True on frames inside a word: runs of >= 30 ms at or above word_db (a tail flickering around the level is not a word)"""
    if id(db) not in _MASK:
        hi = db >= word_db(db, thr); m = np.zeros(len(db), bool); i = 0
        while i < len(hi):
            if hi[i]:
                j = i
                while j < len(hi) and hi[j]:
                    j += 1
                if j - i >= 3:
                    m[i:j] = True
                i = j
            else:
                i += 1
        _MASK[id(db)] = m
    return _MASK[id(db)]


def onset_after(db, thr, t, limit=1.0):
    """first frame of the word after t, seconds"""
    i = fr(t); wm = words_mask(db, thr)
    for k in range(i, min(len(db), i + fr(limit))):
        if wm[k]:
            return k * HOP
    return t + limit


def offset_before(db, thr, t, limit=1.0):
    """end of the word before t, seconds"""
    i = fr(t) - 1; wm = words_mask(db, thr)
    for k in range(i, max(-1, i - fr(limit)), -1):
        if wm[k]:
            return (k + 1) * HOP
    return t - limit


def side_ok(p, side):
    """(ok, detail) for one side of a join: room noise, or a soft edge whose fade stays off the word"""
    db, thr = levels(p["file"])
    if side == "end":
        t = p["b"]; lv = float(db[min(len(db) - 1, max(0, fr(t) - 1))]); sil = run_in(db, thr, t, -1)
        if lv <= thr and sil >= MIN_SIL * 1000:
            return True, f"end {t:.2f} {lv:5.1f} dB sil {sil:3d} ms"
        fo = float(p.get("fade_out", 0.03)); w = offset_before(db, thr, t)
        if p.get("soft_out") and t - fo >= w + 0.004:
            return True, f"end {t:.2f} soft: quietest point, fade {fo * 1000:.0f} ms starts {(t - fo - w) * 1000:.0f} ms after the word"
        return False, f"end {t:.2f} {lv:5.1f} dB sil {sil:3d} ms"
    t = p["a"]; lv = float(db[min(len(db) - 1, fr(t))]); sil = run_in(db, thr, t, 1)
    if lv <= thr and sil >= MIN_SIL * 1000:
        return True, f"start {t:.2f} {lv:5.1f} dB sil {sil:3d} ms"
    fi = float(p.get("fade_in", 0.02)); w = onset_after(db, thr, t)
    if p.get("soft_in") and t + fi <= w - 0.004:
        return True, f"start {t:.2f} soft: quietest point, fade {fi * 1000:.0f} ms ends {(w - t - fi) * 1000:.0f} ms before the word"
    return False, f"start {t:.2f} {lv:5.1f} dB sil {sil:3d} ms"


def report(cut, quiet=False):
    P = cut["pieces"]; offs, _ = out_time_map(P); rows = []
    for i in range(len(P) - 1):
        o = offs[i + 1]; ok1, d1 = side_ok(P[i], "end"); ok2, d2 = side_ok(P[i + 1], "start")
        rows.append({"join": i, "at": round(o, 2), "ok": ok1 and ok2, "end": d1, "start": d2})
        quiet or print(f"{'ok  ' if ok1 and ok2 else 'FAIL'} join {i:2d} at {o:6.2f}  {d1} | {d2}", flush=True)
    return rows


def neighbours(P, f):
    return sorted((q["a"], q["b"]) for q in P if q["file"] == f)


def fix_start(P, n):
    p = P[n]; db, thr = levels(p["file"]); s = fr(p["a"]); N = fr(MIN_SIL)
    quiet = lambda i, j: i >= 0 and j <= len(db) and bool((db[i:j] <= thr).all())
    if db[min(len(db) - 1, s)] <= thr and quiet(s, s + N):
        return None
    ends = [e for a, e in neighbours(P, p["file"]) if e <= p["a"] + 1e-6 and (a, e) != (p["a"], p["b"])]
    lo = max(fr(max(ends)) if ends else 0, s - fr(REACH))
    t = next((t for t in range(s, lo - 1, -1) if quiet(t, t + N) and (db[t:s] < SOUND_DB).all()), None)
    if t is not None:
        p["a"] = round(t * HOP, 3); p.pop("soft_in", None); p.pop("fade_in", None)
        return f"piece {n} start -> {p['a']:.2f} (room noise)"
    wm = words_mask(db, thr); k = min(s, len(db) - 1)         # the word this piece starts with: its real onset
    if wm[k]:
        while k > lo and wm[k - 1]:
            k -= 1
    else:
        k = fr(onset_after(db, thr, p["a"]))
    w, hi = k * HOP, k
    lo2 = k                                                   # back through the gap before it, up to the earlier word
    while lo2 > lo and not wm[lo2 - 1]:
        lo2 -= 1
    if hi - lo2 < 1:
        return f"piece {n} start {p['a']:.2f}: no quiet point before the word"
    t = lo2 + int(np.argmin(db[lo2:hi])); p["a"] = round(t * HOP, 3)
    p["fade_in"] = round(float(np.clip(w - p["a"] - 0.005, 0.003, 0.02)), 4); p["soft_in"] = True
    return f"piece {n} start -> {p['a']:.2f} quietest point ({db[t]:.1f} dB), fade {p['fade_in'] * 1000:.0f} ms ends before the word"


def fix_end(P, n):
    p = P[n]; db, thr = levels(p["file"]); e = fr(p["b"]); N = fr(MIN_SIL)
    quiet = lambda i, j: i >= 0 and j <= len(db) and bool((db[i:j] <= thr).all())
    if db[max(0, e - 1)] <= thr and quiet(e - N, e):
        return None
    starts = [a for a, b in neighbours(P, p["file"]) if a >= p["b"] - 1e-6 and (a, b) != (p["a"], p["b"])]
    hi = min(fr(min(starts)) if starts else len(db), e + fr(REACH))
    t = next((t for t in range(e, hi + 1) if quiet(t - N, t) and (db[e:t] < SOUND_DB).all()), None)
    if t is not None:
        p["b"] = round(t * HOP, 3); p.pop("soft_out", None); p.pop("fade_out", None)
        return f"piece {n} end -> {p['b']:.2f} (room noise)"
    wm = words_mask(db, thr); k = e                           # the word this piece ends with: where it (and its tail) really ends
    if wm[max(0, k - 1)]:
        while k < hi and wm[k]:
            k += 1
    else:
        k = fr(offset_before(db, thr, p["b"]))
    w, lo = k * HOP, k
    hi2 = k                                                   # on through the gap after it, up to the next word
    while hi2 < hi and not wm[hi2]:
        hi2 += 1
    if hi2 - lo < 1:
        return f"piece {n} end {p['b']:.2f}: no quiet point after the word"
    t = lo + int(np.argmin(db[lo:hi2])) + 1; p["b"] = round(t * HOP, 3)   # cut after the quietest frame
    p["fade_out"] = round(float(np.clip(p["b"] - w - 0.005, 0.003, 0.03)), 4); p["soft_out"] = True
    return f"piece {n} end -> {p['b']:.2f} quietest point ({db[t - 1]:.1f} dB), fade {p['fade_out'] * 1000:.0f} ms starts after the word"


def joins(job, argv):
    cut = C.load_json("cut.json") or C.fail("no cut.json: run reel-tool analyze")
    P = cut["pieces"]
    if "--fix" in argv:
        moved = []
        for n in range(len(P)):
            for fn, ok in ((fix_start, n > 0), (fix_end, n < len(P) - 1)):
                m = ok and fn(P, n)
                if m:
                    moved.append(m); print(m)
        for n, p in enumerate(P):                             # whole frames (derive snaps them): pick the length that keeps the end quiet
            L = (p["b"] - p["a"]) * 30; opts = sorted({max(1, int(np.floor(L + 1e-6))), max(1, int(np.ceil(L - 1e-6)))}, reverse=True)
            if len(opts) > 1:
                good = [k for k in opts if side_ok(dict(p, b=p["a"] + k / 30), "end")[0]]
                if n < len(P) - 1 and good:
                    p["b"] = round(p["a"] + good[0] / 30, 4)
            p["words"] = [w for w in p["words"] if p["a"] <= (w[0] + w[1]) / 2 <= p["b"]]
        if moved:
            derive(job, cut); Path("gate.json").unlink(missing_ok=True)
            print("cut updated: run reel-tool wordcheck, stutter and subs again")
    rows = report(cut)
    bad = [r for r in rows if not r["ok"]]
    C.save_json("joins.json", {"joins": rows, "fail": len(bad), "cut_mtime": Path("cut.json").stat().st_mtime})
    print(f"{len(rows)} joins, {len(bad)} fail" + (f": reel-tool joins {job.name} --fix" if bad and "--fix" not in argv else ""))
    return not bad


def scan_clicks(cut):
    """isolated mouth clicks inside pauses: [(piece, reel t, src t, +dB, on_word)]"""
    P = cut["pieces"]; offs, _ = out_time_map(P); out = []
    for i, (p, o) in enumerate(zip(P, offs)):
        x = audio(p["file"]); db, thr = levels(p["file"])
        y = x[int(p["a"] * SR):int(p["b"] * SR)].astype(np.float64); hp = np.diff(y); H = SR // 500; n = len(hp) // H
        if n < 30:
            continue
        e = 20 * np.log10(np.sqrt((hp[:n * H].reshape(-1, H) ** 2).mean(1)) + 1e-9)
        lv = 20 * np.log10(np.sqrt((y[:n * H].reshape(-1, H) ** 2).mean(1)) + 1e-9)
        last = -10
        for j in range(n):
            bg = np.median(lv[max(0, j - 25):j + 25]); bge = np.median(e[max(0, j - 25):j + 25])
            if bg < SOUND_DB and e[j] - bge > 14 and j - last > 5:
                last = j; ts = p["a"] + j * 0.002
                k = fr(ts); on_word = bool((db[k:k + 4] >= thr + SPEECH_ABOVE).any())
                out.append((i, round(o + j * 0.002, 3), round(ts, 3), round(float(e[j] - bge), 1), on_word))
    return out


def clicks(job, argv):
    cut = C.load_json("cut.json") or C.fail("no cut.json: run reel-tool analyze")
    P = cut["pieces"]; found = scan_clicks(cut); muted = 0
    for i, t, ts, d, on_word in found:
        already = any(m0 <= ts <= m1 for m0, m1 in P[i].get("mutes", []))
        state = "muted" if already else "on a word onset, left" if on_word else "MUTE" if "--mute" in argv else "isolated"
        if state == "MUTE":
            P[i].setdefault("mutes", []).append([round(ts - 0.004, 4), round(ts + 0.008, 4)]); muted += 1; state = "muted now"
        print(f"piece {i:2d} reel {t:6.2f}  src {ts:7.3f}  +{d:.0f} dB  {state}")
    if muted:
        C.save_json("cut.json", cut); Path("gate.json").unlink(missing_ok=True)
    left = [c for c in found if not c[4] and not any(m0 <= c[2] <= m1 for m0, m1 in P[c[0]].get("mutes", []))]
    C.save_json("clicks.json", {"clicks": [{"piece": c[0], "at": c[1], "src": c[2], "db": c[3], "on_word": c[4]} for c in found],
                                "isolated_left": len(left), "cut_mtime": Path("cut.json").stat().st_mtime})
    print(f"{len(found)} clicks: {sum(c[4] for c in found)} on word onsets (left), {len(found) - sum(c[4] for c in found) - len(left)} muted, "
          f"{len(left)} isolated and not muted" + (f": reel-tool clicks {job.name} --mute" if left else ""))
    return not left


def sound(job, argv):
    ts = [float(a) for a in argv if a.replace(".", "", 1).isdigit()] or C.fail("give the time: reel-tool sound <job> 12.4")
    sx = C.load_json("sfx_events.json", {}) or {}; V = C.load_json("visuals.json", {}) or {}
    cut = C.load_json("cut.json", {}) or {}; P = cut.get("pieces", []); offs, _ = out_time_map(P) if P else ([], 0)
    segs = (V.get("hybrid") or {}).get("segments", [])
    for T in ts:
        print(f"--- {T:.2f} s")
        ev = [e for e in sx.get("events", []) if abs(float(e[0]) - T) <= 1.0]
        print("1. sound effects:", "; ".join(f"{e[1]} at {float(e[0]):.2f}" for e in ev) or ("none (rendered with --no-sfx)" if sx.get("off") else
              "none near" if sx else "no sfx_events.json: render again to record them"))
        tr = [f"animation {k} {'in' if abs(s['t0'] - T) <= 1 else 'out'} at {s['t0'] if abs(s['t0'] - T) <= 1 else s['t1']:.2f}"
              for k, s in enumerate(segs) if abs(s["t0"] - T) <= 1 or abs(s["t1"] - T) <= 1]
        inside = [k for k, s in enumerate(segs) if s["t0"] < T < s["t1"]]
        print("2. transitions:", "; ".join(tr) or "none near" + (f" (inside animation {inside[0]}: its scene changes whoosh too)" if inside else ""))
        jn = [(i, o) for i, o in enumerate(offs) if i and abs(o - T) <= 0.5]
        print("3. joins:", "; ".join(f"join {i - 1} at {o:.2f}" + (f" (fade in {P[i]['fade_in'] * 1000:.0f} ms)" if P[i].get("fade_in") else "")
                                      for i, o in jn) or "none near")
        ck = [c for c in (C.load_json("clicks.json", {}) or {}).get("clicks", []) if abs(c["at"] - T) <= 0.5]
        print("4. clicks:", "; ".join(f"{c['at']:.2f} +{c['db']:.0f} dB{' on a word' if c['on_word'] else ''}" for c in ck) or "none near (reel-tool clicks)")
    print("Only when 1-4 explain nothing: listen to the source piece there (the speech itself).")


def main(argv):
    cmd = argv[0]; job = C.job_dir(argv[1]).resolve(); rest = argv[2:]
    import os
    os.chdir(job)
    ok = {"joins": joins, "clicks": clicks, "sound": sound}[cmd](job, rest)
    sys.exit(0 if ok in (True, None) else 1)


if __name__ == "__main__":
    main(sys.argv[1:])
