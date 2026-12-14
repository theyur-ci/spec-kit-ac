"""Check a single GitHub artifact against a freshly verified checkout. Never extract a ZIP."""
import hashlib
import io
import json
import os
import re
import stat
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_run import REPO, RID, PRIMARY, RECOVERY, api, checkout, git, live, number, require, succeeded, analysis_event

LIMIT = 8 * 1024 * 1024


def normalize(data, files):
    require(0 < len(data) <= LIMIT and b"\0" not in data, "invalid report size or encoding")
    text = data.decode("utf-8-sig")
    # coverage.py emits a declaration and comments. Never parse a DTD or entity definition.
    text = re.sub(r'^<\?xml version="1\.0"(?: encoding="utf-8")?\s*\?>', "", text, flags=re.I)
    require("<!" not in text.replace("<!--", "") and "<?" not in text, "unsafe XML")
    root = ET.fromstring(text)
    require(root.tag == "coverage" and len(root.findall("sources")) == 1 and
            sorted(s.text for s in root.findall("sources/source")) == ["src", "tools"], "wrong roots")
    report = ET.Element("coverage")
    ET.SubElement(ET.SubElement(report, "sources"), "source").text = "."
    package = ET.SubElement(ET.SubElement(report, "packages"), "package", name="project")
    classes = ET.SubElement(package, "classes")
    seen = set()
    total = 0
    for entry in root.findall("packages/package/classes/class"):
        path = entry.attrib["filename"].replace("\\", "/")
        require(re.fullmatch(r"[\w./-]+\.py", path) and not set(path.split("/")) & {"", ".", ".."},
                "unsafe coverage path")
        matches = [p for p in ("src/" + path, "tools/" + path) if p in files]
        require(len(matches) == 1 and matches[0] not in seen, "ambiguous or missing source")
        name = matches[0]
        seen.add(name)
        lines = ET.SubElement(ET.SubElement(classes, "class", filename=name, name=name), "lines")
        numbers = set()
        for line in entry.findall("lines/line"):
            n, hits = line.attrib["number"], line.attrib["hits"]
            require(re.fullmatch("[1-9][0-9]{0,7}", n) and int(n) <= files[name]
                    and n not in numbers and hits in ("0", "1"), "invalid line")
            numbers.add(n)
            ET.SubElement(lines, "line", number=n, hits=hits)
            total += 1
    require(total and len(seen) == len(list(root.iter("class"))) and total == len(list(root.iter("line"))),
            "unexpected coverage structure")
    return ET.tostring(report, encoding="utf-8")


def unpack(blob, digest):
    require(len(blob) <= LIMIT and hashlib.sha256(blob).hexdigest() == digest, "bad archive digest")
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        require(archive.namelist() == ["coverage.xml"], "unexpected archive contents")
        item = archive.infolist()[0]
        require(item.orig_filename == item.filename and item.file_size <= LIMIT
                and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "unsafe archive")
        with archive.open(item) as stream:
            return stream.read(LIMIT + 1)


def provenance(artifacts, jobs, *, run, attempt, head, producer, artifact_id, digest):
    """Require exactly one possible producer across all attempts, before the consumer starts."""
    name = f"{producer}-{attempt}"
    matches = [a for a in artifacts["artifacts"] if a["name"] == name]
    require(len(matches) == 1 and artifacts["total_count"] == len(artifacts["artifacts"]),
            "ambiguous artifact")
    artifact = matches[0]
    origin = artifact["workflow_run"]
    require(artifact["id"] == number(artifact_id) and artifact["expired"] is False
            and origin["id"] == run and origin["repository_id"] == origin["head_repository_id"] == RID
            and origin["head_sha"] == head and re.fullmatch("[0-9a-f]{64}", digest)
            and artifact["digest"] == "sha256:" + digest and 0 < artifact["size_in_bytes"] <= LIMIT,
            "artifact mismatch")
    created = datetime.fromisoformat(artifact["created_at"])
    require(len(jobs["jobs"]) == jobs["total_count"], "incomplete jobs")
    possible = []
    for job in jobs["jobs"]:
        if job["started_at"] is None and job["status"] in {"queued", "waiting", "pending"}:
            continue
        start = datetime.fromisoformat(job["started_at"])
        end = job["completed_at"]
        if start <= created and (not end or created <= datetime.fromisoformat(end)):
            possible.append(job)
    require(len(possible) == 1, "ambiguous producer interval")
    job = possible[0]
    require(job["run_id"] == run and job["run_attempt"] == attempt and job["name"] == producer
            and job["head_sha"] == head and job["conclusion"] == "success"
            and job["status"] == "completed", "wrong producer")
    # Match the receipt in GitHub's authenticated job record as well as the run artifact.
    require(succeeded(job, f"Uploaded {artifact_id} {digest}"), "missing job upload evidence")
    return number(job["id"])


class Download(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require(urlsplit(newurl).scheme == "https", "insecure redirect")
        return Request(newurl)  # Never forward GitHub credentials.


def download(artifact_id):
    request = Request(f"https://api.github.com/repos/{REPO}/actions/artifacts/{artifact_id}/zip")
    request.add_unredirected_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
    with build_opener(Download).open(request, timeout=30) as response:
        blob = response.read(LIMIT + 1)
    require(len(blob) <= LIMIT, "oversized archive")
    return blob


def scan_settings(event, target, proof):
    """Trusted settings for the read-only source mount. Never load project overrides."""
    base, head, branch, merge = proof
    settings = {
        "sonar.organization": "theyur", "sonar.projectKey": "theyur_spec-kit-ac",
        "sonar.host.url": "https://sonarcloud.io", "sonar.sources": "src,tools", "sonar.tests": "tests",
        "sonar.python.version": "3.11", "sonar.python.coverage.reportPaths": "coverage.xml",
        "sonar.qualitygate.wait": "true", "sonar.scm.revision": target,
    }
    if "pull_request" in event:
        require(target == head and event["pull_request"]["base"]["sha"] == base, "wrong PR input")
        settings.update({"sonar.pullrequest.key": str(number(event["number"])),
                         "sonar.pullrequest.branch": branch, "sonar.pullrequest.base": "master"})
    else:
        require(target == merge == event["after"], "wrong master input")
    return settings


def artifact_revision(workflow, event, target, proof):
    """Match GitHub upload metadata to the run, keeping the scan on the tested tree."""
    if workflow == RECOVERY and event["inputs"]["reason"] == "repair":
        base, head, _, _ = proof
        require(base == event["inputs"]["controller"] and target == head,
                "repair controller or checkout mismatch")
        return base
    return target


def main():
    repo = Path.cwd()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    workflow = RECOVERY if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" else PRIMARY
    target, proof = live(event, os.environ, workflow, api)
    checkout(repo, target)
    run, attempt = int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"])
    artifact_id, digest = int(os.environ["ARTIFACT_ID"]), os.environ["ARTIFACT_DIGEST"]
    producer = os.environ["PRODUCER"]
    head = artifact_revision(workflow, event, target, proof)
    path = f"actions/runs/{run}"
    job = provenance(api(path + "/artifacts?per_page=100"), api(path + "/jobs?filter=all&per_page=100"),
                     run=run, attempt=attempt, head=head, producer=producer,
                     artifact_id=artifact_id, digest=digest)
    data = unpack(download(artifact_id), digest)
    files = {p: len((repo / p).read_bytes().splitlines())
             for p in git(repo, "ls-files", "-z", "--", "src", "tools").decode().split("\0") if p.endswith(".py")}
    if producer == "coverage":
        result = normalize(data, files)
    else:
        # Bind the verifier's output bytes to its job output before scan.
        require(producer == "verify" and hashlib.sha256(data).hexdigest() == os.environ["REPORT_SHA"],
                "verifier output mismatch")
        result = data
        scan_settings(analysis_event(event, proof), target, proof)
    require((target, proof) == live(event, os.environ, workflow, api), "analysis drift")
    checkout(repo, target)
    report = Path(os.environ["RUNNER_TEMP"]) / "coverage.xml"
    with report.open("xb") as out:
        out.write(result)
    print(json.dumps(dict(run=run, attempt=attempt, job=job, artifact=artifact_id,
                          digest=digest, target=target, tree=git(repo, "rev-parse", "HEAD^{tree}").decode().strip())))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("report_sha=" + hashlib.sha256(result).hexdigest(), file=output)


if __name__ == "__main__":
    main()
