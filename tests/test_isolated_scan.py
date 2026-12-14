"""Synthetic scanner tests with no actual token, network or Docker invocation."""
import hashlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("scan", Path(__file__).parents[1] / "tools/isolated_scan.py")
scan = importlib.util.module_from_spec(spec)
path = sys.path[:]
try:
    spec.loader.exec_module(scan)
finally:
    sys.path[:] = path


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in (".git", "src", "tools", "tests"):
        (tmp_path / name).mkdir()
    (tmp_path / "sonar-project.properties").write_text("sonar.host.url=https://example.invalid")
    (tmp_path / "coverage.xml").write_bytes(b"verified")
    sha = "a"*40
    event = tmp_path / "event.json"
    event.write_text('{"after":"' + sha + '"}')
    for key, value in dict(GITHUB_EVENT_PATH=str(event), RUNNER_TEMP=str(tmp_path), GITHUB_RUN_ID="8",
                           GITHUB_EVENT_NAME="push", GITHUB_RUN_ATTEMPT="1", SONAR_TOKEN="fake-input",
                           GH_TOKEN="no-forward", AUTH_PROJECT="theyur_spec-kit-ac", AUTH_ORG="theyur",
                           AUTH_REGION="", REPORT_SHA=hashlib.sha256(b"verified").hexdigest()).items():
        monkeypatch.setenv(key, value)
    calls = []
    monkeypatch.setattr(scan, "live", lambda *a: (sha, ("b"*40, "c"*40, "feature", sha)))
    monkeypatch.setattr(scan, "checkout", lambda *a: calls.append("checkout"))
    monkeypatch.setattr(scan, "objects", lambda *a: calls.append("objects"))

    def run(args, **kwargs):
        calls.append(args[1])
        if args[1] == "run":
            assert kwargs["env"] == {"PATH": os.environ["PATH"], "SONAR_TOKEN": "fake-input"}
            assert not any("fake-input" in arg or "example.invalid" in arg for arg in args)
            assert scan.IMAGE in args and "@sha256:" in scan.IMAGE
            assert "--read-only" in args and "--cap-drop=ALL" in args
            assert len([arg for arg in args if arg.endswith(",readonly")]) == 5
            assert "-Dsonar.qualitygate.wait=true" in args and "-Dsonar.scm.revision=" + sha in args
            assert not any("pullrequest" in arg for arg in args)
            assert "-Dsonar.scanner.skipJreProvisioning=true" in args
            assert "-Dsonar.working.directory=/tmp/analysis" in args
            assert "-Dsonar.scanner.metadataFilePath=/work/report-task.txt" in args
            assert "--tmpfs=/tmp:rw,nosuid,nodev" in args
            mount = next(a for a in args if a.endswith(",dst=/work"))
            scratch = Path(mount.split("src=")[1].split(",dst=")[0])
            (scratch / "report-task.txt").write_text(
                "projectKey=theyur_spec-kit-ac\nserverUrl=https://sonarcloud.io\nceTaskId=real-shaped-id\n")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(scan.subprocess, "run", run)
    return calls


def test_prepare_and_scan(isolated):
    scan.main("prepare")
    scan.main("scan")
    assert isolated == ["pull", "objects", "checkout", "objects", "checkout", "run", "objects", "checkout"]


@pytest.mark.parametrize("field", ["AUTH_REGION", "AUTH_PROJECT", "AUTH_ORG", "REPORT_SHA", "SONAR_TOKEN"])
def test_scan_stops_before_docker(isolated, field, monkeypatch):
    monkeypatch.setenv(field, "" if field == "SONAR_TOKEN" else "unexpected")
    with pytest.raises(ValueError):
        scan.main("scan")
    assert "run" not in isolated


def test_missing_sources(isolated):
    Path("src").rmdir()
    with pytest.raises(ValueError):
        scan.main("scan")
    assert "run" not in isolated


def test_wrong_task(tmp_path):
    task = tmp_path / "receipt"
    task.write_text("projectKey=other\nserverUrl=https://sonarcloud.io\nceTaskId=id\n")
    with pytest.raises(ValueError):
        scan.task_id(task, "theyur_spec-kit-ac")
