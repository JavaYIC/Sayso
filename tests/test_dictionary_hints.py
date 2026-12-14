"""Verify vocabulary reaches the configured recognition and polishing APIs."""

import json
import sys
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))
import server


class DictionaryHintTests(unittest.TestCase):
    entries: ClassVar[list[str]] = ["Obsidian", "星羽契约", "ACME Cloud, Inc.", "vector<T>"]
    vocabulary = "\r\n".join([*entries, "Obsidian"])

    def transcription_fields(self, model, vocabulary):
        with patch.object(server, "openai_request", return_value={"text": "转写正文"}) as request:
            self.assertEqual(server.transcribe(b"WAVE", "wav", vocabulary, "test", model=model), "转写正文")
        endpoint, _, body, content_type = request.call_args.args
        self.assertEqual(endpoint, "audio/transcriptions")
        request_headers = f"Content-Type: {content_type}\r\n\r\n".encode("ascii")
        message = BytesParser(policy=policy.default).parsebytes(request_headers + body)
        return [(part.get_param("name", header="content-disposition"), part.get_payload(decode=True))
                for part in message.iter_parts()]

    def test_transcription_uses_keywords_only_for_supported_terms(self):
        fields = self.transcription_fields("gpt-transcribe", self.vocabulary)
        self.assertEqual([value.decode() for name, value in fields if name == "keywords[]"], self.entries[:-1])
        fields = dict(fields)
        self.assertEqual(fields["file"], b"WAVE")
        self.assertIn(self.entries[-1], fields["prompt"].decode())
        self.assertIn("没说到的词条不加入正文", fields["prompt"].decode())

    def test_legacy_transcription_uses_prompt_and_empty_vocabulary_is_optional(self):
        fields = dict(self.transcription_fields("gpt-4o-mini-transcribe", self.vocabulary))
        self.assertNotIn("keywords[]", fields)
        for term in self.entries:
            self.assertIn(term, fields["prompt"].decode())
        fields = dict(self.transcription_fields("gpt-transcribe", ""))
        self.assertNotIn("keywords[]", fields)
        self.assertEqual(fields["prompt"].decode(), server.RAW_PROMPT)

    def test_all_polishing_routes_include_exact_terms_and_spelling_rule(self):
        result = json.dumps({"body": "成稿正文", "literal_format": False})
        tool_response = {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
            {"type": "function", "function": {"name": "submit_dictation", "arguments": result}}
        ]}}]}
        with patch.object(server, "json_request", return_value=tool_response) as request:
            self.assertEqual(server.polish_audio(b"WAVE", "wav", self.vocabulary, "test", polish="formal"), "成稿正文")
        messages = request.call_args.args[2]["messages"]
        self.assertIn("发音和语境支持", messages[0]["content"])
        for term in self.entries:
            self.assertIn(term, messages[1]["content"][0]["text"])

        with patch.object(server, "generate_text", return_value=result) as generate:
            self.assertEqual(server.polish_text("转写正文", self.vocabulary, "test", polish="formal"), "成稿正文")
        instructions, input_data, _ = generate.call_args.args
        self.assertIn("没说到的词条不加入正文", instructions)
        self.assertEqual(input_data, {"transcript": "转写正文", "vocabulary_hint": self.entries})

        with patch.object(server, "deepseek_json_completion", return_value=result) as generate:
            self.assertEqual(server.polish_deepseek("转写正文", self.vocabulary, "test", "", "deepseek-v4-pro",
                                                   polish="formal"), "成稿正文")
        self.assertIn(instructions, generate.call_args.args[0])
        self.assertEqual(generate.call_args.args[1], input_data)


if __name__ == "__main__":
    unittest.main()
