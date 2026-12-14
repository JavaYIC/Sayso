"""Route a captured selection to the native translation popup."""

import threading
from pathlib import Path


class SelectionTranslation:
    _capture_errors: tuple[type[Exception], ...] = (OSError, ValueError, RuntimeError, OverflowError)

    def __init__(self, form, server):
        import clr

        clr.AddReference(str(Path(__file__).resolve().parent / "native" / "VoiceOverlay.dll"))
        from Shenggao.Native import SelectedText, SelectionTranslationOverlay
        from System import Action, Int64
        from System import Exception as ClrException
        from System.Drawing import Rectangle

        self._capture = SelectedText.Capture
        self._capture_errors = (*self._capture_errors, ClrException)
        self._empty = Rectangle.Empty
        self._server = server
        self._lock = threading.RLock()
        self._slots = threading.BoundedSemaphore(2)
        self._revision = 0
        self._active = None
        self._closed = False
        self._dismissed = Action[Int64](self._dismiss)
        self._overlay = SelectionTranslationOverlay(form, self._dismissed)

    def begin(self, hwnd):
        with self._lock:
            if self._closed or not hwnd:
                return None
            if self._active is not None:
                self._overlay.Hide()
            self._revision += 1
            self._active = self._revision
            return self._active

    def start(self, hwnd, language, dark, x, y):
        token = self.begin(hwnd)
        if token is None:
            return False
        threading.Thread(
            target=self.route, args=(token, hwnd, language, dark, x, y), kwargs={"allow_voice": False},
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

    def route(self, token, hwnd, language, dark, x, y, *, allow_voice=True):
        from server import MAX_SELECTION_TEXT

        if token is None:
            return "ignored"
        with self._lock:
            if self._active != token:
                return "ignored"
        try:
            selected = self._capture(hwnd, x, y)
        except self._capture_errors:
            selected = None
        english = language == "en"
        text = str(selected.Text or "") if selected is not None else ""
        too_long = bool(selected is not None and selected.TooLong) or len(text) > MAX_SELECTION_TEXT
        if not text.strip() and not too_long and allow_voice:
            with self._lock:
                if self._active != token:
                    return "ignored"
                self._active = None
                return "voice" if selected is not None else "ignored"

        if selected is None or too_long or not text.strip():
            if not self._display(token, self._overlay.Show, english, dark, "", "", self._empty, x, y):
                return "ignored"
            if too_long:
                message = (f"Select up to {MAX_SELECTION_TEXT} characters." if english else
                           f"选区超过 {MAX_SELECTION_TEXT} 字，请分段翻译。")
            else:
                message = "Select text to translate." if english else "请先选中要翻译的文字。"
            self._display(token, self._overlay.Fail, message)
            return "selection"

        settings = self._server.selection_translation_settings()
        target = settings["target"]
        if not self._display(token, self._overlay.Show, english, dark, text, self._label(target, english),
                             selected.Bounds, x, y):
            return "ignored"
        threading.Thread(target=self._translate, args=(token, text, english, settings),
                         name="Translate selected text", daemon=True).start()
        return "selection"

    @staticmethod
    def _label(target, english):
        if english:
            return target
        from server import TRANSLATION_OPTIONS

        aliases = TRANSLATION_OPTIONS.get(target, ())
        return next((alias for alias in aliases if any("\u4e00" <= char <= "\u9fff" for char in alias)), target)

    def _translate(self, token, text, english, settings):
        from server import RequestError, RouteError

        if not self._slots.acquire(blocking=False):
            self._display(token, self._overlay.Fail,
                          "Other translations are still running." if english else "还有翻译正在进行，请稍后再试。")
            return
        try:
            with self._lock:
                if self._active != token:
                    return
            result = self._server.translate_selection(text, expected_settings=settings)
            translated = result["text"], result["sourceLanguage"], self._label(result["target"], english)
        except (RouteError, RequestError) as error:
            self._display(token, self._overlay.Fail, str(error))
        except (OSError, RuntimeError, ValueError, TypeError, LookupError):
            self._display(token, self._overlay.Fail,
                          "Could not translate the text. Try again." if english else "暂时无法翻译，请重试。")
        else:
            self._display(token, self._overlay.Complete, *translated)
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
