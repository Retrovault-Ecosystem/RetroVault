"""Exercise the audit runner only against tiny disposable synthetic suites."""
import json
from pathlib import Path
import sys

import pytest

from scripts import audit_regression


def checkout(tmp_path, monkeypatch, source):
    repo=tmp_path/'checkout';(repo/'.venv/bin').mkdir(parents=True)
    (repo/'.venv/bin/python').symlink_to(sys.executable)
    (repo/'tests').mkdir();(repo/'tests/test_fixture.py').write_text(source)
    evidence=tmp_path/'evidence'
    def temporary(**kwargs):
        evidence.mkdir();return str(evidence)
    monkeypatch.setattr(audit_regression.tempfile,'mkdtemp',temporary)
    return repo,evidence


def test_runner_uses_disposable_profile_and_records_success(tmp_path,monkeypatch):
    monkeypatch.setenv('WAYLAND_DISPLAY','synthetic-host-display')
    for name in ("SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS", "GITHUB_TOKEN",
                 "PYTEST_ADDOPTS", "QT_PLUGIN_PATH", "LD_PRELOAD"):
        monkeypatch.setenv(name, "host-only")
    repo,evidence=checkout(tmp_path,monkeypatch,"""
import os
from pathlib import Path
def test_profile():
    assert "host-only" not in os.environ.values()
    assert Path(os.environ['TMPDIR']).parent == Path.home()
    assert 'WAYLAND_DISPLAY' not in os.environ
    assert 'DISPLAY' not in os.environ
    assert os.environ['QT_QPA_PLATFORM']=='offscreen'
    assert Path.home().name=='profile'
    assert Path(os.environ['XDG_RUNTIME_DIR']).stat().st_mode & 0o777 == 0o700
""")
    assert audit_regression.run(repo)==0
    receipt=json.loads((evidence/'receipt.json').read_text())
    assert receipt['disposition']=='PASS' and receipt['exit_code']==0
    assert '1 passed' in (evidence/'suite.log').read_text()
    assert os_environment_unchanged()=='synthetic-host-display'


def os_environment_unchanged():
    import os
    return os.environ['WAYLAND_DISPLAY']


def test_runner_preserves_failed_suite(tmp_path,monkeypatch):
    repo,evidence=checkout(tmp_path,monkeypatch,'def test_failure():\n    assert False\n')
    assert audit_regression.run(repo)==1
    assert json.loads((evidence/'receipt.json').read_text())['disposition']=='FAIL'
    assert '1 failed' in (evidence/'suite.log').read_text()


def test_runner_timeout_cannot_pass(tmp_path,monkeypatch):
    repo,evidence=checkout(tmp_path,monkeypatch,'import time\ndef test_wait():\n    time.sleep(60)\n')
    with pytest.raises(TimeoutError):audit_regression.run(repo,timeout=.2)
    receipt=json.loads((evidence/'receipt.json').read_text())
    assert receipt['disposition']=='INCOMPLETE'
    assert 'TimeoutError' in receipt['error']


def test_application_inventory_blocks_incomplete_checkout(tmp_path, monkeypatch):
    repo, evidence = checkout(tmp_path, monkeypatch, 'raise AssertionError("must not collect")')
    with pytest.raises(ValueError, match="Missing tests"):
        audit_regression.run(repo, suite="application")
    assert not (evidence / "suite.log").exists()
    assert json.loads((evidence / "receipt.json").read_text())["disposition"] == "INCOMPLETE"


@pytest.mark.parametrize("case", ["missing", "skip", "incomplete", "good", "subtests", "wrong_summary"])
def test_zero_exit_requires_complete_results(tmp_path, case):
    record = tmp_path / "result.xml"
    skipped = "<skipped/>" if case == "skip" else ""
    count = 2 if case in {"incomplete", "subtests"} else 1
    summary = "1 passed, 1 subtest passed" if case == "subtests" else "1 passed"
    if case == "wrong_summary":
        summary = "2 passed"
    (tmp_path / "suite.log").write_text(summary + " in 65.40s (0:01:05)\n")
    record.write_text(
        f'<testsuites><testsuite tests="{count}" failures="0" errors="0" skipped="0">'
        f'<testcase classname="tests.test_one.Case" name="test_x">{skipped}</testcase>'
        '</testsuite></testsuites>'
    )
    modules = {"test_one", "test_two"} if case == "missing" else {"test_one"}
    if case in {"good", "subtests"}:
        totals = audit_regression._reconcile(record, modules)
        assert totals["passed"] == 1 and totals["subtests"] == int(case == "subtests")
    else:
        with pytest.raises(ValueError):
            audit_regression._reconcile(record, modules)


@pytest.mark.parametrize('suffix,valid', [
    ('1 warning, 1 subtest passed', True),
    ('1 subtest passed, 43 warnings', True),
    ('43 warnings, 2 subtests passed', False),
    ('43 warnings, 1 skipped', False),
    ('1 warning, 1 subtest passed, 1 warning', False),
    ('1 subtest passed, 1 subtest passed', False),
    ('1 subtest passed, 1 failed', False),
])
def test_mixed_warning_and_subtest_counts(tmp_path, suffix, valid):
    record = tmp_path / 'result.xml'
    (tmp_path / 'suite.log').write_text(f'1 passed, {suffix} in 217.07s (0:03:37)\n')
    record.write_text(
        '<testsuites><testsuite tests="2" failures="0" errors="0" skipped="0">'
        '<testcase classname="tests.test_one.Case" name="test_x"/>'
        '</testsuite></testsuites>'
    )
    if valid:
        totals = audit_regression._reconcile(record, {'test_one'})
        assert (totals['passed'], totals['subtests']) == (1, 1)
    else:
        with pytest.raises(ValueError):
            audit_regression._reconcile(record, {'test_one'})


def test_workflow_and_local_runtime_locks_agree():
    import re
    from scripts import linux_release

    root = Path(__file__).resolve().parents[1]
    expected = {line.lower() for name in ("requirements.txt", "requirements-dev.txt")
                for line in (root / name).read_text().splitlines()
                if line and not line.startswith(("#", "-r"))}
    entries = (root / "requirements-ci.lock").read_text().splitlines()
    assert len(entries) == len(expected)
    assert {item.split()[0] for item in entries} == expected
    assert all(re.fullmatch(r"\S+ --hash=sha256:[0-9a-f]{64}", item) for item in entries)
    assert set(linux_release.wheel_lock(include_installer=False).decode().splitlines()) <= set(entries)
