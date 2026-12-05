"""reel-tool repeats <job> [--gap 0.15 --gap 0.08] [file]: word-by-word repeat check on the FINISHED audio (final.mp4).

Whisper on a whole sentence merges a restart into one clean phrase ("we we can" comes out "we can"). So the final audio is
split at EVERY pause (>= gap under -46 dB; by default two passes: 0.15 s, then 0.08 s for quick restarts) and each part
is transcribed on its own, without the text before it. The words heard are then checked for: the same word twice in a
row, a run of words repeated right after itself (a hidden restart), and any phrase of 2-5 words that occurs twice. Every
hit is compared with the cut's own words (words.json): a phrase that occurs as often there is part of the script (the
speaker really says it twice), anything else is a REPEAT that slipped through the cut. Also prints heard-vs-script
differences. Writes repeats.json; exit 1 on any REPEAT. The gate requires it on the current final.mp4.
"""
import difflib, re, sys, unicodedata
from pathlib import Path

import numpy as np

import common as C

SR = 16000


def norm(t):
    t = unicodedata.normalize("NFKC", t).lower()
    return "".join(ch for ch in t if ch.isalnum() or ch == "%")


def parts(db, gap):
    """speech parts (frame ranges) split where >= gap frames are quiet"""
    quiet = db < -46; out, start, run = [], None, 0
    for k, q in enumerate(quiet):
        if not q and start is None:
            start = k
        run = run + 1 if q else 0
        if start is not None and run >= gap:
            out.append((start, k - run + 1)); start = None
    if start is not None:
        out.append((start, len(quiet)))
    return out


def count(seq, g):
    k = len(g)
    return sum(1 for i in range(len(seq) - k + 1) if seq[i:i + k] == g)


def hear(sess, x, db, gap, lang):
    heard = []
    for a, b in parts(db, int(round(gap * 100))):
        if b - a < 6 or (db[a:b] > -40).sum() < 8:             # a breath or a click, not speech
            continue
        pad = np.zeros(int(0.3 * SR), np.float32)
        segs, _ = sess._model.transcribe(np.concatenate([pad, x[a * 160:b * 160], pad]), language=lang, beam_size=5, vad_filter=False,
                                         condition_on_previous_text=False)
        txt = " ".join(s.text.strip() for s in segs)
        ws = [norm(w) for w in txt.split() if norm(w)]
        if len(ws) > max(4, 5 * (b - a) / 100):                # more than 5 words a second: Whisper looping, not speech
            continue
        heard += [(a / 100, w) for w in ws]
    return heard


def check(heard, script):
    hw = [h[1] for h in heard]; hits = []
    for i in range(1, len(hw)):
        if hw[i] == hw[i - 1]:
            hits.append(("DOUBLE WORD", heard[i][0], hw[i - 1:i + 1]))
    for i in range(len(hw)):
        for k in range(2, 7):
            if i + 2 * k <= len(hw) and hw[i:i + k] == hw[i + k:i + 2 * k]:
                hits.append(("RESTART", heard[i][0], hw[i:i + 2 * k]))
    seen = set()
    for k in range(5, 1, -1):
        for i in range(len(hw) - k + 1):
            g = hw[i:i + k]
            if tuple(g) in seen or any(" ".join(g) in " ".join(s) for s in seen):
                continue
            if count(hw, g) > 1:
                seen.add(tuple(g)); hits.append((f"PHRASE x{count(hw, g)}", heard[i][0], g))
    out = []
    for kind, t, g in sorted(hits, key=lambda h: h[1]):
        ok = count(script, g) >= count(hw, g) if kind.startswith("PHRASE") else count(script, g) > 0
        out.append({"kind": kind, "at": round(t, 2), "words": " ".join(g), "in_script": ok})
    return out


def main(argv):
    job = C.job_dir(argv[0]).resolve()
    gaps = [float(argv[i + 1]) for i, a in enumerate(argv) if a == "--gap"] or [0.15, 0.08]
    f = next((a for a in argv[1:] if not a.startswith("--") and a not in map(str, gaps) and Path(a).exists()), str(job / "final.mp4"))
    Path(f).exists() or C.fail("no final.mp4: run reel-tool render")
    cut = C.load_json(job / "cut.json", {}) or {}; lang = cut.get("lang") or None
    from autoedit import audio as A, speech
    x = A.load(f); n = len(x) // 160 * 160
    db = 20 * np.log10(np.sqrt((x[:n].reshape(-1, 160).astype(np.float64) ** 2).mean(1)) + 1e-9)
    script = [norm(w[2]) for w in (C.load_json(job / "words.json", {}) or {}).get("words", []) if norm(w[2])]
    allhits, bad, said = [], 0, {}
    words_m, check_m = C.config().get("whisper_model", "large-v3"), C.check_model()
    with speech.WhisperSession(check_m) as sess:
        for gap in gaps:
            heard = hear(sess, x, db, gap, lang); said[gap] = " ".join(h[1] for h in heard)
            hits = check(heard, script)
            for h in hits:
                h["gap"] = gap
                if not any(o["words"] == h["words"] and abs(o["at"] - h["at"]) < 1 for o in allhits):
                    allhits.append(h)
    todo = [h for h in allhits if not h["in_script"]]
    if todo and check_m != words_m:                           # a smaller check model's REPEAT must be heard by the words model too
        with speech.WhisperSession(words_m) as big:
            for h in todo:
                s0, s1 = max(0, int((h["at"] - 0.5) * 100)), min(len(db), int((h["at"] + 3.0) * 100))
                sub = hear(big, x[s0 * 160:s1 * 160], db[s0:s1], h["gap"], lang)
                again = [g for g in check(sub, script) if not g["in_script"] and (g["words"] == h["words"] or set(g["words"].split()) & set(h["words"].split()))]
                if not again:
                    h["in_script"] = True; h["dismissed"] = f"not heard by Whisper {words_m} (heard: {' '.join(w for _, w in sub)})"
            hw = [h[1] for h in heard]
            diff = [(op, " ".join(script[a:b]), " ".join(hw[c:d])) for op, a, b, c, d in
                    difflib.SequenceMatcher(None, script, hw, autojunk=False).get_opcodes() if op != "equal"]
            print(f"gap {gap:.2f}: {len(hw)} words heard / {len(script)} in the cut; differences: {diff[:12]}")
    for h in sorted(allhits, key=lambda h: h["at"]):
        bad += not h["in_script"]
        print(f"{h['kind']:12s} {h['at']:6.2f}  {h['words']}  -> " + (h["dismissed"] if h.get("dismissed") else "in the script" if h["in_script"] else "REPEAT"))
    st = Path(f).stat()
    C.save_json(job / "repeats.json", {"file": Path(f).name, "size": st.st_size, "mtime": st.st_mtime, "gaps": gaps, "hits": allhits,
                                       "repeats": bad, "heard": said})
    print(f"repeats not in the script: {bad}" + (" (cut them: reel-tool recut --drop, then stutter, subs, render)" if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
