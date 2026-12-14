"""Read-only comparison of Git objects for an ordinary Step 24 fork handoff.

Run a trusted copy outside the candidate checkout. No fetch, checkout, signing,
approval or publishing. The caller must obtain live GitHub IDs independently.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path

# Changes to these inputs belong in a separate, owner-reviewed control PR.
CONTROL_DIRS = {".github", "tools"}
CONTROL_FILES = {"sonar-project.properties", "pyproject.toml", "uv.lock", ".python-version",
                 ".coveragerc", ".gitmodules", ".gitattributes", "uv.toml", "pytest.ini",
                 "setup.cfg", "tox.ini", "sitecustomize.py", "usercustomize.py",
                 "nuget.config", "packages.config", "packages.lock.json", "global.json", "project.assets.json"}
# CodeQL's C# build-mode none still restores solution dependencies.
RESTORE_SUFFIXES = (".sln", ".slnx", ".slnf", ".props", ".targets", ".rsp", ".nupkg")


def git(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        capture_output=True, check=True, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
    ).stdout


def controls(repo: Path, commit: str) -> dict[bytes, bytes]:
    """Keep raw paths, modes and blob IDs. Reject links and submodules."""
    result = {}
    seen = {}
    for entry in git(repo, "ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        if not meta.startswith((b"100644 blob ", b"100755 blob ")):
            raise ValueError("unreviewed file type")
        parts = path.decode("utf-8").casefold().split("/")
        for i, part in enumerate(parts, 1):
            key = tuple(parts[:i])
            spelling = path.split(b"/")[:i]
            if (not part or part.endswith((" ", ".")) or re.search(r'[\x00-\x1f\\:<>|"?*]', part)
                    or re.fullmatch(r"(?:\.git|git~\d+|aux|con|prn|nul|com\d|lpt\d)(?:\..*)?", part)
                    or seen.setdefault(key, spelling) != spelling):
                raise ValueError("ambiguous checkout path")
        if (parts[0] in CONTROL_DIRS or parts[-1] in CONTROL_FILES
                or parts[-1].endswith(RESTORE_SUFFIXES) or re.fullmatch(r".*\.[a-z]*proj", parts[-1])):
            result[path] = meta
    return result


def oid(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value) or value == "0" * 40:
        raise ValueError("expected full GitHub object IDs")
    return value


def transfer(repo, branch, base, head, *, source=None, credits=None):
    match = re.fullmatch(r"contrib/pr-([1-9][0-9]*)/[a-z0-9][a-z0-9_-]*", branch)
    if not match:
        raise ValueError("expected dedicated transfer branch")
    message = git(repo, "show", "-s", "--format=%B", head).decode().strip()
    trailers = message.split("\n\n")[-1].splitlines()
    expected = "Source-PR: https://github.com/theyur/spec-kit-ac/pull/" + match[1]
    if (len(trailers) < 4 or trailers[0] != expected or trailers[2] != "Source-Base: " + base
            or not trailers[1].startswith("Source-Head: ")
            or len(re.findall(r"(?im)^(?:source-(?:pr|head|base)|co-authored-by):", message)) != len(trailers)):
        raise ValueError("source trace mismatch")
    original = oid(trailers[1][13:])
    if original in (head, base) or (source is not None and original != source):
        raise ValueError("source trace mismatch")
    authors = trailers[3:]
    if (not all(re.fullmatch(r"Co-authored-by: [^<>]+ <[^<>\s@]+@[^<>\s@]+>", a) for a in authors)
            or len(set(authors)) != len(authors)
            or (credits is not None and sorted(authors) != sorted("Co-authored-by: " + c for c in credits))):
        raise ValueError("check contributor credits")
    if git(repo, "show", "-s", "--format=%P", head).strip() != base.encode():
        raise ValueError("credited transfer must be a single commit on master")
    if controls(repo, base) != controls(repo, head):
        raise ValueError("control changes need separate owner review")


def verify(repo: Path, *, base: str, source: str, head: str, tree: str, branch: str,
           credit: list[str], merge: str | None = None) -> None:
    """Compare the reviewed source, proposed transfer and optional GitHub test merge."""
    for value in [base, source, head, tree] + ([] if merge is None else [merge]):
        oid(value)

    def parents(oid: str) -> list[str]:
        if git(repo, "cat-file", "-t", oid).strip() != b"commit":
            raise ValueError("expected a commit")
        values = git(repo, "log", "-1", "--no-show-signature", "--no-notes", "--format=%T %P", oid).decode("ascii").split()
        if values[0] != tree:
            raise ValueError("tree differs from review")
        return values[1:]

    if git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("full history required")
    if git(repo, "show-ref", "--verify", "--hash", "refs/remotes/origin/master").strip() != base.encode():
        raise ValueError("destination changed")
    if git(repo, "show-ref", "--verify", "--hash", "refs/remotes/fork-review/source").strip() != source.encode():
        raise ValueError("fork head changed")
    parents(source)
    if source == base or git(repo, "cat-file", "-t", base).strip() != b"commit":
        raise ValueError("expected a distinct source based on master")
    git(repo, "merge-base", "--is-ancestor", base, source)
    # With current master as ancestor the prospective merge has the source tree.
    if source == head:
        raise ValueError("direct reuse prohibited")
    parents(head)
    transfer(repo, branch, base, head, source=source, credits=credit)
    if merge is not None and parents(merge) != [base, head]:
        raise ValueError("test merge parents differ")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    for field in ("base", "source", "head", "tree", "merge"):
        parser.add_argument("--" + field, required=field != "merge")
    parser.add_argument("--branch", required=True)
    parser.add_argument("--credit", action="append", required=True)
    args = parser.parse_args()
    try:
        verify(**vars(args))
    except subprocess.CalledProcessError:
        parser.exit(1, "STOP: verify local objects, refs and current master ancestry.\n")
    except (ValueError, OSError) as error:
        parser.exit(1, f"STOP: {error}\n")
    print(f"{args.branch} source={args.source} base={args.base} head={args.head} tree={args.tree}")
    print("Local objects match. Recheck both live PRs when applicable. Publication requires owner permission.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
