#!/usr/bin/env python3
"""dsh-skillopt — engine bootstrap helper (mirrors the official run-sleep.sh).

Resolves the skillopt_sleep engine the same way the official SkillOpt plugin
runner does, so the dsh tools work in every install shape:

  1. Source checkout: a `skillopt_sleep/` package next to this script (or under
     SKILLOPT_SLEEP_REPO) is importable — run from that root with Python >= 3.10.
  2. Fallback 1: `skillopt-sleep` CLI on PATH (uv tool / pipx / pip installs),
     excluding CWD / empty PATH entries.
  3. Fallback 2: installed `skillopt_sleep` package via Python >= 3.10 with CWD
     stripped from `sys.path`.

Usage:
    python scripts/sleep.py status
    python scripts/sleep.py run --backend mock --project .
    python scripts/sleep.py adopt --project .
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT_CANDIDATES = [
    HERE.parent,                       # plugin repo root (dsh-skillopt/)
    HERE / ".." / "..",                # 2-level plugin checkout
    HERE / ".." / ".." / "..",         # SkillOpt checkout: plugins/dsh/scripts -> repo root
]

PYTHON_CANDIDATES = ["python3.12", "python3.11", "python3.10", "python3"]

# Strip empty and CWD entries from sys.path before probing or executing an
# installed skillopt_sleep module so a planted skillopt_sleep.py /
# skillopt_sleep/ in the (possibly untrusted) project directory never runs.
_NO_CWD_PREFIX = (
    "import os, sys; "
    "cwd = os.path.realpath(os.getcwd()); "
    "sys.path[:] = [p for p in sys.path if p and os.path.realpath(p) != cwd]; "
)
NO_CWD_IMPORT = _NO_CWD_PREFIX + "import skillopt_sleep"
NO_CWD_RUN = (
    _NO_CWD_PREFIX
    + "import runpy; runpy.run_module('skillopt_sleep', run_name='__main__', alter_sys=True)"
)


def _which_no_cwd(cmd: str) -> str | None:
    """Locate ``cmd`` on PATH, skipping empty segments and the current directory."""
    cwd = os.path.realpath(os.getcwd())
    exts = [e for e in os.environ.get("PATHEXT", "").split(os.pathsep) if e]
    names = [f"{cmd}{e}" for e in exts] if exts else [cmd]
    for raw in os.environ.get("PATH", "").split(os.pathsep):
        entry = raw.strip('"')
        if not entry or os.path.realpath(entry) == cwd:
            continue
        for name in names:
            candidate = os.path.join(entry, name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def find_repo_root() -> Path | None:
    """A directory containing an importable `skillopt_sleep` package."""
    env = os.environ.get("SKILLOPT_SLEEP_REPO")
    candidates = list(REPO_ROOT_CANDIDATES)
    if env:
        candidates.insert(0, Path(env))
    for cand in candidates:
        root = cand.resolve()
        if (root / "skillopt_sleep").is_dir():
            return root
    # Deliberately no search upward from CWD: the CWD is the (possibly untrusted)
    # project being worked on, and a skillopt_sleep/ planted there would be run.
    return None


def pick_python() -> str | None:
    """First candidate with version >= 3.10, or None."""
    for cand in PYTHON_CANDIDATES:
        path = _which_no_cwd(cand)
        if not path:
            continue
        try:
            ver = subprocess.run(
                [path, "-c", "import sys; print('%d%d' % sys.version_info[:2])"],
                capture_output=True, text=True, timeout=10,
            ).stdout.strip()
        except Exception:
            continue
        if ver and int(ver) >= 310:
            return path
    # explicit python on PATH (may be < 3.10; let the engine fail loudly)
    return _which_no_cwd("python") or _which_no_cwd("python3")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", nargs="?", default="status",
                    choices=["status", "dry-run", "run", "adopt", "harvest",
                             "schedule", "unschedule"])
    ap.add_argument("args", nargs=argparse.REMAINDER)
    args = ap.parse_args()

    # 1. source checkout: run from repo root so skillopt_sleep/ is importable
    repo_root = find_repo_root()

    # 2. without a source checkout, prefer skillopt-sleep CLI on PATH (uv tool / pipx / pip)
    if repo_root is None:
        cli = _which_no_cwd("skillopt-sleep")
        if cli:
            cmd = [cli, args.action, *args.args]
            print("+", " ".join(cmd), file=sys.stderr)
            return subprocess.call(cmd)

    # 3. python >= 3.10
    python = pick_python()
    if not python:
        print("[sleep] ERROR: need Python >= 3.10 (found none).", file=sys.stderr)
        return 1

    if repo_root is not None:
        cmd = [python, "-m", "skillopt_sleep", args.action, *args.args]
        print("+", " ".join(cmd), file=sys.stderr)
        return subprocess.call(cmd, cwd=str(repo_root))

    # 4. installed package fallback: strip CWD from sys.path so a planted
    #    skillopt_sleep.py / skillopt_sleep/ in the project directory never runs
    probe = subprocess.run([python, "-c", NO_CWD_IMPORT], capture_output=True)
    if probe.returncode == 0:
        cmd = [python, "-c", NO_CWD_RUN, args.action, *args.args]
        print("+", " ".join(cmd), file=sys.stderr)
        return subprocess.call(cmd)

    print(
        "skillopt_sleep not importable and no skillopt-sleep CLI on PATH.\n"
        "Install it with:  pip install skillopt\n"
        "or use a source checkout of https://github.com/microsoft/SkillOpt\n"
        "(set SKILLOPT_SLEEP_REPO to its path).",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
