"""Frameless Windows shell for the local voice workspace."""

import ctypes
import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path

import webview


class WindowControls:
    def __init__(self, server):
        from context_reply import ContextReply
        self._context = ContextReply(server)
        self._server = server
        self._window: webview.Window  # Assigned before webview.start dispatches any bridge calls.
        self._overlay = None
        self._selection = None
        self._selection_lock = threading.Lock()
        self._selection_closed = False
        self._reply_picker = None
        self._maximized = False
        self._minimized = False
        self._correction_trace_path = None
        self._correction_trace_until = 0.0
        self._correction_trace_lock = threading.Lock()
        if getattr(sys, "frozen", False) and not server.fixture:
            folder = Path(sys.executable).resolve().parent / ".updates"
            try:
                expires = (folder / "correction-check.request").stat().st_mtime + 900
                if expires > time.time():
                    self._correction_trace_until = expires
                    self._correction_trace_path = folder / f"correction-check-{os.getpid()}.log"
            except OSError:
                pass

    def context_reply(self, hwnd, method="caret", x=None, y=None, language="zh-CN", dark=False):
        if type(hwnd) is not int or not 0 < hwnd < 2**63:
            raise ValueError("无法识别当前窗口。")
        self._context.start(hwnd, method, x, y, language, dark)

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

    def _trace_correction(self, stage):
        path = self._correction_trace_path
        if path is None or time.time() >= self._correction_trace_until:
            return
        if not isinstance(stage, str) or not re.fullmatch(r"[a-z0-9_=, .-]{1,96}", stage):
            return
        try:
            with self._correction_trace_lock, path.open("a", encoding="ascii") as trace:
                trace.write(f"{time.time():.3f} {stage}\n")
        except OSError:
            pass

    def _remember_correction(self, word):
        from System import Exception as ClrException

        if not self._window.events.loaded.is_set():
            self._trace_correction("webview_unavailable")
            return
        try:
            result = self._window.evaluate_js(f"window.addDictationCorrection?.({json.dumps(word)}, true)")
            if result in ("saved", "duplicate", "full", "invalid", "storage_error"):
                self._trace_correction("dictionary_" + result)
            else:
                self._trace_correction("dictionary_unavailable")
        except (webview.JavascriptException, webview.WebViewException, ClrException,
                OSError, RuntimeError, TypeError, ValueError):
            self._trace_correction("dictionary_bridge_error")

    def voice_start(self, token, language, dark, pause_music=False):
        if not isinstance(token, str) or len(token) != 36:
            return False
        if self._overlay is None:
            from voice_overlay import VoiceOverlay
            self._overlay = VoiceOverlay(
                self._window.native, self._stop_recording, self._cancel_recording, self._remember_correction,
                self._trace_correction if self._correction_trace_path is not None else None,
            )
        self._overlay.start(token, language, bool(dark), pause_music is True and not self._server.fixture)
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

    def voice_finish(self, token, text, learn=False):
        self._trace_correction("voice_finish_dictate" if learn is True else "voice_finish_other")
        if self._overlay:
            return self._overlay.finish(token, text, learn is True)
        self._trace_correction("voice_overlay_unavailable")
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
            self._window.hide()

    def _install_tray_icon(self):
        from app_update import is_applying
        from System.Windows.Forms import CloseReason, ContextMenuStrip, NotifyIcon

        form = self._window.native
        if form is None:
            raise RuntimeError("Sayso 窗口尚未就绪。")
        target = Path(sys.executable).resolve()
        exiting = False

        def exit_app(sender, event):
            nonlocal exiting
            exiting = True
            try:
                form.Close()
            finally:
                exiting = False

        def close_or_hide(sender, event):
            # The updater holds its install lock while asking this window to close.
            if event.CloseReason == CloseReason.UserClosing and not exiting and not is_applying(target):
                event.Cancel = True
                form.Hide()
            if not event.Cancel:
                self._close_overlay()

        menu = ContextMenuStrip()
        menu.Items.Add("打开 Sayso").Click += lambda sender, event: self.activate()
        menu.Items.Add("退出 Sayso").Click += exit_app

        tray = NotifyIcon()
        tray.Icon = form.Icon
        tray.Text = "Sayso"
        tray.ContextMenuStrip = menu
        tray.DoubleClick += lambda sender, event: self.activate()

        def remove_tray(sender, event):
            tray.Dispose()
            menu.Dispose()

        form.FormClosing += close_or_hide
        form.FormClosed += remove_tray
        tray.Visible = True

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


def bind_webview_session(view, url, token):
    """Only the owned WebView can issue privileged API requests in desktop mode."""
    def restrict_navigation(sender, event):
        if str(event.Uri).split("#", 1)[0] not in (url + "/", url + "/index.html"):
            event.Cancel = True

    def attach_session(sender, event):
        request = event.Request
        if str(request.Uri).startswith(url + "/api/"):
            request.Headers.SetHeader("X-Sayso-Session", token)

    def when_ready(sender, event):
        if event.IsSuccess:
            sender.CoreWebView2.WebResourceRequested += attach_session

    # The pinned pywebview Edge renderer already registers an all-resources filter.
    # Its Python request_sent event is asynchronous and cannot reliably add a header.
    view.NavigationStarting += restrict_navigation
    if view.CoreWebView2 is None:
        view.CoreWebView2InitializationCompleted += when_ready
    else:
        view.CoreWebView2.WebResourceRequested += attach_session


def run_desktop(server):
    folder = Path(os.environ["LOCALAPPDATA"]) / "Shenggao" / ("Preview" if server.fixture else "Workspace")
    folder.mkdir(parents=True, exist_ok=True)
    api = WindowControls(server)
    server.session_token = secrets.token_urlsafe(32)
    # Global dictation still needs the WebView while the window is minimized or hidden.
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
    if window is None:
        raise RuntimeError("无法创建 Sayso 窗口。")
    api._window = window

    def neutral_window_edge():
        form = window.native
        if form is None:
            raise RuntimeError("Sayso 窗口尚未就绪。")
        bind_webview_session(form.webview, server.url, server.session_token)
        # Avoid an accent-colored top edge inherited from Windows.
        hwnd = form.Handle.ToInt64()
        none = ctypes.c_uint(0xfffffffe)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 34, ctypes.byref(none), ctypes.sizeof(none)
        )

    window.events.before_show += neutral_window_edge
    window.events.before_show += api._install_tray_icon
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
