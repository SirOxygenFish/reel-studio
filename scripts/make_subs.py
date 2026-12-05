"""reel-tool subs <job> [--title "line one|line two"] [--title-end SEC] [--title-margin PX] [--phrases "keep together|these words"] [--keywords "a|b"]
                         [--second-voice "T0-T1,T0-T1"] [--same-title]

Word-timed subtitles (1-3 words, the spoken word in the active colour with a small bump, each line pops in) plus the title.
Options are remembered in edit.json. Numbers are shown as digits, phantom Whisper echoes dropped, dashes removed.
Writes subs.ass and words.json (display words, the ones scene refs use); prints every line with its time for review.
Then: the safe-box fit (textsafe.py: real libass pixels, smaller where a line or the title would leave the box) and, when the job
has pinned anchors (reel-tool anchors), the scene times and word refs are moved onto the new words.
Duplicate-title guard: a title that another job already uses (a delivered Reel or another work folder) is refused, because a
copied job or a re-used command line carries the old Reel's title; --same-title allows it on purpose (a correction keeps its title).
"""
import json, re, sys
from pathlib import Path

import common as C
from autoedit import subs as S


def _norm_title(t):
    return re.sub(r"\W+", " ", " ".join(t) if isinstance(t, (list, tuple)) else str(t or "")).strip().lower()


def same_title(job, J, title):
    """the job or delivered Reel that already has this title (corrections of that same Reel excepted), else None"""
    want = _norm_title(title)
    if not want:
        return None
    mine = Path(job).resolve(); ext = J.get("extends")
    for d in sorted(Path(job).parent.glob("*/edit.json")):
        if d.parent.resolve() == mine or (ext and d.parent.name == ext):
            continue
        if _norm_title((C.load_json(d, {}) or {}).get("title")) == want:
            return f"the job {d.parent.name}"
    for j in (C.load_json(C.JOBS_LEDGER, {"jobs": []}) or {"jobs": []}).get("jobs", []):
        if j.get("job") in (J.get("job"), ext):
            continue
        if _norm_title(j.get("title")) == want:
            return f"the delivered Reel «{j.get('name')}»"
    return None


def main(argv):
    job = C.job_dir(argv[0]); argv = argv[1:]
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    J = C.job_sync(job); cut = C.load_json(job / "cut.json") or C.fail("no cut.json")
    E = C.load_json(job / "edit.json", {}) or {}
    if opt("--title") is not None:
        E["title"] = [x.strip() for x in opt("--title").split("|") if x.strip()]
    if opt("--title-end"):
        E["title_end"] = float(opt("--title-end"))
    if opt("--title-start"):
        E["title_start"] = float(opt("--title-start"))
    if opt("--subs-at") is not None:                          # "a-b:top,a-b:chest" (Reel seconds); "" clears
        E["subs_ranges"] = [{"t0": float(r.split(":")[0].split("-")[0]), "t1": float(r.split(":")[0].split("-")[1]),
                             "place": (r.split(":") + ["top"])[1]} for r in opt("--subs-at").split(",") if r.strip()]
    if opt("--title-margin"):
        E["title_margin"] = int(opt("--title-margin"))
    if opt("--phrases") is not None:
        E["phrases"] = [x.strip() for x in opt("--phrases").split("|") if x.strip()]
    if opt("--keywords") is not None:
        E["keywords"] = [x.strip() for x in opt("--keywords").split("|") if x.strip()]
    if opt("--second-voice") is not None:
        E["roles"] = [[float(x) for x in r.split("-")] for r in opt("--second-voice").split(",") if r]
    if E.get("title") and "--same-title" not in argv:
        other = same_title(job, J, E["title"])
        if other:
            C.fail(f"the title «{' / '.join(E['title'])}» is already the title of {other}. A copied job or an old command line "
                   f"carries the previous Reel's title: give this Reel its own with --title, or pass --same-title if it is meant")
    C.save_json(job / "edit.json", E)
    B = C.brand(J.get("brand")); S.configure(dict(B["subs"], **({"title_margin_v": E["title_margin"]} if E.get("title_margin") else {})))
    # raw Reel-time words come straight from the cut, so a re-run after subs never works on display words
    from autoedit import speech  # noqa: F401 (keeps the import order of the package simple)
    pieces = cut["pieces"]; o = 0.0; raw = []
    for p in pieces:
        for w in p["words"]:
            s = max(w[0], p["a"]) - p["a"] + o; e = min(w[1], p["b"]) - p["a"] + o
            raw.append([round(s, 3), round(max(e, s + 0.05), 3), w[2], w[3] if len(w) > 3 else 1.0])
        o += C.piece_len(p)                                  # the rendered length: subtitles never drift from the picture
    lang = cut.get("lang") or "en"
    ws = S.subtitle_words(raw, lang)
    if lang != "de":                                       # a piece's first word can carry a capital from Whisper's window edge
        starts = {round(max(p["words"][0][0], p["a"]) - p["a"] + C.reel_offsets(pieces[:k])[1], 2) for k, p in enumerate(pieces) if p["words"]}
        for x, y in zip(ws, ws[1:]):
            t = y[2]
            if any(abs(y[0] - st) < 0.06 for st in starts) and len(t) > 1 and t[0].isupper() and t[1:].lower() == t[1:] \
                    and not t.startswith(("I'", "I’")) and not re.search(r"[.?!…:]$", x[2]):
                y[2] = t[0].lower() + t[1:]
    C.save_json(job / "words.json", {"total": round(o, 3), "words": [[w[0], w[1], w[2]] for w in ws]})
    if (job / "anchors.json").exists():                    # pinned visuals follow their words through a recut (and the title end)
        import anchors
        anchors.remap(job)
        E = C.load_json(job / "edit.json", {}) or {}
    title = E.get("title") or None
    secs = E.get("title_end", 7.0)
    doc = S.ass_document(ws, o, title=title, lang=lang, phrases=E.get("phrases") or (), title_secs=secs,
                         keywords=E.get("keywords") or (), roles=E.get("roles") or (), title_start=E.get("title_start", 0.0),
                         ranges=E.get("subs_ranges") or ())
    S.write_ass(job / "subs.ass", doc)
    import textsafe
    fails, _ = textsafe.fit(job / "subs.ass", textsafe.fonts_dir(job))
    if fails:
        print("textsafe: some text is still outside the safe box: shorten the title or the line (see above); render refuses it")
    small = S.SMALL_BY_LANG.get(lang, frozenset())
    clean = [[float(w[0]), float(w[1]), S._safe(w[2])] for w in ws]
    ch = S.chunk(clean, E.get("phrases") or (), small)
    long_ = [c for c in ch if len(" ".join(S.clean(x[2]) for x in c)) > 24]
    for c in ch:
        print(f"{c[0][0]:6.2f}  {' '.join(S.clean(x[2]) for x in c)}")
    print(f"total {o:.2f} s, {len(ws)} words, {len(ch)} lines, {len(long_)} over 24 characters; title: {title} {E.get('title_start', 0):g}-{secs} s"
          + (f"; subtitles moved: {E['subs_ranges']}" if E.get("subs_ranges") else ""))


if __name__ == "__main__":
    main(sys.argv[1:])
