"""Run the local OCR preview and send only its selected text to the reply model."""
import base64
from pathlib import Path
import subprocess
import threading

from chinese_text import simplified_chinese


class ContextReply:
    def __init__(self, server):
        self.server = server
        self.process = None
        self.lock = threading.Lock()

    def start(self, hwnd, method, x, y):
        if method not in ("caret", "mouse", "window"):
            raise ValueError("未知提取方式")
        args = [str(hwnd), method]
        if x is not None and y is not None:
            args.extend((str(int(x)), str(int(y))))
        instruction = self.server.reply_modes.instruction()
        with self.lock:
            if self.process and self.process.poll() is None:
                # The user may have gone back to the chat to sample another message.
                self.process.terminate()
            helper = Path(__file__).resolve().parent / "native" / "ChatContext.exe"
            process = subprocess.Popen([str(helper), *args],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            self.process = process
            threading.Thread(target=self._respond, args=(process, method, self.server.selected_models()["context"], instruction), daemon=True).start()

    def _respond(self, process, method, model, instruction):
        from server import generate_text, RouteError, RequestError
        try:
            with process.stdout, process.stdin:
                line = process.stdout.readline(131072)
                if not line or process.poll() is not None:
                    return
                selected = base64.b64decode(line.strip(), validate=True).decode("utf-8")
                try:
                    if not selected.strip() or len(selected) > (16000 if method == "window" else 4000):
                        raise ValueError("识别文字过长或为空，请靠近目标消息再试。")
                    if self.server.fixture:
                        reply = "收到，我看一下。"
                    else:
                        key, _, _ = self.server.credentials.resolve({})
                        reply = generate_text(instruction,
                            {"message": selected}, key, 400, model=model)
                    if not reply.strip():
                        raise ValueError("没有生成回复，请重试。")
                    reply = simplified_chinese(reply)
                    prefix = b"+"
                except (RouteError, RequestError, ValueError) as error:
                    prefix, reply = b"-", str(error)
                except Exception:
                    prefix, reply = b"-", "回复暂时无法生成。"
                process.stdin.write(prefix + base64.b64encode(reply.encode("utf-8")) + b"\n")
                process.stdin.flush()
        except (OSError, ValueError):
            pass

    def close(self):
        with self.lock:
            if self.process and self.process.poll() is None:
                self.process.terminate()
