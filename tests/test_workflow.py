"""The workflow restarts itself after each run (backup for GitHub's unreliable schedule)."""
import json, os, yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_wf():
    with open(os.path.join(ROOT, ".github", "workflows", "collect.yml")) as f:
        return yaml.safe_load(f)


def test_next_job_restarts_after_run():
    wf = load_wf()
    nxt = wf["jobs"]["next"]
    assert nxt["needs"] == "run"
    assert "always()" in nxt["if"]
    assert nxt["permissions"]["actions"] == "write"
    script = nxt["steps"][-1]["run"]
    assert "actions/workflows/collect.yml/dispatches" in script
    # one run at a time, never cancel a running one, so restarts can't pile up
    assert wf["concurrency"]["cancel-in-progress"] is False
    # the wait must finish well inside the job timeout
    assert nxt["timeout-minutes"] >= 55 + 10


def test_config_self_restart():
    cfg = json.load(open(os.path.join(ROOT, "config.json")))
    sr = cfg["self_restart"]
    assert isinstance(sr["on"], bool)
    assert 5 <= sr["wait_minutes"] <= 55
