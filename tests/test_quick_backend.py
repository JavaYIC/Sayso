"""Verify real-mode routing with a simulated transport, in a disposable Windows profile."""
import base64
import io
import json
import os
import sys
import tempfile
import threading
import wave
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))
import server


def recording():
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(12800))
    return base64.b64encode(out.getvalue()).decode("ascii")


def check():
    sample = recording()
    body = {"mode": "dictate", "format": "wav", "audio": sample, "vocabulary": "Anki"}
    text = '把“正在录音”的按钮移到屏幕底部，留出边距。'
    wrapped = json.dumps({"final_text": text}, ensure_ascii=False)
    screenshot = "我使用截图的时候，以前它会自动地识别当前的窗口，并截取当前窗口。现在呢，我不知道我是设置错了哪个地方，现在没有这个自动选取当前窗口截图这个功能了。就是说以前我点击自由截图的时候，鼠标放在哪个窗口，它会自动地在那个窗口有一个虚线，我就知道就是这个软件的窗口了。现在没这个功能了，怎么重新打开这个功能？"
    shortcut = "我的截图键跟那个 Windows 自带的截图键冲突了，我如何取消 Windows 自带的那个截图的快捷键？"
    quoted = '她说“好”，又补了一句 "OK"。\n保留 {示例}。'
    cases = [
        ('{"' + shortcut + '"}', shortcut),
        ("{" + json.dumps(quoted, ensure_ascii=False) + "}", quoted),
        (json.dumps({"text": screenshot}, ensure_ascii=False), screenshot),
        (wrapped, text),
        ("```json\n" + wrapped + "\n```", text),
    ]
    for literal in ('final_text 是字段名。', '{"name":"值"}', '请保留 {"示例"}。', '{"甲","乙"}', '"OK"'):
        cases.append((literal, literal))
    def completion(args):
        return {"finish_reason": "tool_calls", "message": {"content": "外层说明", "tool_calls": [
            {"type": "function", "function": {"name": "submit_dictation", "arguments": args}}]}}

    expected = [text, quoted, shortcut, '"OK"', '{"text":"这是我要输入的代码"}', '她说：“请保留 {符号}。”']
    replies = [completion(json.dumps({"body": value, "literal_format": value.startswith(('"', '{'))}))
               for value in expected]
    blocks = [
        {"paragraph": "我觉得画面有些挤。", "items": []},
        {"paragraph": "我想问三个问题：", "items": ["为什么显得挤？", "配色有影响吗？", "这算常见问题吗？"]},
        {"paragraph": '请保留 {例子} 和 "OK" 的写法。', "items": []},
    ]
    formatted = {"body": "", "literal_format": False, "blocks": blocks}
    expected.append('我觉得画面有些挤。\n\n我想问三个问题：\n\n1. 为什么显得挤？\n2. 配色有影响吗？\n3. 这算常见问题吗？\n\n请保留 {例子} 和 "OK" 的写法。')
    replies.append(completion(json.dumps(formatted)))
    expected.append(expected[-1])
    replies.append(completion(json.dumps({**formatted, "body": expected[-1].replace("\n\n", "\n")})))
    expected.append('打开 GitHub 后，检查后台设置。\n\n1. 保留「著作」和 {API}。\n2. 東京で会議をします。')
    replies.append(completion(json.dumps({
        "body": '打開 GitHub 後，檢查後臺設置。\n\n1. 保留「著作」和 {API}。\n2. 東京で会議をします。',
        "literal_format": False,
    })))
    for original, normalized, literal in (
        ("1. 关闭预览窗口。", "关闭预览窗口。", False),
        ("一、关闭预览窗口。", "关闭预览窗口。", False),
        ("1. 关闭预览窗口。\n\n2. 保存文件。", "1. 关闭预览窗口。\n\n2. 保存文件。", False),
        ("1.5 小时后提醒我。", "1.5 小时后提醒我。", False),
        ("1. 引用里的原文", "1. 引用里的原文", True),
    ):
        expected.append(normalized)
        replies.append(completion(json.dumps({"body": original, "literal_format": literal})))
    expected.append("请做这件事。\n\n关闭预览窗口。")
    replies.append(completion(json.dumps({
        "body": "请做这件事。\n\n1. 关闭预览窗口。",
        "literal_format": False,
        "blocks": [{"paragraph": "请做这件事。", "items": ["关闭预览窗口。"]}],
    })))
    replies[0]["finish_reason"] = "stop"  # Audio model also uses stop with a valid tool call.
    malformed = [{"finish_reason":"stop","message":{"content": value}} for value, _ in cases]
    for args in ('{"other":"正文"}', '{"body":1,"literal_format":false}', '{"body":"甲","body":"乙","literal_format":false}', 'bad'):
        malformed.append(completion(args))
    for leaked in ('{"new_field":"正文"}','{"正文"}','"正文"', '```json\\n{}\\n```', '[无语音]', '[無語音]'):
        malformed.append(completion(json.dumps({"body": leaked, "literal_format":False})))
    malformed.append(completion(json.dumps({**formatted, "body": "重复正文"})))
    malformed.append(completion(json.dumps({"body": '1. {"text":"正文"}', "literal_format": False})))
    malformed.append(completion(json.dumps({**formatted, "blocks": [{"paragraph": "正文", "items": [None]}]})))
    outputs = iter(replies + malformed)

    def transport(endpoint, key, data, *args):
        assert endpoint == "chat/completions"
        payload = json.loads(data)
        assert payload["tool_choice"]["function"]["name"] == "submit_dictation"
        assert server.SIMPLIFIED_CHINESE_PROMPT in payload["messages"][0]["content"]
        assert "blocks" in payload["tools"][0]["function"]["parameters"]["required"]
        assert payload["messages"][1]["content"][1]["input_audio"]["data"] == sample
        return {"choices": [next(outputs)]}

    with tempfile.TemporaryDirectory() as profile, patch.dict(os.environ, {
        "LOCALAPPDATA": profile, "OPENAI_API_KEY": "offline-placeholder"
    }), patch.object(server, "openai_request", side_effect=transport) as upstream, server.LocalServer(0, False) as service:
        worker = threading.Thread(target=service.serve_forever, daemon=True)
        worker.start()
        try:
            req = Request(service.url + "/api/voice", data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
            for wanted in expected:
                with urlopen(req) as res:
                    assert json.load(res)["text"] == wanted
            for _ in malformed:
                with urlopen(req) as res:
                    result = json.load(res)
                    assert result["error"] and result["text"] == ""
            with urlopen(service.url + "/api/usage") as res:
                counts = json.load(res)
            assert counts["days"] == {counts["today"]: {"dictate": len(expected)}}
            assert upstream.call_count == len(replies) + len(malformed)
        finally:
            service.shutdown()
            worker.join(3)
    print("Passed: one call per dictation; model receives original audio; only success increments usage.")


if __name__ == "__main__":
    check()
