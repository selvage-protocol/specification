#!/usr/bin/env python3
"""Checks the binary decoder without a server: the code the replay half leans on.

CI cannot build a `selvaged`, so `run_vectors.py --schema-only` exercises none of the
y-protocols decoder. These two checks do, straight from the vectors: the frames vector
009 applies rebuild the text it then asserts, and every `frame` description in vector
010 matches the bytes the peer sent.
"""

from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import yprotocols  # noqa: E402

VECTOR_DIR = pathlib.Path(__file__).resolve().parent.parent / "vectors"


def load(vector_id: str) -> dict:
    for path in sorted(VECTOR_DIR.glob("*.json")):
        vector = json.loads(path.read_text())
        if vector["id"] == vector_id:
            return vector
    raise AssertionError(f"no vector {vector_id}")


def hex_bytes(text: str) -> bytes:
    return bytes(int(byte, 16) for byte in text.split())


class TestReplica(unittest.TestCase):
    def test_vector_009_rebuilds_the_text_it_asserts(self) -> None:
        vector = load("009")
        replica = yprotocols.Replica()
        for step in vector["steps"]:
            if (
                step["op"] in ("sendBinary", "expectBinary")
                and step.get("apply")
                and step["conn"] == "guest"
            ):
                replica.apply(hex_bytes(step["hex"]))

        self.assertEqual(replica.text_at("src/main.rs"), "!a😀bXc")
        self.assertEqual(replica.state(), ((1, 6), (2, 1)))

    def replica_for(self, conn: str) -> yprotocols.Replica:
        vector = load("009")
        replica = yprotocols.Replica()
        for step in vector["steps"]:
            if (
                step["op"] in ("sendBinary", "expectBinary")
                and step.get("apply")
                and step["conn"] == conn
            ):
                replica.apply(hex_bytes(step["hex"]))
        return replica

    def test_both_roles_rebuild_the_same_text(self) -> None:
        # The guest and the host apply the same three payloads from opposite sides of
        # each exchange; both replicas must converge on the asserted text and state.
        # `expectSameState` pins this on the wire, this pins it in the decoder's reader.
        host = self.replica_for("host")
        guest = self.replica_for("guest")
        self.assertEqual(host.text_at("src/main.rs"), "!a😀bXc")
        self.assertEqual(host.state(), ((1, 6), (2, 1)))
        self.assertEqual(host.text_at("src/main.rs"), guest.text_at("src/main.rs"))
        self.assertEqual(host.state(), guest.state())


class TestUpdateItems(unittest.TestCase):
    """Every apply-payload of 009 decodes to the items the Replica integrates.

    The text tests pin the outcome; these pin the reading — client, clock, length,
    kind and linkage — so a decoder that misplaces an origin or miscounts a UTF-16
    length still fails.
    """

    def decoded(self) -> list[tuple[str, int, list[tuple]]]:
        vector = load("009")
        out = []
        for step in vector["steps"]:
            if step.get("apply"):
                message = yprotocols.decode_message(hex_bytes(step["hex"]))
                self.assertIsInstance(message, yprotocols.SyncMessage)
                out.append(
                    (
                        step["conn"],
                        message.subtype,
                        [
                            (
                                item.client,
                                item.clock,
                                item.length,
                                item.kind,
                                item.text,
                                item.origin,
                                item.right,
                                item.parent,
                            )
                            for item in yprotocols.decode_update(message.payload)
                        ],
                    )
                )
        return out

    def test_both_roles_apply_the_same_item_streams(self) -> None:
        decoded = self.decoded()
        self.assertEqual(len(decoded), 6, "009 applies three payloads on each side")
        host = [entry for entry in decoded if entry[0] == "host"]
        guest = [entry for entry in decoded if entry[0] == "guest"]
        self.assertEqual([entry[1:] for entry in host], [entry[1:] for entry in guest])

    def test_the_payloads_decode_to_their_items(self) -> None:
        seen = {(subtype, tuple(items)) for _, subtype, items in self.decoded()}
        self.assertIn(
            (1, ((1, 0, 5, "String", "a😀bc", None, None, "src/main.rs"),)),
            seen,
        )
        self.assertIn(
            (2, ((1, 5, 1, "String", "X", (1, 3), (1, 4), None),)),
            seen,
        )
        self.assertIn(
            (2, ((2, 0, 1, "String", "!", None, (1, 0), None),)),
            seen,
        )

    def test_an_unknown_content_ref_is_a_decode_error(self) -> None:
        # One struct, client 1, clock 0, origin and right present so no parent is read,
        # then content ref 7, which this reader does not know.
        with self.assertRaises(yprotocols.DecodeError):
            yprotocols.decode_update(bytes([1, 1, 1, 0, 0xC7, 1, 0, 1, 0]))

    def test_gc_structs_are_skipped(self) -> None:
        # A GC run of length 3, then the string it leaves the clock after: only the
        # string is an item, starting where the run ended.
        items = yprotocols.decode_update(
            bytes([1, 2, 1, 0, 0x00, 0x03, 0x04, 0x01, 0x01]) + b"p" + bytes([0x02]) + b"hi"
        )
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(
            (item.client, item.clock, item.length, item.kind, item.text, item.parent),
            (1, 3, 2, "String", "hi", "p"),
        )


class TestAwareness(unittest.TestCase):
    def test_vector_010_descriptions_match_the_sent_bytes(self) -> None:
        vector = load("010")
        import run_vectors

        checked = 0
        sent: str | None = None
        for step in vector["steps"]:
            if step["op"] == "sendBinary":
                sent = step["hex"]
            if step["op"] == "expectBinary" and "frame" in step:
                self.assertIsNotNone(sent, "a frame description before any send")
                run_vectors.check_frame_spec(step["frame"], hex_bytes(sent))
                checked += 1
        self.assertEqual(checked, 2, "vector 010 describes two frames")


class TestCarriesContent(unittest.TestCase):
    """The whole-stream content scan, over the message types `yrs` defines."""

    def test_a_leading_request_does_not_hide_the_update_behind_it(self) -> None:
        # SyncStep1 (type 0, sub-type 0, one-byte empty state vector), then an update.
        self.assertTrue(yprotocols.carries_content(bytes([0, 0, 1, 0, 0, 2, 0])))

    def test_a_lone_request_is_not_content(self) -> None:
        self.assertFalse(yprotocols.carries_content(bytes([0, 0, 1, 0])))

    def test_an_auth_message_does_not_hide_the_update_behind_it(self) -> None:
        # Auth is a status varint (granted, `02 01`), not a length-prefixed buffer: a walk
        # that reads it as one loses alignment and misses the update.
        self.assertTrue(yprotocols.carries_content(bytes([2, 1, 0, 2, 0])))

    def test_a_truncated_message_returns_what_it_saw(self) -> None:
        self.assertTrue(yprotocols.carries_content(bytes([0, 2, 0, 0, 0])))
        self.assertFalse(yprotocols.carries_content(bytes([0, 0])))


class TestDecodeStream(unittest.TestCase):
    """`PROTOCOL.md` §7: an auth message and an awareness query are read and ignored."""

    def test_an_auth_message_is_read_and_the_stream_goes_on(self) -> None:
        # Denied with the reason "x", granted, a query, then an update.
        frame = bytes([2, 0, 1, ord("x"), 2, 1, 3, 0, 2, 0])
        messages = yprotocols.decode_stream(frame)
        self.assertEqual(len(messages), 1)
        self.assertIsInstance(messages[0], yprotocols.SyncMessage)

    def test_an_auth_reason_that_is_not_utf8_raises(self) -> None:
        # Denied, with a one-byte reason that is a lone continuation byte.
        with self.assertRaises(yprotocols.DecodeError):
            yprotocols.decode_stream(bytes([2, 0, 1, 0x80]))

    def test_an_undefined_message_type_raises(self) -> None:
        with self.assertRaises(yprotocols.DecodeError):
            yprotocols.decode_stream(bytes([0, 0, 1, 0, 4, 0]))


class TestStreamProperty(unittest.TestCase):
    """Property: a generated stream decodes to exactly its sync and awareness messages,
    in order, and `carries_content` agrees with that reading on every byte string the
    decoder accepts. On bytes it refuses, no exception but `DecodeError` may escape:
    `sealed.py` catches only that type around `decode_stream`.

    The fixed examples above pin each message type alone. Three fixes were alignment
    bugs between walkers of the same stream: `fce955d` read only the first message, so
    content behind a SyncStep1 was missed; `789928e` refused the auth and query
    messages a stream may carry between sync messages; `8429df0` let a non-UTF-8
    string escape as `UnicodeDecodeError`. A stream generator interleaving every
    message type, plus truncations of the result, is the shape that catches all
    three at once, which no single fixed frame does.

    The encoder here is written from the wire table, not imported from the module
    under test, so a shared misunderstanding cannot cancel out.
    """

    def test_stream_round_trip_and_content_agree(self) -> None:
        from hypothesis import given, settings
        from hypothesis import strategies as st

        def varuint(value: int) -> bytes:
            out = bytearray()
            while value > 0x7F:
                out.append((value & 0x7F) | 0x80)
                value >>= 7
            out.append(value)
            return bytes(out)

        def varbytes(data: bytes) -> bytes:
            return varuint(len(data)) + data

        def varstring(text: str) -> bytes:
            return varbytes(text.encode("utf-8"))

        def encode(message: tuple) -> bytes:
            kind = message[0]
            if kind == "sync":
                return varuint(0) + varuint(message[1]) + varbytes(message[2])
            if kind == "aware":
                body = varuint(len(message[1])) + b"".join(
                    varuint(client) + varuint(clock) + varstring(state)
                    for client, clock, state in message[1]
                )
                return varuint(1) + varbytes(body)
            if kind == "auth":
                return varuint(2) + varuint(message[1]) + (
                    varstring(message[2]) if len(message) > 2 else b""
                )
            return varuint(3)

        def expected(messages: list[tuple]) -> list:
            out = []
            for message in messages:
                if message[0] == "sync":
                    out.append(yprotocols.SyncMessage(message[1], message[2]))
                elif message[0] == "aware":
                    out.append(
                        yprotocols.AwarenessMessage(
                            [
                                yprotocols.AwarenessEntry(client, clock, state)
                                for client, clock, state in message[1]
                            ]
                        )
                    )
            return out

        sync = st.builds(
            lambda subtype, payload: ("sync", subtype, payload),
            st.sampled_from([0, 1, 2, 3, 99]),
            st.binary(max_size=32),
        )
        aware = st.builds(
            lambda entries: ("aware", entries),
            st.lists(
                st.tuples(
                    st.integers(0, 2**63),
                    st.integers(0, 100),
                    st.text(max_size=8),
                ),
                max_size=3,
            ),
        )
        auth = st.one_of(
            st.just(("auth", 1)),
            st.builds(lambda reason: ("auth", 0, reason), st.text(max_size=8)),
        )
        messages = st.lists(st.one_of(sync, aware, auth, st.just(("query",))), max_size=6)

        @given(messages, st.binary(max_size=32))
        @settings(derandomize=True, database=None, deadline=None, max_examples=200)
        def run(msgs: list[tuple], junk: bytes) -> None:
            frame = b"".join(encode(message) for message in msgs)
            decoded = yprotocols.decode_stream(frame)
            if decoded != expected(msgs):
                raise AssertionError(f"stream decoded to {decoded}, expected {expected(msgs)}")
            want_content = any(
                message[0] == "sync" and message[1] in (1, 2) for message in msgs
            )
            if yprotocols.carries_content(frame) != want_content:
                raise AssertionError(f"carries_content({frame.hex()}) != {want_content}")
            # Every truncation, and the frame with junk behind it: either the
            # decoder refuses with DecodeError alone, or it returns a reading
            # carries_content must agree with.
            flipped = {
                frame[:at] + bytes([replacement]) + frame[at + 1 :]
                for at in range(len(frame))
                for replacement in (0x80, frame[at] ^ 0xFF)
            }
            for mutated in [frame[:cut] for cut in range(len(frame))] + [frame + junk] + sorted(flipped):
                try:
                    got = yprotocols.decode_stream(mutated)
                except yprotocols.DecodeError:
                    continue
                agrees = any(
                    isinstance(item, yprotocols.SyncMessage) and item.subtype in (1, 2)
                    for item in got
                )
                if yprotocols.carries_content(mutated) != agrees:
                    raise AssertionError(
                        f"carries_content disagrees with decode_stream on {mutated.hex()}"
                    )

        run()


if __name__ == "__main__":
    unittest.main()
