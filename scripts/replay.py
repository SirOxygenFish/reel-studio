"""reel-tool replay: rebuild a Reel from its recipe.json with no Claude step, time every stage, and compare with a golden file.

  reel-tool replay <recipe.json> [--source FILE | --sources DIR] [--profile low|mid|high] [--out DIR]
                   [--compare GOLDEN.mp4] [--save-golden GOLDEN.mp4] [--no-hash] [--ssim-points N]
  reel-tool replay --compare GOLDEN.mp4 --out DIR        compare a replay that already ran
  reel-tool replay --sample [--profile low|mid|high]     the bundled 11 s synthetic sample against its golden file (a self-test)

The replay is a project folder of its own (--out, default ./replay-<recipe name>): the job is written there from the recipe
(cut points in source seconds, words, title, visuals, bespoke scenes, brand and theme, reviews), the source clip is found by
name (--source, --sources, next to the recipe, the current folder) and checked by its sha256, and then every machine step
runs as it would in a real job:
  pieces -> wordcheck (transcribes the cut) -> stutter -> joins + clicks (checks only, the recipe's fixes are already in
  the cut) -> gaze -> subs (subtitles, anchors, safe-box fit) -> render (voice chain, scenes, stickers) -> repeats -> gate
Nothing touches the user's own config, brands, ledgers or library (RS_PROJECT and RS_BRANDS point into the replay folder).
The eye / mouth / visual reviews come from the recipe (the picture itself is checked by --compare).

Profiles: the hardware profiles of `reel-tool profile` (render workers, the 1080p intermediate on low, the Whisper check
model, the judging model, the check budget), forced instead of detected. On a computer without a GPU, a stutter pass whose
flags a large model judges is capped at 30 min (--stage-cap stutter=SECONDS) and then runs again with Whisper medium; on low
the stutter check keeps within its own budget (hardware.py check_budget) and the cap only catches a hang. A cap is listed
under "findings" in timings.json.

Writes timings.json in the replay folder: seconds and peak RAM (the whole process tree) of every stage, the hardware, and the
compare result. --save-golden copies final.mp4 to GOLDEN.mp4 with GOLDEN.json beside it (length, pieces, loudness, gate rows,
final transcript), which --compare reads on another computer.

Compare: length within 0.1 s; the same number of cuts; SSIM of N frames (default 12) at least 0.75 each and 0.90 on average;
loudness within 0.5 LU; no click at a join that the golden file does not have; every gate row that passed for the golden
passes; the final transcript within --tolerance (default 0.88) of the golden's (word times may move with the model size).
Exit 0 PASS, 2 FAIL, 1 error.
"""
import base64, datetime, json, os, platform, re, shutil, subprocess, sys, threading, time
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

import common as C

PROFILES = {"low": {"profile": "low"}, "mid": {"profile": "mid"}, "high": {"profile": "high"}}   # hardware.py: workers, intermediate, check model
STAGES = ["pieces", "wordcheck", "stutter", "joins", "clicks", "gaze", "subs", "render", "repeats", "gate"]
GROUPS = [["pieces"], ["wordcheck", "stutter", "joins", "clicks", "gaze"], ["subs"], ["render"], ["repeats"], ["gate"]]
CLI = C.ROOT / "scripts" / "cli.py"


def opt(argv, k, d=None):
    return argv[argv.index(k) + 1] if k in argv and argv.index(k) + 1 < len(argv) else d


# ---------- memory of a process tree ----------
class Peak:
    """peak resident memory of a process and all its children, sampled every 0.25 s (psutil); without psutil the
    largest single finished child (getrusage, macOS and Linux)"""

    def __init__(self, pid):
        self.pid, self.peak, self.stop = pid, 0, False
        try:
            import psutil
            self.ps = psutil
        except ImportError:
            self.ps = None
        self.ru0 = self._ru()
        if self.ps:
            self.t = threading.Thread(target=self.run, daemon=True); self.t.start()

    def _ru(self):
        try:
            import resource
            m = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
            return m if C.IS_MAC else m * 1024
        except (ImportError, AttributeError):
            return 0

    def run(self):
        try:
            p = self.ps.Process(self.pid)
        except Exception:
            return
        while not self.stop:
            try:
                tot = p.memory_info().rss
                for ch in p.children(recursive=True):
                    try:
                        tot += ch.memory_info().rss
                    except Exception:
                        pass
                self.peak = max(self.peak, tot)
            except Exception:
                break
            time.sleep(0.25)

    def done(self) -> float:
        self.stop = True
        if self.ps:
            self.t.join(timeout=2)
        else:
            ru = self._ru()
            self.peak = ru if ru > self.ru0 else 0
        return round(self.peak / 2 ** 20, 1)


def kill_tree(p):
    try:
        import psutil
        for ch in psutil.Process(p.pid).children(recursive=True):
            ch.kill()
    except Exception:
        if C.IS_WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    p.kill()


def run_stage(name, cmd, cwd, env, log, cap=None) -> dict:
    t0 = time.time()
    with open(log, "a" if Path(log).exists() else "w", encoding="utf-8") as f:
        f.write("$ " + " ".join(map(str, cmd)) + "\n"); f.flush()
        p = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=f, stderr=subprocess.STDOUT)
        pk = Peak(p.pid)
        try:
            rc = p.wait(timeout=cap); capped = False
        except subprocess.TimeoutExpired:
            kill_tree(p); rc = p.wait(); capped = True
            f.write(f"\nCAPPED after {cap} s\n")
        mb = pk.done()
    r = {"stage": name, "seconds": round(time.time() - t0, 1), "peak_ram_mb": mb, "rc": rc}
    if capped:
        r["capped_at"] = cap
    tail = [ln for ln in Path(log).read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()][-1:]
    print(f"{'ok  ' if rc == 0 else 'FAIL'}  {name:<10} {r['seconds']:>7.1f} s  {mb:>8.0f} MB   {(tail or [''])[0][:110]}", flush=True)
    return r


# ---------- writing the job ----------
def find_source(s, recipe_path, argv) -> Path:
    cands = []
    if opt(argv, "--source"):
        cands.append(Path(opt(argv, "--source")))
    if opt(argv, "--sources"):
        cands.append(Path(opt(argv, "--sources")) / s["name"])
    cands += [recipe_path.parent / s["name"], Path.cwd() / s["name"]]
    for c in cands:
        if c.is_file() and (c.name == s["name"] or opt(argv, "--source")):
            return c.resolve()
    C.fail(f"source clip {s['name']} not found: give it with --source FILE or --sources DIR")


def write_job(R, recipe_path, out, argv, profile) -> Path:
    import recipe as RC
    from scan import info
    srcs = []
    for s in R["sources"]:
        f = find_source(s, recipe_path, argv)
        if "--no-hash" not in argv and s.get("sha256"):
            t0 = time.time(); h = RC.sha256(f)
            if h != s["sha256"]:
                C.fail(f"{f} is not the recipe's source (sha256 {h[:12]} != {s['sha256'][:12]}); --no-hash to use it anyway")
            print(f"source ok: {f.name} (sha256 checked in {time.time() - t0:.1f} s)")
        srcs.append(str(f))
    name = re.sub(r"[^\w.-]+", "_", R.get("job_name") or "replay")
    job = out / "reels-work" / name
    if job.exists():
        old = out / "reels-work" / f"_old_{datetime.datetime.now():%Y%m%d_%H%M%S}"
        shutil.move(str(job), str(old))                         # an earlier replay in the same folder is kept, not deleted
    job.mkdir(parents=True)
    cfg = {k: v for k, v in (R.get("config") or {}).items() if v is not None}
    cfg.update(PROFILES[profile])
    C.save_json(out / "reel-studio.json", cfg)
    cut = dict(R["cut"]); cut["pieces"] = []
    for p in R["cut"]["pieces"]:
        q = {k: v for k, v in p.items() if k != "src"}; q["file"] = srcs[p["src"]]; cut["pieces"].append(q)
    C.save_json(job / "cut.json", cut)
    jr = dict(R.get("job") or {}); jr.pop("stabilized", None)
    J = {"job": name, "created": datetime.datetime.now().strftime("%Y-%m-%d_%H%M"), "picked_by": "replay", "clips": srcs,
         "info": [info(Path(f)) for f in srcs], "duplicates": [], "notes": [], "photos": [], **jr, "replay_of": R.get("job_name")}
    C.save_json(job / "job.json", J)
    C.save_json(job / "edit.json", R.get("edit") or {})
    if R.get("brief"):
        (job / "job.md").write_text(R["brief"], encoding="utf-8")
    if R.get("visuals"):
        C.save_json(job / "visuals.json", R["visuals"])
    if R.get("anchors"):
        C.save_json(job / "anchors.json", R["anchors"])
    for rel, b64 in (R.get("files") or {}).items():
        if rel.startswith("_brand/"):
            dst = out / "_brands" / R.get("brand", "default") / rel.split("/", 1)[1]
        else:
            dst = job / rel
        dst.parent.mkdir(parents=True, exist_ok=True); dst.write_bytes(base64.b64decode(b64))
    for x in R.get("too_big") or []:
        print(f"note  {x['path']} ({x['size'] / 2 ** 20:.0f} MB) was too big for the recipe: put it in {job} before the render")
    return job


def reviews_from_recipe(R, job):
    M = dict(R.get("reviews") or {}); now = time.time() + 1
    for k in ("eyes", "mouth", "visual", "words"):
        if M.get(k):
            M[k] = f"{M[k]} [from the recipe; replay]"
    if M.get("visual"):
        M["visual_at"] = now
    if M.get("words"):
        M["words_at"] = now
    C.save_json(job / "reviews.json", M)


# ---------- compare ----------
def _dur(f):
    return C.duration(f)


def _lufs(f):
    r = subprocess.run([C.FF, "-hide_banner", "-nostats", "-i", str(f), "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True)
    m = re.findall(r"I:\s*(-?[\d.]+) LUFS", r.stderr)
    return float(m[-1]) if m else None


def _ssim(a, b, t):
    g = "[0:v]scale=540:960:flags=bicubic,format=gray[a];[1:v]scale=540:960:flags=bicubic,format=gray[b];[a][b]ssim"
    r = subprocess.run([C.FF, "-hide_banner", "-nostats", "-ss", f"{t:.3f}", "-i", str(a), "-ss", f"{t:.3f}", "-i", str(b),
                        "-frames:v", "1", "-lavfi", g, "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"All:([\d.]+)", r.stderr)
    return float(m.group(1)) if m else 0.0


def _pcm(f, sr=48000):
    r = subprocess.run([C.FF, "-v", "error", "-i", str(f), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.float32)


def join_clicks(f, joins, sr=48000) -> list:
    """joins of the final file with a click: a 2 ms frame 14 dB over the median of the 2 ms frames within 60 ms"""
    x = _pcm(f, sr); n = int(sr * 0.002); out = []
    for t in joins:
        c = int(t * sr); a, b = max(0, c - int(sr * 0.06)), min(len(x), c + int(sr * 0.06))
        seg = x[a:b][: (b - a) // n * n]
        if len(seg) < n * 5:
            continue
        db = 20 * np.log10(np.sqrt((seg.reshape(-1, n) ** 2).mean(axis=1)) + 1e-9)
        mid = len(db) // 2; near = db[max(0, mid - 3):mid + 4]
        if near.max() - np.median(db) > 14 and near.max() > -45:
            out.append(round(t, 3))
    return out


def _model(job):
    """the Whisper model that made this replay's final transcript (the judge model of its profile)"""
    cfg = C.merged(C.config(), C.load_json(Path(job).parent.parent / "reel-studio.json", {}) or {})
    if cfg.get("judge_model") not in (None, "auto"):
        return cfg["judge_model"]
    import hardware
    return (hardware.PROFILES.get(cfg.get("profile")) or {}).get("judge_model") or cfg.get("whisper_model")


def _words(t):
    return [w for w in re.sub(r"[^\w\s]", " ", (t or "").lower()).split() if w]


def compare(job, golden, argv, recipe=None) -> dict:
    job, golden = Path(job), Path(golden)
    fin = job / "final.mp4"
    if not fin.exists():
        C.fail(f"no {fin}: the replay did not finish")
    if not golden.exists():
        C.fail(f"golden file {golden} not found")
    gj = C.load_json(golden.with_suffix(".json"), {}) or {}
    res = (recipe or {}).get("result") or {}
    rows = []

    def row(name, ok, detail):
        rows.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)
    d1, d0 = _dur(fin), _dur(golden)
    row("duration", abs(d1 - d0) <= 0.1, f"{d1:.2f} s vs golden {d0:.2f} s")
    cut = C.load_json(job / "cut.json") or {}
    n1 = len(cut.get("pieces", [])); n0 = gj.get("pieces") or res.get("pieces") or len(((recipe or {}).get("cut") or {}).get("pieces", [])) or n1
    row("cut count", n1 == n0, f"{n1} pieces vs {n0}")
    N = int(opt(argv, "--ssim-points", "12")); ts = [0.4 + (min(d0, d1) - 0.8) * (i + 0.5) / N for i in range(N)]
    ss = [_ssim(fin, golden, t) for t in ts]
    row("frames (SSIM)", min(ss) >= 0.75 and sum(ss) / len(ss) >= 0.90,
        f"mean {sum(ss) / len(ss):.3f}, min {min(ss):.3f} at {ts[ss.index(min(ss))]:.1f} s ({N} frames)")
    l1, l0 = _lufs(fin), gj.get("lufs_measured") or _lufs(golden)
    row("loudness", l1 is not None and l0 is not None and abs(l1 - l0) <= 0.5, f"{l1} LUFS vs golden {l0}")
    offs, _ = C.reel_offsets(cut.get("pieces", []))
    joins = offs[1:]
    c1 = join_clicks(fin, joins); c0 = set(gj.get("join_clicks", join_clicks(golden, joins)))
    new = [t for t in c1 if not any(abs(t - u) < 0.05 for u in c0)]
    row("no clicks at the joins", not new, f"{len(joins)} joins, clicks {c1 or 'none'}" + (f" (golden has {sorted(c0)})" if c0 else ""))
    G = C.load_json(job / "gate.json", {}) or {}
    want = {r["check"] for r in (gj.get("gate") or res.get("gate") or []) if r["ok"]} or None
    bad = [r for r in G.get("rows", []) if not r["ok"] and (want is None or r["check"] in want)]
    known = [r["check"] for r in G.get("rows", []) if not r["ok"] and want is not None and r["check"] not in want]
    row("quality gates", G and not bad, ("; ".join(f"{r['check']}: {r['detail'][:70]}" for r in bad) or f"{len(G.get('rows', []))} rows")
        + (f" (failed in the golden too: {', '.join(known)})" if known else ""))
    ft = (job / "final_transcript.txt").read_text(encoding="utf-8") if (job / "final_transcript.txt").exists() else ""
    gt = gj.get("final_transcript") or res.get("final_transcript") or ""
    meant = " ".join(w[2] for w in (C.load_json(job / "words.json", {}) or {}).get("words", [])) or res.get("words") or ""
    tol = float(opt(argv, "--tolerance", "0.88"))
    sim = lambda a, b: SequenceMatcher(None, _words(a), _words(b), autojunk=False).ratio() if a and b else 0.0
    s_g, s_r, s_gm = sim(ft, gt), sim(ft, meant), sim(gt, meant)
    # the same words as the golden's transcript, or about as close to the approved words of the recipe as the golden's
    # transcript was: 0.05 less with the same Whisper model, 0.15 less with another one (a smaller model mishears more)
    m1, m0 = _model(job), gj.get("whisper_model")
    drop = 0.05 if (m0 or m1) == m1 else 0.15
    ok_t = bool(ft) and (s_g >= tol or (meant and s_r >= s_gm - drop))
    row("transcript", ok_t, f"vs golden transcript {s_g:.3f} (need {tol}); vs the approved words {s_r:.3f} (golden {s_gm:.3f}, "
        f"need {s_gm - drop:.3f}; Whisper {m1} vs {m0 or '?'})" + ("" if ft else ": no final_transcript.txt"))
    ok = all(r["ok"] for r in rows)
    print(f"COMPARE {'PASS' if ok else 'FAIL'}: {sum(r['ok'] for r in rows)}/{len(rows)}")
    return {"pass": ok, "rows": rows, "golden": str(golden), "ssim": ss}


def save_golden(job, dst, profile):
    job, dst = Path(job), Path(dst); dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(job / "final.mp4", dst)
    import recipe as RC
    G = C.load_json(job / "gate.json", {}) or {}; cut = C.load_json(job / "cut.json") or {}
    offs, _ = C.reel_offsets(cut["pieces"])
    C.save_json(dst.with_suffix(".json"), {
        "made": datetime.datetime.now().isoformat(timespec="seconds"), "profile": profile, "hardware": RC.hardware(),
        "whisper_model": _model(job),
        "duration": round(C.duration(dst), 3), "pieces": len(cut["pieces"]), "lufs_measured": _lufs(dst),
        "join_clicks": join_clicks(dst, offs[1:]), "gate": [{"check": r["check"], "ok": r["ok"]} for r in G.get("rows", [])],
        "final_transcript": (job / "final_transcript.txt").read_text(encoding="utf-8").strip() if (job / "final_transcript.txt").exists() else "",
        "sha256": RC.sha256(dst)})
    print(f"golden: {dst} (+ {dst.with_suffix('.json').name})")


# ---------- main ----------
def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return
    if argv[0] == "--sample":                                     # the bundled synthetic sample: the engine self-test
        smp = C.ROOT / "samples" / "replay"
        rest = argv[1:] + ([] if "--out" in argv else ["--out", str(Path.cwd() / "replay-sample")])
        argv = [str(smp / "recipe.json"), "--compare", str(smp / "golden.mp4")] + rest
    golden = opt(argv, "--compare")
    if argv[0].startswith("--"):                                  # compare only
        out = Path(opt(argv, "--out") or C.fail("--out DIR: the replay folder to compare")).resolve()
        jobs = sorted(p for p in (out / "reels-work").iterdir() if p.is_dir() and not p.name.startswith("_"))
        R = C.load_json(out / "recipe.json", {})
        r = compare(jobs[-1], golden, argv, R)
        T = C.load_json(out / "timings.json", {}) or {}; T["compare"] = r; C.save_json(out / "timings.json", T)
        sys.exit(0 if r["pass"] else 2)
    rp = Path(argv[0]).resolve(); R = C.load_json(rp) or C.fail(f"cannot read {rp}")
    if R.get("recipe") != 1:
        C.fail("not a recipe.json (version 1)")
    if (R.get("job") or {}).get("format") == "faceless":
        C.fail("replay of faceless Reels is not supported yet")
    profile = opt(argv, "--profile", "high")
    if profile not in PROFILES:
        C.fail("--profile low|mid|high")
    slug = re.sub(r"[^\w.-]+", "_", R.get("job_name") or "reel")
    out = Path(opt(argv, "--out") or Path.cwd() / f"replay-{slug}").resolve()
    out.mkdir(parents=True, exist_ok=True); (out / "logs").mkdir(exist_ok=True)
    if rp != out / "recipe.json":
        shutil.copy2(rp, out / "recipe.json")
    import recipe as RC
    T = {"recipe": str(rp), "profile": profile, "started": datetime.datetime.now().isoformat(timespec="seconds"),
         "hardware": RC.hardware(), "stages": []}
    t0 = time.time()
    job = write_job(R, rp, out, argv, profile)
    T["stages"].append({"stage": "prepare", "seconds": round(time.time() - t0, 1), "peak_ram_mb": None, "rc": 0})
    env = dict(os.environ, RS_PROJECT=str(out), RS_BRANDS=str(out / "_brands"), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env["REEL_STUDIO_DATA"] = str(C.DATA)
    (out / "_brands").mkdir(exist_ok=True)
    print(f"replay of {R.get('job_name')} in {out} (profile {profile}: {PROFILES[profile] or 'the recipe settings'})")
    py = sys.executable; skit = (R.get("job") or {}).get("skit")
    RS = C.load_json(out / "reel-studio.json", {}) or {}
    model = RS.get("whisper_model") or "large-v3"
    PS = __import__("hardware").PROFILES[profile]
    judge = str(RS.get("judge_model") or "auto")
    judge = (PS.get("judge_model") or model) if judge == "auto" else judge
    cpu_only = T["hardware"].get("whisper") != "mlx" and not T["hardware"].get("gpu")
    caps = {}                                                    # --stage-cap stutter=1800 (seconds); by default the stutter
    for x in [a for i, a in enumerate(argv) if i and argv[i - 1] == "--stage-cap"]:   # pass on CPU only, when its flags are
        k, v = x.split("="); caps[k] = float(v)                                       # judged by a large model
    if cpu_only and "stutter" not in caps:
        if PS.get("check_budget"):                               # low: the check keeps its own budget; this only catches a hang
            kept = sum(C.piece_len(p) for p in (C.load_json(job / "cut.json", {}) or {}).get("pieces", []))
            caps["stutter"] = float(round(2 * max(600.0, PS["check_budget"] * kept) + 600))
        elif judge.startswith("large"):
            caps["stutter"] = 1800.0
    T["whisper_model"] = model; T["judge_model"] = judge; T["cpu_only"] = cpu_only; T["caps"] = caps
    args = {"subs": ["--same-title"], "repeats": []}
    failed = None
    par = int(C.merged(C.load_json(out / "reel-studio.json", {}), {}).get("parallel_checks") or 0) or \
        int(__import__("hardware").PROFILES[profile]["parallel_checks"])
    T["parallel_checks"] = par
    from concurrent.futures import ThreadPoolExecutor
    for group in GROUPS:
        group = [st for st in group if not (st == "stutter" and skit)]
        if "gate" in group:
            reviews_from_recipe(R, job)
        if len(group) > 1:                                    # the cut checks read the cut, not each other: side by side
            with ThreadPoolExecutor(par) as ex:
                rs = list(ex.map(lambda st: run_stage(st, [py, str(CLI), st, str(job)] + args.get(st, []), out, env,
                                                      out / "logs" / f"{st}.log", caps.get(st)), group))
            T["stages"] += rs; C.save_json(out / "timings.json", T)
            for r in rs:
                if r.get("capped_at"):
                    T.setdefault("findings", []).append(f"{r['stage']} capped after {r['capped_at']} s")
            continue
        st = group[0]
        cap = caps.get(st)
        r = run_stage(st, [py, str(CLI), st, str(job)] + args.get(st, []), out, env, out / "logs" / f"{st}.log", cap)
        T["stages"].append(r); C.save_json(out / "timings.json", T)
        if r.get("capped_at"):                                   # too slow on this computer: once more with a smaller model
            small = "medium" if model in ("large-v3", "large-v2", "large-v3-turbo", "turbo") else "small"
            T.setdefault("findings", []).append(f"{st} with Whisper {model} capped after {cap} s on this computer "
                                                f"({'no GPU' if cpu_only else 'GPU'}); ran again with Whisper {small}")
            print(f"note  {st} capped after {cap} s with Whisper {model}: again with {small}", flush=True)
            r = run_stage(st + f"[{small}]", [py, str(CLI), st, str(job)] + args.get(st, []), out, dict(env, RS_WHISPER_MODEL=small),
                          out / "logs" / f"{st}.log")
            T["stages"].append(r); C.save_json(out / "timings.json", T)
        if r["rc"] != 0 and st in ("pieces", "subs", "render"):
            failed = st; break
    T["total_seconds"] = round(time.time() - t0, 1)
    T["peak_ram_mb"] = max([s["peak_ram_mb"] or 0 for s in T["stages"]] or [0])
    G = C.load_json(job / "gate.json", {}) or {}
    T["gate_pass"] = G.get("pass"); T["gate_failed"] = [r["check"] for r in G.get("rows", []) if not r["ok"]]
    T["failed_stage"] = failed
    print(f"replay {'stopped at ' + failed if failed else 'done'} in {T['total_seconds']:.0f} s, peak RAM {T['peak_ram_mb']:.0f} MB; "
          f"gate {'PASS' if G.get('pass') else 'FAIL: ' + ', '.join(T['gate_failed'])}")
    if failed:
        C.save_json(out / "timings.json", T); print(f"see {out / 'logs' / (failed + '.log')}"); sys.exit(1)
    if opt(argv, "--save-golden"):
        save_golden(job, opt(argv, "--save-golden"), profile)
    if golden:
        T["compare"] = compare(job, golden, argv, R)
    C.save_json(out / "timings.json", T)
    print(f"timings: {out / 'timings.json'}")
    if golden:
        sys.exit(0 if T["compare"]["pass"] else 2)


if __name__ == "__main__":
    main(sys.argv[1:])
