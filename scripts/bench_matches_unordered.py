#!/usr/bin/env python3
"""Times `runner/run_vectors.py`'s `matches_unordered` over the real corpus.

Scenario: `026-room-joined-peers-reversed`.
The scale is every `room.joined` frame in `vectors/026-full-room-refuses-join.json`
(127 frames, 8128 peer objects in total, roster sizes 1 to 127).
`events.json` promises no order for `peers`, so the wire roster here is the
vector's own roster in reverse order, with each `$name` placeholder replaced
by the deterministic value `p-<name>` that a wire frame would carry.
Every repetition checks the result: the bindings after the match must map
each placeholder name to exactly that value, or the bench exits nonzero.

Run from the repository root:

    python3 scripts/bench_matches_unordered.py [--reps N]
"""

from __future__ import annotations

import argparse
import copy
import json
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runner"))

import run_vectors  # noqa: E402


def substituted(value: object) -> object:
    """The wire form of a vector value: placeholders become their bound values."""
    if isinstance(value, str) and value.startswith("$"):
        return "p-" + value[1:]
    if isinstance(value, dict):
        return {member: substituted(entry) for member, entry in value.items()}
    if isinstance(value, list):
        return [substituted(entry) for entry in value]
    return value


def expected_named(peers: list) -> dict[str, str]:
    """The bindings a correct match of this roster must produce."""
    named: dict[str, str] = {}

    def walk(value: object) -> None:
        if isinstance(value, str) and value.startswith("$") and value != "$_":
            named[value] = "p-" + value[1:]
        elif isinstance(value, dict):
            for entry in value.values():
                walk(entry)
        elif isinstance(value, list):
            for entry in value:
                walk(entry)

    walk(peers)
    return named


def load_frames() -> list[tuple[list, list, dict[str, str]]]:
    document = json.loads(
        (ROOT / "vectors" / "026-full-room-refuses-join.json").read_text()
    )
    frames = []
    for step in document["steps"]:
        if step.get("op") != "expect":
            continue
        frame = json.loads(step["text"])
        if frame.get("event") != "room.joined":
            continue
        peers = frame["params"]["peers"]
        wire = list(reversed(substituted(peers)))
        frames.append((peers, wire, expected_named(peers)))
    return frames


def prepare(frames: list[tuple[list, list, dict[str, str]]]) -> list:
    """Fresh mutable rosters, made outside the timed section each repetition."""
    return [(copy.deepcopy(want), wire, named) for want, wire, named in frames]


def run_once(prepared: list) -> list:
    """Matches every roster once, returning the bindings for the untimed check."""
    all_bindings = []
    for want, wire, named in prepared:
        bindings = run_vectors.Bindings()
        run_vectors.matches_unordered(want, wire, bindings)
        all_bindings.append(bindings)
    return all_bindings


def verify(prepared: list, all_bindings: list) -> None:
    """The untimed check: bindings and matched counts must be exactly right."""
    for (want, wire, named), bindings in zip(prepared, all_bindings):
        if bindings.named != named:
            raise SystemExit(f"wrong bindings: {bindings.named!r} != {named!r}")
        matched = sum(
            1
            for peer in want
            for value in peer.values()
            if isinstance(value, str) and value.startswith("$")
        )
        if len(bindings.matched) != matched:
            raise SystemExit(
                f"matched {len(bindings.matched)} values, placeholders in the roster {matched}"
            )

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reps", type=int, default=7, help="timed repetitions")
    args = parser.parse_args()

    frames = load_frames()
    total_peers = sum(len(wire) for _, wire, _ in frames)
    print(
        f"scenario       026-room-joined-peers-reversed\n"
        f"scale          {len(frames)} room.joined frames, {total_peers} peer objects, "
        f"wire order reversed"
    )
    times = []
    for rep in range(args.reps):
        prepared = prepare(frames)
        start = time.perf_counter()
        results = run_once(prepared)
        elapsed = time.perf_counter() - start
        verify(prepared, results)
        times.append(elapsed)
        print(f"rep {rep + 1}         {elapsed:.4f}s")
    print(f"median         {statistics.median(times):.4f}s over {args.reps} reps")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
