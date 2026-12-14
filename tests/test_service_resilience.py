"""Offline release checks for account settings, local HTTP and interruption safety."""

import json
import os
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))

import server
from model_catalog import load_model_cache
from reply_modes import DEFAULT_PROMPTS, ReplyModes
from usage import UsageStore
from windows_settings import WindowsIntegration


@contextmanager
def running(instance):
    worker = threading.Thread(target=instance.serve_forever, kwargs={"poll_interval": 0.01})
    worker.start()
    try:
        yield
    finally:
        instance.shutdown()
        worker.join(2)


class ServiceChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        env = patch.dict(os.environ, {"LOCALAPPDATA": tmp.name, "OPENAI_API_KEY": "", "DEEPSEEK_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)

    @staticmethod
    def request(instance, path, body=None, headers=None):
        with closing(HTTPConnection("127.0.0.1", instance.server_port, timeout=3)) as link:
            link.request("POST" if body is not None else "GET", path, body=body, headers=headers or {})
            with link.getresponse() as res:
                return res.status, res.headers, res.read()

    def test_private_routes_require_the_same_desktop_session(self):
        with server.LocalServer(0, True) as service, running(service):
            service.session_token = secrets.token_urlsafe(32)
            good = {"X-Sayso-Session": service.session_token}
            for path in ("/api/status", "/api/windows/events", "/api/reply-modes", "/api/usage"):
                self.assertEqual(self.request(service, path)[0], 403)
                self.assertEqual(self.request(service, path, headers=good)[0], 200)
            self.assertEqual(self.request(service, "/api/health")[0], 200)
            self.assertEqual(self.request(service, "/api/dictation/settings", b"{}")[0], 403)
            self.assertEqual(self.request(service, "/api/status", headers={**good, "Origin": "https://example.org"})[0], 403)
            self.assertEqual(self.request(service, "/api/status", headers={**good, "Host": "example.org"})[0], 403)
            _, headers, html = self.request(service, "/")
            self.assertNotIn(service.session_token.encode(), html)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            service.session_token = secrets.token_urlsafe(32)
            self.assertEqual(self.request(service, "/api/status", headers=good)[0], 403)

    def test_bad_json_recovers_and_releases_audio_slot(self):
        with server.LocalServer(0, True) as service, running(service):
            for body in (b'{"a":', b"[" * 1500 + b"]" * 1500, b"null",
                         b'{"format":"wav","audio":"","vocabulary":"\\ud800"}'):
                code, _, raw = self.request(service, "/api/voice", body, {"Content-Type": "application/json"})
                self.assertEqual(code, 400)
                self.assertTrue(json.loads(raw)["error"])
                self.assertTrue(service.compare_slot.acquire(blocking=False))
                service.compare_slot.release()
            self.assertEqual(self.request(service, "/api/status")[0], 200)

    def test_invalid_catalog_does_not_hide_other_preferences(self):
        path = self.profile / "models.sqlite3"
        options = server.discover_models([{"id": "gpt-4.1"}, {"id": "gpt-transcribe"}])
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE catalogs(identity TEXT PRIMARY KEY, choices TEXT)")
            db.executemany("INSERT INTO catalogs VALUES (?,?)", [
                ("a", "{"), ("b", json.dumps(options)), ("c", "[]"),
                ("d", json.dumps({**options, "direct": [None]})),
            ])
            db.execute("CREATE TABLE provider_preferences(feature TEXT, name TEXT, value TEXT)")
            db.execute("INSERT INTO provider_preferences VALUES ('dictation', 'provider', 'deepseek')")
        snapshot = path.read_bytes()
        cache = load_model_cache(path)
        self.assertEqual(cache.catalogs, {"b": options})
        self.assertEqual(cache.preferences["dictation"]["provider"], "deepseek")
        self.assertEqual(path.read_bytes(), snapshot)

    def test_damaged_model_database_preserved_and_no_upstream_call(self):
        path = self.profile / "Shenggao" / "models.sqlite3"
        path.parent.mkdir()
        path.write_bytes(b"not a valid sqlite database")
        with server.LocalServer(0, False) as service, running(service), patch.object(server, "upstream_request") as upstream:
            self.assertTrue(json.loads(self.request(service, "/api/status")[2])["modelStorageError"])
            self.assertEqual(self.request(service, "/api/voice", b"{}", {"Content-Type": "application/json"})[0], 503)
            with self.assertRaises(server.RequestError):
                service.translate_selection("sample")
            upstream.assert_not_called()
            self.assertEqual(self.request(service, "/api/health")[0], 200)
        self.assertEqual(path.read_bytes(), b"not a valid sqlite database")

    def test_failed_catalog_write_preserves_working_credential(self):
        with server.LocalServer(0, False) as service:
            creds = service.credentials
            creds.saved, creds.verified = secrets.token_hex(10), True
            previous = creds.saved
            proof = creds.proof(secrets.token_hex(10), creds.generation, True, server.discover_models([]))
            self.addCleanup(creds._invalidate)
            with patch.object(creds.file, "write") as write, patch.object(
                service, "_save_catalog", side_effect=server.RequestError(500, "unavailable")
            ), self.assertRaises(server.RequestError):
                service.update_credentials({"action": "confirm", "proof": proof})
            write.assert_not_called()
            self.assertTrue(creds.verified and creds.saved == previous)

    def test_verification_cannot_be_accepted_twice_or_after_rejection(self):
        creds = server.Credentials(False)
        self.addCleanup(creds._invalidate)
        token = secrets.token_hex(16)
        proof = creds.proof(token, creds.generation, True)
        with patch.object(creds.file, "write") as write:
            with self.assertRaises(server.RequestError):
                creds.update({"action": "confirm", "proof": "无效"})
            self.assertTrue(creds.update({"action": "confirm", "proof": proof})["keyVerified"])
            with self.assertRaises(server.RequestError):
                creds.update({"action": "confirm", "proof": proof})
            write.side_effect = PermissionError
            rejected = creds.proof(token, creds.generation, True)
            creds.reject(token, creds.generation)
            self.assertFalse(creds.status()["keyVerified"])
            self.assertIn("credentialError", creds.status())
            with self.assertRaises(server.RequestError):
                creds.update({"action": "confirm", "proof": rejected})
            write.side_effect = None
            new = creds.proof(token, creds.generation, True)
            self.assertNotIn("credentialError", creds.update({"action": "confirm", "proof": new}))

    def test_bad_prompt_rows_do_not_hide_valid_modes_or_rewrite_the_database(self):
        path = self.profile / "modes.sqlite3"
        modes = ReplyModes(path)
        modes.save_prompt("normal", "保留这条提示词")
        with closing(sqlite3.connect(path)) as db, db:
            db.executemany("INSERT INTO reply_modes VALUES (?, ?)", [
                ("selected", "unknown"), ("romance", b"invalid"), ("debate", " " * 2000)
            ])
        snapshot = path.read_bytes()
        restored = ReplyModes(path)
        self.assertEqual(restored.snapshot(), {
            "mode": "normal", "prompts": {**DEFAULT_PROMPTS, "normal": "保留这条提示词"}
        })
        self.assertIn("保留这条提示词", restored.instruction())
        self.assertEqual(path.read_bytes(), snapshot)

    def test_provider_change_during_selection_does_not_send_text(self):
        with server.LocalServer(0, False) as service, patch.object(server, "upstream_request") as upstream:
            before = service.selection_translation_settings()
            service.save_selection_translation({"provider": "deepseek"})
            with self.assertRaisesRegex(server.RequestError, "设置已更改"):
                service.translate_selection("sample", expected_settings=before)
            upstream.assert_not_called()

    def test_audio_model_selection_does_not_build_menus(self):
        with server.LocalServer(0, True) as service:
            models = service.model_status()["models"]
            with patch.object(server, "model_menu_rank", side_effect=AssertionError("unnecessary sort")):
                self.assertEqual(service.selected_models(), models)

    def test_failed_upstream_payload_is_not_silent_audio(self):
        for payload in ({}, {"choices": []}, {"output": [{"type": "message", "content": [None]}]}):
            with patch.object(server, "openai_request", return_value=payload):
                for operation in (lambda: server.transcribe(b"", "wav", "", ""),
                                  lambda: server.polish_audio(b"", "wav", "", ""),
                                  lambda: server.generate_text("task", {}, "")):
                    result = server.route_result(operation, time.perf_counter())
                    self.assertIn("error", result)
                    self.assertNotIn("code", result)
        actual = server.route_result(lambda: "", time.perf_counter())
        self.assertEqual(actual["code"], "no_speech")

    def test_usage_commits_aggregate_and_counts_together(self):
        store = UsageStore()
        self.assertTrue(store.record("dictate", 37, 10))
        self.assertTrue(store.record("compare"))
        with closing(sqlite3.connect(store.path)) as db, db:
            db.execute("INSERT INTO daily_usage VALUES('invalid','dictate',11)")
        report = UsageStore().snapshot()
        self.assertEqual(report["days"], {report["today"]: {"dictate": 1, "compare": 1}})
        self.assertEqual(report["speech"], {"chars": 37, "seconds": 10})

    def test_unreadable_totals_do_not_break_calendar_or_json(self):
        store = UsageStore()
        self.assertTrue(store.record("dictate", 8, 5))
        for value in (float("inf"), -1, b"bad data"):
            with closing(sqlite3.connect(store.path)) as db, db:
                db.execute("UPDATE speech_totals SET seconds=?", (value,))
            report = store.snapshot()
            self.assertEqual(report["days"][report["today"]]["dictate"], 1)
            self.assertIsNone(report["speech"])
            json.dumps(report, allow_nan=False)

    def test_long_poll_wakes_for_event_and_exit(self):
        integration = WindowsIntegration()
        result = []

        def receive():
            result.append(integration.events()["events"])

        thread = threading.Thread(target=receive)
        thread.start()
        integration._publish_shortcut(time.monotonic(), "dictate", None)
        thread.join(1)
        self.assertEqual(result, [[{"mode": "dictate", "anchor": None}]])
        thread = threading.Thread(target=receive)
        thread.start()
        integration.close()
        thread.join(1)
        self.assertEqual(result[-1], [])

    def test_reloaded_window_receives_first_key_even_when_old_poll_is_waiting(self):
        integration = WindowsIntegration()
        self.addCleanup(integration.close)
        waiting = threading.Event()
        results = []
        real_wait = integration._events_ready.wait_for

        def marked_wait(condition, timeout):
            waiting.set()
            return real_wait(condition, timeout=timeout)

        with patch.object(integration._events_ready, "wait_for", marked_wait):
            old = threading.Thread(target=lambda: results.append(integration.events()))
            old.start()
            self.assertTrue(waiting.wait(1))
            integration._set_shortcuts({})
            integration._publish_shortcut(time.monotonic(), "dictate", None)
            old.join(1)
        self.assertEqual(results, [{"events": []}])
        self.assertEqual(integration.events(), {"events": [{"mode": "dictate", "anchor": None}]})


if __name__ == "__main__":
    unittest.main()
