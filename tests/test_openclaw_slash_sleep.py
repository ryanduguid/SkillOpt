"""Exercise the OpenClaw command with isolated state and no installed scheduler."""

import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from plugins.openclaw import slash_sleep as cli


@pytest.fixture
def state(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    monkeypatch.setattr(cli, "STATE_DIR", state_dir)
    monkeypatch.setattr(cli, "_resolve_state_dir", lambda: state_dir)
    return state_dir


def write_state(state, *nights):
    (state / "state.json").write_text(json.dumps({"history": nights}), encoding="utf-8")


def test_state_resolution_prefers_state_over_staging(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    parent = tmp_path / "parent"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    home = tmp_path / ".skillopt-sleep"
    alternatives = {
        "/home/ethanclaw/.openclaw/workspace/.skillopt-sleep": workspace,
        "/home/ethanclaw/.openclaw/.skillopt-sleep": parent,
    }
    monkeypatch.setattr(cli, "Path", lambda name: alternatives.get(name, Path(name)))
    assert cli._resolve_state_dir() == home
    (workspace / "staging").mkdir(parents=True)
    assert cli._resolve_state_dir() == workspace
    parent.mkdir()
    write_state(parent)
    assert cli._resolve_state_dir() == parent


def test_status_reports_staging_and_the_last_night(state, capsys):
    (state / "staging" / "night-2").mkdir(parents=True)
    assert cli.status() == 0
    assert "no state.json" in capsys.readouterr().out
    write_state(state)
    assert cli.status() == 0
    assert "total nights: 0" in capsys.readouterr().out
    write_state(state, {"night": 1, "accepted": False},
                {"night": 2, "accepted": True, "baseline": 0.5, "candidate": 0.75})
    assert cli.status() == 0
    out = capsys.readouterr().out
    assert "staging entries: 1" in out
    assert "accepted: 1" in out and "rejected: 1" in out
    assert "last night: 2" in out and "candidate: 0.750" in out


def test_runs_existing_categories_and_propagates_the_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "SKILL_DIR", tmp_path)
    monkeypatch.setattr(cli, "TESTS_DIR", tmp_path)
    child = Mock(side_effect=[SimpleNamespace(returncode=0), SimpleNamespace(returncode=7),
                              SimpleNamespace(returncode=0)])
    monkeypatch.setattr(cli, "subprocess", SimpleNamespace(run=child))
    assert cli.run_category("missing") == 1
    child.assert_not_called()
    for category in ("research-cron", "devops", "wiki"):
        (tmp_path / f"{category}-tasks.json").write_text("[]", encoding="utf-8")
    assert cli.run_all(dry_run=True) == 7
    assert [call.args[0] for call in child.call_args_list] == [
        [sys.executable, str(tmp_path / "run_sleep.py"), "--dry-run", "--tasks",
         str(tmp_path / f"{category}-tasks.json")]
        for category in ("research-cron", "devops", "wiki")
    ]


def test_adoption_requires_a_proposal_and_backs_up_the_live_skill(state):
    assert cli.adopt() == 1
    write_state(state)
    assert cli.adopt() == 1
    staging = state / "staging"
    rejected = {"night": 1, "accepted": False}
    write_state(state, rejected)
    assert cli.adopt() == 1
    assert cli.adopt("2") == 1
    write_state(state, rejected, {"night": 2, "accepted": True, "staging": str(staging),
                                "baseline": 0.5, "candidate": 0.75})
    assert cli.adopt() == 1
    staging.mkdir()
    assert cli.adopt("2") == 1
    proposed = staging / "proposed.md"
    (staging / "manifest.json").write_text(json.dumps({"proposed_skill": str(proposed)}), encoding="utf-8")
    assert cli.adopt() == 1
    proposed.write_text("New skill", encoding="utf-8")
    live = state / "live_skill.md"
    live.write_text("Old skill", encoding="utf-8")
    assert cli.adopt() == 0
    assert live.read_text(encoding="utf-8") == "New skill"
    assert (state / "live_skill.md.bak-2").read_text(encoding="utf-8") == "Old skill"


def test_rejection_discards_only_the_selected_staging(state, monkeypatch):
    delete = Mock()
    monkeypatch.setattr(cli, "shutil", SimpleNamespace(rmtree=delete))
    assert cli.reject() == 1
    write_state(state, {"night": 1})
    assert cli.reject() == 1
    staging = state / "staging"
    staging.mkdir()
    write_state(state, {"night": 1}, {"night": 2, "staging": str(staging)},
                {"night": 3, "staging": str(state / "absent")})
    assert cli.reject("2") == 0
    delete.assert_called_once_with(str(staging))
    assert cli.reject() == 0
    delete.assert_called_once()
    saved = json.loads((state / "state.json").read_text(encoding="utf-8"))
    assert saved["history"] == [{"night": 1}]


@pytest.mark.parametrize(("model", "amount"), [
    ("fixture-pro", "0.020"), ("fixture-flash", "0.006"), ("fixture", "0.023"),
])
def test_cost_uses_the_configured_model_and_task_count(tmp_path, monkeypatch, capsys, model, amount):
    monkeypatch.setattr(cli, "SKILL_DIR", tmp_path)
    assert cli.cost() == 0
    assert "12" in capsys.readouterr().out
    (tmp_path / "config.json").write_text(json.dumps({"model": model, "max_tasks_per_night": 12}), encoding="utf-8")
    assert cli.cost() == 0
    assert f"cost/night: ${amount}" in capsys.readouterr().out


def test_schedule_and_unschedule_use_the_shared_scheduler(monkeypatch):
    monkeypatch.setitem(sys.modules, "skillopt_sleep.scheduler", None)
    assert cli.schedule_cmd(2, 4) == 1
    assert cli.unschedule_cmd(False) == 1
    scheduler = SimpleNamespace(schedule=Mock(return_value=(True, "Added")),
                                unschedule=Mock(return_value=(False, "Missing")))
    monkeypatch.setitem(sys.modules, "skillopt_sleep.scheduler", scheduler)
    assert cli.schedule_cmd(2, 4) == 0
    assert cli.unschedule_cmd(True) == 1
    scheduler.schedule.assert_called_once_with(str(cli.SKILL_DIR), hour=2, minute=4)
    scheduler.unschedule.assert_called_once_with(str(cli.SKILL_DIR), all_projects=True)


@pytest.mark.parametrize(("argv", "function", "args", "kwargs"), [
    (["status"], "status", (), {}),
    (["run", "wiki", "--dry-run"], "run_category", ("wiki",), {"dry_run": True}),
    (["run"], "run_all", (), {"dry_run": False}),
    (["dry-run"], "run_all", (), {"dry_run": True}),
    (["adopt", "7"], "adopt", ("7",), {}),
    (["reject"], "reject", (None,), {}),
    (["cost"], "cost", (), {}),
    (["schedule", "--hour", "1"], "schedule_cmd", (1, 17), {}),
    (["unschedule", "--all"], "unschedule_cmd", (True,), {}),
])
def test_cli_routes_subcommands(monkeypatch, argv, function, args, kwargs):
    run = Mock(return_value=7)
    monkeypatch.setattr(cli, function, run)
    monkeypatch.setattr(sys, "argv", ["/sleep", *argv])
    assert cli.main() == 7
    run.assert_called_once_with(*args, **kwargs)


def test_entry_point_can_display_help(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["/sleep", "--help"])
    with pytest.raises(SystemExit) as result:
        runpy.run_path(cli.__file__, run_name="__main__")
    assert result.value.code == 0
