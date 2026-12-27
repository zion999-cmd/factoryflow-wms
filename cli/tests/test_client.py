import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ffwms.client import Client, Failure, origin, save


class Connect(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        env = patch.dict(os.environ, {"FFWMS_HOME": d.name}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        save("http://127.0.0.1:18365", {"access_token": "example"})
        self.path = Path(d.name) / "connection.json"

    def test_strict_origin_and_permissions(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(Client().token, "example")
        for value in ("http://somewhere", "https://bob:password@test", "http://localhost/foo"):
            with self.assertRaises(ValueError):
                origin(value)
        with patch.dict(os.environ, FFWMS_URL="https://example.org"):
            self.assertIsNone(Client().token)
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            Client()

    def test_response_lost_queries_original_before_replay(self):
        client = Client()
        spec = dict(side_effect_level="write", completion_semantics="sync")
        ok = dict(status="succeeded", replayed=True)
        lost = Failure("TRANSPORT", "lost", "unknown")
        with patch.object(client, "call", side_effect=[spec, lost, spec,
                          {"capability_id": "CAP-MD-012"}, ok]) as call:
            with self.assertRaises(Failure) as observed:
                client.invoke("CAP-MD-012", {}, ref="same")
            self.assertEqual(observed.exception.data["status"], "unknown")
            self.assertEqual(observed.exception.data["command_ref"], "same")
            self.assertTrue(client.invoke("CAP-MD-012", {}, ref="same", recover=True)["replayed"])
            self.assertEqual(call.call_args_list[-2].args, ("/commands/same",))
            self.assertEqual(call.call_args_list[-1].args[1]["command_ref"], "same")

    def test_accepted_is_not_complete(self):
        client = Client()
        with patch.object(client, "call", side_effect=[
            dict(side_effect_level="write", completion_semantics="accepted"), dict(status="succeeded")]):
            self.assertEqual(client.invoke("CAP-OUT-001", {})["status"], "running")

    def test_unexpected_error_body_does_not_echo_token(self):
        with patch("ffwms.client.HTTPConnection") as transport:
            res = transport.return_value.getresponse.return_value
            res.status = 403
            res.read.return_value = json.dumps({"error": "DENIED", "message": "denied"}).encode()
            with self.assertRaises(Failure) as observed:
                Client().call("/auth/me")
            self.assertEqual(observed.exception.data["error"]["code"], "DENIED")
            self.assertNotIn("example", str(observed.exception.data))
