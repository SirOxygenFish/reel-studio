"""Hardware profile: what this computer has, which profile (low | mid | high) fits it, and what that profile changes.

  reel-tool profile            print the detected hardware, the profile and the time estimate
  reel-tool config profile low|mid|high|auto    override the automatic choice

GPUs are first-class for Apple (Metal), NVIDIA (CUDA) and AMD (Vulkan; ROCm on Linux where it helps). Intel is best effort,
the CPU always works. In 1.6 speech uses the GPU on Apple Silicon (MLX) and NVIDIA (CUDA); an AMD or Intel GPU is detected
and reported, and speech runs on the CPU until the whisper.cpp backend (Vulkan) in 1.7. Nothing assumes CUDA.

Detection needs no administrator rights: nvidia-smi; on Linux /sys/class/drm (vendor id, VRAM) with lspci for the name;
on Windows the display-adapter registry keys (their 64-bit memory size; WMI's AdapterRAM stops at 4 GB); on macOS sysctl.
"""
import json, os, platform, re, shutil, subprocess, sys
from pathlib import Path

import common as C

VENDORS = {"0x10de": "nvidia", "0x1002": "amd", "0x1022": "amd", "0x8086": "intel"}

# What each profile changes (1.6). check_model: the Whisper model for the check passes (wordcheck, stutter bursts, repeats);
# every flag a smaller model raises is re-heard by the words model (whisper_model) before it counts.
# judge_model: the model that hears a flag again before it counts, and re-hears the whole cut (wordcheck) and the final
# (the gate's transcript); None = whisper_model (large-v3). Low computers (8 GB) judge with medium: large-v3 on 4 slow
# cores made the checks slower than before and took the peak RAM to 5.7 GB. engine_workers: headless browsers per scene.
# check_budget: seconds the stutter check may spend per second of audio (low only; at least 10 min). A starved low computer
# (the 1.6.0 lab: Windows on 1.6 slow cores while Defender and Windows Update ran) needed over an hour; within the budget
# the coarse pass comes first, then the fine pass, then the judging, and whatever is left becomes "listen" (a review in
# the gate) instead of the check never finishing. Healthy low runs (Ubuntu 10 s/s, Windows 17 s/s) never reach it.
PROFILES = {
    "low":  {"render_workers": 1, "intermediate": "1080", "parallel_checks": 1, "check_model": "small", "judge_model": "medium", "engine_workers": 2,
             "check_budget": 25},
    "mid":  {"render_workers": 2, "intermediate": "4k", "parallel_checks": 2, "check_model": "small", "judge_model": None, "engine_workers": 3,
             "check_budget": None},
    "high": {"render_workers": 4, "intermediate": "4k", "parallel_checks": 3, "check_model": "small", "judge_model": None, "engine_workers": 4,
             "check_budget": None},
}
# seconds per minute of finished Reel, measured by the replay lab (60 s hybrid fixture, 1.5.1 timings; refreshed per release)
ESTIMATE = {("low", "cpu"): (2250, 2850), ("mid", "cpu"): (1730, 3320), ("high", "cpu"): (1250, 1560), ("high", "gpu"): (800, 1000),
            ("mid", "gpu"): (900, 1300), ("low", "gpu"): (1500, 2200)}


def _run(cmd, timeout=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _ram_gb():
    try:
        import psutil
        return round(psutil.virtual_memory().total / 2 ** 30, 1)
    except Exception:
        pass
    if C.IS_MAC:
        return round(int(_run(["sysctl", "-n", "hw.memsize"]) or 0) / 2 ** 30, 1)
    if C.IS_WIN:
        out = _run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"])
        return round(int(out.strip() or 0) / 2 ** 30, 1)
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30, 1)
    except (ValueError, OSError):
        return 0.0


def _cores():
    try:
        import psutil
        return psutil.cpu_count(logical=False) or os.cpu_count() or 1
    except Exception:
        return os.cpu_count() or 1


def _gpus_nvidia():
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]) if shutil.which("nvidia-smi") else ""
    return [{"vendor": "nvidia", "name": n.strip(), "vram_gb": round(float(m) / 1024, 1), "api": "cuda"}
            for n, m in (ln.rsplit(",", 1) for ln in out.strip().splitlines() if "," in ln)]


def _gpus_linux():
    out = []
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]")):
        dev = card / "device"
        try:
            ven = (dev / "vendor").read_text().strip()
        except OSError:
            continue
        v = VENDORS.get(ven)
        if not v or v == "nvidia":                      # NVIDIA comes from nvidia-smi (with the driver that CUDA needs)
            continue
        vram = 0.0
        for f in ("mem_info_vram_total",):
            try:
                vram = round(int((dev / f).read_text()) / 2 ** 30, 1)
            except (OSError, ValueError):
                pass
        name = ""
        slot = (dev / "uevent").read_text() if (dev / "uevent").exists() else ""
        m = re.search(r"PCI_SLOT_NAME=(\S+)", slot)
        if m and shutil.which("lspci"):
            name = _run(["lspci", "-s", m.group(1)]).split(": ", 1)[-1].strip()
        api = "vulkan"
        if v == "amd" and (Path("/opt/rocm").exists() or shutil.which("rocminfo")):
            api = "rocm+vulkan"
        out.append({"vendor": v, "name": name or f"{v} GPU", "vram_gb": vram, "api": api})
    return out


def _gpus_windows():
    ps = (r"Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}' -ErrorAction SilentlyContinue | "
          r"ForEach-Object { $p = Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue; if ($p.DriverDesc) { "
          r"[pscustomobject]@{name=$p.DriverDesc; mem=$p.'HardwareInformation.qwMemorySize'; mem32=$p.'HardwareInformation.MemorySize'; "
          r"id=$p.MatchingDeviceId} } } | ConvertTo-Json -Compress")
    raw = _run(["powershell", "-NoProfile", "-Command", ps], timeout=20)
    try:
        rows = json.loads(raw) if raw.strip() else []
    except ValueError:
        rows = []
    rows = rows if isinstance(rows, list) else [rows]
    out = []
    for r in rows:
        mid = (r.get("id") or "").lower(); name = r.get("name") or ""
        v = "amd" if "ven_1002" in mid else "intel" if "ven_8086" in mid else "nvidia" if "ven_10de" in mid else None
        if not v or v == "nvidia" or "basic" in name.lower():
            continue
        mem = r.get("mem") or r.get("mem32") or 0
        if isinstance(mem, list):                      # REG_BINARY comes back as a byte list
            mem = int.from_bytes(bytes(mem[:8]), "little")
        out.append({"vendor": v, "name": name, "vram_gb": round(float(mem or 0) / 2 ** 30, 1), "api": "vulkan"})
    return out


def detect() -> dict:
    hw = {"os": platform.system(), "arch": platform.machine(), "cores": _cores(), "threads": os.cpu_count(), "ram_gb": _ram_gb(), "gpus": []}
    if C.IS_APPLE_SILICON:
        chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
        hw["gpus"].append({"vendor": "apple", "name": chip or "Apple Silicon", "vram_gb": hw["ram_gb"], "api": "metal"})
    else:
        hw["gpus"] += _gpus_nvidia()
        hw["gpus"] += _gpus_windows() if C.IS_WIN else _gpus_linux() if sys.platform.startswith("linux") else []
    try:
        hw["disk_free_gb"] = round(shutil.disk_usage(str(C.folders()["work"].parent if C.folders()["work"].parent.exists() else C.PROJECT)).free / 2 ** 30)
    except OSError:
        pass
    # which GPU speeds up speech in this version
    g = next((x for x in hw["gpus"] if x["vendor"] == "apple"), None) or \
        next((x for x in hw["gpus"] if x["vendor"] == "nvidia" and x["vram_gb"] >= 4), None)
    hw["speech_gpu"] = g["vendor"] if g else None
    return hw


def choose(hw) -> str:
    """low: under 12 GB RAM or 4 cores or fewer; high: 24 GB+ and 8+ cores, or 16 GB+ with a speech GPU; else mid"""
    ram, cores = hw["ram_gb"], hw["cores"]
    if ram < 12 or cores <= 4:
        return "low"
    if (ram >= 24 and cores >= 8) or (ram >= 16 and hw.get("speech_gpu")):
        return "high"
    return "mid"


_HW = None


def cached(max_age=86400) -> dict:
    """detect() once a day (env/hardware.json): the steps ask for the profile often, and a Windows registry query is slow"""
    global _HW
    if _HW is None:
        import time
        f = C.ENVD / "hardware.json"; d = C.load_json(f, None)
        if not d or time.time() - d.get("_at", 0) > max_age:
            d = detect(); d["_at"] = time.time()
            try:
                C.save_json(f, d)
            except OSError:
                pass
        _HW = d
    return _HW


def current(hw=None) -> tuple:
    """(profile name, its settings, hardware): config "profile" (auto|low|mid|high), RS_PROFILE overrides"""
    want = (os.environ.get("RS_PROFILE") or str(C.config().get("profile") or "auto")).lower()
    if want not in PROFILES:
        hw = hw or cached(); want = choose(hw)
    return want, dict(PROFILES[want]), hw


def estimate(name, hw) -> tuple:
    lo, hi = ESTIMATE.get((name, "gpu" if hw and hw.get("speech_gpu") else "cpu"), (900, 3300))
    return lo, hi


def describe(hw, name) -> str:
    g = "; ".join(f"{x['name']} ({x['vendor']}, {x['vram_gb']:g} GB, {x['api']})" for x in hw["gpus"]) or "no GPU found"
    sp = {"apple": "speech on the Apple GPU (Metal/MLX)", "nvidia": "speech on the NVIDIA GPU (CUDA)"}.get(hw.get("speech_gpu"),
         "speech on the CPU" + (" (AMD/Intel GPUs: Vulkan speech arrives with 1.7)" if any(x["vendor"] in ("amd", "intel") for x in hw["gpus"]) else ""))
    lo, hi = estimate(name, hw)
    return (f"profile {name}: {hw['cores']} cores, {hw['ram_gb']:g} GB RAM; GPU: {g}; {sp}. "
            f"A 60 s hybrid Reel takes about {lo // 60}-{hi // 60} min here")


def main(argv):
    hw = detect(); d = dict(hw); d["_at"] = __import__("time").time(); C.save_json(C.ENVD / "hardware.json", d)
    name, P, _ = current(hw)
    print(describe(hw, name))
    print("settings:", json.dumps(P))
    if "--json" in argv:
        print(json.dumps({"profile": name, "settings": P, "hardware": hw}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
