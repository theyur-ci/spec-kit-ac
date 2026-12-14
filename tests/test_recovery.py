"""Recovery must tie the owner dispatch to independent GitHub event evidence."""
import pytest

from test_verify_run import IDS, evidence, host

BASE, HEAD, MERGE = IDS.values()


def dispatch(reason, workflow=host.RECOVERY):
    repair = reason == "repair"
    event, env, data = evidence(IDS, push=not repair)
    tip = BASE if repair else MERGE
    inputs = dict(incident="outage-7", controller=tip, run_id="4", attempt="2", reason=reason, defect="")
    event = dict(repository=event["repository"], sender=host.OWNER, ref="master", inputs=inputs)
    path = ".github/workflows/" + workflow
    env.update(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_SHA=tip, GITHUB_REF=host.MASTER,
               GITHUB_RUN_ID="5", WORKFLOW_REF=f"{host.REPO}/{path}@{host.MASTER}", WORKFLOW_SHA=tip)
    primary = dict(id=10, state="disabled_manually", path=".github/workflows/sonar.yml")
    data["actions/workflows/sonar.yml"] = primary
    for state in ("in_progress", "queued", "waiting", "requested", "pending"):
        data[f"actions/workflows/sonar.yml/runs?status={state}&per_page=1"] = dict(total_count=0)
    original = data["actions/runs/4"]
    data["actions/runs/5"] = dict(original, id=5, head_sha=tip, head_branch="master", path=path,
                                 event="workflow_dispatch", workflow_id=11 if workflow == host.RECOVERY else 9)
    data["actions/workflows/sonar-recovery.yml"] = dict(id=11, state="active", path=".github/workflows/sonar-recovery.yml")
    names = host.TESTS if workflow == host.CI else {"coverage", "verify", "scan"}
    jobs = [dict(name=n, run_attempt=2, run_id=5) for n in names]
    data["actions/runs/5/attempts/2/jobs?per_page=100"] = dict(jobs=jobs, total_count=len(jobs))
    original.update(status="completed", conclusion="success")
    original_jobs = data["actions/runs/4/attempts/2/jobs?per_page=100"]["jobs"]
    if repair:
        inputs.update(number="8", base=BASE, head=HEAD, merge=MERGE)
        for job in original_jobs:
            job.update(status="completed", conclusion="success", head_sha=HEAD,
                       steps=[dict(name=f"Validated PR 8 {BASE} {HEAD} {MERGE}", conclusion="success")])
    else:
        origin = host.CI if workflow == host.CI else host.PRIMARY
        pushes = [] if reason == "suppressed" else [original]
        data[f"actions/workflows/{origin}/runs?event=push&head_sha={MERGE}&per_page=100"] = dict(
            total_count=len(pushes), workflow_runs=pushes)
        data[f"commits/{tip}/check-runs?filter=all&per_page=100"] = dict(total_count=0, check_runs=[])
        if reason == "suppressed":
            original.update(event="workflow_dispatch", path=path, workflow_id=11, head_sha=BASE,
                            updated_at="2026-11-01T12:30:00Z")
            data["pulls/8"]["merged_at"] = "2026-11-01T12:31:00Z"
            for j, name in zip(original_jobs, ["verify", "scan"]):
                j.update(name=name, head_sha=BASE, conclusion="success", status="completed", steps=[])
            original_jobs[1]["steps"].append(dict(name=f"Primary disabled outage-7 8 {BASE} {HEAD}", conclusion="success"))
        else:
            if workflow == host.RECOVERY:
                original.update(path=primary["path"], workflow_id=10)
            if reason == "unusable":
                inputs["defect"] = "Late competing task"
            else:
                original["conclusion"] = reason

    def validate():
        return host.live(event, env, workflow, data.__getitem__)

    return validate, inputs, data


@pytest.mark.parametrize("reason", ["failure", "cancelled", "unusable", "suppressed", "repair"])
def test_sonar_modes(reason):
    validate, inputs, data = dispatch(reason)
    target, proof = validate()
    event = host.analysis_event({"inputs": inputs}, proof)
    if reason == "repair":
        assert target == HEAD and event["number"] == 8 and proof[3] == MERGE
    else:
        assert target == MERGE and event == {"after": MERGE}
    data["git/ref/heads/master"]["object"]["sha"] = "d"*40
    with pytest.raises(ValueError):
        validate()


@pytest.mark.parametrize("reason", ["failure", "cancelled", "unusable"])
def test_ci_recovery(reason):
    validate, inputs, data = dispatch(reason, host.CI)
    assert validate()[0] == MERGE
    inputs["number"] = "8"
    with pytest.raises(ValueError):
        validate()


@pytest.mark.parametrize("field,value", [
    ("number", "9"), ("attempt", "1"), ("head", BASE), ("base", MERGE), ("merge", HEAD),
    ("controller", HEAD), ("incident", ""), ("number", "8.0"), ("run_id", "master"),
])
def test_bad_repair_inputs(field, value):
    validate, inputs, _ = dispatch("repair")
    inputs[field] = value
    with pytest.raises(ValueError):
        validate()


@pytest.mark.parametrize("change", ["primary", "active", "missing", "wrong", "retry", "actor", "red",
                                    "stale", "ambiguous", "marker", "late", "green", "wrong_push"])
def test_recovery_denials(change):
    reason = {"red": "failure", "missing": "failure", "green": "unusable", "wrong_push": "failure",
              "marker": "suppressed", "late": "suppressed"}.get(change, "repair")
    validate, inputs, data = dispatch(reason)
    jobs = data["actions/runs/4/attempts/2/jobs?per_page=100"]["jobs"]
    if change == "primary":
        data["actions/workflows/sonar.yml"]["state"] = "active"
    elif change == "active":
        data["actions/workflows/sonar.yml/runs?status=queued&per_page=1"]["total_count"] = 1
    elif change == "missing":
        data[f"actions/workflows/sonar.yml/runs?event=push&head_sha={MERGE}&per_page=100"]["workflow_runs"].clear()
    elif change == "wrong":
        jobs[1]["steps"][0]["name"] = "Validated PR 8"
    elif change == "retry":
        jobs[0]["run_attempt"] = 1
    elif change == "actor":
        data["actions/runs/5"]["triggering_actor"] = dict(login="other", id=1)
    elif change == "red":
        data[f"commits/{MERGE}/check-runs?filter=all&per_page=100"] = dict(total_count=1, check_runs=[
            dict(app=dict(id=12526), name="SonarCloud Code Analysis", status="completed", conclusion="failure")])
    elif change == "stale":
        data["pulls/8"]["merge_commit_sha"] = HEAD
    elif change == "ambiguous":
        data["pulls?state=open&base=master&per_page=100"].append(data["pulls/8"])
    elif change == "marker":
        inputs["incident"] = "another"
    elif change == "late":
        data["actions/runs/4"]["updated_at"] = data["pulls/8"]["merged_at"]
    elif change == "green":
        inputs["defect"] = ""
    elif change == "wrong_push":
        data["actions/runs/4"]["head_sha"] = HEAD
    with pytest.raises(ValueError):
        validate()
