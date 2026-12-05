"""Read a running Sayso instance's identity from its loopback server."""

from http.client import HTTPConnection, HTTPException
import json


APP_ID = "voice-compare.windows"
HOST = "127.0.0.1"
_HEALTH_LIMIT = 4096
_LEGACY_LIMIT = 1024 * 1024


def read_running_status(port, *, timeout=1.5):
    for path, limit in (("/api/health", _HEALTH_LIMIT), ("/api/status", _LEGACY_LIMIT)):
        connection = HTTPConnection(HOST, port, timeout=timeout)
        try:
            connection.request("GET", path)
            with connection.getresponse() as response:
                if path == "/api/health" and response.status == 404:
                    continue
                if response.status != 200 or response.headers.get_content_type() != "application/json":
                    return None
                body = response.read(limit + 1)
                if len(body) > limit:
                    return None
                status = json.loads(body)
        except (OSError, HTTPException, ValueError, RecursionError):
            return None
        finally:
            connection.close()
        if not isinstance(status, dict) or status.get("app") != APP_ID or type(status.get("fixture")) is not bool:
            return None
        version = status.get("version")
        if path == "/api/status" and not version:
            version = "legacy"
        if not isinstance(version, str) or not version:
            return None
        return {"app": APP_ID, "version": version, "fixture": status["fixture"]}
    return None
