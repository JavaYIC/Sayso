"""Frameless Windows shell for the local voice workspace."""

import ctypes
import json
import os
from pathlib import Path
import threading

import webview


class WindowControls:
    def __init__(self, server):
        from context_reply import ContextReply
        self._context = ContextReply(server)
        self._server = server
        self._window = None
        self._overlay = None
        self._selection = None
        self._selection_lock = threading.Lock()
        self._selection_closed = False
        self._reply_picker = None
        self._maximized = False
        self._minimized = False

    def context_reply(self, hwnd, method="caret", x=None, y=None):
        self._context.start(int(hwnd), method, x, y)

    def _selection_for_event(self, hwnd, x, y):
        if self._selection_closed:
            return None
        if type(hwnd) is not int or hwnd <= 0 or type(x) is not int or type(y) is not int:
            return None
        if not (-2147483648 <= x <= 2147483647 and -2147483648 <= y <= 2147483647):
            return None
        if self._selection is None:
            from selection_translation import SelectionTranslation
            self._selection = SelectionTranslation(self._window.native, self._server)
        return self._selection

    def selection_translate(self, hwnd, language, dark, x=None, y=None):
        with self._selection_lock:
            selection = self._selection_for_event(hwnd, x, y)
            return bool(selection and selection.start(hwnd, language, bool(dark), x, y))

    def translate_hotkey(self, hwnd, language, dark, x=None, y=None):
        with self._selection_lock:
            selection = self._selection_for_event(hwnd, x, y)
            if selection is None:
                return "ignored"
            token = selection.begin(hwnd)
        return selection.route(token, hwnd, language, bool(dark), x, y)

    def hide_selection_translation(self):
        with self._selection_lock:
            return bool(self._selection and self._selection.hide())

    def show_reply_modes(self, hwnd, language, dark, x=None, y=None):
        if self._reply_picker is None:
            from voice_overlay import ReplyModeSelector

            self._reply_picker = ReplyModeSelector(self._window.native, self._server.reply_modes.select)
        current = self._server.reply_modes.snapshot()
        self._reply_picker.show(current["mode"], int(hwnd), language, bool(dark), x, y)

    def release_reply_modes(self, x=None, y=None):
        if self._reply_picker:
            self._reply_picker.release(x, y)

    def hide_reply_modes(self):
        if self._reply_picker:
            self._reply_picker.hide()

    def update_offer(self):
        import app_update
        return app_update.available(self._server)

    def apply_update(self):
        import app_update
        try:
            return {"started": app_update.begin(self._server, self._window)}
        except RuntimeError as error:
            return {"started": False, "error": str(error)}

    def _stop_recording(self, token):
        if self._window.events.loaded.is_set():
            self._window.evaluate_js(f"window.stopDesktopDictation?.({json.dumps(token)})")

    def _cancel_recording(self, token):
        if self._window.events.loaded.is_set():
            self._window.evaluate_js(f"void window.cancelDesktopDictation?.({json.dumps(token)})")

    def voice_start(self, token, language, dark):
        if not isinstance(token, str) or len(token) != 36:
            return False
        if self._overlay is None:
            from voice_overlay import VoiceOverlay
            self._overlay = VoiceOverlay(self._window.native, self._stop_recording, self._cancel_recording)
        self._overlay.start(token, language, bool(dark))
        return True

    def voice_recording(self, token):
        if self._overlay:
            self._overlay.recording(token)

    def voice_level(self, token, level):
        if self._overlay:
            self._overlay.level(token, min(1.0, max(0.0, float(level))))

    def voice_generating(self, token):
        if self._overlay:
            self._overlay.generating(token)

    def voice_finish(self, token, text):
        if self._overlay:
            return self._overlay.finish(token, text)
        return "stale"

    def voice_no_speech(self, token):
        return bool(self._overlay and self._overlay.no_speech(token))

    def voice_fail(self, token, message):
        if self._overlay:
            self._overlay.fail(token, message)

    def voice_cancel(self, token):
        if self._overlay:
            self._overlay.cancel(token)

    def _close_overlay(self):
        self._context.close()
        with self._selection_lock:
            self._selection_closed = True
            if self._selection:
                self._selection.close()
        if self._reply_picker:
            self._reply_picker.close()
        if self._overlay:
            self._overlay.close()

    def window_action(self, action):
        if action == "minimize":
            self._window.minimize()
        elif action == "maximize":
            if self._maximized:
                self._window.restore()
            else:
                self._window.maximize()
        elif action == "close":
            self._window.destroy()

    def activate(self):
        if self._window.events.shown.is_set():
            if self._minimized:
                self._window.restore()
            self._window.show()
            form = self._window.native
            if form is not None:
                from System import Action

                form.BeginInvoke(Action(form.Activate))

    def set_maximized(self, maximized):
        self._maximized = maximized
        self._minimized = False
        if self._window.events.loaded.is_set():
            self._window.evaluate_js(f"window.updateWindowChrome?.({str(maximized).lower()})")

    def set_minimized(self):
        self._minimized = True


def run_desktop(server):
    folder = Path(os.environ["LOCALAPPDATA"]) / "Shenggao" / ("Preview" if server.fixture else "Workspace")
    folder.mkdir(parents=True, exist_ok=True)
    api = WindowControls(server)
    # Global dictation must still sample the microphone and receive shortcuts when minimized.
    current = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
        current + " --disable-background-timer-throttling --disable-renderer-backgrounding"
        " --disable-backgrounding-occluded-windows --autoplay-policy=no-user-gesture-required"
    )
    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
    window = webview.create_window(
        "Sayso", f"{server.url}/", width=1160, height=780, min_size=(480, 450),
        frameless=True, easy_drag=False, shadow=True, text_select=True, js_api=api,
    )
    api._window = window

    def neutral_window_edge():
        # Avoid an accent-colored top edge inherited from Windows.
        hwnd = window.native.Handle.ToInt64()
        none = ctypes.c_uint(0xfffffffe)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 34, ctypes.byref(none), ctypes.sizeof(none)
        )

    window.events.before_show += neutral_window_edge
    window.events.closing += api._close_overlay
    window.events.maximized += lambda: api.set_maximized(True)
    window.events.restored += lambda: api.set_maximized(False)
    window.events.minimized += api.set_minimized
    server.activate_window = api.activate
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(folder),
                      icon=str(Path(__file__).resolve().parent / "web" / "icons" / "brand.ico"))
    finally:
        server.shutdown()
        worker.join()
