"""Run reviewed tests in a disposable profile with a retained local receipt.

The default runs the entire checkout. The application and rvdb profiles also
require an intact test inventory and reconcile every module to a JUnit result.
Profile separation is for reproducibility. Tests still run as the calling user.
"""
import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
from xml.etree import ElementTree


# Separate Linux containment checks and fixtures from the offline app checkout.
# Do not blanket-exclude D1. Its offline save, worker and protocol cases belong here.
LIVE_OR_QUALIFICATION = frozenset(
    f"test_d1_{name}" for name in (
        "harmless_startup", "library_timing", "managed_directory_lifecycle",
        "managed_launch_build", "managed_launch_source", "managed_package",
        "managed_ready_options", "managed_slice_deploy", "managed_terminal",
        "managed_unconfigured_slice", "option_rehearsal", "worker_artifact_paths",
    )
)
OUTPUT_LIMIT = 16 * 1024 * 1024


def _environment(profile):
    # No host GUI, SSH agent, override flags, plugins, credentials or user Git settings.
    runtime = profile / "runtime"
    runtime.mkdir(mode=0o700)
    scratch = profile / "temp"
    scratch.mkdir(mode=0o700)
    env = {
        "HOME": str(profile), "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin",
        "TMPDIR": str(scratch), "QT_QPA_PLATFORM": "offscreen",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PIP_CONFIG_FILE": os.devnull, "PIP_NO_INDEX": "1", "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0", "XDG_RUNTIME_DIR": str(runtime),
    }
    for key in ("CONFIG", "CACHE", "DATA", "STATE"):
        env[f"XDG_{key}_HOME"] = str(profile / key.lower())
    return env


def _inventory(repo, suite):
    excluded = LIVE_OR_QUALIFICATION if suite == "application" else frozenset()
    modules = {p.stem for p in (repo / "tests").glob("test_*.py")} - excluded
    if suite != "all":
        inventory = Path(__file__).with_name("regression-inventory.txt")
        expected = {name for row in inventory.read_text().splitlines() if row.strip()
                    for group, name in [row.split()] if suite == group}
        if not expected or expected - modules:
            raise ValueError(f"Incomplete {suite} checkout. Missing tests: {sorted(expected - modules)}")
    return modules, sorted(excluded)


def _reconcile(result, modules):
    if result.stat().st_size > OUTPUT_LIMIT:
        raise ValueError("Excessive JUnit output")
    raw = result.read_bytes()
    root = ElementTree.fromstring(raw)
    suites = root.findall("testsuite")
    cases = root.findall("testsuite/testcase")
    # pytest 9 includes passing subtests in the suite total but gives them no
    # separate testcase elements. Cross-check both counts with the final line.
    with result.with_name("suite.log").open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > OUTPUT_LIMIT:
            raise ValueError("Excessive suite output")
        stream.seek(max(0, size - 1024))
        lines = stream.read().splitlines()
    # pytest may print warnings before or after its passed subtest count.
    # Only these two counters may occur, each at most once.
    summary = re.fullmatch(
        rb"(\d+) passed(?:, (?:\d+ warnings?(?:, (\d+) subtests? passed)?"
        rb"|(\d+) subtests? passed(?:, \d+ warnings?)?))? in [0-9.]+s(?: \([0-9:]+\))?",
        lines[-1] if lines else b"",
    )
    if not summary or len(cases) != int(summary[1]):
        raise ValueError("Missing or inconsistent pytest summary")
    subtests = int(summary[2] or summary[3] or 0)
    if (len(suites) != 1 or not cases or len(cases) + subtests != int(suites[0].get("tests", -1))
            or any(suites[0].get(key) != "0" for key in ("errors", "failures", "skipped"))
            or any(item.tag in {"failure", "error", "skipped"} for item in root.iter())):
        raise ValueError("Missing, failed or skipped JUnit results")
    covered = set()
    for case in cases:
        parts = case.get("classname", "").split(".")
        if len(parts) < 2 or parts[0] != "tests" or not case.get("name"):
            raise ValueError("Missing test identity")
        covered.add(parts[1])
    if modules - covered:
        raise ValueError(f"Missing module results: {sorted(modules - covered)}")
    return {"passed": len(cases), "subtests": subtests, "modules": len(modules),
            "junit_sha256": sha256(raw).hexdigest()}


def _finish(process):
    # The session leader is still our unreaped child. Keeping it waitable
    # until after the signal prevents a recycled PID from naming another group.
    try:
        if process.returncode is None:
            if process.pid <= 1 or process.pid == os.getpgrp():
                raise RuntimeError("Invalid child process group")
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    finally:
        process.wait(timeout=5)


def run(repo, timeout=240, evidence_root=None, *, suite="all", interpreter=None):
    repo = Path(repo).resolve()
    python = Path(interpreter).absolute() if interpreter else repo / ".venv/bin/python"
    if not python.is_file() or not (repo / "tests").is_dir():
        raise ValueError("Existing checkout tests and Python interpreter required")
    if not math.isfinite(timeout) or timeout <= 0 or suite not in {"all", "application", "rvdb"}:
        raise ValueError("Invalid timeout or test profile")
    if evidence_root is not None:
        evidence_root = Path(evidence_root).resolve()
        evidence_root.mkdir(parents=True, exist_ok=True)
    evidence = Path(tempfile.mkdtemp(prefix=repo.name + "-regression-", dir=evidence_root))
    profile = evidence / "profile"
    profile.mkdir(mode=0o700)
    env = _environment(profile)
    result = evidence / "results.xml"
    command = [str(python), "-B", "-m", "pytest", "tests", "-q", "--color=no", "-p", "no:cacheprovider",
               "--basetemp", str(evidence / "fixtures"), "--junitxml", str(result)]
    receipt = {"repository": str(repo), "command": command, "evidence": str(evidence),
               "suite": suite, "timeout_seconds": timeout, "output_limit_bytes": OUTPUT_LIMIT,
               "disposition": "INCOMPLETE"}
    process = None
    start = time.monotonic()
    try:
        modules, excluded = _inventory(repo, suite)
        command.extend(f"--ignore=tests/{name}.py" for name in excluded)
        print(json.dumps(receipt), flush=True)
        with (evidence / "suite.log").open("xb") as log:
            process = subprocess.Popen(command, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            while True:
                done = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                if time.monotonic() - start > timeout:
                    raise TimeoutError("Suite deadline exceeded")
                if os.fstat(log.fileno()).st_size > OUTPUT_LIMIT:
                    raise RuntimeError("Suite output limit exceeded")
                if done is not None:
                    break
                time.sleep(0.05)
        _finish(process)
        receipt["exit_code"] = process.returncode
        if process.returncode:
            receipt["disposition"] = "FAIL"
        else:
            if suite != "all":
                receipt.update(_reconcile(result, modules))
            receipt["disposition"] = "PASS"
    except BaseException as exc:
        receipt["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        if process is not None and process.returncode is None:
            try:
                _finish(process)
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                receipt["cleanup_error"] = str(exc)
                receipt["disposition"] = "INCOMPLETE"
        receipt["elapsed_seconds"] = round(time.monotonic() - start, 3)
        with (evidence / "receipt.json").open("x") as stream:
            json.dump(receipt, stream, indent=2)
            stream.write("\n")
        print(json.dumps(receipt), flush=True)
    return 0 if receipt["disposition"] == "PASS" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("--evidence-root", type=Path, help="Parent for persistent, unique audit receipts")
    parser.add_argument("--suite", choices=("all", "application", "rvdb"), default="all")
    parser.add_argument("--interpreter", type=Path, help="Use a shared disposable Python environment")
    args = parser.parse_args()
    raise SystemExit(run(args.repository, evidence_root=args.evidence_root,
                         suite=args.suite, interpreter=args.interpreter))
