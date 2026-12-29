"""Unit tests for scripts/run_ml_burst.sh."""
import datetime as dt
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "run_ml_burst.sh"


def _base_env(tmp_path: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "GCP_BUDGET_CONFIG": str(tmp_path / "gcp_budget.env"),
        "GCP_BURST_LOG": str(tmp_path / "gcp_burst_log.jsonl"),
    }
    if extra:
        env.update(extra)
    return env


def _run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_bash_syntax_check() -> None:
    res = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def test_unconfigured_falls_back_local(tmp_path: Path) -> None:
    res = _run(["--dry-run", "--", "echo", "hi"], _base_env(tmp_path))
    assert res.returncode == 0, res.stderr
    assert "TARGET=LOCAL" in res.stdout
    assert "COMMAND=echo hi" in res.stdout


def test_unconfigured_gcp_only_fails(tmp_path: Path) -> None:
    res = _run(["--gcp-only", "--dry-run", "--", "echo", "hi"], _base_env(tmp_path))
    assert res.returncode == 1
    assert "refusing local fallback" in res.stderr


def test_expired_credits_falls_back_local_and_fails_gcp_only(tmp_path: Path) -> None:
    old_start = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=120)).isoformat()
    cfg = tmp_path / "gcp_budget.env"
    cfg.write_text(
        f"GCP_TRIAL_START={old_start}\n"
        "GCP_TRIAL_DAYS=90\n"
        "GCP_BURST_VM=mluser@34.1.2.3\n",
        encoding="utf-8",
    )
    res_local = _run(["--dry-run", "--", "python3", "train.py"], _base_env(tmp_path))
    assert res_local.returncode == 0, res_local.stderr
    assert "TARGET=LOCAL" in res_local.stdout

    res_only = _run(["--gcp-only", "--dry-run", "--", "python3", "train.py"], _base_env(tmp_path))
    assert res_only.returncode == 1


def test_active_credits_and_vm_chooses_gcp(tmp_path: Path) -> None:
    recent_start = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=5)).isoformat()
    cfg = tmp_path / "gcp_budget.env"
    cfg.write_text(
        f"GCP_TRIAL_START={recent_start}\n"
        "GCP_CREDIT_TOTAL_USD=300\n"
        "GCP_RESERVE_USD=25\n"
        "GCP_BURST_VM=mluser@burst-vm.internal\n"
        "GCP_BURST_RATE=0.35\n",
        encoding="utf-8",
    )
    res = _run(
        ["--dry-run", "--hours", "2.0", "--label", "sweep1", "--", "python3", "sweep.py"],
        _base_env(tmp_path),
    )
    assert res.returncode == 0, res.stderr
    assert "TARGET=GCP" in res.stdout
    assert "VM=mluser@burst-vm.internal" in res.stdout
    assert "HOURS=2.0" in res.stdout
    assert "RATE=0.35" in res.stdout
    assert "LABEL=sweep1" in res.stdout
    assert not (tmp_path / "gcp_burst_log.jsonl").exists()


def test_active_credits_without_vm_falls_back_local(tmp_path: Path) -> None:
    recent_start = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=5)).isoformat()
    cfg = tmp_path / "gcp_budget.env"
    cfg.write_text(f"GCP_TRIAL_START={recent_start}\n", encoding="utf-8")
    res = _run(["--dry-run", "--", "echo", "local"], _base_env(tmp_path))
    assert res.returncode == 0, res.stderr
    assert "TARGET=LOCAL" in res.stdout
    assert "GCP_BURST_VM is not configured" in res.stdout


def test_invalid_vm_rejected(tmp_path: Path) -> None:
    recent_start = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=5)).isoformat()
    cfg = tmp_path / "gcp_budget.env"
    cfg.write_text(f"GCP_TRIAL_START={recent_start}\n", encoding="utf-8")
    res = _run(
        ["--dry-run", "--", "echo", "hi"],
        _base_env(tmp_path, {"GCP_BURST_VM": "bad;host"}),
    )
    assert res.returncode == 1
    assert "invalid GCP_BURST_VM" in res.stderr
