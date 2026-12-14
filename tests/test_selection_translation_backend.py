"""Exercise selection translation settings, routing, and output without API calls."""

import base64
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

SOURCE = 'First line.\n\nKeep "{quoted}" and the second line.'
TRANSLATION = '第一行。\n\n保留 "{引号}" 以及第二行。'
TRADITIONAL = '第一行。\n\n保留 "{引號}" 以及第二行。'
OPENAI_KEY = "test-only-openai-selection"
DEEPSEEK_KEY = "test-only-deepseek-selection"


def check():
    reply = json.dumps({"text": TRADITIONAL, "source_language": "en"}, ensure_ascii=False)
    fenced_reply = "```json\n" + reply + "\n```"

    with tempfile.TemporaryDirectory() as profile, patch.dict(os.environ, {
        "LOCALAPPDATA": profile, "OPENAI_API_KEY": OPENAI_KEY, "DEEPSEEK_API_KEY": DEEPSEEK_KEY,
    }), server.LocalServer(0, False) as service:
        worker = threading.Thread(target=service.serve_forever, daemon=True)
        worker.start()
        try:
            def api(path, body=None, status=200):
                request = Request(
                    service.url + path,
                    data=None if body is None else json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"},
                )
                try:
                    response = urlopen(request, timeout=5)
                except HTTPError as error:
                    response = error
                with response:
                    assert response.status == status
                    return json.load(response)

            def settings(body=None, status=200):
                return api(server.SELECTION_SETTINGS_PATH, body, status)

            original = settings()
            assert original == {"provider": "openai", "model": server.MODELS["translate"],
                                "target": "Chinese (Simplified)"}
            spoken = service.selected_models()
            settings({"model": "gpt-4.1-mini"})
            assert settings({"provider": "deepseek", "model": "unsupported"}, 400)["error"]
            assert settings()["provider"] == "openai"

            with patch.object(server, "generate_text", return_value=fenced_reply) as generate:
                actual = service.translate_selection(SOURCE)
                assert actual == {"provider": "openai", "model": "gpt-4.1-mini", "target": original["target"],
                                  "source": SOURCE, "sourceLanguage": "en", "text": TRANSLATION}
                assert generate.call_args.args[1:] == ({"source": SOURCE, "target_language": original["target"]}, OPENAI_KEY)
                assert generate.call_args.kwargs == {"model": "gpt-4.1-mini"}

            deepseek = settings({"provider": "deepseek", "model": "deepseek-v4-pro", "target": "zh-Hant"})
            assert deepseek == {"provider": "deepseek", "model": "deepseek-v4-pro", "target": "Chinese (Traditional)"}
            with patch.object(server, "deepseek_request", return_value={"choices": [
                {"finish_reason": "stop", "message": {"content": reply}}
            ]}) as request:
                actual = service.translate_selection(SOURCE)
                assert actual == {**deepseek, "source": SOURCE, "sourceLanguage": "en", "text": TRADITIONAL}
                endpoint, key, body = request.call_args.args
                assert key == DEEPSEEK_KEY and endpoint == "chat/completions"
                payload = json.loads(body)
                assert payload["model"] == deepseek["model"]
                assert json.loads(payload["messages"][1]["content"]) == {"source": SOURCE, "target_language": deepseek["target"]}

            for invalid_text, expected_status in (("  ", 400), ("x" * (server.MAX_SELECTION_TEXT + 1), 413)):
                try:
                    service.translate_selection(invalid_text)
                except server.RequestError as error:
                    assert error.status == expected_status
                else:
                    raise AssertionError("Invalid selection was accepted")

            with server.LocalServer(0, False) as restarted:
                assert restarted.selection_translation_settings() == deepseek
                assert restarted.selected_models() == spoken
                assert restarted.save_selection_translation({"provider": "openai"})["model"] == "gpt-4.1-mini"
                assert restarted.save_selection_translation({"provider": "deepseek"})["model"] == "deepseek-v4-pro"
            dictation_path = server.DICTATION_SETTINGS_PATH
            assert api(dictation_path) == {"provider": "openai", "model": spoken["direct"]}
            api("/api/models", {"role": "direct", "model": "gpt-audio-mini"})
            assert api(dictation_path)["model"] == "gpt-audio-mini"
            webm = bytes.fromhex("1a45dfa3") + b"\x8f" + b"\x42\x82\x84webm" + bytes(24)
            compact = {"mode": "dictate", "format": "webm", "audio": base64.b64encode(webm).decode()}
            with patch.object(server, "openai_request") as direct:
                assert api("/api/voice", compact, 415)["error"]
                assert api("/api/compare", compact, 415)["error"]
                direct.assert_not_called()
            dictation = api(dictation_path, {"provider": "deepseek", "model": "deepseek-flash"})
            assert dictation == {"provider": "deepseek", "model": "deepseek-flash"}
            assert settings({"provider": "openai"})["model"] == "gpt-4.1-mini"

            with (
                patch.object(server, "openai_request", return_value={"text": SOURCE}) as upload,
                patch.object(server, "polish_deepseek", return_value=TRANSLATION),
            ):
                invalid = {**compact, "audio": recording()}
                assert api("/api/voice", invalid, 400)["error"]
                assert api("/api/voice", compact)["text"] == TRANSLATION
                upload.assert_called_once()
                endpoint, key, body, content_type = upload.call_args.args
                assert endpoint == "audio/transcriptions" and key == OPENAI_KEY
                assert content_type.startswith("multipart/form-data; boundary=")
                assert b'filename="speech.webm"\r\nContent-Type: audio/webm\r\n\r\n' + webm in body

            request = {"mode": "dictate", "format": "wav", "audio": recording(), "variant": "简体中文",
                       "polish": "formal", "vocabulary": "术语"}
            with (
                patch.object(server, "transcribe", return_value=SOURCE) as transcribe,
                patch.object(server, "polish_deepseek", return_value=TRADITIONAL) as polish,
            ):
                result = api("/api/voice", request)
                assert result["text"] == TRANSLATION and result["model"] == dictation["model"]
                assert result["provider"] == dictation["provider"]
                assert transcribe.call_args.args[1:] == ("wav", "术语", OPENAI_KEY, "简体中文", spoken["raw"])
                assert polish.call_args.args == (SOURCE, "术语", DEEPSEEK_KEY, "简体中文", dictation["model"])
                assert polish.call_args.kwargs == {"polish": "formal"}
                transcribe.return_value = "[无语音]"
                assert api("/api/voice", request)["code"] == "no_speech"
                assert polish.call_count == 1
                transcribe.return_value = SOURCE
                polish.side_effect = server.RouteError("DeepSeek API 密钥无效。", 401)
                result = api("/api/voice", request)
                assert result["httpStatus"] == 401 and "deepseekCredentials" in result and "credentials" not in result
                transcribe.side_effect = server.RouteError("OpenAI API 密钥无效。", 401)
                result = api("/api/voice", request)
                assert result["httpStatus"] == 401 and "credentials" in result and "deepseekCredentials" not in result

            with server.LocalServer(0, False) as restarted:
                assert restarted.dictation_settings() == dictation
                assert restarted.selection_translation_settings()["provider"] == "openai"
                assert restarted.save_dictation_settings({"provider": "openai"})["model"] == "gpt-audio-mini"
                assert restarted.save_dictation_settings({"provider": "deepseek"})["model"] == "deepseek-flash"

            saved = service.model_path.read_bytes()
            assert SOURCE.encode() not in saved and OPENAI_KEY.encode() not in saved and DEEPSEEK_KEY.encode() not in saved
        finally:
            service.shutdown()
            worker.join(3)

    print("Passed: independent selection and dictation preferences, correct credentials, and preserved translation text.")


if __name__ == "__main__":
    check()
