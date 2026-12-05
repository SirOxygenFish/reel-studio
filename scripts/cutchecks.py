"""reel-tool cutchecks <job> [--fix]: the checks of a finished cut, side by side.

wordcheck, stutter, joins, clicks and gaze read the cut and nothing of each other, so they run at the same time, as many as
the hardware profile allows (reel-tool profile: low 1, mid 2, high 3). Each one writes its own report as when run alone;
this prints the last line of each and exits 1 if any failed. --fix runs joins --fix and clicks --mute FIRST (they change the
cut) and rebuilds the pieces, then the rest. gaze needs the pieces (reel-tool pieces).
"""
import subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import common as C

CHECKS = ["wordcheck", "stutter", "joins", "clicks", "gaze"]


def run(job, steps, n, out=None):
    """run reel-tool steps on a job, n at a time; [(step, rc, seconds, last line)]"""
    cli = Path(__file__).with_name("cli.py")

    def one(st):
        t0 = time.time(); args = [sys.executable, str(cli)] + st.split() + [str(job)]
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", env=C.run_env())
        if out:
            (Path(out) / f"{st.split()[0]}.log").write_text(r.stdout + r.stderr, encoding="utf-8")
        tail = [ln for ln in (r.stdout + r.stderr).splitlines() if ln.strip()][-1:] or [""]
        return st, r.returncode, round(time.time() - t0, 1), tail[0]
    with ThreadPoolExecutor(max(1, n)) as ex:
        return list(ex.map(one, steps))


def main(argv):
    job = C.job_dir(argv[0]) if argv else C.fail("usage: reel-tool cutchecks <job> [--fix]")
    n = int(C.profile_settings().get("parallel_checks", 1))
    if "--fix" in argv:
        for st, rc, s, tail in run(job, ["joins --fix", "clicks --mute", "pieces"], 1):
            print(f"{'ok  ' if rc == 0 else 'FAIL'}  {st:<14} {s:6.1f} s  {tail[:120]}", flush=True)
    t0 = time.time(); res = run(job, CHECKS, n)
    for st, rc, s, tail in res:
        print(f"{'ok  ' if rc == 0 else 'FAIL'}  {st:<14} {s:6.1f} s  {tail[:120]}")
    print(f"cut checks: {sum(r[1] == 0 for r in res)}/{len(res)} ok in {time.time() - t0:.0f} s ({n} at a time)")
    sys.exit(0 if all(r[1] == 0 for r in res) else 1)


if __name__ == "__main__":
    main(sys.argv[1:])
