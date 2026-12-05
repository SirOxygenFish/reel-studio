"""reel-tool recipe <job> [--out FILE]: record every decision of a finished job in recipe.json, so `reel-tool replay` can
rebuild the Reel with no Claude step at all (a regression test of the engine, the same Reel on another computer).

`reel-tool deliver` writes it by itself. What it holds:
  sources      every source clip: name, size, sha256, duration (the clip itself is not copied)
  job          job.json without paths: language, format, brand, skit, voices
  cut          cut.json: the chosen takes and cut points in SOURCE seconds, joins, per-piece fades and mutes, the words
               (text as approved) of every piece; pieces name their clip by index into sources
  brief        job.md (the brief: format, brand, voice, segment plan)
  edit         edit.json: title, title end and margin, phrases, keywords, second voice
  visuals      visuals.json: stickers, cutaways, hybrid segments and their scenes with text and word anchors ("@N"), bgswap
  anchors      anchors.json (word index + offset of every time); reviews: the eye / mouth / visual reviews
  files        small files the render reads, base64: the job's bespoke scenes, scenes from the user's library that it uses,
               photos and other images named in visuals.json, and the brand folder (brand.json, theme.json, logo)
  config       render settings: quality, camera, safe box, whisper model and backend, render workers
  hardware     where it was made: OS, CPU, RAM, GPU, ffmpeg, plugin version
  result       final.mp4: length, sha256, loudness, piece count, the final transcript; and the gate rows
"""
import base64, datetime, hashlib, json, os, platform, re, subprocess, sys
from pathlib import Path

import common as C

MAX_FILE = 8 * 1024 * 1024          # a file bigger than this is listed (name, sha256) but not embedded
CFG_KEYS = ("quality", "camera", "safe_box", "whisper_model", "whisper_backend", "render_workers", "voice", "subtitle_language")


def sha256(path, block=1 << 22) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(block), b""):
            h.update(b)
    return h.hexdigest()


def plugin_version() -> str:
    return (C.load_json(C.ROOT / ".claude-plugin" / "plugin.json", {}) or {}).get("version", "?")


def hardware() -> dict:
    """a short profile of this computer (what the timings of a replay depend on)"""
    hw = {"os": platform.system(), "os_version": platform.release(), "arch": platform.machine(), "cpus": os.cpu_count(),
          "python": platform.python_version(), "plugin": plugin_version()}
    try:
        import psutil
        hw["ram_gb"] = round(psutil.virtual_memory().total / 2 ** 30, 1)
    except Exception:
        try:
            hw["ram_gb"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30, 1)
        except (ValueError, OSError, AttributeError):
            pass
    if C.IS_MAC:
        r = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True)
        hw["cpu"] = r.stdout.strip(); hw["gpu"] = "Apple GPU" if C.IS_APPLE_SILICON else ""
    else:
        hw["cpu"] = platform.processor() or ""
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], capture_output=True, text=True, timeout=10)
            hw["gpu"] = r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ""
        except (OSError, subprocess.SubprocessError):
            hw["gpu"] = ""
    try:
        hw["whisper"] = C.whisper_backend()
        r = subprocess.run([C.FF, "-version"], capture_output=True, text=True)
        hw["ffmpeg"] = (r.stdout.split("\n")[0].split(" ") + ["", "", ""])[2]
    except Exception:
        pass
    return hw


def _scene_types(V) -> set:
    out = set()

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("type"), str):
                out.add(o["type"])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for s in (V.get("hybrid") or {}).get("segments") or []:
        walk(s.get("scenes") or [])
    return out


def _named_files(V, job) -> list:
    """strings in visuals.json that are files of the job folder (photos, bgswap image, cutaway clips)"""
    out = []

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and len(o) < 260 and re.search(r"\.(png|jpe?g|webp|gif|svg|mp4|mov|mkv|wav|mp3|m4a|json)$", o, re.I):
            p = (job / o) if not Path(o).is_absolute() else Path(o)
            if p.is_file():
                out.append(p)
    walk(V)
    return out


def _embed(files: dict, rel: str, path: Path, listed: list):
    if path.stat().st_size > MAX_FILE:
        listed.append({"path": rel, "size": path.stat().st_size, "sha256": sha256(path)})
    else:
        files[rel] = base64.b64encode(path.read_bytes()).decode("ascii")


def build(job) -> dict:
    job = Path(job).resolve()
    J = C.load_json(job / "job.json") or C.fail("no job.json")
    cut = C.load_json(job / "cut.json") or C.fail("no cut.json: nothing to record")
    E = C.load_json(job / "edit.json", {}) or {}
    V = C.load_json(job / "visuals.json", {}) or {}
    # sources by index; pieces refer to them
    srcs, idx = [], {}
    for p in cut["pieces"]:
        f = p["file"]
        if f not in idx:
            fp = Path(f)
            idx[f] = len(srcs)
            srcs.append({"name": fp.name, "size": fp.stat().st_size if fp.exists() else None,
                         "sha256": sha256(fp) if fp.exists() else None, "duration": C.duration(fp) if fp.exists() else None})
    pieces = []
    for p in cut["pieces"]:
        q = {k: v for k, v in p.items() if k != "file"}; q["src"] = idx[p["file"]]; pieces.append(q)
    cutr = {k: v for k, v in cut.items() if k != "pieces"}; cutr["pieces"] = pieces
    jobr = {k: J.get(k) for k in ("lang", "format", "brand", "skit", "voices", "voice_preset", "name", "user_request", "retake_of") if k in J}
    jobr["stabilized"] = sorted(Path(f).name for f in (J.get("stab") or {}))
    files, listed = {}, []
    for f in sorted((job / "scenes").glob("*.js")) if (job / "scenes").is_dir() else []:
        _embed(files, f"scenes/{f.name}", f, listed)
    for t in sorted(_scene_types(V)):                          # scenes of the user's library (not bundled with the plugin)
        lf = C.USER_LIB / f"{t}.js"
        if lf.exists() and f"scenes/{t}.js" not in files and not (C.MOTION / "library" / f"{t}.js").exists():
            _embed(files, f"scenes/{t}.js", lf, listed)
    for f in _named_files(V, job):
        rel = f.relative_to(job).as_posix() if job in f.parents else f"assets/{f.name}"
        _embed(files, rel, f, listed)
    B = C.brand(J.get("brand")); bdir = C.BRANDS / B["slug"]
    if bdir.is_dir():
        for f in sorted(bdir.iterdir()):
            if f.is_file() and f.name != "usage_ledger.json":
                _embed(files, f"_brand/{f.name}", f, listed)
    cfg = C.config()
    R = {"recipe": 1, "made": datetime.datetime.now().isoformat(timespec="seconds"), "job_name": J.get("job"),
         "sources": srcs, "job": jobr, "brand": B["slug"], "cut": cutr, "edit": E, "visuals": V,
         "brief": (job / "job.md").read_text(encoding="utf-8") if (job / "job.md").exists() else None,
         "anchors": C.load_json(job / "anchors.json"), "reviews": C.load_json(job / "reviews.json", {}) or {},
         "config": {k: cfg.get(k) for k in CFG_KEYS}, "files": files, "too_big": listed, "hardware": hardware(),
         "fonts": {k: {"name": Path(f).name, "sha256": sha256(f)} for k, f in
                   (("subtitles", C.sub_font(B["subs"])[1]), ("symbols", C.symbol_font())) if f and Path(f).exists()}}
    fin = job / "final.mp4"
    if fin.exists():
        G = C.load_json(job / "gate.json", {}) or {}
        W = C.load_json(job / "words.json", {}) or {}
        R["result"] = {"duration": round(C.duration(fin), 3), "sha256": sha256(fin), "pieces": len(pieces), "lufs": G.get("lufs"),
                       "words": " ".join(w[2] for w in W.get("words", [])),
                       "final_transcript": (job / "final_transcript.txt").read_text(encoding="utf-8").strip() if (job / "final_transcript.txt").exists() else None,
                       "gate": [{"check": r["check"], "ok": r["ok"]} for r in G.get("rows", [])], "gate_pass": G.get("pass")}
    return R


def write(job, out=None, quiet=False) -> Path:
    R = build(job); out = Path(out) if out else Path(job) / "recipe.json"
    C.save_json(out, R)
    if not quiet:
        kb = out.stat().st_size / 1024
        print(f"recipe: {out} ({kb:.0f} KB): {len(R['cut']['pieces'])} pieces from {len(R['sources'])} source(s), "
              f"{len(R['files'])} files embedded" + (f", {len(R['too_big'])} too big to embed" if R["too_big"] else ""))
    return out


def main(argv):
    job = C.job_dir(argv[0]) if argv else C.fail("usage: reel-tool recipe <job> [--out FILE]")
    write(job, argv[argv.index("--out") + 1] if "--out" in argv else None)


if __name__ == "__main__":
    main(sys.argv[1:])
