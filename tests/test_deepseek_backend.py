"""Check cross-provider request dispatch and credential isolation without network access."""

import base64
import io
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))
import server
from test_quick_backend import recording

OPENAI_KEY = "sk-openai-test-only"
DEEPSEEK_KEY = "sk-deepseek-test-only"
TRANSCRIPT = "嗯，周四……不对，还是周五。"
GPT_BODY = "还是周五。"
DEEPSEEK_BODY = "改到周五。"


def run_test():
    calls = []
    tasks = {}
    both_polishers = threading.Barrier(2)
    deepseek_error = False

    def envelope(text):
        return json.dumps({"body": text, "literal_format": False})

    class MockOpener:
        def open(self, request, timeout):
            url = request.full_url
            deepseek = url.startswith("https://api.deepseek.com/")
            expected = DEEPSEEK_KEY if deepseek else OPENAI_KEY
            assert request.get_header("Authorization") == f"Bearer {expected}"
            calls.append(url)
            if url.endswith("/models"):
                assert request.get_method() == "GET"
                response = {"object": "list", "data": [{"id": "deepseek-flash"}]}
            elif url == "https://api.openai.com/v1/audio/transcriptions":
                assert b"audio/wav" in request.data
                response = {"text": "嗯，週四……不對，還是週五。"}
            elif url == "https://api.openai.com/v1/responses":
                tasks["gpt"] = json.loads(request.data)
                both_polishers.wait(timeout=3)
                response = {"output": [{"type": "message", "content": [
                    {"type": "output_text", "text": envelope("還是週五。")}
                ]}]}
            elif url == "https://api.deepseek.com/chat/completions":
                tasks["deepseek"] = json.loads(request.data)
                both_polishers.wait(timeout=3)
                if deepseek_error:
                    raise HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":{}}'))
                response = {"choices": [{"finish_reason": "stop", "message": {
                    "content": envelope("1、改到週五。")
                }}]}
            else:
                raise AssertionError(f"Unexpected upstream {url}")
            return io.BytesIO(json.dumps(response).encode())

    def opener(*handlers):
        assert any(isinstance(handler, server.NoRedirects) for handler in handlers)
        return MockOpener()

    with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
        "LOCALAPPDATA": directory, "OPENAI_API_KEY": "", "DEEPSEEK_API_KEY": "",
    }), patch.object(server, "build_opener", opener), server.LocalServer(0, False) as service:
        worker = threading.Thread(target=service.serve_forever, daemon=True)
        worker.start()
        try:
            def api(path, body=None, *, status=200):
                request = Request(
                    service.url + path, data=None if body is None else json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"},
                )
                try:
                    response = urlopen(request, timeout=5)
                except HTTPError as error:
                    response = error
                with response:
                    assert response.code == status, (path, response.code, status)
                    return json.load(response)

            def record(**kwargs):
                wav = recording()
                assert base64.b64decode(wav).startswith(b"RIFF")
                return {"audio": wav, "format": "wav", "vocabulary": "术语",
                        "variant": "简体中文", "polish": "formal", **kwargs}

            api("/api/credential", {"action": "save", "key": OPENAI_KEY})
            openai_blob = service.credentials.file.path.read_bytes()
            api("/api/compare", record(deepseekModel="unknown"), status=400)
            api("/api/compare", record(deepseekModel="deepseek-flash"), status=400)
            assert not calls

            proof = api("/api/deepseek/test-connection", {"key": DEEPSEEK_KEY})["proof"]
            assert calls == ["https://api.deepseek.com/models"]
            assert not api("/api/status")["deepseek"]["hasKey"]
            api("/api/credential", {"action": "confirm", "proof": proof}, status=409)
            status = api("/api/deepseek/credential", {"action": "confirm", "proof": proof})
            assert status["hasKey"] and status["hasSavedKey"] and status["keyVerified"]
            assert status["models"] == list(server.DEEPSEEK_MODELS)
            assert DEEPSEEK_KEY not in json.dumps(status)
            ds_blob = service.deepseek.file.path.read_bytes()
            assert ds_blob != openai_blob and DEEPSEEK_KEY.encode() not in ds_blob
            assert openai_blob == service.credentials.file.path.read_bytes()
            with server.LocalServer(0, False) as restarted:
                assert restarted.deepseek.status()["keyVerified"]
                assert restarted.credentials.resolve({})[0] == OPENAI_KEY
                assert restarted.deepseek.resolve({})[0] == DEEPSEEK_KEY

            result = api("/api/compare", record(deepseekModel="deepseek-v4-pro"))
            assert result["raw"]["text"] == TRANSCRIPT
            assert result["cascade"]["text"] == GPT_BODY
            assert result["deepseek"]["text"] == DEEPSEEK_BODY
            assert result["models"]["deepseek"] == "deepseek-v4-pro"
            assert "direct" not in result
            assert calls.count("https://api.openai.com/v1/audio/transcriptions") == 1
            assert tasks["deepseek"]["thinking"] == {"type": "disabled"}
            assert tasks["deepseek"]["response_format"] == {"type": "json_object"}
            assert tasks["deepseek"]["messages"][0]["content"].startswith(tasks["gpt"]["instructions"])
            assert "正规润色" in tasks["gpt"]["instructions"]
            assert json.loads(tasks["deepseek"]["messages"][1]["content"]) == json.loads(tasks["gpt"]["input"])
            assert not any(key in json.dumps(tasks) for key in (OPENAI_KEY, DEEPSEEK_KEY))

            deepseek_error = True
            result = api("/api/compare", record(deepseekModel="deepseek-flash"))
            assert result["deepseek"]["httpStatus"] == 401
            assert result["cascade"]["text"] == GPT_BODY
            assert result["deepseekCredentials"]["keyVerified"] is False
            assert api("/api/status")["hasKey"]
            cleared = api("/api/deepseek/credential", {"action": "clear"})
            assert not cleared["hasKey"] and not service.deepseek.file.path.exists()
            assert service.credentials.file.path.read_bytes() == openai_blob
        finally:
            service.shutdown()
            worker.join()


if __name__ == "__main__":
    run_test()
    print("Passed: same transcript and style, parallel polish, isolated/restart-safe credentials, and independent failures.")
