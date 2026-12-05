"""Verify that restart confirmation works with populated model settings."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Thread
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))
from local_health import read_running_status
from server import APP_ID, APP_VERSION, LocalServer


STATUS = {"app": "voice-compare.windows", "version": "1.2.0", "fixture": False}


def json_reply(payload, status=200):
    return status, json.dumps(payload).encode("utf-8")


@contextmanager
def serve(server):
    with server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def endpoint(routes):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            status, body = routes.get(self.path, (404, b""))
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

        def log_message(self, *_):
            pass

    with serve(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as port:
        yield port, requests


class StartupHealth(unittest.TestCase):
    def test_application_health_does_not_calculate_model_choices(self):
        server = LocalServer(0, fixture=True)
        with patch.object(server, "model_status", wraps=server.model_status) as model_status, serve(server) as port:
            self.assertEqual(
                read_running_status(port),
                {"app": APP_ID, "version": APP_VERSION, "fixture": True},
            )
            model_status.assert_not_called()

    def test_uses_lightweight_health_when_available(self):
        with endpoint({"/api/health": json_reply(STATUS)}) as (port, requests):
            self.assertEqual(read_running_status(port), STATUS)
            self.assertEqual(requests, ["/api/health"])

    def test_reads_complete_legacy_status_with_model_catalog(self):
        legacy_status = json_reply({
            **STATUS,
            "modelChoices": {"direct": [f"model-{index:04d}-long-id" for index in range(300)]},
        })
        self.assertGreater(len(legacy_status[1]), 4096)
        with endpoint({"/api/status": legacy_status}) as (port, requests):
            actual = read_running_status(port)
            self.assertIsNotNone(actual)
            self.assertEqual({key: actual[key] for key in STATUS}, STATUS)
            self.assertEqual(requests, ["/api/health", "/api/status"])

    def test_fallback_only_when_route_is_missing(self):
        for status in (403, 500):
            with self.subTest(status=status), endpoint({
                "/api/health": json_reply({}, status),
                "/api/status": json_reply(STATUS),
            }) as (port, requests):
                self.assertIsNone(read_running_status(port))
                self.assertEqual(requests, ["/api/health"])

    def test_rejects_invalid_health(self):
        for invalid in (
            (200, b'{"app":'),
            json_reply([STATUS]),
            json_reply({**STATUS, "app": "different-app"}),
            json_reply({**STATUS, "version": 12}),
            json_reply({**STATUS, "fixture": "false"}),
        ):
            with self.subTest(invalid=invalid), endpoint({
                "/api/health": invalid,
                "/api/status": json_reply(STATUS),
            }) as (port, requests):
                self.assertIsNone(read_running_status(port))
                self.assertEqual(requests, ["/api/health"])

    def test_rejects_oversized_legacy_status(self):
        oversized = json_reply({**STATUS, "unexpected": "x" * (1024 * 1024)})
        with endpoint({"/api/status": oversized}) as (port, requests):
            self.assertIsNone(read_running_status(port))
            self.assertEqual(requests, ["/api/health", "/api/status"])


if __name__ == "__main__":
    unittest.main()
