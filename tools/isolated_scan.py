"""Isolated Sonar scanner. Run only from the pinned bootstrap on a fresh Linux runner."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_coverage import scan_settings
from verify_run import PRIMARY, RECOVERY, analysis_event, api, checkout, live, objects, require

IMAGE = "sonarsource/sonar-scanner-cli@sha256:8bb84373f00346f9a579adb7ccb2999f8cd050ab7167fa9ae08a16069de03c84"


def command(repo, report, scratch, settings):
    args = ["docker", "run", "--rm", "--pull=never", "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--user=1000:1000", "--tmpfs=/tmp:rw,nosuid,nodev",
            "--workdir=/usr/src", "--env=SONAR_TOKEN", "--env=SONAR_USER_HOME=/tmp/sonar",
            "--entrypoint=/opt/sonar-scanner/bin/sonar-scanner"]
    # Do not mount root-level scanner configuration, Actions metadata or runner credentials.
    for name in (".git", "src", "tools", "tests", "coverage.xml"):
        path = report if name == "coverage.xml" else repo / name
        require(path.exists() and not path.is_symlink() and "," not in str(path), "invalid mount")
        args.extend(["--mount", f"type=bind,src={path},dst=/usr/src/{name},readonly"])
    args.extend(["--mount", f"type=bind,src={scratch},dst=/work", IMAGE,
                 "-Dsonar.scanner.skipJreProvisioning=true",
                 # Keep scanner-owned intermediates on disposable tmpfs. Only the task receipt crosses the mount.
                 "-Dsonar.working.directory=/tmp/analysis",
                 "-Dsonar.scanner.metadataFilePath=/work/report-task.txt"])
    return args + [f"-D{k}={v}" for k, v in settings.items()]


def validate(repo, report):
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    workflow = RECOVERY if os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch" else PRIMARY
    target, proof = live(event, os.environ, workflow, api)
    objects(repo, target, proof)
    checkout(repo, target)
    require(not report.is_symlink() and hashlib.sha256(report.read_bytes()).hexdigest() == os.environ["REPORT_SHA"],
            "report changed before scan")
    return scan_settings(analysis_event(event, proof), target, proof)


def task_id(path, project):
    pairs = [line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if line]
    task = dict(pairs)
    require(len(pairs) == len(task) and task["projectKey"] == project
            and task["serverUrl"].rstrip("/") == "https://sonarcloud.io"
            and re.fullmatch("[a-zA-Z0-9_-]+", task["ceTaskId"]), "invalid task receipt")
    return task["ceTaskId"]


def main(mode):
    repo = Path.cwd()
    temp = Path(os.environ["RUNNER_TEMP"])
    report = temp / "coverage.xml"
    if mode == "prepare":
        subprocess.run(["docker", "pull", IMAGE], check=True)
        validate(repo, report)
        return
    require(mode == "scan", "invalid scanner operation")
    token = os.environ.pop("SONAR_TOKEN")
    require(token and os.environ["AUTH_REGION"] == "" and os.environ["AUTH_ORG"] == "theyur"
            and os.environ["AUTH_PROJECT"] == "theyur_spec-kit-ac", "wrong Sonar identity")
    with tempfile.TemporaryDirectory(dir=temp) as folder:
        scratch = Path(folder)
        # The enclosing temp directory stays private to this job. The container uses UID 1000.
        scratch.chmod(0o777)
        settings = validate(repo, report)
        args = command(repo, report, scratch, settings)
        result = subprocess.run(args, env={"PATH": os.environ["PATH"], "SONAR_TOKEN": token})
        task = task_id(scratch / "report-task.txt", settings["sonar.projectKey"])
        print(json.dumps({"task": task, "revision": settings["sonar.scm.revision"],
                          "run": os.environ["GITHUB_RUN_ID"], "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
                          "pr": settings.get("sonar.pullrequest.key")}))
        result.check_returncode()
        require(validate(repo, report) == settings, "analysis target changed")


if __name__ == "__main__":
    main(sys.argv[1])
