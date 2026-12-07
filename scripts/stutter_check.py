"""reel-tool stutter <job> [--final]: stutter and false-start passes on the kept audio.

Why: Whisper on a whole piece often writes a false start or a doubled word only once ("Tylko, tylko że dziś" ->
"Tylko, że dziś"), so re-transcribing the finished Reel cannot see it. This pass looks at the audio itself: it splits the
kept speech into bursts at short gaps, transcribes each burst on its own, and compares neighbouring bursts.

Two passes, always: gap 0.12 s, then gap 0.04 s. A quick restart with only ~0.06 s pause merges into one burst at 0.12 and
only shows at 0.04; the fine pass also splits words into parts, so every flag is VOTED: the stretch around it is
transcribed three more times (different temperatures, no context) and the flag stands only if the repeat is heard at least
twice. Confirmed flags carry a suggested cut in Reel seconds (reel-tool recut <job> --drop A-B).

Flags: RESTART (B starts like A), DOUBLE (A's last word = B's first), WORDREP (word repeated or word prefix repeated inside a
burst, within 1 s), SHORT? (an unclear burst under 0.6 s in the first 1.5 s of a piece, followed by a pause).
Low profile (check_budget, or config check_budget = seconds per second of audio, 0 = none): the check measures its own speed
as it goes and keeps within the budget: the coarse pass first, then the fine pass, then the judging; a stretch it had no
time for is an UNCHECKED "listen" (a review in the gate), never a check that does not finish.
With --final the same passes run on the audio of final.mp4 (must also be 0).
Writes stutter_report.json.
"""
import re, sys, time, wave
from difflib import SequenceMatcher
import numpy as np

import common as C

SR = 16000
PAT = re.compile(r"[^\w]", re.UNICODE)


def norm(t):
    return PAT.sub("", t.lower())


def same_start(a, b):
    """a, b: first words. True if b begins like a (false start / repeat)."""
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 2 and b.startswith(a):
        return True
    k = min(len(a), len(b), 4)
    return k >= 3 and SequenceMatcher(None, a[:k], b[:k]).ratio() >= 0.75


class Pass:
    def __init__(self, model, A, lang, t0=False):
        self.m, self.A, self.lang, self.t0, self.cache = model, A, lang, t0, {}
        self.calls, self.call_s = 0, 0.0                       # measured speed: transcriptions and their seconds

    def estimate(self, s0, s1, gap):
        """seconds the bursts of this stretch not heard yet would take at the speed measured so far"""
        if not self.calls:
            return 0.0
        step = 0.02 if gap < 0.1 else 0.05
        new = [b for b in self.bursts(s0, s1, gap, step) if (round(b[0], 2), round(b[1], 2)) not in self.cache]
        return len(new) * self.call_s / self.calls

    def bursts(self, s0, s1, gap, step, thr=-40):
        A, st = self.A, int(step * SR)
        db = [20 * np.log10(np.sqrt(np.mean(A[i:i + st] ** 2)) + 1e-9) for i in range(int(s0 * SR), int(s1 * SR), st)]
        sp = [x > thr for x in db]; g = max(1, round(gap / step)); out = []; i = 0
        while i < len(sp):
            if sp[i]:
                j = i
                while j < len(sp) and (sp[j] or any(sp[j:j + g])):
                    j += 1
                out.append([round(s0 + i * step, 2), round(s0 + j * step, 2)]); i = j
            else:
                i += 1
        return [b for b in out if b[1] - b[0] >= 0.1]

    def words_of(self, b0, b1, pad=0.06):
        """the words of one burst heard alone; cached (both passes share most bursts); with t0 no temperature fallback,
        which on a 0.2 s fragment can try 6 decodes and changes nothing about which bursts start alike"""
        key = (round(b0, 2), round(b1, 2))
        if key not in self.cache:
            A = self.A; kw = {"temperature": 0.0} if self.t0 else {}; t = time.time()
            segs, _ = self.m.transcribe(A[int(max(0, b0 - pad) * SR):int((b1 + pad) * SR)], language=self.lang, beam_size=5,
                                        vad_filter=False, condition_on_previous_text=False, word_timestamps=True, **kw)
            self.cache[key] = [(x.start + b0 - pad, x.end + b0 - pad, norm(x.word)) for s in segs for x in s.words if norm(x.word)]
            self.calls += 1; self.call_s += time.time() - t
        return self.cache[key]

    def vote(self, a, b, needle):
        """transcribe the stretch whole, three ways: is the repeat really heard?"""
        pad = np.zeros(8000, np.float32); hits = 0; heard = []
        for T in (0.0, 0.3, 0.6):
            segs, _ = self.m.transcribe(np.concatenate([pad, self.A[int(max(0, a) * SR):int(b * SR)], pad]), language=self.lang, beam_size=5,
                                        temperature=T, vad_filter=False, condition_on_previous_text=False)
            ws = [w for w in (norm(x) for s in segs for x in s.text.split()) if w]; heard.append(" ".join(ws))
            if any(same_start(x, y) and (not needle or x.startswith(needle[:3]) or y.startswith(needle[:3])) for x, y in zip(ws, ws[1:])):
                hits += 1
        return hits, heard


def flags_in(P, spans, gap, known=()):
    """known: (start, end, normalised word) of the kept words; a short burst that is simply one of them is not a problem"""
    step = 0.02 if gap < 0.1 else 0.05; out = []
    near = lambda t: {w[2] for w in known if t - 0.7 <= w[0] <= t + 0.7}
    for c0, c1 in spans:
        bs = P.bursts(c0, c1, gap, step); tx = [P.words_of(b0, b1) for b0, b1 in bs]; fl = []
        for k in range(len(bs) - 1):
            (a0, a1), (b0, b1) = bs[k], bs[k + 1]; wa, wb = tx[k], tx[k + 1]; g = b0 - a1
            fa, fb = (wa[0][2] if wa else ""), (wb[0][2] if wb else "")
            two_a, two_b = [x[2] for x in wa[:2]], [x[2] for x in wb[:2]]
            if wa and wb and same_start(fa, fb) and (len(wa) <= 3 or two_a == two_b):
                fl.append({"type": "RESTART", "at": a0, "cut": [a0, round(b0 - 0.08, 2)], "key": fa, "pair": [[a0, a1], [b0, b1]],
                           "win": [a0, round(b0 + 0.6, 2)],
                           "heard": f"{' '.join(x[2] for x in wa)} | {' '.join(x[2] for x in wb[:4])}"})
            elif wa and wb and wa[-1][2] == fb and len(fb) >= 2:
                fl.append({"type": "DOUBLE", "at": a1, "cut": [round(wa[-1][0] - 0.03, 2), round(b0 - 0.08, 2)], "key": fb, "pair": [[a0, a1], [b0, b1]],
                           "win": [round(wa[-1][0], 2), round(wb[0][1], 2)],
                           "heard": f"...{wa[-1][2]} | {' '.join(x[2] for x in wb[:3])}"})
            elif (a1 - a0) < 0.6 and a0 - c0 < 1.5 and g >= 0.25 and gap > 0.1 and not (wa and all(x[2] in near(a0) for x in wa)):
                fl.append({"type": "SHORT?", "at": a0, "cut": [a0, round(b0 - 0.08, 2)], "key": "",
                           "heard": f"[{' '.join(x[2] for x in wa) or '?'}] | {' '.join(x[2] for x in wb[:3])}"})
        for ws in tx:
            for i in range(len(ws) - 1):
                x, y = ws[i], ws[i + 1]
                if y[0] - x[0] < 1.0 and (x[2] == y[2] or (len(x[2]) >= 2 and y[2].startswith(x[2]) and len(y[2]) > len(x[2]))):
                    mid = round((x[1] + y[0]) / 2, 3)
                    fl.append({"type": "WORDREP", "at": round(x[0], 2), "cut": [round(x[0] - 0.03, 2), round(y[0] - 0.05, 2)], "key": x[2],
                               "pair": [[round(x[0] - 0.05, 2), mid], [mid, round(y[1] + 0.3, 2)]], "win": [round(x[0], 2), round(y[1], 2)],
                               "heard": f"{x[2]} {y[2]}"})
        out += fl
    return out


def in_script(f, known) -> bool:
    """the repeat is in the approved words (a parallel the speaker means, "Kto ... / Kto ..."), not a stutter"""
    lo, hi = f.get("win") or (f["at"], f["cut"][1])
    k = f["key"]
    return bool(k) and sum(1 for w in known if w[1] >= lo - 0.4 and w[0] <= hi + 0.4 and (same_start(k, w[2]) or same_start(w[2], k))) >= 2


def heard_alone(Pw, f) -> bool:
    """the words model hears the two parts of the flag ON THEIR OWN and the pattern is still there"""
    (a0, a1), (b0, b1) = f["pair"]
    wa, wb = Pw.words_of(a0, a1), Pw.words_of(b0, b1)
    if not wa or not wb:
        return False
    if f["type"] == "RESTART":
        return same_start(wa[0][2], wb[0][2])
    return same_start(wa[-1][2], wb[0][2]) or wa[-1][2] == wb[0][2]


def judge(f, Pw, known, total) -> None:
    """verdict of one flag. The script decides first (a repeat the approved words also have twice is meant); then the
    words model must hear the pattern in the two parts alone (a smaller check model's mishearing ends here); then the
    3-way vote on the whole stretch confirms it. Heard alone but not in the vote -> "listen": Whisper smooths a repeat
    away when it hears it in context, so that case goes to the ears, never silently through."""
    if f["type"] == "SHORT?":
        f["verdict"] = "listen"; return
    if in_script(f, known):
        f["verdict"] = "false alarm"; f["why"] = "in the script"; return
    if "pair" in f and not heard_alone(Pw, f):
        f["verdict"] = "false alarm"; f["why"] = "not heard by the words model"; return
    hits, heard = Pw.vote(max(0, f["at"] - 0.6), min(total, f["cut"][1] + 1.2), f["key"])
    f["votes"], f["voted_text"] = hits, heard
    f["verdict"] = "CONFIRMED" if hits >= 2 else "listen"
    if hits < 2:
        f["why"] = "each part alone has it, the whole stretch does not: listen"


def join_spans(cut, total, pad=1.5):
    """the final pass: only the joins (+/- pad s), the one place the final audio can differ from the checked cut"""
    offs, _ = C.reel_offsets(cut.get("pieces", []))
    out = []
    for t in offs[1:]:
        a, b = max(0.0, t - pad), min(total, t + pad)
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out or [(0.0, total)]


def budget_s(spans):
    """seconds this check may take on this computer (the low profile's check_budget x the audio, at least 10 min), or None"""
    per = C.config().get("check_budget")
    if per in (None, "", "auto"):
        per = C.profile_settings().get("check_budget")
    try:
        per = float(per or 0)
    except (TypeError, ValueError):
        per = 0.0
    return max(600.0, per * sum(b - a for a, b in spans)) if per > 0 else None


def unchecked(gap, a, b, why):
    return {"type": "UNCHECKED", "at": round(a, 2), "cut": [round(a, 2), round(b, 2)], "key": f"gap {gap}", "verdict": "listen",
            "heard": f"{'coarse' if gap > 0.1 else 'fine'} pass ({gap} s) not run here", "why": why}


def main(argv):
    t_start = time.time()
    job = C.job_dir(argv[0]); final = "--final" in argv
    J = C.load_json(job / "job.json", {}); cut = C.load_json(job / "cut.json") or {}
    lang = cut.get("lang") or J.get("lang") or "en"
    from autoedit import speech                               # puts the GPU runtime on PATH
    judge_m, check_m = C.judge_model(), C.check_model()
    whole = "--whole" in argv                                 # the final pass over the whole file, not just the joins
    wav = job / ("final16k.wav" if final else "kept16k.wav")
    if final:
        C.ff("-i", str(job / "final.mp4"), "-vn", "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(wav))
    else:
        from autoedit import audio as AU
        parts, cache = [], {}                                 # the raw kept audio, back to back = Reel time
        for p in cut["pieces"]:
            a = cache.setdefault(p["file"], AU.load(p["file"]))
            n = int(round(C.piece_len(p) * SR)); s = int(round(p["a"] * SR)); parts.append(a[s:s + n])
        x = np.concatenate(parts); del cache
        with wave.open(str(wav), "w") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    w = wave.open(str(wav)); A = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768; w.close()
    if final:
        spans = [(0.0, len(A) / SR)] if whole else join_spans(cut, len(A) / SR)
    else:
        spans, o = [], 0.0
        for p in cut["pieces"]:
            L = C.piece_len(p); spans.append((o, o + L)); o += L
    W = (C.load_json(job / "words.json", {}) or {}).get("words", [])
    known = [(w[0], w[1], norm(w[2])) for w in W]; total = len(A) / SR
    # 1) the burst passes with the check model; the script settles what it can without any model
    budget = budget_s(spans); end = t_start + budget if budget else None
    late = f"no time for it on this computer within the check budget ({budget:.0f} s): listen" if budget else ""
    rep, keep, judged = [], None, 0
    sess = speech.WhisperSession(check_m).load()
    P = Pass(sess._model, A, lang, t0=check_m != judge_m)
    for gap in (0.12, 0.04):
        for c0, c1 in spans:                                  # 3/4 of the budget for the passes, the rest for the judging
            if end and time.time() + P.estimate(c0, c1, gap) > t_start + 0.75 * budget:
                rep.append(unchecked(gap, c0, c1, late)); continue
            for f in flags_in(P, [(c0, c1)], gap, known):
                f["gap"] = gap
                if f["type"] == "SHORT?":
                    f["verdict"] = "listen"
                elif in_script(f, known):
                    f["verdict"] = "false alarm"; f["why"] = "in the script"
                rep.append(f)
    todo = [f for f in rep if "verdict" not in f]
    if end and todo and time.time() > end:                    # no time left even to load the judging model
        for f in todo:
            f["verdict"] = "listen"; f["why"] = "not judged: " + late
        todo = []
    # 2) the judging model only when a flag needs it, and only after the check model is gone (low-memory computers)
    if todo:
        if judge_m == check_m:
            keep = sess
        else:
            sess.close(); del P, sess
            keep = speech.WhisperSession(judge_m).load()
        Pw = Pass(keep._model, A, lang)
        for f in todo:
            if end and time.time() > end:
                f["verdict"] = "listen"; f["why"] = "not judged: " + late; continue
            judge(f, Pw, known, total); judged += 1
        keep.close()
    elif sess is not None:
        sess.close()
    seen, uniq = set(), []                                    # the same flag from both passes counts once
    for f in rep:
        k = (f["type"], round(f["at"]), f.get("key"))
        if k not in seen:
            seen.add(k); uniq.append(f)
    conf = [f for f in uniq if f["verdict"] == "CONFIRMED"]; lst = [f for f in uniq if f["verdict"] == "listen"]
    unc = [f for f in uniq if f["type"] == "UNCHECKED"]
    late_j = [f for f in uniq if f.get("why", "").startswith("not judged")]
    C.save_json(job / ("stutter_final.json" if final else "stutter_report.json"),
                {"confirmed": conf, "listen": lst, "all": uniq, "unchecked": len(unc), "not_judged": len(late_j),
                 "budget_s": budget, "seconds": round(time.time() - t_start, 1)})
    for f in uniq:
        print(f"{f['verdict']:12s} {f['type']:8s} at {f['at']:6.2f} s  cut {f['cut'][0]}-{f['cut'][1]}  heard: {f['heard']}"
              + (f"  votes {f['votes']}/3" if "votes" in f else "") + (f"  ({f['why']})" if f.get("why") else ""))
    print(f"FLAGS: {len(conf)} confirmed, {len(lst)} to listen, {len(uniq) - len(conf) - len(lst)} false alarms ({'final at the joins' if final and not whole else 'final' if final else 'cut'}; "
          f"bursts heard by Whisper {check_m}, {judged} flag(s) judged by {judge_m})"
          + (f"; over the check budget ({budget:.0f} s): {len(unc)} stretch(es) unchecked, {len(late_j)} flag(s) not judged, all to listen"
             if unc or late_j else ""))


if __name__ == "__main__":
    main(sys.argv[1:])
