"""Coverage handoff tests. No network or Sonar credentials."""
import hashlib
import importlib.util
import io
import sys
import zipfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("coverage_check", Path(__file__).parents[1] / "tools/verify_coverage.py")
check = importlib.util.module_from_spec(spec)
path = sys.path[:]
try:
    spec.loader.exec_module(check)
finally:
    sys.path[:] = path

XML = b"""<?xml version="1.0" ?>
<coverage><sources><source>src</source><source>tools</source></sources>
<packages><package><classes><class filename="example.py"><lines><line number="1" hits="1"/>
</lines></class></classes></package></packages></coverage>"""
FILES = {"src/example.py": 2}


def test_normalize():
    result = check.normalize(XML, FILES)
    assert b'filename="src/example.py"' in result and b'hits="1"' in result
    with pytest.raises(ValueError):
        check.normalize(XML, {**FILES, "tools/example.py": 1})


@pytest.mark.parametrize("path", [b"../example.py", b"..\\example.py", b"file:///example.py",
                                  b"/example.py", b"C:\\example.py", b"missing.py", b".git/config"])
def test_wrong_path(path):
    with pytest.raises(ValueError):
        check.normalize(XML.replace(b"example.py", path), FILES)


@pytest.mark.parametrize("data", [b'<!DOCTYPE x [<!ENTITY x "bad">]>' + XML, XML.replace(b"src", b".."),
                                  XML.replace(b'number="1"', b'number="3"'), XML.replace(b'hits="1"', b'hits="9"'),
                                  XML.replace(b"</lines>", b'<line number="1" hits="0"/></lines>'),
                                  XML.replace(b"coverage", b"\0coverage"), b""])
def test_wrong_xml(data):
    with pytest.raises(ValueError):
        check.normalize(data, FILES)


def archive(*names):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as out:
        for name in names:
            out.writestr(name, XML)
    blob = data.getvalue()
    return blob, hashlib.sha256(blob).hexdigest()


def test_zip(monkeypatch):
    blob, digest = archive("coverage.xml")
    assert check.unpack(blob, digest) == XML
    for args in [(blob, "0"*64), archive("../coverage.xml"), archive("coverage.xml", "extra")]:
        with pytest.raises(ValueError):
            check.unpack(*args)
    monkeypatch.setattr(check, "LIMIT", 10)
    with pytest.raises(ValueError):
        check.unpack(blob, digest)
    with pytest.raises(ValueError):
        check.normalize(XML, FILES)


@pytest.mark.parametrize("change", ["ok", "id", "attempt", "name", "run_id", "head_sha", "digest",
                                    "expired", "duplicate", "cancelled", "overlap", "late", "missing", "no_receipt"])
def test_producer(change):
    args = dict(run=42, attempt=2, head="a"*40, producer="coverage", artifact_id=33, digest="b"*64)
    origin = dict(id=42, repository_id=check.RID, head_repository_id=check.RID, head_sha=args["head"])
    artifact = dict(name="coverage-2", id=33, digest="sha256:" + args["digest"], expired=False,
                    workflow_run=origin, size_in_bytes=321, created_at="2026-12-12T12:00:02Z")
    producer = dict(id=77, name="coverage", started_at="2026-12-12T12:00:00Z", completed_at="2026-12-12T12:00:03Z",
                    status="completed", conclusion="success", head_sha=args["head"], run_id=42, run_attempt=2)
    producer["steps"] = [dict(name="Uploaded 33 " + args["digest"], conclusion="success")]
    jobs = [producer]
    artifacts = [artifact]

    def validate():
        return check.provenance(dict(total_count=len(artifacts), artifacts=artifacts),
                                dict(total_count=len(jobs), jobs=jobs), **args)

    if change == "ok":
        assert validate() == 77
        return
    if change == "no_receipt":
        producer["steps"].clear()
    elif change == "duplicate":
        artifacts.append(artifact)
    elif change == "missing":
        jobs.clear()
    elif change == "attempt":
        producer["run_attempt"] = 1
    elif change == "overlap":
        jobs.append(dict(producer, id=78, name="other"))
    elif change == "late":
        artifact["created_at"] = "2026-12-12T12:00:04Z"
    elif change == "cancelled":
        producer["conclusion"] = "cancelled"
    elif change in producer and change != "id":
        producer[change] = "wrong"
    else:
        artifact[change] = True
    with pytest.raises(ValueError):
        validate()

@pytest.mark.parametrize("pr", [False, True])
def test_scan_settings(pr):
    proof = ("a"*40, "b"*40, "feature", "c"*40)
    event = ({"number": 9, "pull_request": {"base": {"sha": proof[0]}}} if pr else {"after": proof[3]})
    settings = check.scan_settings(event, proof[1 if pr else 3], proof)
    assert settings["sonar.qualitygate.wait"] == "true"
    assert settings["sonar.sources"] == "src,tools"
    assert settings.get("sonar.pullrequest.key") == ("9" if pr else None)
    with pytest.raises(ValueError):
        check.scan_settings(event, proof[3 if pr else 1], proof)


def test_report_round_trip(tmp_path, monkeypatch):
    event = tmp_path / "event.json"
    head = "a"*40
    event.write_text('{"after":"' + head + '"}')
    source = tmp_path / "src"
    source.mkdir()
    (source / "example.py").write_text("pass")
    monkeypatch.chdir(tmp_path)
    for key, value in dict(GITHUB_EVENT_PATH=str(event), GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="2",
                           GITHUB_OUTPUT=str(tmp_path / "outputs"), ARTIFACT_ID="33").items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(check, "live", lambda *args: (head, ("b"*40, "c"*40, "feature", head)))
    monkeypatch.setattr(check, "checkout", lambda *args: None)
    monkeypatch.setattr(check, "git", lambda *args: b"src/example.py" if args[1] == "ls-files" else b"tree")
    payload = XML
    for stage in ("coverage", "verify"):
        folder = tmp_path / stage
        folder.mkdir()
        monkeypatch.setenv("RUNNER_TEMP", str(folder))
        monkeypatch.setenv("PRODUCER", stage)
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, "w") as out:
            out.writestr("coverage.xml", payload)
        digest = hashlib.sha256(blob.getvalue()).hexdigest()
        monkeypatch.setenv("ARTIFACT_DIGEST", digest)
        origin = dict(id=42, repository_id=check.RID, head_repository_id=check.RID, head_sha=head)
        artifact = dict(name=stage + "-2", id=33, digest="sha256:" + digest, expired=False,
                        workflow_run=origin, size_in_bytes=len(blob.getvalue()), created_at="2026-12-12T12:00:02Z")
        job = dict(id=77, name=stage, started_at="2026-12-12T12:00:00Z", completed_at="2026-12-12T12:00:03Z",
                   status="completed", conclusion="success", head_sha=head, run_id=42, run_attempt=2)
        job["steps"] = [dict(name="Uploaded 33 " + digest, conclusion="success")]
        monkeypatch.setattr(check, "api", lambda url: dict(total_count=1, artifacts=[artifact])
                            if "artifacts" in url else dict(total_count=2, jobs=[job, dict(started_at=None, status="queued")]))
        monkeypatch.setattr(check, "download", lambda i: blob.getvalue())
        if stage == "verify":
            monkeypatch.setenv("REPORT_SHA", "0"*64)
            with pytest.raises(ValueError, match="verifier output"):
                check.main()
            assert not (folder / "coverage.xml").exists()
            monkeypatch.setenv("REPORT_SHA", hashlib.sha256(payload).hexdigest())
        check.main()
        payload = (folder / "coverage.xml").read_bytes()
        assert payload == check.normalize(XML, FILES)


BASE, HEAD, MERGE = "a" * 40, "b" * 40, "c" * 40
PROOF = (BASE, HEAD, "codex/repair", MERGE)


def test_repair_artifacts_follow_controller_but_scan_follows_pr():
    event = {"inputs": {"reason": "repair", "controller": BASE, "number": "4"}}
    assert check.artifact_revision(check.RECOVERY, event, HEAD, PROOF) == BASE
    settings = check.scan_settings(check.analysis_event(event, PROOF), HEAD, PROOF)
    assert settings["sonar.scm.revision"] == HEAD
    assert settings["sonar.pullrequest.key"] == "4"


@pytest.mark.parametrize("controller,target", [(HEAD, HEAD), (BASE, MERGE)])
def test_reject_wrong_repair_revision(controller, target):
    event = {"inputs": {"reason": "repair", "controller": controller}}
    with pytest.raises(ValueError, match="repair controller or checkout mismatch"):
        check.artifact_revision(check.RECOVERY, event, target, PROOF)


@pytest.mark.parametrize("reason", ["failure", "cancelled", "unusable", "suppressed"])
def test_master_recovery_uses_merged_revision(reason):
    event = {"inputs": {"reason": reason, "controller": MERGE}}
    assert check.artifact_revision(check.RECOVERY, event, MERGE, PROOF) == MERGE
    settings = check.scan_settings(check.analysis_event(event, PROOF), MERGE, PROOF)
    assert settings["sonar.scm.revision"] == MERGE
    assert "sonar.pullrequest.key" not in settings


def test_normal_runs_use_the_checked_out_revision():
    assert check.artifact_revision(check.PRIMARY, {"pull_request": {}}, HEAD, PROOF) == HEAD
    assert check.artifact_revision(check.PRIMARY, {"after": MERGE}, MERGE, PROOF) == MERGE
