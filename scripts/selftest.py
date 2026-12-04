"""reel-tool selftest [clip] [--seconds 10] [--keep]: the 1.4 and 1.5 checks end to end on a short piece of a clip, in a temp folder
(nothing in the user's jobs, ledgers or folders changes). Without a clip, a talking test clip is generated (macOS `say`,
else espeak-ng / espeak if present, else a tone: then the speech steps only check that they run).

Steps: tool paths, Whisper on this computer's backend (MLX on Apple Silicon), a two-piece cut, the join gate with --fix,
the click scan with --mute, the pieces with their fades and mutes (built in parallel), the eye-contact track, the word-by-word
repeat pass on the joined result, 1.5: subtitles on the rendered timeline, the text safe box (an over-long title is fitted), the
duplicate-title guard, anchors through a recut, the sticker safe box, the person cut-out (macOS; elsewhere the clear message),
then the subtitle font, a calm engine scene and the Trash helper (one small file goes to the Trash).
"""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path

import numpy as np

import common as C

R = []


def row(name, ok, detail=""):
    R.append(bool(ok)); print(f"{'ok  ' if ok else 'FAIL'}  {name}: {detail}", flush=True)


def make_clip(tmp, secs):
    """a 1080x1920 test clip with speech when a TTS is at hand"""
    text = ("This is the Reel Studio self test. We check the joins. Then we check the clicks. "
            "And then we check the eyes, the words and the repeats.")
    wav = tmp / "voice.aiff"
    if C.IS_MAC and shutil.which("say"):
        subprocess.run(["say", "-o", str(wav), text], capture_output=True)
    elif shutil.which("espeak-ng") or shutil.which("espeak"):
        wav = tmp / "voice.wav"
        subprocess.run([shutil.which("espeak-ng") or shutil.which("espeak"), "-w", str(wav), text], capture_output=True)
    a = ["-i", str(wav)] if wav.exists() else ["-f", "lavfi", "-i", f"sine=frequency=220:duration={secs}"]
    out = tmp / "clip.mp4"
    r = C.ff("-f", "lavfi", "-i", f"testsrc2=s=1080x1920:r=30:d={secs}", *a, "-af", "apad,aresample=48000", "-t", str(secs),
             "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out))
    return out if r.returncode == 0 else None


def checks_frames(f):
    """frames in a built piece (what the render really joins)"""
    r = subprocess.run([C.FP, "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True)
    return int((r.stdout.strip() or "0").split(",")[0])


def main(argv):
    secs = float(argv[argv.index("--seconds") + 1]) if "--seconds" in argv else 10.0
    clip = next((a for a in argv if not a.startswith("--") and Path(a).exists()), None)
    tmp = Path(tempfile.mkdtemp(prefix="reel_selftest_")); job = tmp / "job"; job.mkdir()
    t00 = time.time()
    print(f"selftest in {tmp} ({'mac' if C.IS_MAC else 'windows' if C.IS_WIN else 'linux'}, {'Apple Silicon' if C.IS_APPLE_SILICON else os.uname().machine if hasattr(os, 'uname') else ''})")
    try:
        row("ffmpeg", subprocess.run([C.FF, "-version"], capture_output=True).returncode == 0, C.FF)
        row("face model", Path(C.yunet()).exists(), C.yunet())
        src = Path(clip) if clip else make_clip(tmp, secs)
        if not src:
            row("test clip", False, "could not make one"); return
        part = tmp / "part.mov"
        r = C.ff("-ss", "0", "-i", str(src), "-t", f"{secs:.2f}", "-map", "0:v:0", "-map", "0:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                 "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(part))
        row("test clip", r.returncode == 0, f"{'given clip' if clip else 'generated'}, {C.duration(part):.1f} s")
        import scan
        info = scan.info(part); f = str(part)

        # Whisper on this computer's backend
        from autoedit import audio as A, speech
        x = A.load(f); t0 = time.time()
        with speech.WhisperSession(C.config().get("whisper_model", "large-v3")) as s:
            lang, prob = s.detect_language(x)
            res = s.words(x, lang or None)
            dev = s.device
        ws = res["words"]
        row("Whisper", True, f"{C.whisper_backend()} on {dev}, language {lang} ({prob:.2f}), {len(ws)} words in {time.time() - t0:.1f} s: "
            + " ".join(w[2] for w in ws)[:90])

        # a two-piece cut at the longest real pause (measured, not Whisper's word gaps), both edges deliberately only 30 ms into
        # it, so the join gate must fail them and --fix must move them into room noise
        db = 20 * np.log10(np.sqrt((x[: len(x) // 160 * 160].reshape(-1, 160).astype(np.float64) ** 2).mean(1)) + 1e-9)
        q = db < np.percentile(db, 20) + 3; best, i, n = (len(db) // 2, len(db) // 2), int(len(db) * 0.2), int(len(db) * 0.8)
        while i < n:
            j = i
            while j < n and q[j]:
                j += 1
            if j - i > best[1] - best[0]:
                best = (i, j)
            i = j + 1
        p0, p1 = best[0] / 100, best[1] / 100; mid = (p0 + p1) / 2
        dur = min(secs, len(db) / 100)
        pieces = [{"file": f, "a": 0.0, "b": round(p0 + 0.03, 3), "joint": "clip", "words": [w for w in ws if w[1] <= mid]},
                  {"file": f, "a": round(p1 - 0.03, 3), "b": round(dur - 0.05, 3), "joint": "take", "words": [w for w in ws if w[0] >= mid]}]
        C.save_json(job / "cut.json", {"lang": lang or "en", "skit": False, "pieces": pieces})
        C.save_json(job / "job.json", {"job": "selftest", "info": [info]})
        from autocut import derive
        derive(job, C.load_json(job / "cut.json"))
        env = C.run_env(); py = sys.executable; here = Path(__file__).parent
        run = lambda *a: subprocess.run([py, str(here / "cli.py"), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        r = run("joins", str(job), "--fix")
        last = [l for l in r.stdout.splitlines() if "joins," in l]
        row("join gate (--fix)", bool(last) and last[-1].endswith(" 0 fail"), f"pause {p0:.2f}-{p1:.2f} s; " + (last[-1] if last else r.stderr[-200:]) + "; " +
            "; ".join(l for l in r.stdout.splitlines() if "->" in l)[:160])
        r = run("clicks", str(job), "--mute")
        row("click scan (--mute)", "clicks:" in r.stdout, ([l for l in r.stdout.splitlines() if "clicks:" in l] or [r.stderr[-200:]])[-1])

        # pieces with their own fades / mutes, then the eye track on them
        cut = C.load_json(job / "cut.json")
        import render, checks
        os.chdir(job)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=C.render_workers()) as ex:
            list(ex.map(lambda kp: render.build_piece(job, kp[0], kp[1]["file"], kp[1]["a"], kp[1]["b"], info, C.quality(), kp[1]), enumerate(cut["pieces"])))
        row("pieces", all(checks.piece_file(job, p).exists() for p in cut["pieces"]), f"{len(cut['pieces'])} built ({C.quality()}), fades "
            + ", ".join(f"{p.get('fade_in', 0.02) * 1000:.0f}/{p.get('fade_out', 0.03) * 1000:.0f} ms" for p in cut["pieces"]))
        r = run("gaze", str(job))
        gz = C.load_json(job / "gaze.json")
        row("eye-contact track", gz is not None, f"face in {gz['face_frames']} of {gz['frames']} frames, {len(gz['away'])} look-away runs" if gz else r.stderr[-200:])

        # the joined result -> the word-by-word repeat pass
        (job / "_list.txt").write_text("".join(f"file '{checks.piece_file(job, p).as_posix()}'\n" for p in cut["pieces"]), encoding="utf-8")
        r = C.ff("-f", "concat", "-safe", "0", "-i", str(job / "_list.txt"), "-map", "0:v", "-map", "0:a", "-vf", "scale=540:960", "-c:v", "libx264",
                 "-preset", "veryfast", "-c:a", "aac", str(job / "final.mp4"))
        r = run("repeats", str(job))
        rp = C.load_json(job / "repeats.json")
        row("repeat pass (word by word)", rp is not None, f"gaps {rp['gaps']}, {len(rp['hits'])} doubles, {rp['repeats']} not in the script" if rp else r.stderr[-200:])

        # 1.5: subtitles on the rendered timeline, the text safe box, the duplicate-title guard
        r = run("subs", str(job), "--title", "A deliberately long test title line|that has to be made smaller to fit")
        W_ = C.load_json(job / "words.json") or {}
        real = sum(checks_frames(checks.piece_file(job, p)) for p in cut["pieces"]) / 30
        row("subtitles on the rendered timeline", W_ and abs(W_["total"] - real) < 0.001,
            f"words.json total {W_.get('total')} s, pieces {real:.3f} s" if W_ else r.stderr[-200:])
        import textsafe
        tf, tev = textsafe.check(job / "subs.ass", textsafe.fonts_dir(job), verbose=False)
        tb = [e["box"] for e in tev if e["style"] == "Title" and e["box"]]
        row("text safe box (libass pixels)", r.returncode == 0 and not tf and bool(tb), f"{len(tev)} lines measured, title x {tb[0][0]}..{tb[0][2]} "
            f"(box {C.safe_box()['x'][0]}..{C.safe_box()['x'][1]})" if tb else (r.stderr or r.stdout)[-200:])
        twin = tmp / "twin"; twin.mkdir()
        shutil.copy(job / "cut.json", twin / "cut.json"); C.save_json(twin / "job.json", {"job": "twin", "info": [info]})
        r2 = run("subs", str(twin), "--title", "A deliberately long test title line|that has to be made smaller to fit")
        row("duplicate-title guard", r2.returncode != 0 and "already the title" in r2.stderr, (r2.stderr.strip().splitlines() or ["accepted a copied title"])[-1][:110])

        # 1.5: anchors keep a beat and a word ref on their words when a recut removes the first word
        Wd = C.load_json(job / "words.json")["words"]
        if len(Wd) >= 3:
            C.save_json(job / "visuals.json", {"beats": [{"t": round(Wd[2][0] + 0.1, 2), "pop": "TEST"}],
                                               "hybrid": {"segments": [{"t0": Wd[1][0], "t1": Wd[-1][1], "scenes": [{"type": "bigword", "at": "@2"}]}]}})
            import anchors
            anchors.pin(job, quiet=True)
            sh = Wd[1][0] - Wd[0][0]
            C.save_json(job / "words.json", {"total": 9, "words": [[round(w[0] - sh, 3), round(w[1] - sh, 3), w[2]] for w in Wd[1:]]})
            anchors.remap(job, quiet=True)
            V2 = C.load_json(job / "visuals.json"); want = round(Wd[2][0] - sh + 0.1, 2)
            ok = abs(V2["beats"][0]["t"] - want) < 0.011 and V2["hybrid"]["segments"][0]["scenes"][0]["at"] == "@1"
            row("anchors through a recut", ok, f"beat {Wd[2][0] + 0.1:.2f} -> {V2['beats'][0]['t']} s (want {want}), ref @2 -> {V2['hybrid']['segments'][0]['scenes'][0]['at']}")
            C.save_json(job / "words.json", {"total": W_.get("total"), "words": Wd}); (job / "visuals.json").unlink(); (job / "anchors.json").unlink()
        else:
            row("anchors through a recut", False, "too few words heard to test")

        # 1.5: the sticker safe box (visuals.py rules) and the person cut-out
        sb_ = C.safe_box()                                   # visuals.py in its own process, as the render runs it
        r = subprocess.run([py, "-c", "import visuals as v; print(not v.outside_safe((300, 600, 700, 900)) and bool(v.outside_safe((900, 1300, 1000, 1400))) "
                            "and bool(v.outside_safe((300, 1650, 700, 1760))))"], capture_output=True, text=True, env=env, cwd=str(job))
        row("sticker safe box", r.stdout.strip().endswith("True"), f"x {sb_['x']}, y {sb_['top']}..{sb_['bottom']}, buttons {sb_['buttons']}"
            if r.returncode == 0 else r.stderr[-200:])
        ps, why = C.personseg()
        if C.IS_MAC:
            pin_, pout = tmp / "seg_in", tmp / "seg_out"; pin_.mkdir()
            C.ff("-ss", "1", "-i", str(part), "-frames:v", "1", "-vf", "scale=540:960", str(pin_ / "000001.png"))
            r = subprocess.run([ps, str(pin_), str(pout)], capture_output=True, text=True) if ps else None
            row("person cut-out (Apple Vision)", bool(ps) and r is not None and r.returncode == 0, (r.stdout.strip() if r else why)[:120])
        else:
            row("person cut-out", bool(why) and not ps, "macOS only; message here: " + why[:90])

        name, ttf = C.sub_font()
        row("subtitle font", bool(ttf), f"{name} ({ttf})")
        sb = tmp / "calm.json"
        C.save_json(sb, {"theme": "default", "size": [1080, 1920], "t0": 0, "t1": 1.5, "words": str(job / "words.json"), "noMark": True,
                         "camera": "calm", "scenes": [{"type": "bigword", "lines": ["Calm", "camera"], "hl": ["camera"], "at": 0.1}]})
        r = subprocess.run([C.node(), str(C.MOTION / "engine" / "render.mjs"), str(sb), "--out", str(tmp / "calm.mkv"), "--alpha", "--workers", "2"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        row("engine (calm camera)", r.returncode == 0 and (tmp / "calm.mkv").exists(), (r.stdout.strip().splitlines() or [""])[-1][:100] if r.returncode == 0
            else (r.stderr or r.stdout)[-300:])
        t = tmp / "reel-studio-selftest.txt"; t.write_text("Reel Studio selftest: safe to delete\n", encoding="utf-8")
        row("Trash helper", C.trash(t), "moved a small test file to " + ("~/.Trash" if C.IS_MAC else "the Recycle Bin" if C.IS_WIN else "the Trash"))
    finally:
        os.chdir(tmp.parent)
        if "--keep" not in argv:
            shutil.rmtree(tmp, ignore_errors=True)               # our own temp folder only
    print(f"\nSELFTEST {'PASS' if all(R) else 'FAIL'}: {sum(R)}/{len(R)} in {time.time() - t00:.0f} s")
    sys.exit(0 if all(R) else 1)


if __name__ == "__main__":
    main(sys.argv[1:])
