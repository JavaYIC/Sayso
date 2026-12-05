"""Coordinate explicit selection capture, translation and the native popup."""

from pathlib import Path
import threading


class SelectionTranslation:
    def __init__(self, form, server):
        import clr

        clr.AddReference(str(Path(__file__).resolve().parent / "native" / "VoiceOverlay.dll"))
        from Shenggao.Native import SelectedText, SelectionTranslationOverlay
        from System import Action, Int64
        from System.Drawing import Rectangle

        self._capture = SelectedText.Capture
        self._empty = Rectangle.Empty
        self._server = server
        self._lock = threading.RLock()
        self._slots = threading.BoundedSemaphore(2)
        self._revision = 0
        self._active = None
        self._closed = False
        self._dismissed = Action[Int64](self._dismiss)
        self._overlay = SelectionTranslationOverlay(form, self._dismissed)

    def start(self, hwnd, language, dark, x, y):
        with self._lock:
            if self._closed or not hwnd:
                return False
            self._revision += 1
            token = self._revision
            self._active = token
        threading.Thread(
            target=self._translate, args=(token, hwnd, language == "en", dark, x, y),
            name="Selection translation", daemon=True,
        ).start()
        return True

    def _dismiss(self, token):
        with self._lock:
            if self._active == token:
                self._active = None

    def _display(self, token, callback, *args):
        with self._lock:
            if self._active != token:
                return False
            callback(token, *args)
            return True

    def _translate(self, token, hwnd, english, dark, x, y):
        from server import MAX_SELECTION_TEXT, TRANSLATION_OPTIONS, RequestError, RouteError

        def label(target):
            aliases = TRANSLATION_OPTIONS.get(target, ())
            if english:
                return target
            return next((alias for alias in aliases if any("\u4e00" <= char <= "\u9fff" for char in alias)), target)

        try:
            selected = self._capture(hwnd, x, y)
        except Exception:
            selected = None
        text = str(selected.Text or "") if selected is not None else ""
        if not text.strip() or len(text) > MAX_SELECTION_TEXT:
            if self._display(token, self._overlay.Show, english, dark, "", "", self._empty, x, y):
                too_long = bool(selected is not None and selected.TooLong) or len(text) > MAX_SELECTION_TEXT
                if too_long:
                    message = (f"Select up to {MAX_SELECTION_TEXT} characters." if english else
                               f"选区超过 {MAX_SELECTION_TEXT} 字，请分段翻译。")
                else:
                    message = "Select text to translate." if english else "请先选中要翻译的文字。"
                self._display(token, self._overlay.Fail, message)
            return

        target = self._server.selection_translation_settings()["target"]
        if not self._display(token, self._overlay.Show, english, dark, text, label(target), selected.Bounds, x, y):
            return
        if not self._slots.acquire(blocking=False):
            self._display(token, self._overlay.Fail,
                          "Other translations are still running." if english else "还有翻译正在进行，请稍后再试。")
            return
        try:
            result = self._server.translate_selection(text)
        except (RouteError, RequestError) as error:
            self._display(token, self._overlay.Fail, str(error))
        except Exception:
            self._display(token, self._overlay.Fail,
                          "Could not translate the text. Try again." if english else "暂时无法翻译，请重试。")
        else:
            self._display(token, self._overlay.Complete, result["text"],
                          result["sourceLanguage"], label(result["target"]))
        finally:
            self._slots.release()

    def hide(self):
        with self._lock:
            if self._active is None:
                return False
            self._active = None
            self._overlay.Hide()
            return True

    def close(self):
        with self._lock:
            self._closed = True
            self._active = None
            self._overlay.Dispose()
