"""Trusted hosted checks. Run from a digest-pinned directory with Python -I."""
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_handoff import controls, git, oid, transfer

REPO = "theyur/spec-kit-ac"
RID = 1452471487
OWNER = {"login": "theyur", "id": 7945084}
MASTER = "refs/heads/master"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def api(path):
    request = Request(f"https://api.github.com/repos/{REPO}/{path}", headers={
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "Accept": "application/vnd.github+json",
    })
    with urlopen(request, timeout=20) as response:
        require(response.url == request.full_url and "next" not in response.headers.get("Link", ""),
                "redirected or incomplete response")
        return json.load(response)


def upstream(repo):
    return repo["id"] == RID and repo["full_name"] == REPO


def owner(user):
    return all(user[k] == v for k, v in OWNER.items())


def number(value):
    require(type(value) is int and value > 0, "missing numeric identity")
    return value



CI = "ci.yml"
PRIMARY = "sonar.yml"
RECOVERY = "sonar-recovery.yml"
TESTS = {"test (3.11)", "test (3.14)"}


def run_identity(run, definition, workflow, kind, run_id, attempt):
    path = ".github/workflows/" + workflow
    require(run["id"] == run_id and run["run_attempt"] == attempt
            and run["workflow_id"] == number(definition["id"])
            and run["path"] == definition["path"] == path and run["event"] == kind
            and upstream(run["repository"]) and upstream(run["head_repository"])
            and owner(run["actor"]) and owner(run["triggering_actor"]), "run identity mismatch")


def decimal(value):
    require(isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,18}", value), "invalid dispatch number")
    return int(value)


def succeeded(job, marker):
    return (job["status"] == "completed" and job["conclusion"] == "success"
            and [step["conclusion"] for step in job["steps"] if step["name"] == marker] == ["success"])


def prior(get, inputs, workflow, event):
    rid, attempt = decimal(inputs["run_id"]), decimal(inputs["attempt"])
    run = get(f"actions/runs/{rid}")
    run_identity(run, get("actions/workflows/" + workflow), workflow, event, rid, attempt)
    require(run["status"] == "completed", "original run is unfinished")
    return run


def completed_jobs(get, run):
    path = f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100"
    result = get(path)
    jobs = result["jobs"]
    require(len(jobs) == result["total_count"] and all(
        j["run_id"] == run["id"] and j["run_attempt"] == run["run_attempt"]
        and j["head_sha"] == run["head_sha"] for j in jobs), "wrong original attempt")
    return jobs


def repair(get, inputs, master):
    n = decimal(inputs["number"])
    head, base, merge = (oid(inputs[k]) for k in ("head", "base", "merge"))
    ci = prior(get, inputs, CI, "pull_request")
    jobs = completed_jobs(get, ci)
    require(base == master and ci["head_sha"] == head and ci["conclusion"] == "success"
            and len(jobs) == 2 and {j["name"] for j in jobs} == TESTS
            and all(succeeded(j, f"Validated PR {n} {base} {head} {merge}") for j in jobs),
            "missing original PR event evidence")
    pr = get(f"pulls/{n}")
    require(pr["number"] == n and pr["state"] == "open" and owner(pr["user"])
            and upstream(pr["head"]["repo"]) and upstream(pr["base"]["repo"])
            and pr["base"]["ref"] == "master" and pr["base"]["sha"] == base
            and pr["head"]["sha"] == head and pr["head"]["ref"] == ci["head_branch"]
            and pr["merge_commit_sha"] == merge, "repair PR changed")
    unique_pr(get, n, head)
    return head, (base, head, ci["head_branch"], merge)


def unique_pr(get, n, head):
    matches = get("pulls?state=open&base=master&per_page=100")
    require([p["number"] for p in matches if p["head"]["sha"] == head] == [n], "ambiguous PR")


def merged_pr(get, master):
    matches = [p for p in get(f"commits/{master}/pulls") if p["merge_commit_sha"] == master]
    require(len(matches) == 1, "missing unique merged PR")
    pr = get(f"pulls/{number(matches[0]['number'])}")
    require(pr["merged"] is True and pr["merge_commit_sha"] == master and owner(pr["merged_by"])
            and upstream(pr["head"]["repo"]) and upstream(pr["base"]["repo"])
            and pr["base"]["ref"] == "master" and owner(pr["user"]), "unverified merge")
    return pr


def master_incident(get, inputs, master, workflow):
    require(not any(inputs.get(k) for k in ("number", "head", "base", "merge")), "PR inputs on master")
    pr = merged_pr(get, master)
    base, head = oid(pr["base"]["sha"]), oid(pr["head"]["sha"])
    reason = inputs["reason"]
    original = PRIMARY if workflow == RECOVERY else CI
    runs = get(f"actions/workflows/{original}/runs?event=push&head_sha={master}&per_page=100")
    pushes = runs["workflow_runs"]
    require(len(pushes) == runs["total_count"], "incomplete push history")
    if reason == "suppressed":
        # The earlier repair scan explicitly recorded suppression before the repair merged.
        require(workflow == RECOVERY and not pushes, "unexpected primary push")
        proof = prior(get, inputs, RECOVERY, "workflow_dispatch")
        marker = f"Primary disabled {inputs['incident']} {pr['number']} {base} {head}"
        require(proof["head_sha"] == base and proof["head_branch"] == "master"
                and proof["conclusion"] == "success" and proof["updated_at"] < pr["merged_at"]
                and [j["name"] for j in completed_jobs(get, proof) if succeeded(j, marker)] == ["scan"],
                "suppression was not documented before merge")
    else:
        run = prior(get, inputs, original, "push")
        require([p["id"] for p in pushes] == [run["id"]] and run["head_sha"] == master
                and run["head_branch"] == "master", "missing or ambiguous master run")
        require((reason in {"failure", "cancelled"} and run["conclusion"] == reason)
                or (reason == "unusable" and run["conclusion"] == "success"
                    and re.fullmatch(r"[a-zA-Z0-9 ./_-]{12,160}", inputs["defect"].strip())),
                "incident and actual conclusion differ")
    return master, (base, head, pr["head"]["ref"], master)


def recovery(get, event, run, workflow, master, sha):
    inputs = event["inputs"]
    require(workflow in {CI, RECOVERY} and event["ref"] in ("master", MASTER)
            and run["head_branch"] == "master" and master == sha == run["head_sha"] == oid(inputs["controller"])
            and re.fullmatch("[A-Za-z0-9_-]{1,64}", inputs["incident"]), "invalid recovery controller")
    if workflow == RECOVERY:
        require(get("actions/workflows/sonar.yml")["state"] == "disabled_manually",
                "disable primary before recovery")
        for status in ("in_progress", "queued", "waiting", "requested", "pending"):
            active = get(f"actions/workflows/sonar.yml/runs?status={status}&per_page=1")
            require(active["total_count"] == 0, "primary still active")
    if inputs["reason"] == "repair":
        require(workflow == RECOVERY, "CI repair must use the original PR trigger")
        return repair(get, inputs, master)
    if workflow == RECOVERY:
        checks = get(f"commits/{master}/check-runs?filter=all&per_page=100")
        require(checks["total_count"] == len(checks["check_runs"]) and all(
            c["status"] == "completed" and c["conclusion"] == "success" for c in checks["check_runs"]
            if c["app"]["id"] == 12526 and c["name"] == "SonarCloud Code Analysis"),
            "unresolved Sonar result requires investigation")
    return master_incident(get, inputs, master, workflow)


def analysis_event(event, proof):
    """Build scan parameters from the corroborated PR proof, never dispatch refs."""
    if not event.get("inputs"):
        return event
    if event["inputs"]["reason"] == "repair":
        return {"number": decimal(event["inputs"]["number"]), "pull_request": {"base": {"sha": proof[0]}}}
    return {"after": proof[3]}


def route(event, kind, ref, sha, workflow):
    oid(sha)
    require(upstream(event["repository"]), "unexpected repository")
    if kind == "pull_request":
        pr = event["pull_request"]
        require(ref == f"refs/pull/{number(event['number'])}/merge" and pr["number"] == event["number"]
                and pr["state"] == "open" and upstream(pr["base"]["repo"])
                and pr["base"]["ref"] == "master", "unexpected PR")
        head = pr["head"]["repo"]
        oid(pr["head"]["sha"])
        oid(pr["base"]["sha"])
        require(head["full_name"] and pr["head"]["ref"], "missing source")
        if number(head["id"]) != RID:
            require(head["full_name"] != REPO and head["fork"] is True and workflow == "ci.yml",
                    "unexpected external validation")
            return "fork"
        require(upstream(head), "unknown head")
    elif kind == "push":
        require(ref == event["ref"] == MASTER and sha == event["after"] and event["forced"] is False,
                "unexpected push")
    elif kind == "workflow_dispatch":
        require(ref == MASTER and workflow in {CI, RECOVERY}, "unexpected dispatch")
    else:
        raise ValueError("unexpected event")
    require(owner(event["sender"]), "unexpected sender")
    return "trusted"


def active_run(get, env, workflow, kind, run_id, attempt):
    require(env["GITHUB_ACTOR"] == env["GITHUB_TRIGGERING_ACTOR"] == OWNER["login"]
            and env["GITHUB_ACTOR_ID"] == str(OWNER["id"]), "unexpected runner actor")
    # A newly started job can see its workflow run still queued.
    for delay in (0, 2, 4, 8):
        if delay:
            print(f"Run still queued, rechecking in {delay}s", flush=True)
            time.sleep(delay)
        run = get(f"actions/runs/{run_id}")
        definition = get(f"actions/workflows/{workflow}")
        run_identity(run, definition, workflow, kind, run_id, attempt)
        require(definition["state"] == "active", "workflow is inactive")
        if run["status"] == "in_progress":
            return run
        require(run["status"] == "queued", "unexpected workflow run status")
    raise ValueError("workflow run remained queued")


def live(event, env, workflow, get):
    kind, ref, sha = env["GITHUB_EVENT_NAME"], env["GITHUB_REF"], oid(env["GITHUB_SHA"])
    path = ".github/workflows/" + workflow
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REPOSITORY_ID"] == str(RID)
            and env["WORKFLOW_REF"] == f"{REPO}/{path}@{ref}" and env["WORKFLOW_SHA"] == sha,
            "wrong workflow revision")
    if route(event, kind, ref, sha, workflow) == "fork":
        return sha, None
    run_id, attempt = number(int(env["GITHUB_RUN_ID"])), number(int(env["GITHUB_RUN_ATTEMPT"]))
    run = active_run(get, env, workflow, kind, run_id, attempt)
    jobs = get(f"actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    names = TESTS if workflow == CI else {"coverage", "verify", "scan"}
    actual = [j["name"] for j in jobs["jobs"]]
    require(len(actual) == jobs["total_count"] == len(set(actual)) and set(actual) <= names
            and (names <= set(actual) if workflow == "ci.yml" else "coverage" in actual)
            and all(j["run_attempt"] == attempt and j["run_id"] == run_id for j in jobs["jobs"]),
            "partial or ambiguous attempt")
    master = oid(get("git/ref/heads/master")["object"]["sha"])
    if kind == "workflow_dispatch":
        return recovery(get, event, run, workflow, master, sha)
    if kind == "pull_request":
        original = event["pull_request"]
        n = event["number"]
        pr = get(f"pulls/{n}")
        head, base = oid(original["head"]["sha"]), oid(original["base"]["sha"])
        branch = original["head"]["ref"]
        # The webhook can precede merge computation. GITHUB_SHA identifies the actual event merge.
        merge_ref = oid(get(f"git/ref/pull/{n}/merge")["object"]["sha"])
        print("Webhook merge matches event:", original.get("merge_commit_sha") == sha,
              "webhook merge pending:", original.get("merge_commit_sha") is None)
        require(master == base and pr["state"] == "open" and sha == pr["merge_commit_sha"] == merge_ref
                and pr["number"] == n
                and run["head_sha"] == head and run["head_branch"] == branch, "PR drift")
        unique_pr(get, n, head)
        target = head
    else:
        require(master == run["head_sha"] == sha and run["head_branch"] == "master", "master drift")
        pr = merged_pr(get, sha)
        head, base, branch = oid(pr["head"]["sha"]), oid(event["before"]), pr["head"]["ref"]
        target = sha
    require(upstream(pr["base"]["repo"]) and upstream(pr["head"]["repo"])
            and pr["head"]["ref"] == branch and pr["head"]["sha"] == head
            and pr["base"]["ref"] == "master" and pr["base"]["sha"] == base and owner(pr["user"]),
            "wrong PR endpoints")
    return target, (base, head, branch, sha)


def objects(repo, target, proof):
    controls(repo, target)
    if proof is None:
        return
    base, head, branch, merge = proof
    tree = git(repo, "rev-parse", head + "^{tree}").decode().strip()
    require(git(repo, "show", "-s", "--format=%T %P", merge).decode().split() == [tree, base, head],
            "merge parents or tree differ")
    git(repo, "merge-base", "--is-ancestor", base, head)
    if branch.casefold().startswith("contrib/"):
        transfer(repo, branch, base, head)
    else:
        message = git(repo, "show", "-s", "--format=%B", head)
        require(not re.search(rb"(?im)^Source-(?:PR|Head|Base):", message), "misplaced transfer")


def checkout(repo, target):
    require(git(repo, "rev-parse", "HEAD").strip() == target.encode()
            and not git(repo, "status", "--porcelain", "--ignored", "--untracked-files=all"),
            "checkout differs from validated revision")


def main(workflow):
    repo = Path.cwd()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    target, proof = live(event, os.environ, workflow, api)
    if workflow == RECOVERY and event["inputs"]["reason"] == "repair":
        git(repo, "fetch", "--no-tags", "--no-recurse-submodules", f"https://github.com/{REPO}.git", proof[3])
    objects(repo, target, proof)
    if proof is not None and workflow != CI:
        # The scanner resolves the PR base by name. Use the already verified commit.
        master = proof[0] if target == proof[1] else target
        git(repo, "update-ref", "refs/remotes/origin/master", master)
    git(repo, "checkout", "--detach", target)
    require((target, proof) == live(event, os.environ, workflow, api), "changed during checkout")
    checkout(repo, target)
    print(json.dumps(dict(checkout=target, proof=proof, run=os.environ["GITHUB_RUN_ID"],
                          attempt=os.environ["GITHUB_RUN_ATTEMPT"])))


if __name__ == "__main__":
    main(sys.argv[1])
