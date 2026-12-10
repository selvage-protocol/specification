#!/usr/bin/env python3
"""Checks the workflows that gate this repository.

One rule lives here, about something this repository cannot observe by
running its own tests:

- **Every `uses:` is pinned to a commit sha**, with the release it is in a comment. A tag
  is a mutable ref: `actions/checkout@v7.0.1` is resolved on the runner, so whoever can
  move the tag decides what runs in a job that holds a token. `release.yml` is the one
  that matters most — it carries `contents: write` and pushes the tag — but `validate.yml`
  runs on every pull request, and a pull request is where a wrong revision would be tested
  and merged. The pin is shape and agreement rather than identity: whether the sha really
  is that release is checked against the tag by hand (`gh api repos/<owner>/<repo>/git/ref/
  tags/<tag>`, whose `.object.sha` is the value a `uses:` must carry), because this check
  runs where the network does not reach.

The scan is line-based on purpose: the flake's Python has no YAML parser, and the
relationship is readable without one: a `uses:` line.
It fails when it reaches no workflow file and no `uses:` line, so a scan that found nothing
cannot read as a clean tree.

Run it from the repository root:

    python3 scripts/check-workflows.py

It takes an optional directory to scan instead, which is how the failure is demonstrated
against a tree whose pins are not yet fixed.
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW_DIR = pathlib.Path(".github") / "workflows"
# `- uses: <ref> # <comment>`, with or without the list dash. Deliberately loose about
# what follows the colon: a `uses:` line this did not recognise would be a line the scan
# never checked, so the rest of the line is parsed here rather than matched, and a line
# that names nothing is a failure instead of a skip.
USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(?P<rest>.*?)\s*$")
SHA = re.compile(r"^[0-9a-f]{40}$")
RELEASE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")

CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"

FAILURES: list[str] = []


def fail(where: str, problem: str) -> None:
    FAILURES.append(f"{where}: {problem}")


def workflow_files(root: pathlib.Path) -> list[pathlib.Path]:
    directory = root / WORKFLOW_DIR
    return sorted(
        [*directory.glob("*.yml"), *directory.glob("*.yaml")] if directory.is_dir() else []
    )


def reference_problems(
    at: str, ref: str, comment: str | None, pins: dict[str, tuple[str, str]]
) -> list[str]:
    """What is wrong with one `uses:` reference, as a list of problems.

    The rule the scan applies to every line: nothing to pin for a reference to this
    repository, and a full commit sha with the release it is in a comment for anything
    else. `$/<path>` is this repository at the running commit, which is
    why it carries no pin and no `@ref`, and a bare `$/` names nothing at all. The comment is
    the text after `#`, whose first word has to be the release; a note after it is allowed.
    """
    if not ref:
        return ["`uses:` names nothing"]
    if ref.startswith("./"):
        return []
    if ref.startswith("$/"):
        if len(ref) > 2 and "@" not in ref:
            return []
        return [f"`{ref}` is a self-repository reference: it is `$/<path>`, with no `@ref`"]
    action, _, revision = ref.partition("@")
    if not revision:
        return [f"`{ref}` names no revision"]
    if not SHA.fullmatch(revision):
        return [
            f"`{ref}` is not pinned to a commit sha: a tag is a mutable ref, and the pin is "
            f"what a runner resolves"
        ]
    words = comment.split() if comment else []
    label = words[0] if words else None
    problems = []
    if label is None or not RELEASE.fullmatch(label):
        problems.append(
            f"`{ref}` has no `# v<major>.<minor>.<patch>` comment saying which release the "
            f"sha is"
        )
    earlier = pins.setdefault(action, (revision, at))
    if earlier[0] != revision:
        problems.append(
            f"`{action}` is pinned to …{revision[-8:]} here and to …{earlier[0][-8:]} at "
            f"{earlier[1]}: one action, one pin"
        )
    return problems


def check_shape_drift() -> int:
    """Drives the one-action-one-pin rule over a drifted pair, returning how many values ran."""
    pins: dict[str, tuple[str, str]] = {}
    reference_problems("a.yml:1", CHECKOUT, "v7.0.1", pins)
    other = "actions/checkout@" + "9" * 40
    second = reference_problems("b.yml:1", other, "v7.0.2", pins)
    if not second:
        fail("probe", "one action at two revisions is not reported")
    return 2


def check_pins(root: pathlib.Path) -> int:
    """Checks every `uses:` in the workflows, and that they agree, returning how many."""
    files = workflow_files(root)
    if not files:
        fail(f"{WORKFLOW_DIR}", "no workflow file: the scan would report a clean tree")
        return 0
    pins: dict[str, tuple[str, str]] = {}
    seen = 0
    for path in files:
        where = path.relative_to(root)
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            match = USES.match(line)
            if match is None:
                continue
            seen += 1
            at = f"{where}:{number}"
            ref, _, comment = match.group("rest").partition("#")
            for problem in reference_problems(at, ref.strip(), comment, pins):
                fail(at, problem)
    if seen == 0:
        fail(f"{WORKFLOW_DIR}", "no `uses:` line: the scan would report a clean tree")
    return seen


def main(argv: list[str]) -> int:
    root = pathlib.Path(argv[1]).resolve() if len(argv) > 1 else ROOT
    pins = check_pins(root)
    drift = check_shape_drift()
    for problem in FAILURES:
        print(f"FAIL           {problem}")
    print(
        f"workflows      {pins} `uses:` lines checked, {drift} shape-drift values"
    )
    print(f"result         {'FAIL' if FAILURES else 'OK'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
