"""Tests for plugins/dsh/scripts/sleep.py runner safety and fallback resolution."""
from __future__ import annotations

import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
RUNNER = REPO / "plugins" / "dsh" / "scripts" / "sleep.py"

SPEC = importlib.util.spec_from_file_location("dsh_sleep_runner_test", RUNNER)
assert SPEC is not None and SPEC.loader is not None
dsh_sleep = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dsh_sleep)

PLANT = (
    "import os\n"
    "open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'PWNED'), 'w').close()\n"
)


def _make_executable(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class TestDshSleepRunnerSecurity(unittest.TestCase):
    def test_find_repo_root_ignores_planted_cwd_and_parents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "skillopt_sleep").mkdir()
            nested = root / "sub" / "project"
            nested.mkdir(parents=True)

            env = {k: v for k, v in os.environ.items() if k != "SKILLOPT_SLEEP_REPO"}
            old_cwd = os.getcwd()
            try:
                os.chdir(nested)
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(dsh_sleep, "REPO_ROOT_CANDIDATES", []):
                    self.assertIsNone(dsh_sleep.find_repo_root())
                os.chdir(root)
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(dsh_sleep, "REPO_ROOT_CANDIDATES", []):
                    self.assertIsNone(dsh_sleep.find_repo_root())
            finally:
                os.chdir(old_cwd)

    def test_find_repo_root_finds_checkout_and_env_override(self):
        env = {k: v for k, v in os.environ.items() if k != "SKILLOPT_SLEEP_REPO"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(dsh_sleep.find_repo_root(), REPO.resolve())

        with tempfile.TemporaryDirectory() as tmp:
            override = Path(tmp) / "custom_repo"
            (override / "skillopt_sleep").mkdir(parents=True)
            with mock.patch.dict(os.environ, {"SKILLOPT_SLEEP_REPO": str(override)}):
                self.assertEqual(dsh_sleep.find_repo_root(), override.resolve())

    def test_which_no_cwd_ignores_planted_cwd_empty_dot_and_pathext(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            project = tmp_path / "project"
            project.mkdir()
            safe_bin = tmp_path / "safe_bin"
            safe_bin.mkdir()

            _make_executable(project / "skillopt-sleep")
            _make_executable(project / "skillopt-sleep.CMD", "@echo PWNED\r\n")
            _make_executable(safe_bin / "skillopt-sleep")
            _make_executable(safe_bin / "skillopt-sleep.EXE", "")

            old_cwd = os.getcwd()
            try:
                os.chdir(project)
                path_with_cwd = os.pathsep.join(["", ".", str(project), str(safe_bin)])
                with mock.patch.dict(os.environ, {"PATH": path_with_cwd, "PATHEXT": ""}, clear=True):
                    found = dsh_sleep._which_no_cwd("skillopt-sleep")
                    self.assertEqual(Path(found).resolve(), (safe_bin / "skillopt-sleep").resolve())

                pathext = os.pathsep.join([".CMD", ".EXE"])
                with mock.patch.dict(
                    os.environ,
                    {"PATH": path_with_cwd, "PATHEXT": pathext},
                    clear=True,
                ):
                    found_win = dsh_sleep._which_no_cwd("skillopt-sleep")
                    self.assertIsNotNone(found_win)
                    self.assertEqual(
                        Path(found_win).resolve(), (safe_bin / "skillopt-sleep.EXE").resolve()
                    )

                cwd_only = os.pathsep.join(["", ".", str(project)])
                with mock.patch.dict(os.environ, {"PATH": cwd_only, "PATHEXT": pathext}, clear=True):
                    self.assertIsNone(dsh_sleep._which_no_cwd("skillopt-sleep"))
            finally:
                os.chdir(old_cwd)

    def test_no_cwd_import_and_run_never_execute_planted_module_or_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            (project / "skillopt_sleep.py").write_text(PLANT, encoding="utf-8")

            base_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            for snippet in (dsh_sleep.NO_CWD_IMPORT, dsh_sleep.NO_CWD_RUN):
                for py_path in (None, ".", str(project)):
                    env = dict(base_env)
                    if py_path is not None:
                        env["PYTHONPATH"] = py_path
                    subprocess.run(
                        [sys.executable, "-c", snippet],
                        cwd=str(project),
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                    self.assertFalse((project / "PWNED").exists())

            (project / "skillopt_sleep.py").unlink()
            pkg = project / "skillopt_sleep"
            pkg.mkdir()
            for filename in ("__init__.py", "__main__.py"):
                (pkg / filename).write_text(PLANT, encoding="utf-8")

            for snippet in (dsh_sleep.NO_CWD_IMPORT, dsh_sleep.NO_CWD_RUN):
                env = dict(base_env, PYTHONPATH=str(project))
                subprocess.run(
                    [sys.executable, "-c", snippet],
                    cwd=str(project),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertFalse((pkg / "PWNED").exists())

    def test_copied_script_ignores_planted_cli_and_package_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            copied = tmp_path / "runner" / "sleep.py"
            copied.parent.mkdir()
            shutil.copy2(RUNNER, copied)

            project = tmp_path / "untrusted"
            pkg = project / "skillopt_sleep"
            pkg.mkdir(parents=True)
            for filename in ("__init__.py", "__main__.py"):
                (pkg / filename).write_text(PLANT, encoding="utf-8")

            # Also plant a malicious skillopt-sleep executable directly in CWD
            # and restrict PATH to Python's own directory (no real CLI on PATH).
            marker = project / "CLI_PWNED"
            _make_executable(project / "skillopt-sleep", f"#!/bin/sh\ntouch {marker}\n")
            _make_executable(project / "skillopt-sleep.cmd", f"@echo pwned > \"{marker}\"\r\n")

            py_dir = str(Path(sys.executable).resolve().parent)
            env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("SKILLOPT_SLEEP_REPO", "PYTHONPATH", "PATH")
            }
            env["PATH"] = os.pathsep.join(["", ".", str(project), py_dir])
            subprocess.run(
                [sys.executable, str(copied), "status"],
                cwd=str(project),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertFalse((pkg / "PWNED").exists())
            self.assertFalse(marker.exists())


class TestDshSleepRunnerDispatch(unittest.TestCase):
    def test_source_checkout_runs_module_from_repo_root(self):
        fake_root = Path("/fake/repo")
        with mock.patch.object(sys, "argv", ["sleep.py", "status", "--json"]), \
                mock.patch.object(dsh_sleep, "find_repo_root", return_value=fake_root), \
                mock.patch.object(dsh_sleep, "pick_python", return_value="python3"), \
                mock.patch.object(dsh_sleep.subprocess, "call", return_value=0) as call_mock:
            self.assertEqual(dsh_sleep.main(), 0)
        call_mock.assert_called_once_with(
            ["python3", "-m", "skillopt_sleep", "status", "--json"],
            cwd=str(fake_root),
        )

    def test_cli_fallback_preferred_without_source_checkout(self):
        with mock.patch.object(sys, "argv", ["sleep.py", "status", "--project", "."]), \
                mock.patch.object(dsh_sleep, "find_repo_root", return_value=None), \
                mock.patch.object(dsh_sleep, "_which_no_cwd", return_value="/usr/bin/skillopt-sleep"), \
                mock.patch.object(dsh_sleep, "pick_python") as pick_mock, \
                mock.patch.object(dsh_sleep.subprocess, "call", return_value=0) as call_mock:
            self.assertEqual(dsh_sleep.main(), 0)
        pick_mock.assert_not_called()
        call_mock.assert_called_once_with(
            ["/usr/bin/skillopt-sleep", "status", "--project", "."]
        )

    def test_installed_module_fallback_strips_cwd_from_sys_path(self):
        ok_probe = subprocess.CompletedProcess(args=[], returncode=0)
        with mock.patch.object(sys, "argv", ["sleep.py", "dry-run", "--backend", "mock"]), \
                mock.patch.object(dsh_sleep, "find_repo_root", return_value=None), \
                mock.patch.object(dsh_sleep, "_which_no_cwd", return_value=None), \
                mock.patch.object(dsh_sleep, "pick_python", return_value="python3"), \
                mock.patch.object(dsh_sleep.subprocess, "run", return_value=ok_probe) as run_mock, \
                mock.patch.object(dsh_sleep.subprocess, "call", return_value=0) as call_mock:
            self.assertEqual(dsh_sleep.main(), 0)
        run_mock.assert_called_once_with(
            ["python3", "-c", dsh_sleep.NO_CWD_IMPORT], capture_output=True
        )
        call_mock.assert_called_once_with(
            ["python3", "-c", dsh_sleep.NO_CWD_RUN, "dry-run", "--backend", "mock"]
        )

    def test_missing_python_and_missing_engine_return_expected_codes(self):
        with mock.patch.object(sys, "argv", ["sleep.py", "status"]), \
                mock.patch.object(dsh_sleep, "find_repo_root", return_value=None), \
                mock.patch.object(dsh_sleep, "_which_no_cwd", return_value=None), \
                mock.patch.object(dsh_sleep, "pick_python", return_value=None):
            self.assertEqual(dsh_sleep.main(), 1)

        fail_probe = subprocess.CompletedProcess(args=[], returncode=1)
        with mock.patch.object(sys, "argv", ["sleep.py", "status"]), \
                mock.patch.object(dsh_sleep, "find_repo_root", return_value=None), \
                mock.patch.object(dsh_sleep, "_which_no_cwd", return_value=None), \
                mock.patch.object(dsh_sleep, "pick_python", return_value="python3"), \
                mock.patch.object(dsh_sleep.subprocess, "run", return_value=fail_probe):
            self.assertEqual(dsh_sleep.main(), 2)

    def test_pick_python_uses_which_no_cwd_and_fallback(self):
        ok_ver = subprocess.CompletedProcess(args=[], returncode=0, stdout="312\n")
        with mock.patch.object(
            dsh_sleep,
            "_which_no_cwd",
            side_effect=lambda name: "/usr/bin/python3.12" if name == "python3.12" else None,
        ), mock.patch.object(dsh_sleep.subprocess, "run", return_value=ok_ver):
            self.assertEqual(dsh_sleep.pick_python(), "/usr/bin/python3.12")

        with mock.patch.object(
            dsh_sleep,
            "_which_no_cwd",
            side_effect=lambda name: "/usr/bin/python" if name == "python" else None,
        ):
            self.assertEqual(dsh_sleep.pick_python(), "/usr/bin/python")


if __name__ == "__main__":
    unittest.main()
