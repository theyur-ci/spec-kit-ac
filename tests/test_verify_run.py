"""Offline event, REST and real Git object checks for the Windows jobs."""
import copy
import importlib.util
import sys
from pathlib import Path

import pytest

from test_verify_handoff import candidate, BRANCH

spec = importlib.util.spec_from_file_location("hosted", Path(__file__).parents[1] / "tools/verify_run.py")
host = importlib.util.module_from_spec(spec)
path = sys.path[:]
try:
    spec.loader.exec_module(host)
finally:
    sys.path[:] = path


def evidence(args, push=False):
    base, head, merge = (args[k] for k in ("base", "head", "merge"))
    repo = dict(id=host.RID, full_name=host.REPO)
    pr = dict(number=8, state="closed" if push else "open", user=host.OWNER,
              merged=push, merged_by=host.OWNER, merge_commit_sha=merge,
              base=dict(repo=repo, sha=base, ref="master"), head=dict(repo=repo, sha=head, ref=BRANCH))
    kind, ref = ("push", host.MASTER) if push else ("pull_request", "refs/pull/8/merge")
    event = dict(repository=repo, sender=host.OWNER, number=8, pull_request=copy.deepcopy(pr),
                 ref=ref, before=base, after=merge, forced=False)
    workflow = ".github/workflows/ci.yml"
    env = dict(GITHUB_EVENT_NAME=kind, GITHUB_REF=ref, GITHUB_SHA=merge,
               GITHUB_REPOSITORY=host.REPO, GITHUB_REPOSITORY_ID=str(host.RID),
               WORKFLOW_REF=f"{host.REPO}/{workflow}@{ref}", WORKFLOW_SHA=merge,
               GITHUB_RUN_ID="4", GITHUB_RUN_ATTEMPT="2", GITHUB_ACTOR="theyur",
               GITHUB_ACTOR_ID=str(host.OWNER["id"]), GITHUB_TRIGGERING_ACTOR="theyur")
    run = dict(id=4, run_attempt=2, workflow_id=9, path=workflow, event=kind, status="in_progress",
               repository=repo, head_repository=repo, actor=host.OWNER, triggering_actor=host.OWNER,
               head_sha=merge if push else head, head_branch="master" if push else BRANCH)
    jobs = [dict(name=f"test ({v})", run_attempt=2, run_id=4) for v in ("3.11", "3.14")]
    data = {"actions/runs/4": run, "actions/workflows/ci.yml": dict(id=9, state="active", path=workflow),
            "actions/runs/4/attempts/2/jobs?per_page=100": dict(total_count=2, jobs=jobs),
            "git/ref/pull/8/merge": {"object": {"sha": merge}},
            "pulls/8": pr, "pulls?state=open&base=master&per_page=100": [pr],
            "git/ref/heads/master": {"object": {"sha": merge if push else base}},
            f"commits/{merge}/pulls": [pr]}
    return event, env, data


@pytest.mark.parametrize("push", [False, True])
@pytest.mark.parametrize("ordinary", [False, True])
def test_effective_checkout(candidate, push, ordinary):
    git, args = candidate
    if ordinary:
        args["head"] = args["source"]
    args["merge"] = git("commit-tree", args["tree"], "-p", args["base"], "-p", args["head"], "-m", "merge")
    event, env, data = evidence(args, push)
    if ordinary:
        data["pulls/8"]["head"]["ref"] = event["pull_request"]["head"]["ref"] = "feature"
        if not push:
            data["actions/runs/4"]["head_branch"] = "feature"
    target, proof = host.live(event, env, "ci.yml", data.__getitem__)
    assert target == args["merge" if push else "head"]
    host.objects(args["repo"], target, proof)
    git("checkout", "--detach", target)
    host.checkout(args["repo"], target)
    with pytest.raises(ValueError):
        host.checkout(args["repo"], args["base"])
    (args["repo"] / "unexpected").touch()
    with pytest.raises(ValueError):
        host.checkout(args["repo"], target)
    for tree, first, second in [(args["tree"], args["head"], args["base"]),
                                (git("mktree", data=""), args["base"], args["head"])]:
        other = git("commit-tree", tree, "-p", first, "-p", second, "-m", "wrong")
        with pytest.raises(ValueError, match="parents or tree"):
            host.objects(args["repo"], target, (*proof[:3], other))


IDS = dict(base="a"*40, head="b"*40, merge="c"*40)


@pytest.mark.parametrize("location,field", [
    ("head", "sha"), ("head", "ref"), ("base", "sha"), ("master", "sha"), ("pr", "merge_commit_sha"),
    ("pr", "state"), ("run", "run_attempt"), ("run", "status"), ("run", "path"), ("run", "actor"),
    ("env", "WORKFLOW_SHA"), ("env", "GITHUB_TRIGGERING_ACTOR"), ("env", "GITHUB_REPOSITORY_ID"),
    ("env", "GITHUB_REF"), ("env", "GITHUB_EVENT_NAME"), ("jobs", "total_count"),
])
def test_drift(location, field):
    event, env, data = evidence(IDS)
    pr = data["pulls/8"]
    locations = dict(env=env, pr=pr, head=pr["head"], base=pr["base"], run=data["actions/runs/4"],
                     master=data["git/ref/heads/master"]["object"],
                     jobs=data["actions/runs/4/attempts/2/jobs?per_page=100"])
    locations[location][field] = "d" * 40
    with pytest.raises((TypeError, ValueError)):
        host.live(event, env, "ci.yml", data.__getitem__)


def test_fork_independent_of_privileged_jobs():
    event, env, _ = evidence(IDS)
    event["sender"] = {"login": "alice", "id": 23}
    head = event["pull_request"]["head"]
    head["repo"] = dict(id=2, full_name="alice/example", fork=True)
    assert host.live(event, env, "ci.yml", pytest.fail) == (IDS["merge"], None)
    with pytest.raises(ValueError):
        host.live(event, env, "sonar.yml", pytest.fail)
    for value in (None, 0, -1, "2", True):
        head["repo"]["id"] = value
        with pytest.raises(ValueError):
            host.live(event, env, "ci.yml", pytest.fail)


@pytest.fixture
def probe(monkeypatch):
    delays = []
    monkeypatch.setattr(host.time, "sleep", delays.append)
    repo = dict(id=host.RID, full_name=host.REPO)
    path = ".github/workflows/ci.yml"
    run = dict(id=7, workflow_id=8, run_attempt=1, path=path, event="pull_request",
               actor=host.OWNER, triggering_actor=host.OWNER, repository=repo, head_repository=repo)
    env = dict(GITHUB_ACTOR=host.OWNER["login"], GITHUB_TRIGGERING_ACTOR=host.OWNER["login"],
               GITHUB_ACTOR_ID=str(host.OWNER["id"]))

    def check(*responses, state="active"):
        replies = iter(responses)

        def get(path_requested):
            if path_requested == "actions/runs/7":
                return {**run, **next(replies)}
            assert path_requested == "actions/workflows/ci.yml"
            return dict(id=8, state=state, path=path)

        return host.active_run(get, env, host.CI, "pull_request", 7, 1)

    return check, delays, env


QUEUED = dict(status="queued")
RUNNING = dict(status="in_progress")


def test_wait_for_running(probe):
    check, delays, _ = probe
    assert check(QUEUED, QUEUED, RUNNING)["status"] == "in_progress"
    assert delays == [2, 4]


def test_stop_waiting(probe):
    check, delays, _ = probe
    with pytest.raises(ValueError, match="remained queued"):
        check(*[QUEUED] * 4)
    assert delays == [2, 4, 8]


def test_recheck_identity(probe):
    check, delays, _ = probe
    with pytest.raises(ValueError, match="identity mismatch"):
        check(QUEUED, dict(RUNNING, run_attempt=2))
    assert delays == [2]


def test_fail_immediately(probe):
    check, delays, env = probe
    with pytest.raises(ValueError, match="unexpected workflow run status"):
        check(dict(status="completed"))
    with pytest.raises(ValueError, match="inactive"):
        check(QUEUED, state="disabled_manually")
    with pytest.raises(ValueError, match="identity mismatch"):
        check(dict(QUEUED, id=99))
    env["GITHUB_TRIGGERING_ACTOR"] = "other"
    with pytest.raises(ValueError, match="runner actor"):
        check(QUEUED)
    assert not delays


@pytest.mark.parametrize("webhook", [None, "d"*40])
def test_live_merge_ref_is_authoritative(webhook):
    event, env, data = evidence(IDS)
    event["pull_request"]["merge_commit_sha"] = webhook
    assert host.live(event, env, host.CI, data.__getitem__)[0] == IDS["head"]
    data["git/ref/pull/8/merge"]["object"]["sha"] = "e"*40
    with pytest.raises(ValueError, match="PR drift"):
        host.live(event, env, host.CI, data.__getitem__)


@pytest.mark.parametrize("workflow,repair,push", [
    (host.PRIMARY, False, False), (host.PRIMARY, False, True),
    (host.RECOVERY, True, False), (host.RECOVERY, False, True),
])
def test_named_master_for_scanner(workflow, repair, push, monkeypatch, tmp_path):
    event = tmp_path / "event.json"
    reason = "repair" if repair else "unusable"
    event.write_text(host.json.dumps({"inputs": {"reason": reason}} if workflow == host.RECOVERY else {}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_RUN_ID", "4")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    target = IDS["merge" if push else "head"]
    proof = (IDS["base"], IDS["head"], "feature", IDS["merge"])
    calls = []
    monkeypatch.setattr(host, "live", lambda *args: (target, proof))
    monkeypatch.setattr(host, "objects", lambda *args: calls.append(("verified",)))
    monkeypatch.setattr(host, "git", lambda repo, *args: calls.append(args))
    monkeypatch.setattr(host, "checkout", lambda *args: None)
    host.main(workflow)
    assert calls[-3:] == [("verified",), ("update-ref", "refs/remotes/origin/master",
                                        IDS["merge" if push else "base"]), ("checkout", "--detach", target)]
