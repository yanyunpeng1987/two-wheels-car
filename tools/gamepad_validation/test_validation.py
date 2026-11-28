"""Synthetic self-tests only. No server, port, device or SWD access."""
import copy
import datetime as dt
import io
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch

import server


class Fixture:
    def __init__(self, base):
        self.e = server.Engine(base)
        self.t = 1800000000.0
        self.count = 0
        self.velocity = 3
        self.turn = 2
        self.source = {"deployment": str(base / "synthetic-deployment"), "path": "synthetic.json", "sha256": "synthetic"}

    def sample(self, axis=None, sign=1, button=0, channel=1, count=True, span=0.6):
        self.t += span
        self.count += 1 if count else 0
        channels = [{"channel": i, "accepted": self.count, "rawButtons": 0, "buttons": 0, "hat": 0, "lx": 0, "ly": 0, "rx": 0, "ry": 0, "raw": "synthetic"} for i in range(2)]
        if axis:
            channels[channel][axis] = sign * 127
        channels[channel]["buttons"] = button
        channels[channel]["rawButtons"] = next((s["rawMask"] for s in server.STEPS if s.get("mask") == button), 0)
        sample = {"capturedAt": dt.datetime.fromtimestamp(self.t, dt.timezone.utc).isoformat(), "tag": str(self.t), "profile": 4, "hostState": 11, "accepted": self.count * 2, "activeChannel": channel if axis or button else 255, "speedRequest": sign * 15 if axis == "ly" else 0, "turnRequest": sign * 160 if axis == "rx" else 0, "channels": channels, "gamepadInfo": dict(channels[channel]), "velocityLevel": self.velocity, "turnLevel": self.turn, "flagMove": 0}
        return sample

    def feed(self, **values):
        sample = self.sample(**values)
        self.e.accept(sample, self.source, self.t)
        return sample

    def start(self):
        self.feed()
        self.e.command("start", self.t)

    def stable(self, **values):
        for _ in range(7):
            self.feed(**values)

    def release(self):
        for _ in range(4):
            self.feed()

    def first_axis(self):
        self.start()
        self.stable()
        self.e.command("start", self.t)


class SnapshotReaderTests(unittest.TestCase):
    def test_portable_session_pointer(self):
        with tempfile.TemporaryDirectory() as tmp:
            deployment = Path(tmp).resolve() / "deployment"
            session = deployment / "sample-run"
            session.mkdir(parents=True)
            fixture = Fixture(session)
            sample = fixture.sample()
            (session / "latest-snapshot.json").write_text(json.dumps(sample), encoding="utf-8")
            pointer_file = deployment / "latest-path.txt"
            with patch.object(server, "DEPLOYMENT", deployment):
                for pointer in (session.name, str(session)):
                    with self.subTest(pointer=pointer):
                        pointer_file.write_text(pointer, encoding="utf-8")
                        actual, ref = server.read_latest()
                        self.assertEqual(actual, sample)
                        self.assertEqual(Path(ref["deployment"]), session)
                pointer_file.write_text("..", encoding="utf-8")
                with self.assertRaises(ValueError):
                    server.read_latest()


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synthetic-selftest-")
        self.fixture = Fixture(Path(self.temp.name))

    def tearDown(self):
        self.temp.cleanup()

    def test_complete_session(self):
        f = self.fixture
        f.start()
        f.stable()
        self.assertEqual(f.e.index, 1)
        for step in server.STEPS[1:]:
            f.e.command("start", f.t)
            if step["kind"] in ("axis", "poweroff"):
                f.stable(axis=step["axis"], sign=step["sign"])
            else:
                if step.get("level") == "velocityLevel":
                    f.velocity += step["delta"]
                if step.get("level") == "turnLevel":
                    f.turn += step["delta"]
                f.stable(button=step["mask"])
            if step["kind"] == "poweroff":
                self.assertEqual(f.e.phase, "await_off")
                f.e.command("confirm_off", f.t)
                for _ in range(4):
                    f.feed(count=False)
            else:
                self.assertEqual(f.e.phase, "release")
                f.release()
        self.assertEqual(f.e.phase, "complete")
        self.assertEqual(len(f.e.results), len(server.STEPS))
        self.assertEqual(f.e.channel, 1)
        self.assertEqual((f.velocity, f.turn), (3, 2))
        evidence = json.loads((f.e.folder / "evidence.json").read_text(encoding="utf-8"))
        self.assertTrue(evidence["readOnly"])
        self.assertTrue(evidence["results"][-1]["powerOffUserConfirmation"])
        self.assertEqual(len(evidence["notes"]), 4)
        self.assertGreater(len(evidence["samples"]), 60)

    def test_no_input_cannot_confirm_motion(self):
        f = self.fixture
        f.first_axis()
        f.stable()
        self.assertEqual(f.e.phase, "hold")
        self.assertIsNone(f.e.channel)

    def test_wrong_sign_or_request_rejected(self):
        f = self.fixture
        f.first_axis()
        f.stable(axis="ly", sign=-1)
        self.assertEqual(f.e.phase, "hold")
        for _ in range(8):
            sample = f.sample(axis="ly")
            sample["speedRequest"] = 0
            f.e.accept(sample, f.source, f.t)
        self.assertEqual(f.e.phase, "hold")

    def test_duplicate_snapshot_never_adds_duration(self):
        f = self.fixture
        f.first_axis()
        sample = f.feed(axis="ly")
        for _ in range(20):
            f.e.accept(sample, f.source, f.t + 0.05)
        self.assertEqual(f.e.progress["samples"], 1)
        self.assertEqual(f.e.phase, "hold")

    def test_stale_snapshot_clears_continuity(self):
        f = self.fixture
        f.first_axis()
        f.feed(axis="ly")
        f.feed(axis="ly")
        self.assertEqual(f.e.progress["samples"], 2)
        f.e.status(f.t + 2.1)
        self.assertEqual(f.e.progress["samples"], 0)
        f.feed(axis="ly", span=2.2)
        self.assertEqual(f.e.progress["samples"], 1)

    def test_unchanged_report_count_fails_held_input(self):
        f = self.fixture
        f.first_axis()
        f.stable(axis="ly", count=False)
        self.assertEqual(f.e.phase, "hold")
        self.assertEqual(f.e.progress["samples"], 0)

    def test_wrong_channel_after_lock_rejected(self):
        f = self.fixture
        f.first_axis()
        f.feed(axis="ly", channel=1)
        f.stable(axis="ly", channel=0)
        self.assertEqual(f.e.channel, 1)
        self.assertEqual(f.e.phase, "hold")

    def test_partial_release_does_not_finish(self):
        f = self.fixture
        f.first_axis()
        f.stable(axis="ly")
        self.assertEqual(f.e.phase, "release")
        f.feed()
        self.assertEqual(f.e.phase, "release")
        f.stable(axis="rx")
        self.assertEqual(f.e.phase, "release")

    def test_button_requires_level_change(self):
        f = self.fixture
        f.feed()
        f.e.index = next(i for i, step in enumerate(server.STEPS) if step["id"] == "l1")
        f.e.channel = 1
        f.e.command("start", f.t)
        f.stable(button=16384)
        self.assertEqual(f.e.phase, "hold")
        f.velocity = 4
        f.stable(button=16384)
        self.assertEqual(f.e.phase, "release")

    def test_shutdown_cannot_pass_initial_zero_or_before_confirmation(self):
        f = self.fixture
        f.feed()
        f.e.index = len(server.STEPS) - 1
        f.e.channel = 1
        f.e.command("start", f.t)
        with self.assertRaises(ValueError):
            f.e.command("confirm_off", f.t)
        f.stable()
        self.assertEqual(f.e.phase, "hold")
        f.stable(axis="ly")
        self.assertEqual(f.e.phase, "await_off")
        f.stable()
        self.assertEqual(f.e.phase, "await_off")
        self.assertEqual(len(f.e.results), 0)
        f.e.command("confirm_off", f.t)
        self.assertEqual(f.e.phase, "off_zero")
        f.feed(count=False)
        self.assertEqual(f.e.phase, "off_zero")
        for _ in range(3):
            f.feed(count=False)
        self.assertEqual(f.e.phase, "complete")

    def test_counter_rollback_is_latched(self):
        f = self.fixture
        f.first_axis()
        sample = f.sample()
        sample["channels"][0]["accepted"] = 0
        f.e.accept(sample, f.source, f.t)
        self.assertIsNotNone(f.e.fatal)
        f.feed()
        self.assertFalse(f.e.ready_input(f.t))

    def test_deployment_switch_is_latched(self):
        f = self.fixture
        f.start()
        source = dict(f.source, deployment="different-deployment")
        f.e.accept(f.sample(), source, f.t)
        self.assertIsNotNone(f.e.fatal)


class HttpTests(unittest.TestCase):
    def handler(self, path="/api/state", origin=None, host="127.0.0.1:8768", body=None):
        handler = server.Handler.__new__(server.Handler)
        handler.path = path
        handler.client_address = ("127.0.0.1", 50000)
        handler.headers = Message()
        handler.headers["Host"] = host
        if origin:
            handler.headers["Origin"] = origin
        if body is not None:
            payload = json.dumps(body).encode()
            handler.headers["Content-Type"] = "application/json"
            handler.headers["Content-Length"] = str(len(payload))
            handler.rfile = io.BytesIO(payload)
        handler.responses = []
        handler.reply = lambda *args: handler.responses.append(args)
        return handler

    def test_get_and_static_routes_without_listening(self):
        for route in ("/", "/app.js", "/style.css", "/api/state"):
            h = self.handler(route)
            h.do_GET()
            self.assertEqual(h.responses[0][0], 200)

    def test_unrecognized_host_rejected(self):
        h = self.handler(host="attacker.example:8768")
        h.do_GET()
        self.assertEqual(h.responses[0][0], 403)

    def test_post_without_or_cross_origin_rejected(self):
        for origin in (None, "http://evil.example"):
            h = self.handler("/api/action", origin=origin, body={"action": "start"})
            h.do_POST()
            self.assertEqual(h.responses[0][0], 403)

    def test_valid_origin_unknown_action_rejected(self):
        h = self.handler("/api/action", origin="http://127.0.0.1:8768", body={"action": "shell"})
        h.do_POST()
        self.assertEqual(h.responses[0][0], 400)

    def test_arbitrary_paths_unavailable(self):
        h = self.handler("/../../server.py")
        h.do_GET()
        self.assertEqual(h.responses[0][0], 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
