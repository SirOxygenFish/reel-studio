"""reel-tool anchors <job> [--pin]: keep every timed visual on its word through recuts.

A recut (a shorter pause, a false start taken out, another take) moves every word after it, but visuals.json holds seconds:
segment starts and ends, sticker beats, cutaways, the title end, numeric scene times. Pinned, each of those times is held as
"word N of words.json + offset". After a recut, `reel-tool subs` (which rebuilds words.json) moves them onto the new words
by itself; word-index refs inside scenes ("@14", "end:@14+0.2") are renumbered the same way when words were added or removed.

  --pin    record the anchors from the current visuals.json and words.json (run it once the visuals are written, and again
           after you change times in visuals.json by hand; a time changed since the pin is re-pinned automatically anyway)
  (none)   remap now: words.json changed since the pin -> new times and refs written into visuals.json (and edit.json)

Matching old words to new ones is by text, in order (difflib): a changed take keeps its anchors when its words stay the same.
A time whose word is gone moves with the nearest kept word before it, and is listed so you can check it.
"""
import json, re, sys
from difflib import SequenceMatcher
from pathlib import Path

import common as C

REF = re.compile(r"^(end:)?@(\d+)([+-]\d+(?:\.\d+)?)?$")
TIME_KEYS = {"t", "t0", "t1", "at", "title_end", "title_start"}


def _norm(t):
    return re.sub(r"[^\w%]+", "", str(t).lower())


def _fields(V, E):
    """(file, path, value) of every pinned time"""
    out = []
    for k in ("title_start", "title_end"):
        if isinstance(E.get(k), (int, float)) and E[k] > 0:
            out.append(("edit.json", [k], E[k]))
    for i, r in enumerate(E.get("subs_ranges") or []):
        for k in ("t0", "t1"):
            if isinstance(r.get(k), (int, float)):
                out.append(("edit.json", ["subs_ranges", i, k], r[k]))
    if isinstance(V.get("title_end"), (int, float)):
        out.append(("visuals.json", ["title_end"], V["title_end"]))
    for k in ("beats", "cutaways"):
        for i, b in enumerate(V.get(k) or []):
            if isinstance(b.get("t"), (int, float)):
                out.append(("visuals.json", [k, i, "t"], b["t"]))
    bg = V.get("bgswap") or {}
    for k in ("t0", "t1"):
        if isinstance(bg.get(k), (int, float)) and bg[k] > 0:
            out.append(("visuals.json", ["bgswap", k], bg[k]))

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and (k in TIME_KEYS or k.endswith("At")):
                    out.append(("visuals.json", path + [k], v))
                else:
                    walk(v, path + [k])
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, path + [i])
    for i, s in enumerate((V.get("hybrid") or {}).get("segments") or []):
        for k in ("t0", "t1"):
            if isinstance(s.get(k), (int, float)):
                out.append(("visuals.json", ["hybrid", "segments", i, k], s[k]))
        walk(s.get("scenes") or [], ["hybrid", "segments", i, "scenes"])
    return out


def _get(o, path):
    for k in path:
        o = o[k]
    return o


def _set(o, path, v):
    for k in path[:-1]:
        o = o[k]
    o[path[-1]] = v


def _pin_one(words, t):
    """the word start or end nearest to t: (index, use the end, offset)"""
    best = None
    for i, w in enumerate(words):
        for end, x in ((False, w[0]), (True, w[1])):
            d = abs(t - x)
            if best is None or d < best[0] - 1e-9:
                best = (d, i, end, round(t - x, 3))
    return (best[1], best[2], best[3]) if best else (None, False, round(t, 3))


def pin(job, quiet=False):
    job = Path(job); V = C.load_json(job / "visuals.json", {}) or {}; E = C.load_json(job / "edit.json", {}) or {}
    words = (C.load_json(job / "words.json", {}) or {}).get("words") or C.fail("no words.json: run reel-tool subs first")
    pins = []
    for f, path, v in _fields(V, E):
        i, end, off = _pin_one(words, float(v))
        pins.append({"file": f, "path": path, "value": v, "i": i, "end": end, "off": off})
    C.save_json(job / "anchors.json", {"words": [[w[0], w[1], w[2]] for w in words], "pins": pins})
    if not quiet:
        print(f"anchors: {len(pins)} times pinned to words ({len(words)} words)")
    return pins


def mapping(old, new):
    """old word index -> (new index, exact); unmatched words go with the nearest kept word before them"""
    a, b = [_norm(w[2]) for w in old], [_norm(w[2]) for w in new]
    m = {}
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):     # the same words, or the same count re-spelled
            for k in range(i2 - i1):
                m[i1 + k] = (j1 + k, True)
    out, last = {}, (0, False)
    for i in range(len(old)):
        if i in m:
            last = m[i]; out[i] = m[i]
        else:
            out[i] = (last[0], False)
    return out


def remap(job, quiet=False):
    job = Path(job); A = C.load_json(job / "anchors.json")
    if not A:
        return pin(job, quiet)
    V = C.load_json(job / "visuals.json", {}) or {}; E = C.load_json(job / "edit.json", {}) or {}
    new = (C.load_json(job / "words.json", {}) or {}).get("words") or []
    old = A["words"]; docs = {"visuals.json": V, "edit.json": E}
    known = {(p["file"], json.dumps(p["path"])): p for p in A["pins"]}
    pins = []
    for f, path, v in _fields(V, E):                          # a time edited since the pin (or a new one) is pinned on the OLD words
        p = known.get((f, json.dumps(path)))
        if not p or p.get("value") != v:
            i, end, off = _pin_one(old, float(v)); p = {"file": f, "path": path, "value": v, "i": i, "end": end, "off": off}
        pins.append(p)
    if [[w[0], w[1], w[2]] for w in new] == old:
        if not quiet:
            print("anchors: words unchanged, nothing to move")
        C.save_json(job / "anchors.json", {"words": old, "pins": pins})
        return []
    M = mapping(old, new); moved, loose = 0, []
    for p in pins:
        if p["i"] is None or not new:
            continue
        j, exact = M.get(p["i"], (len(new) - 1, False))
        j = min(j, len(new) - 1)
        t = round((new[j][1] if p["end"] else new[j][0]) + p["off"], 2)
        if t != p["value"]:
            _set(docs[p["file"]], p["path"], t); moved += 1
        if not exact:
            loose.append(f"{'.'.join(map(str, p['path']))} {p['value']} -> {t} (its word «{old[p['i']][2]}» is gone; moved with «{new[j][2]}»)")
        p.update(value=t, i=j)
    refs = 0

    def walk(o):                                              # "@N" refs inside scenes
        nonlocal refs
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, str) and REF.match(v):
                    e, n, off = REF.match(v).groups(); j = M.get(int(n), (int(n), True))[0]
                    nv = f"{e or ''}@{j}{off or ''}"
                    if nv != v:
                        o[k] = nv; refs += 1
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for s in (V.get("hybrid") or {}).get("segments") or []:
        walk(s.get("scenes") or [])
    if (job / "visuals.json").exists():
        C.save_json(job / "visuals.json", V)
    if (job / "edit.json").exists():
        C.save_json(job / "edit.json", E)
    C.save_json(job / "anchors.json", {"words": [[w[0], w[1], w[2]] for w in new], "pins": pins})
    if not quiet:
        print(f"anchors: {moved} times moved onto the new words, {refs} word refs renumbered")
        for x in loose:
            print("  check:", x)
    return loose


def main(argv):
    job = C.job_dir(argv[0]) if argv else C.fail("usage: reel-tool anchors <job> [--pin]")
    pin(job) if "--pin" in argv else remap(job)


if __name__ == "__main__":
    main(sys.argv[1:])
