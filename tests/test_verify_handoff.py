"""Local object checks for credited transfers. No remote or working tree checkout."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "verify_handoff.py"
spec = importlib.util.spec_from_file_location("verify_handoff", TOOL)
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)


BRANCH = "contrib/pr-123/example"
CREDIT = "Alice <alice@example.invalid>"
OPTIONS = ["--branch", BRANCH, "--credit", CREDIT]


def copy_commit(git, tree, base, source):
    trace = (f"Reviewed change\n\nSource-PR: https://github.com/theyur/spec-kit-ac/pull/123\n"
             f"Source-Head: {source}\nSource-Base: {base}\nCo-authored-by: {CREDIT}")
    return git("commit-tree", tree, "-p", base, "-m", trace)


@pytest.fixture
def candidate(tmp_path):
    def git(*args, data=None):
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=example@example.invalid",
             "-c", "commit.gpgSign=false", *args], cwd=tmp_path, input=data.encode() if data is not None else None,
            capture_output=True, check=True,
        ).stdout.decode().strip()

    git("init", "-q", "-b", "master")
    base = git("commit-tree", git("mktree", data=""), "-m", "base")
    git("update-ref", "refs/remotes/origin/master", base)
    blob = git("hash-object", "-w", "--stdin", data="sample")
    tree = git("mktree", data=f"100644 blob {blob}\tchange.txt\n")
    source = git("commit-tree", tree, "-p", base, "-m", "source")
    git("update-ref", "refs/remotes/fork-review/source", source)
    return git, dict(repo=tmp_path, base=base, source=source, head=copy_commit(git, tree, base, source),
                     tree=tree, branch=BRANCH, credit=[CREDIT])


def test_verified_transfer_and_base_advance(candidate):
    git, inputs = candidate
    handoff.verify(**inputs)
    inputs["merge"] = git("commit-tree", inputs["tree"], "-p", inputs["base"], "-p", inputs["head"], "-m", "merge")
    handoff.verify(**inputs)
    git("update-ref", "refs/remotes/origin/master", inputs["merge"])
    with pytest.raises(ValueError, match="destination"):
        handoff.verify(**inputs)
    inputs["base"] = inputs["merge"]
    with pytest.raises(subprocess.CalledProcessError):
        handoff.verify(**inputs)


@pytest.mark.parametrize("field", ["source", "tree", "head", "merge", "base"])
def test_reject_changed_or_invalid_object(candidate, field):
    git, inputs = candidate
    inputs[field] = {"tree": inputs["base"], "head": git("commit-tree", inputs["tree"], "-m", "orphan"),
                     "merge": inputs["head"], "source": inputs["base"], "base": "master"}[field]
    with pytest.raises(ValueError):
        handoff.verify(**inputs)


@pytest.mark.parametrize("mode,name", [("100644", "sonar-project.properties"), ("120000", "link"),
                                      ("100755", "uv.lock"), ("100644", "unsafe."),
                                      ("100644", "Shop.slnx"), ("100644", "Pricing.csproj"),
                                      ("100644", "NuGet.Config"), ("100644", "Directory.Build.targets"),
                                      ("100644", "Directory.Build.props"), ("100644", "global.json")])
def test_control_and_file_type_checks(candidate, mode, name):
    git, inputs = candidate
    blob = git("hash-object", "-w", "--stdin", data="target")
    inputs["tree"] = git("mktree", data=f"{mode} blob {blob}\t{name}\n")
    inputs["source"] = git("commit-tree", inputs["tree"], "-p", inputs["base"], "-m", "edit")
    inputs["head"] = copy_commit(git, inputs["tree"], inputs["base"], inputs["source"])
    git("update-ref", "refs/remotes/fork-review/source", inputs["source"])
    with pytest.raises(ValueError):
        handoff.verify(**inputs)


def test_workflow_change_blocks_before_checkout(candidate):
    git, inputs = candidate
    folder = git("mktree", data=f"040000 tree {inputs['tree']}\tworkflows\n")
    tree = git("mktree", data=f"040000 tree {folder}\t.github\n")
    head = git("commit-tree", tree, "-p", inputs["base"], "-m", "new workflow directory")
    git("update-ref", "refs/remotes/fork-review/source", head)
    result = subprocess.run(
        [sys.executable, "-I", str(TOOL), *OPTIONS, str(inputs["repo"]), "--base", inputs["base"],
         "--source", head, "--head", copy_commit(git, tree, inputs["base"], head), "--tree", tree], capture_output=True, text=True,
    )
    assert result.returncode == 1
    assert "control changes" in result.stderr


def test_cli_reports_status_and_rejects_missing_refs(candidate):
    git, inputs = candidate
    args = [sys.executable, "-I", str(TOOL), *OPTIONS, str(inputs["repo"])]
    for key in ("base", "source", "head", "tree"):
        args.extend(["--" + key, inputs[key]])
    assert "requires owner permission" in subprocess.check_output(args, text=True)
    git("update-ref", "-d", "refs/remotes/fork-review/source")
    failure = subprocess.run(args, text=True, capture_output=True)
    assert failure.returncode == 1 and "STOP" in failure.stderr


def test_cli_rejects_invalid_review(candidate):
    result = subprocess.run(
        [sys.executable, "-I", str(TOOL), *OPTIONS, str(candidate[1]["repo"]), "--base", "master",
         "--source", "fork", "--head", "head", "--tree", "tree"], text=True, capture_output=True,
    )
    assert result.returncode == 1 and "full GitHub object IDs" in result.stderr


def test_main_prints_review_limit_and_stops_on_missing_source(candidate, monkeypatch, capsys):
    git, inputs = candidate
    args = [str(TOOL), *OPTIONS, str(inputs["repo"])]
    for key in ("base", "source", "head", "tree"):
        args.extend(["--" + key, inputs[key]])
    monkeypatch.setattr(sys, "argv", args)
    assert handoff.main() == 0
    assert "requires owner permission" in capsys.readouterr().out
    git("update-ref", "-d", "refs/remotes/fork-review/source")
    with pytest.raises(SystemExit) as failure:
        handoff.main()
    assert failure.value.code == 1
    assert "STOP" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", [*args, "--merge", "invalid"])
    with pytest.raises(SystemExit) as failure:
        handoff.main()
    assert failure.value.code == 1
    assert "full GitHub object IDs" in capsys.readouterr().err


def test_rejects_non_commit_and_unchanged_source(candidate):
    git, inputs = candidate
    with pytest.raises(ValueError, match="expected a commit"):
        handoff.verify(**{**inputs, "head": inputs["tree"]})
    git("update-ref", "refs/remotes/fork-review/source", inputs["base"])
    inputs["source"] = inputs["head"] = inputs["base"]
    inputs["tree"] = git("rev-parse", inputs["base"] + "^{tree}")
    with pytest.raises(ValueError, match="distinct source"):
        handoff.verify(**inputs)


@pytest.mark.parametrize("change", ["direct", "branch", "credit", "trace"])
def test_bad_transfer(candidate, change):
    git, args = candidate
    if change == "direct":
        args["head"] = args["source"]
    elif change == "trace":
        args["head"] = copy_commit(git, args["tree"], args["base"], "a" * 40)
    else:
        args[change] = ["Other <o@example.invalid>"] if change == "credit" else "contrib/pr-124/example"
    with pytest.raises(ValueError):
        handoff.verify(**args)


def test_same_branch_update_requires_recorded_lease(candidate):
    git, args = candidate
    ref = "refs/heads/" + BRANCH
    old = args["head"]
    git("update-ref", ref, old)
    source = git("commit-tree", args["tree"], "-p", args["source"], "-m", "updated")
    git("update-ref", "refs/remotes/fork-review/source", source)
    with pytest.raises(ValueError, match="fork head"):
        handoff.verify(**args)
    args.update(source=source, head=copy_commit(git, args["tree"], args["base"], source))
    handoff.verify(**args)

    def replace(expected):
        git("push", "--force-with-lease=" + ref + ":" + expected, ".", args["head"] + ":" + ref)

    with pytest.raises(subprocess.CalledProcessError):
        replace(args["base"])
    assert git("rev-parse", ref) == old
    git("config", "receive.denyNonFastForwards", "true")
    with pytest.raises(subprocess.CalledProcessError):
        replace(old)
    assert git("rev-parse", ref) == old
    git("config", "receive.denyNonFastForwards", "false")
    replace(old)
    assert git("rev-parse", ref) == args["head"]
