"""Loading and pinning the vector corpus, shared by both runners.

Both replays need the same three things: `schema/validate.py` loaded unchanged
for its checks and corpus pins, the vectors of one directory read and sorted
by id, and the corpus size pinned against the schema's count so a deleted
vector cannot replay green on less. The runners keep their own names for
these; what was copied between them lives here.
"""

import importlib.util
import json
import pathlib
import sys


def load_validate_module(schema_dir: pathlib.Path):
    """Loads `schema/validate.py` unchanged, for its checks and its corpus pins."""
    spec = importlib.util.spec_from_file_location(
        "selvage_schema_validate", schema_dir / "validate.py"
    )
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except ImportError as error:
        print(
            f"schema/validate.py needs jsonschema and referencing: {error}\n"
            "install them with `pip install jsonschema referencing`.",
            file=sys.stderr,
        )
        raise SystemExit(2) from error
    return module


def load_vectors(directory: pathlib.Path, error: type[Exception]) -> list[dict]:
    """Every vector in `directory`, sorted by id and tagged with its file name.

    A file that is not JSON fails as `error`, the caller's own corpus error.
    """
    vectors = []
    for path in sorted(directory.glob("*.json")):
        try:
            vector = json.loads(path.read_text())
        except json.JSONDecodeError as decode_error:
            raise error(f"{path.name} is not JSON: {decode_error}") from decode_error
        vector["_file"] = path.name
        vectors.append(vector)
    return sorted(vectors, key=lambda vector: vector.get("id", ""))


def check_corpus_size(
    vectors: list[dict],
    expected: int,
    error: type[Exception],
    noun: str,
    item: str,
) -> None:
    """Fails when the directory does not hold the corpus the pin describes.

    `expected` is `schema/validate.py`'s count — the count has one home there;
    this is the same pin where the replay runs.
    """
    if len(vectors) != expected:
        raise error(
            f"the directory holds {len(vectors)} {noun}, and this suite pins "
            f"{expected}: adding or removing {item} is a deliberate edit"
        )
