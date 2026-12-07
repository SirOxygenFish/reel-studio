"""Shared paths and helpers for every Reel Studio tool.

Mutable state lives in the data dir (survives plugin updates):
    <data>/config.json                 user config (brands, default format, languages, folders, subtitle style)
    <data>/env/                        everything /reel-setup installs (venv, ffmpeg, node, chrome, models, fonts)
    <data>/brands/<slug>/              brand.json, theme.json, palette.png, usage_ledger.json
    <data>/library/                    bespoke scenes written for this user's Reels
    <data>/inputs_ledger.json          every input clip seen, with its audio hash and the job that used it
The data dir comes from REEL_STUDIO_DATA, then CLAUDE_PLUGIN_DATA, then a default under ~/.claude/plugins/data.
"""
import copy, glob, hashlib, json, os, platform, re, shutil, subprocess, sys, unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = Path(os.environ.get("RS_PROJECT") or os.getcwd())    # where the user works; steps may chdir into the job folder
MOTION = ROOT / "motion"
IS_WIN = platform.system() == "Windows"
IS_MAC = sys.platform == "darwin"
IS_APPLE_SILICON = IS_MAC and platform.machine() == "arm64"
EXE = ".exe" if IS_WIN else ""

VIDEO_EXT = {".mov", ".mp4", ".m4v", ".mkv", ".webm", ".avi", ".3gp", ".mts", ".m2ts", ".hevc"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}


def data_dir() -> Path:
    for k in ("REEL_STUDIO_DATA", "CLAUDE_PLUGIN_DATA"):
        v = os.environ.get(k, "").strip()
        if v:
            return Path(v)
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "plugins" / "data"
    ptr = base / ".reel-studio-data"
    if ptr.exists():
        return Path(ptr.read_text(encoding="utf-8").strip())
    hits = sorted(glob.glob(str(base / "reel-studio*")))
    return Path(hits[0]) if hits else base / "reel-studio-siroxygenfish"


DATA = data_dir()
ENVD = DATA / "env"
os.environ.setdefault("HF_HOME", str(ENVD / "hf"))      # the Whisper model lives in the data dir too, not in ~/.cache
CONFIG_FILE = DATA / "config.json"
BRANDS = Path(os.environ.get("RS_BRANDS") or DATA / "brands")    # RS_BRANDS: a replay keeps its brand, theme and variety ledger apart
USER_LIB = DATA / "library"
INPUTS_LEDGER = DATA / "inputs_ledger.json"
JOBS_LEDGER = DATA / "jobs_ledger.json"

DEFAULT_CONFIG = {
    "version": 1,
    "language": "auto",                 # report language: auto = the language of the user's request
    "subtitle_language": "auto",        # auto = the language spoken in the clip
    "default_format": "hybrid",         # hybrid | face | faceless
    "default_brand": "default",
    "input_folder": None,               # None = the current project folder
    "output_folder": None,              # None = <project>/reels-done
    "work_folder": None,                # None = <project>/reels-work
    "whisper_model": "large-v3",
    "voice": {"atten_db": "auto"},      # DeepFilterNet limit: auto = 16 dB, 10 dB for gated/noise-suppressed mics
    "upload_page": {"port": 5080},      # + key (made on first start), folder (the videos folder for the phone page)
    "ui_lang": "auto",                  # en | ru | pl for the phone link page and shortcuts; auto = system language
    "cache_keep": 5,                    # render caches of the newest N finished jobs stay
    "cache_days": 14,                   # ...and of any job delivered in the last N days
    "quality": "v2",                    # v2 = 4K lossless intermediate, BT.709, CRF 16 final; v1 = the 1.0 path (smaller, faster)
    "camera": "normal",                 # normal | calm (no shake or jitter anywhere, at most 1-2 gentle punch zooms per Reel)
    "whisper_backend": "auto",          # auto = MLX on the Apple GPU (Apple Silicon), else faster-whisper | mlx | faster
    "paths": {},                        # ONE place for tool paths, all optional: ffmpeg, ffprobe, node, chrome, yunet, fonts_dir (TTFs),
                                        # font_modules (node_modules with @fontsource), subtitle_font (one TTF), personseg (macOS cut-out tool)
    "render_workers": "auto",           # cut pieces built at once (auto = up to 4, by CPU count); 1 = one after another
    "safe_box": {},                     # override of SAFE_BOX below (pixels of the 1080x1920 frame), e.g. {"x": [80, 1000]}
}

# Where burned-in text and stickers may sit (pixels, 1080x1920). Instagram's full-screen player crops ~16 px per side on tall
# iPhones, its top bar covers y < 100, the caption and username cover y > 1720, and its right-side buttons sit in rows
# 1270..1800 right of x 950. Measured on real phones; textsafe.py (title + subtitles) and visuals.py (stickers) enforce it.
SAFE_BOX = {"x": [70, 1010], "top": 100, "bottom": 1720, "buttons": [1270, 1800, 950]}

# the house subtitle look: white heavy sans, black outline, active word lemon yellow
DEFAULT_SUBS = {
    "font": "auto",                     # auto = Inter Black (bundled), the same on every OS
    "font_file": None,
    "color": "#FFFFFF", "active_color": "#FFF176", "outline_color": "#000000", "outline": 7, "shadow": 4,
    "max_size": 112, "margin_v": 470, "max_words": 3,
    "title_color": "#FFF59D", "title_outline_color": "#141414", "title_size": 128, "title_outline": 8, "title_shadow": 5,
    "title_margin_v": 205, "second_voice_color": "#8FD3FF",
    "sticker_color": "#FFF176", "sticker_ink": "#1D1D1B",
}


def load_json(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8-sig"))
    except (OSError, ValueError):
        return copy.deepcopy(default)


def save_json(p, obj):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def merged(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = merged(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def config() -> dict:
    """user config over the defaults, then an optional reel-studio.json in the project over that"""
    cfg = merged(DEFAULT_CONFIG, load_json(CONFIG_FILE, {}))
    cfg = merged(cfg, load_json(PROJECT / "reel-studio.json", {}))
    if os.environ.get("RS_WHISPER_MODEL"):                  # one step with another model (reel-tool replay's stutter cap)
        cfg["whisper_model"] = os.environ["RS_WHISPER_MODEL"]
    return cfg


def folders(cfg=None) -> dict:
    cfg = cfg or config()
    return {"input": Path(cfg["input_folder"] or PROJECT), "output": Path(cfg["output_folder"] or PROJECT / "reels-done"),
            "work": Path(cfg["work_folder"] or PROJECT / "reels-work")}


def upload_folders(cfg=None) -> dict:
    """the folders the phone page serves: the videos folder chosen at install (upload_page.folder), else the project's"""
    cfg = cfg or config(); f = (cfg.get("upload_page") or {}).get("folder")
    if not f:
        return folders(cfg)
    f = Path(f)
    return {"input": f, "output": Path(cfg["output_folder"] or f / "reels-done"), "work": Path(cfg["work_folder"] or f / "reels-work")}


def ui_lang() -> str:
    """en | ru | pl for texts the app shows by itself (phone link page, shortcuts): config ui_lang, else the system language"""
    v = (config().get("ui_lang") or "auto").lower()
    if v in ("en", "ru", "pl"):
        return v
    cand = [os.environ.get(k, "") for k in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")]
    try:
        if IS_WIN:
            import ctypes
            cand.insert(0, {0x19: "ru", 0x15: "pl"}.get(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF, "en"))
        elif IS_MAC:
            r = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=5)
            cand.insert(0, re.sub(r"[^a-zA-Z_-]", " ", r.stdout).split()[0] if r.stdout.strip() else "")
    except Exception:
        pass
    for c in cand:
        c = c.lower()
        if c.startswith(("ru", "russian")):
            return "ru"
        if c.startswith(("pl", "polish")):
            return "pl"
        if c:
            return "en"
    return "en"


def desktop_dir() -> Path:
    """the user's Desktop (OneDrive-redirected on Windows, localised on Linux, e.g. Pulpit)"""
    try:
        if IS_WIN:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"], capture_output=True, text=True, timeout=20)
            if r.stdout.strip():
                return Path(r.stdout.strip())
        elif not IS_MAC and shutil.which("xdg-user-dir"):
            r = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5)
            if r.stdout.strip():
                return Path(r.stdout.strip())
    except Exception:
        pass
    return Path.home() / "Desktop"


def videos_dir() -> Path:
    """a sensible default videos folder: Videos\\Reels (Windows), Movies/Reels (macOS), <XDG videos>/Reels (Linux)"""
    if IS_MAC:
        return Path.home() / "Movies" / "Reels"
    base = Path.home() / "Videos"
    if not IS_WIN and shutil.which("xdg-user-dir"):
        try:
            r = subprocess.run(["xdg-user-dir", "VIDEOS"], capture_output=True, text=True, timeout=5)
            if r.stdout.strip() and Path(r.stdout.strip()) != Path.home():
                base = Path(r.stdout.strip())
        except Exception:
            pass
    return base / "Reels"


def trash(path) -> bool:
    """move a file or folder we made to the Recycle Bin (Windows), ~/.Trash (macOS) or the freedesktop Trash (Linux) instead of
    deleting it; False if it could not be moved. Never a permanent delete."""
    p = Path(path)
    if not (p.exists() or p.is_symlink()):
        return True
    try:
        if IS_WIN:
            kind = "DeleteDirectory" if p.is_dir() else "DeleteFile"
            ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::"
                  f"{kind}($env:RS_TRASH, 'OnlyErrorDialogs', 'SendToRecycleBin')")
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=dict(os.environ, RS_TRASH=str(p)), capture_output=True, timeout=60)
        elif IS_MAC:
            tr = Path.home() / ".Trash"; tr.mkdir(exist_ok=True)
            dst, n = tr / p.name, 2
            while dst.exists() or dst.is_symlink():
                dst = tr / f"{p.stem} {n}{p.suffix}"; n += 1
            shutil.move(str(p), str(dst))
        elif shutil.which("gio") and subprocess.run(["gio", "trash", str(p)], capture_output=True, timeout=30).returncode == 0:
            pass
        else:                                                    # freedesktop trash by hand
            import time, urllib.parse
            tr = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Trash"
            (tr / "files").mkdir(parents=True, exist_ok=True); (tr / "info").mkdir(parents=True, exist_ok=True)
            name, n = p.name, 2
            while (tr / "files" / name).exists():
                name = f"{p.stem}.{n}{p.suffix}"; n += 1
            (tr / "info" / (name + ".trashinfo")).write_text(
                f"[Trash Info]\nPath={urllib.parse.quote(str(p.resolve()))}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n", encoding="utf-8")
            shutil.move(str(p), str(tr / "files" / name))
    except Exception:
        return False
    return not (p.exists() or p.is_symlink())


def brand_list() -> list:
    return sorted(p.parent.name for p in BRANDS.glob("*/brand.json"))


def brand(slug=None) -> dict:
    """brand profile: {slug, name, wordmark, handle, language, subs{...}, theme_file, ...}; bundled neutral look if none"""
    cfg = config(); slug = slug or cfg.get("default_brand") or "default"
    b = load_json(BRANDS / slug / "brand.json", None)
    if b is None:
        b = {"slug": "default", "name": "Default", "wordmark": "", "handle": "", "theme": "default"}
        slug = "default"
    b["slug"] = slug
    b["subs"] = merged(DEFAULT_SUBS, b.get("subs"))
    b["theme"] = slug if (BRANDS / slug / "theme.json").exists() else b.get("theme", "default")
    return b


def ledger_path(slug) -> Path:
    return BRANDS / slug / "usage_ledger.json"


def safe_box() -> dict:
    """SAFE_BOX with the config's safe_box override"""
    return merged(SAFE_BOX, config().get("safe_box") or {})


# ---------- the Reel timeline ----------
# render.py makes every piece a whole number of frames: round((b - a) * 30) frames. Every tool that turns piece times into
# Reel times (subtitles, words.json, scene word refs, sheets, checks) uses these helpers, so text never drifts from the picture,
# even when cut.json was edited by hand to times that are not whole frames.
TL_FPS = 30


def piece_frames(a, b) -> int:
    return max(1, int(round((float(b) - float(a)) * TL_FPS)))


def piece_len(p) -> float:
    """the rendered length of one piece (dict with a, b, or a [file, a, b] row)"""
    a, b = (p["a"], p["b"]) if isinstance(p, dict) else (p[1], p[2])
    return piece_frames(a, b) / TL_FPS


def reel_offsets(pieces) -> tuple:
    """([start of each piece in the Reel], total length) from the rendered lengths"""
    offs, o = [], 0.0
    for p in pieces:
        offs.append(o); o += piece_len(p)
    return offs, o


def profile_settings() -> dict:
    """the hardware profile's settings (reel-tool profile): render workers, intermediate size, parallel checks, check model"""
    try:
        import hardware
        return hardware.current()[1]
    except Exception:
        return {"render_workers": max(1, min(4, (os.cpu_count() or 2) // 2)), "intermediate": "4k", "parallel_checks": 1, "check_model": "small",
                "judge_model": None, "engine_workers": 4, "check_budget": None}


def render_workers() -> int:
    v = str(config().get("render_workers") or "auto").strip().lower()
    if v.isdigit():
        return max(1, min(8, int(v)))
    return int(profile_settings()["render_workers"])


def intermediate() -> str:
    """'4k' (2160x3840 lossless, the v2 default) or '1080' (the low profile): config intermediate / RS_INTERMEDIATE, else the profile"""
    v = (os.environ.get("RS_INTERMEDIATE") or str(config().get("intermediate") or "auto")).strip().lower()
    return v if v in ("4k", "1080") else profile_settings()["intermediate"]


def judge_model() -> str:
    """the Whisper model that judges every check flag and re-hears the cut and the final: config judge_model /
    RS_JUDGE_MODEL, else the profile's (medium on low), else whisper_model (large-v3)"""
    v = os.environ.get("RS_JUDGE_MODEL") or str(config().get("judge_model") or "auto")
    if v != "auto":
        return v
    return profile_settings().get("judge_model") or config().get("whisper_model", "large-v3")


def engine_workers() -> int:
    """headless browsers per animation render: the profile's (low 2, mid 3, high 4)"""
    return int(profile_settings().get("engine_workers") or 4)


def check_model() -> str:
    """the Whisper model of the check passes (stutter bursts, repeats): config check_model / RS_CHECK_MODEL, else the
    profile's (small). Every flag it raises is re-heard by whisper_model before it counts."""
    v = os.environ.get("RS_CHECK_MODEL") or str(config().get("check_model") or "auto")
    return v if v != "auto" else profile_settings()["check_model"]


def personseg() -> tuple:
    """(path of the person cut-out tool, '') or ('', why not). macOS only: Apple Vision person segmentation, built from
    scripts/personseg/personseg.swift with the Command Line Tools' swiftc on first use (nothing is downloaded)."""
    if path_cfg("personseg"):
        return path_cfg("personseg"), ""
    if not IS_MAC:
        return "", ("the photo-behind-the-speaker cut-out needs macOS (Apple Vision person segmentation); on Windows and Linux "
                    "show the photo as a card or a full-screen cutaway instead, and take bgswap out of visuals.json")
    src = ROOT / "scripts" / "personseg" / "personseg.swift"; out = ENVD / "bin" / "personseg"
    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return str(out), ""
    swiftc = shutil.which("swiftc") or ("xcrun" if shutil.which("xcrun") else "")
    if not swiftc:
        return "", "no Swift compiler: install the Command Line Tools (xcode-select --install), then run the step again"
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = (["xcrun", "swiftc"] if swiftc == "xcrun" else [swiftc]) + ["-O", str(src), "-o", str(out)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except Exception as e:
        return "", f"building the cut-out tool failed: {e}"
    if r.returncode or not out.exists():
        return "", "building the cut-out tool failed (needs macOS 12+ and the Command Line Tools): " + (r.stderr or r.stdout)[-300:]
    return str(out), ""


def libraries() -> list:
    """bespoke scenes: the job's own (scenes/ in the job folder, the render's cwd), this user's, the seed library; _kit.js is in the last"""
    return [Path.cwd() / "scenes", USER_LIB, MOTION / "library"]


# ---------- tools ----------
# Every external path comes from ONE place: the "paths" section of config.json (reel-tool config paths.ffmpeg /opt/x/ffmpeg),
# then an RS_* environment variable, then the copy setup installed in the data dir, then PATH. `reel-tool doctor` prints them all.
def path_cfg(key) -> str:
    """paths.<key> from the config ('~' expanded), '' when unset or missing on disk"""
    try:
        v = (config().get("paths") or {}).get(key)
    except Exception:
        v = None
    v = os.path.expanduser(str(v)) if v else ""
    return v if v and Path(v).exists() else ""


def tool(name) -> str:
    """ffmpeg/ffprobe: paths config, RS_* override, the copy from setup, else PATH (old builds on PATH are rejected by doctor)"""
    for c in (path_cfg(name), os.environ.get("RS_" + name.upper()), ENVD / "ffmpeg" / "bin" / (name + EXE)):
        if c and Path(c).exists():
            return str(c)
    return shutil.which(name) or name


FF, FP = tool("ffmpeg"), tool("ffprobe")


def yunet() -> str:
    """the YuNet face model (OpenCV zoo, MIT)"""
    return path_cfg("yunet") or str(ENVD / "models" / "face_detection_yunet_2023mar.onnx")


def chrome() -> str:
    """chrome-headless-shell for the motion engine: paths.chrome or RS_CHROME, else '' (the engine finds setup's copy)"""
    return path_cfg("chrome") or os.environ.get("RS_CHROME", "")


# MLX builds of the Whisper models (Apple GPU). Any other "whisper_model" value is used as an MLX repo name as it is.
MLX_REPOS = {"large-v3": "mlx-community/whisper-large-v3-mlx", "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
             "turbo": "mlx-community/whisper-large-v3-turbo", "large-v2": "mlx-community/whisper-large-v2-mlx",
             "medium": "mlx-community/whisper-medium-mlx", "small": "mlx-community/whisper-small-mlx", "base": "mlx-community/whisper-base-mlx"}


def mlx_repo(model=None) -> str:
    model = model or config().get("whisper_model", "large-v3")
    return MLX_REPOS.get(model, model if "/" in model else f"mlx-community/whisper-{model}-mlx")


def whisper_backend() -> str:
    """'mlx' (Apple GPU) or 'faster' (faster-whisper: CUDA or CPU). Config whisper_backend / RS_WHISPER_BACKEND: auto | mlx | faster"""
    want = (os.environ.get("RS_WHISPER_BACKEND") or str(config().get("whisper_backend") or "auto")).strip().lower()
    if want in ("faster", "faster-whisper", "ctranslate2"):
        return "faster"
    if want == "mlx" or (want == "auto" and IS_APPLE_SILICON):
        import importlib.util
        if importlib.util.find_spec("mlx_whisper") is not None:
            return "mlx"
    return "faster"


def whisper_ready(model=None) -> bool:
    """the Whisper model files are in the data dir (setup stage "whisper"), for the backend this computer uses"""
    model = model or config().get("whisper_model", "large-v3")
    hub = Path(os.environ["HF_HOME"]) / "hub"
    if whisper_backend() == "mlx":
        snap = hub / ("models--" + mlx_repo(model).replace("/", "--")) / "snapshots"
        return any(snap.glob("*/weights.*")) or any(snap.glob("*/*.safetensors")) or any(snap.glob("*/*.npz"))
    snap = hub / f"models--Systran--faster-whisper-{model}" / "snapshots"
    return any(snap.glob("*/model.bin"))


def node() -> str:
    if path_cfg("node"):
        return path_cfg("node")
    c = ENVD / "node" / ("node" + EXE)
    if not c.exists():
        c = ENVD / "node" / "bin" / "node"
    return str(c) if c.exists() else (shutil.which("node") or "node")


def camera() -> str:
    """'calm' or 'normal': RS_CAMERA, then the config (camera). calm = no shake / jitter / wobble anywhere,
    no kick on hard cuts, at most motion.punchMax (2) gentle punch zooms; the gate's motion targets go down to match."""
    v = os.environ.get("RS_CAMERA") or str(config().get("camera") or "normal")
    return "calm" if v.strip().lower() == "calm" else "normal"


def run_env() -> dict:
    """environment for the engine and helpers"""
    e = dict(os.environ)
    e.update({"REEL_STUDIO_DATA": str(DATA), "RS_PROJECT": str(PROJECT), "RS_FFMPEG": FF, "RS_PYTHON": sys.executable, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
              "RS_CAMERA": camera()})
    if chrome():
        e["RS_CHROME"] = chrome()
    if path_cfg("font_modules"):                                 # a node_modules folder holding @fontsource packages
        e["RS_FONT_MODULES"] = path_cfg("font_modules")
    e["PYTHONPATH"] = str(ROOT / "scripts") + os.pathsep + e.get("PYTHONPATH", "")
    return e


def run_capped(cmd, timeout, env=None, cwd=None) -> tuple:
    """(returncode or None on timeout, output text): output goes to a temp file, not a pipe (on Windows a browser left
    behind by the child would keep a pipe open and block us), and on timeout the whole process tree is killed"""
    import tempfile
    with tempfile.TemporaryFile() as f:
        p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, env=env, cwd=cwd)
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            rc = None
            try:
                import psutil
                for ch in psutil.Process(p.pid).children(recursive=True):
                    ch.kill()
            except Exception:
                if IS_WIN:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            p.kill(); p.wait()
        f.seek(0)
        return rc, f.read().decode("utf-8", "replace")


def ff(*a, **kw):
    return subprocess.run([FF, "-hide_banner", "-nostdin", "-y", *a], capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


# ---------- video quality ----------
# v2 (default since 1.1.0): explicit BT.709 on every RGB/YUV conversion and on the output, one lossless 4K intermediate
# (2160x3840), the push-in done on the 4K frame and ONE Lanczos downscale to 1080x1920, final x264 slow CRF 16 / maxrate 20M.
# v1 = the 1.0 path exactly (1080 pieces at CRF 12, CRF 20 final, matrix left to ffmpeg): --old-quality, RS_QUALITY=v1 or
# reel-tool config quality v1.
TAGS709 = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
SETP709 = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
FINAL_X264 = ["-c:v", "libx264", "-preset", "slow", "-crf", "16", "-tune", "film", "-maxrate", "20M", "-bufsize", "40M",
              "-profile:v", "high", "-level:v", "4.2", "-g", "60", "-pix_fmt", "yuv420p"] + TAGS709
LOSSLESS_X264 = ["-c:v", "libx264", "-qp", "0", "-preset", "veryfast", "-pix_fmt", "yuv420p"] + TAGS709
BSF709 = ["-bsf:v", "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0"]


def quality(argv=()) -> str:
    """'v2' or 'v1' (the old path); the flag wins, then RS_QUALITY, then the config"""
    if "--old-quality" in argv:
        return "v1"
    q = os.environ.get("RS_QUALITY") or str(config().get("quality") or "v2")
    return "v1" if q.strip().lower() == "v1" else "v2"


def hdr_engine() -> str:
    """'placebo' when this ffmpeg has libplacebo AND a Vulkan device really works (GPU tonemap), else 'zscale' (CPU).
    Tested once per ffmpeg build; the answer is kept in <data>/env/hdr_engine.json. RS_HDR_ENGINE forces one (tests)."""
    if os.environ.get("RS_HDR_ENGINE") in ("placebo", "zscale"):
        return os.environ["RS_HDR_ENGINE"]
    return hdr_engine_info()["engine"]


def hdr_engine_info() -> dict:
    try:
        st = Path(FF).stat(); key = f"{FF}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        key = FF
    cache = ENVD / "hdr_engine.json"; c = load_json(cache, {}) or {}
    if c.get("key") == key and c.get("engine") in ("placebo", "zscale"):
        return c
    eng, why = "zscale", "no libplacebo in this ffmpeg"
    try:
        fl = subprocess.run([FF, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30).stdout
        if re.search(r"\blibplacebo\b", fl):
            r = subprocess.run([FF, "-hide_banner", "-v", "error", "-init_hw_device", "vulkan", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=0.2",
                                "-vf", "libplacebo=w=160:h=120:format=yuv420p", "-f", "null", "-"], capture_output=True, text=True, timeout=60)
            eng, why = ("placebo", "libplacebo on Vulkan") if r.returncode == 0 else ("zscale", "libplacebo present, no working Vulkan device")
    except Exception as e:
        why = f"test failed: {str(e)[:80]}"
    c = {"key": key, "engine": eng, "why": why}
    try:
        save_json(cache, c)
    except Exception:
        pass
    return c


def probe(path) -> dict:
    r = subprocess.run([FP, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {}


def duration(path) -> float:
    return float(probe(path).get("format", {}).get("duration") or 0)


# ---------- fonts ----------
def _sys_font(*names):
    if not IS_WIN:
        return None
    root = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for n in names:
        if (root / n).exists():
            return str(root / n)
    return None


FONTS = ROOT / "fonts"        # bundled (OFL): Inter Black/Bold/SemiBold/Regular and Noto Sans Symbols 2, the same on every OS


def _ttf(name):
    """a TTF from paths.fonts_dir, the plugin's bundled fonts, or setup's downloads (env/fonts/ttf)"""
    for d in (path_cfg("fonts_dir"), FONTS, ENVD / "fonts" / "ttf"):
        if d and (Path(d) / name).exists():
            return str(Path(d) / name)
    return None


# 1.6: subtitles and stickers use the bundled Inter on every OS, so a Reel looks the same wherever it is made.
# A brand that names a Segoe UI weight gets it on Windows, and the matching Inter weight elsewhere.
SEGOE_TO_INTER = {"Segoe UI Black": ("Inter Black", "Inter-Black.ttf"), "Segoe UI Bold": ("Inter Bold", "Inter-Bold.ttf"),
                  "Segoe UI Semibold": ("Inter SemiBold", "Inter-SemiBold.ttf"), "Segoe UI": ("Inter", "Inter-Regular.ttf")}


def sub_font(subs=None) -> tuple:
    """(family name for libass, ttf path): the brand's choice, else Inter Black (bundled), the same on every OS"""
    subs = subs or DEFAULT_SUBS
    if subs.get("font_file") and Path(subs["font_file"]).exists():
        return subs["font"], subs["font_file"]
    if path_cfg("subtitle_font"):
        f = path_cfg("subtitle_font")
        return (subs["font"] if subs.get("font") not in (None, "auto") else Path(f).stem.replace("-", " ")), f
    want = subs.get("font") or "auto"
    win = _sys_font({"Segoe UI Black": "seguibl.ttf", "Segoe UI Bold": "segoeuib.ttf", "Segoe UI Semibold": "seguisb.ttf",
                     "Segoe UI": "segoeui.ttf"}.get(want, "seguibl.ttf")) if want.startswith("Segoe UI") else None
    if win:
        return want, win
    if want == "auto" or want in SEGOE_TO_INTER:                # Inter: the default everywhere, and Segoe UI's stand-in off Windows
        fam, fn = SEGOE_TO_INTER.get(want, SEGOE_TO_INTER["Segoe UI Black"])
        if _ttf(fn):
            return fam, _ttf(fn)
    if want != "auto":
        for d in (path_cfg("fonts_dir"), ENVD / "fonts" / "ttf"):
            for f in sorted(Path(d).glob("*.ttf")) if d else []:
                if want.lower().replace(" ", "") in f.stem.lower().replace("-", ""):
                    return want, str(f)
    hit = _ttf("Montserrat-Black.ttf")
    if hit:
        return "Montserrat Black", hit
    fb = _sys_font("arialbd.ttf")
    return ("Arial", fb) if fb else ("Sans", "")


def symbol_font() -> str:
    """Noto Sans Symbols 2 (bundled) on every OS; Segoe UI Symbol / Apple Symbols only if it is somehow missing"""
    hit = _ttf("NotoSansSymbols2-Regular.ttf")
    mac = "/System/Library/Fonts/Apple Symbols.ttf" if IS_MAC and Path("/System/Library/Fonts/Apple Symbols.ttf").exists() else None
    return hit or _sys_font("seguisym.ttf") or mac or sub_font()[1]


def ass_color(hexv, alpha="00") -> str:
    h = hexv.strip().lstrip("#")
    return f"&H{alpha}{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def rgb(hexv) -> tuple:
    h = hexv.strip().lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# ---------- jobs ----------
def slugify(s, maxlen=48) -> str:
    n = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    n = re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-")
    return n[:maxlen].strip("-") or "reel-" + hashlib.sha1(s.encode("utf-8")).hexdigest()[:6]


def job_dir(job) -> Path:
    p = Path(job)
    return p if p.is_absolute() else folders()["work"] / job


def delivered_name(job) -> str | None:
    """the name a finished job was delivered under (delivery.json; older jobs wrote report.json)"""
    for f in ("delivery.json", "report.json"):
        d = load_json(Path(job) / f, {}) or {}
        if d.get("name"):
            return d["name"]
        if d.get("file"):
            return Path(d["file"]).stem
    return None


def replaced_names(J) -> list:
    """a correction replaces the Reel its old job delivered: that Reel is not "an earlier Reel" for the variety rules"""
    old = J.get("extends")
    if not old:
        return []
    try:
        od = job_dir(old)
    except SystemExit:
        return []
    return sorted(n for n in {delivered_name(od), job_name(od)} if n)


def job_name(job, J=None) -> str:
    """the Reel's name: job.json, else the 'Output name' line of the brief"""
    J = J or load_json(Path(job) / "job.json", {}) or {}
    if J.get("name"):
        return J["name"]
    try:
        m = re.search(r"^- Output name:\s*(.+?)\s*$", (Path(job) / "job.md").read_text(encoding="utf-8"), re.M)
    except OSError:
        m = None
    return m.group(1).strip("\"«» ") if m and "TODO" not in m.group(1) else (J.get("job") or "reel")


def job_sync(job) -> dict:
    """the decisions in job.md win: brand and format from the brief go into job.json, so every later step uses them"""
    job = Path(job); J = load_json(job / "job.json", {}) or {}
    try:
        t = (job / "job.md").read_text(encoding="utf-8")
    except OSError:
        return J
    b = re.search(r"^- Brand:\s*`?([a-z0-9-]+)", t, re.M); f = re.search(r"^- Format:\s*`?(hybrid|face|faceless|skit)\b", t, re.M)
    ch = False
    if b and b.group(1) in brand_list() and J.get("brand") != b.group(1):
        J["brand"] = b.group(1); ch = True
    if f and J.get("format") != f.group(1):
        J["format"] = f.group(1); ch = True
    v = re.search(r"^- Voice:\s*`?(normal|phone|outdoor)\b", t, re.M)
    if v and J.get("voice_preset", "normal") != v.group(1):
        J["voice_preset"] = None if v.group(1) == "normal" else v.group(1); ch = True
    if ch:
        save_json(job / "job.json", J)
    return J


def uprint(*a):
    print(*a, flush=True)


def fail(msg, code=1):
    print("ERROR:", msg, file=sys.stderr, flush=True)
    sys.exit(code)
