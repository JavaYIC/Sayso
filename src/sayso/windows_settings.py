"""Windows shortcut, startup, and recording audio settings."""

import ctypes as ct
import os
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as win
from pathlib import Path
from uuid import UUID

if os.name == "nt":
    import winreg


MODES = ("dictate", "translate", "ask", "context", "selection-translate")
DICTATION_HOLD_SECONDS = 0.45
MUTE_LIMIT_SECONDS = 5 * 60 + 5
MODIFIER_VKS = {
    "ShiftLeft": 0xa0, "ShiftRight": 0xa1,
    "ControlLeft": 0xa2, "ControlRight": 0xa3,
    "AltLeft": 0xa4, "AltRight": 0xa5,
    "MetaLeft": 0x5b, "MetaRight": 0x5c,
}
MODIFIERS = frozenset(MODIFIER_VKS)
FUNCTION_KEYS = {0x70 + i: f"F{i + 1}" for i in range(24)}
SCAN_CODES = {
    **dict(enumerate(("Escape", *[f"Digit{i}" for i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 0)],
                       "Minus", "Equal", "Backspace", "Tab"), 0x01)),
    **dict(enumerate((*(f"Key{c}" for c in "QWERTYUIOP"), "BracketLeft", "BracketRight", "Enter"), 0x10)),
    **dict(enumerate((*(f"Key{c}" for c in "ASDFGHJKL"), "Semicolon", "Quote", "Backquote"), 0x1e)),
    **dict(enumerate(("Backslash", *(f"Key{c}" for c in "ZXCVBNM"), "Comma", "Period", "Slash"), 0x2b)),
    0x37: "NumpadMultiply", 0x39: "Space", 0x3a: "CapsLock",
    0x45: "NumLock", 0x46: "ScrollLock", 0x47: "Numpad7", 0x48: "Numpad8",
    0x49: "Numpad9", 0x4a: "NumpadSubtract", 0x4b: "Numpad4", 0x4c: "Numpad5",
    0x4d: "Numpad6", 0x4e: "NumpadAdd", 0x4f: "Numpad1", 0x50: "Numpad2",
    0x51: "Numpad3", 0x52: "Numpad0", 0x53: "NumpadDecimal", 0x56: "IntlBackslash",
}
EXTENDED_SCAN_CODES = {
    0x1c: "NumpadEnter", 0x35: "NumpadDivide", 0x37: "PrintScreen",
    0x47: "Home", 0x48: "ArrowUp", 0x49: "PageUp", 0x4b: "ArrowLeft",
    0x4d: "ArrowRight", 0x4f: "End", 0x50: "ArrowDown", 0x51: "PageDown",
    0x52: "Insert", 0x53: "Delete", 0x5d: "ContextMenu",
}
SPECIAL_KEYS = {0x13: "Pause", 0x90: "NumLock", 0x91: "ScrollLock"}
ALLOWED_KEYS = MODIFIERS.union(FUNCTION_KEYS.values(), SCAN_CODES.values(),
                               EXTENDED_SCAN_CODES.values(), SPECIAL_KEYS.values())


def key_code(vk, scan, extended):
    if vk in (0x10, 0xa0, 0xa1):
        return "ShiftRight" if vk == 0xa1 or scan == 0x36 else "ShiftLeft"
    if vk in (0x11, 0xa2, 0xa3):
        return "ControlRight" if vk == 0xa3 or extended else "ControlLeft"
    if vk in (0x12, 0xa4, 0xa5):
        return "AltRight" if vk == 0xa5 or extended else "AltLeft"
    if vk in (0x5b, 0x5c):
        return "MetaRight" if vk == 0x5c else "MetaLeft"
    return (FUNCTION_KEYS.get(vk) or SPECIAL_KEYS.get(vk)
            or (EXTENDED_SCAN_CODES if extended else SCAN_CODES).get(scan))


class ShortcutMatcher:
    """Prefer the most specific chord and emit it once when a key is released."""

    def __init__(self, bindings, *, allow_hold=False):
        if not isinstance(bindings, dict) or set(bindings) - set(MODES):
            raise ValueError("快捷键设置无效。")
        self.bindings: dict[frozenset[str], str] = {}
        for mode in MODES:
            variants = bindings.get(mode, [])
            if not isinstance(variants, list) or len(variants) > 12:
                raise ValueError("每种模式最多支持 12 组快捷键。")
            seen = set()
            for variant in variants:
                if (not isinstance(variant, list) or not 1 <= len(variant) <= 5
                        or any(not isinstance(code, str) or code not in ALLOWED_KEYS for code in variant)):
                    raise ValueError("这个按键组合无法注册。")
                combo = frozenset(variant)
                registered = self.bindings.get(combo)
                shared_translation = mode == "selection-translate" and registered == "translate"
                if (len(combo) != len(variant) or combo in seen
                        or (registered is not None and not shared_translation)):
                    raise ValueError("这组快捷键已使用。")
                seen.add(combo)
                self.bindings[combo] = "translate" if mode == "selection-translate" else mode
        self.tracked = MODIFIERS.union(*self.bindings)
        self.pressed = set()
        self.pending = None
        self.allow_hold = allow_hold
        self.hold_deadline = None
        self.held_chord = None

    def held_mode(self, now):
        if self.hold_deadline is None or now < self.hold_deadline:
            return None
        self.held_chord = self.pending
        self.pending = None
        self.hold_deadline = None
        return "reply-modes"

    def discard_released_modifiers(self, current_key, is_released):
        released = {code for code in self.pressed & MODIFIERS if code != current_key and is_released(code)}
        self.pressed.difference_update(released)
        if self.pending and self.pending & released:
            self.pending = None
            self.hold_deadline = None
        if self.held_chord and self.held_chord & released:
            self.held_chord = None
            return True
        return False

    def transition(self, code, pressed, now=None):
        if now is None:
            now = time.monotonic()
        if not pressed:
            self.pressed.discard(code)
            if self.held_chord and code in self.held_chord:
                self.held_chord = None
                return "reply-modes-release"
            if self.pending and code in self.pending:
                # A key release can arrive before Windows dispatches the hold
                # timer. Until the picker has opened, finish the tap normally.
                mode = self.bindings[self.pending]
                self.pending = None
                self.hold_deadline = None
                return mode
            return None

        if code in self.pressed:
            return None
        if code in self.tracked:
            self.pressed.add(code)
        if self.held_chord:
            return None
        held_modifiers = self.pressed & MODIFIERS
        if self.pending and (self.pending & MODIFIERS != held_modifiers
                             or (self.pending <= MODIFIERS and code not in MODIFIERS)):
            self.pending = None
            self.hold_deadline = None

        matching = [
            combo for combo in self.bindings
            if code in combo and combo <= self.pressed and combo & MODIFIERS == held_modifiers
        ]
        if matching:
            chord = max(matching, key=len)
            if self.pending is None or len(chord) >= len(self.pending):
                self.pending = chord
                if self.allow_hold and self.bindings[chord] == "dictate":
                    self.hold_deadline = now + DICTATION_HOLD_SECONDS
                else:
                    self.hold_deadline = None
        return None


class KbdData(ct.Structure):
    _fields_ = [
        ("vk", win.DWORD), ("scan", win.DWORD), ("flags", win.DWORD),
        ("time", win.DWORD), ("extra", ct.c_size_t),
    ]


class KeyboardInput(ct.Structure):
    _fields_ = [
        ("vk", win.WORD), ("scan", win.WORD), ("flags", win.DWORD),
        ("time", win.DWORD), ("extra", ct.c_size_t),
    ]


class MouseInput(ct.Structure):
    _fields_ = [
        ("x", win.LONG), ("y", win.LONG), ("data", win.DWORD),
        ("flags", win.DWORD), ("time", win.DWORD), ("extra", ct.c_size_t),
    ]


class InputValue(ct.Union):
    # SendInput expects the full union size, including its mouse member.
    _fields_ = [("keyboard", KeyboardInput), ("mouse", MouseInput)]


class Input(ct.Structure):
    _fields_ = [("type", win.DWORD), ("value", InputValue)]


class AltShortcutFilter:
    """Keep a recognized Alt chord from moving focus to the system menu."""

    def __init__(self):
        self.deferred = {}
        self.swallow_release = set()

    def suppress(self, code, down, event, *, defer_alt, matched, replay):
        if code in self.swallow_release:
            if not down:
                self.swallow_release.remove(code)
            return True
        if code in self.deferred:
            if not down:
                self.swallow_release.update(self.deferred.keys() - {code})
                self.deferred.clear()
            return True
        if not down:
            return False
        if defer_alt or (self.deferred and matched):
            self.deferred[code] = event
            return True
        if self.deferred:
            deferred = tuple(self.deferred.values())
            self.deferred.clear()
            return replay(*deferred, event)
        return False


class KeyboardListener:
    def __init__(self, matcher, publish):
        self.matcher = matcher
        self.publish = publish
        self.ready = threading.Event()
        self.error = False
        self.thread_id = None
        self.thread = threading.Thread(target=self._run, name="Windows shortcuts", daemon=True)
        self.thread.start()

    @property
    def active(self):
        return self.ready.is_set() and not self.error and self.thread.is_alive()

    def _run(self):
        # Keep Alt shortcuts away from the foreground menu. If the user
        # extends one into an unbound chord, pass its keys through in order.
        hook = None
        try:
            user32 = ct.WinDLL("user32", use_last_error=True)
            kernel32 = ct.WinDLL("kernel32", use_last_error=True)
            callback_type = ct.WINFUNCTYPE(ct.c_ssize_t, ct.c_int, win.WPARAM, win.LPARAM)
            install = user32.SetWindowsHookExW
            install.argtypes = (ct.c_int, callback_type, win.HINSTANCE, win.DWORD)
            install.restype = win.HHOOK
            forward = user32.CallNextHookEx
            forward.argtypes = (win.HHOOK, ct.c_int, win.WPARAM, win.LPARAM)
            forward.restype = ct.c_ssize_t
            release = user32.UnhookWindowsHookEx
            release.argtypes = (win.HHOOK,)
            get_message = user32.GetMessageW
            get_message.argtypes = (ct.POINTER(win.MSG), win.HWND, win.UINT, win.UINT)
            get_message.restype = ct.c_int
            kernel32.GetModuleHandleW.argtypes = (win.LPCWSTR,)
            kernel32.GetModuleHandleW.restype = win.HMODULE
            kernel32.GetCurrentThreadId.restype = win.DWORD
            user32.GetForegroundWindow.restype = win.HWND
            user32.GetWindowThreadProcessId.argtypes = (win.HWND, ct.POINTER(win.DWORD))
            user32.GetAsyncKeyState.argtypes = (ct.c_int,)
            user32.GetAsyncKeyState.restype = ct.c_short
            user32.SendInput.argtypes = (win.UINT, ct.POINTER(Input), ct.c_int)
            user32.SendInput.restype = win.UINT
            user32.SetTimer.argtypes = (win.HWND, ct.c_size_t, win.UINT, ct.c_void_p)
            user32.SetTimer.restype = ct.c_size_t
            user32.KillTimer.argtypes = (win.HWND, ct.c_size_t)
            timer = 0
            escape_down = False
            alt_shortcuts = AltShortcutFilter()

            def replay_alt_chord(*keys):
                # Reinsert the downs in one batch to keep their order. The
                # original ups pass through and the matcher ignores injection.
                events = (Input * len(keys))()
                for event, (vk, scan, flags, extra) in zip(events, keys):
                    event.type = 1  # INPUT_KEYBOARD
                    event.value.keyboard = KeyboardInput(vk, scan, flags & 1, 0, extra)
                return user32.SendInput(len(keys), events, ct.sizeof(Input)) == len(keys)

            def external_foreground():
                hwnd = user32.GetForegroundWindow()
                pid = win.DWORD()
                if not hwnd or not user32.GetWindowThreadProcessId(hwnd, ct.byref(pid)):
                    return False
                # Sayso's own window needs these events for editing shortcuts.
                return pid.value != os.getpid()

            def modifier_released(code):
                # Windows never saw the downs of keys still owned by the Alt
                # filter. Their async state cannot tell us whether they are held.
                return (code not in alt_shortcuts.deferred and code not in alt_shortcuts.swallow_release
                        and user32.GetAsyncKeyState(MODIFIER_VKS[code]) >= 0)

            def emit(mode, now):
                anchor = None
                if mode in ("context", "reply-modes", "reply-modes-release", "translate"):
                    anchor = [] if mode == "reply-modes-release" else [user32.GetForegroundWindow() or 0]
                    point = win.POINT()
                    # The picker shares the application's DPI context. The OCR
                    # helper uses a separate, per-monitor-aware process.
                    cursor_position = user32.GetPhysicalCursorPos if mode in ("context", "translate") else user32.GetCursorPos
                    if cursor_position(ct.byref(point)):
                        anchor.extend((point.x, point.y))
                self.publish(now, mode, anchor)

            @callback_type
            def observe(action, message, data):
                nonlocal timer, escape_down
                if action == 0 and message in (0x100, 0x101, 0x104, 0x105):
                    item = ct.cast(data, ct.POINTER(KbdData)).contents
                    if not item.flags & 0x10:  # Ignore synthetic input.
                        code = key_code(item.vk, item.scan & 0xff, bool(item.flags & 1))
                        matcher = self.matcher
                        now = time.monotonic()
                        previous_deadline = matcher.hold_deadline
                        pressed = message in (0x100, 0x104)
                        new_press = pressed and code not in matcher.pressed
                        if new_press and matcher.discard_released_modifiers(code, modifier_released):
                            emit("reply-modes-cancel", now)
                        mode = matcher.transition(code, pressed, now)
                        if matcher.hold_deadline != previous_deadline:
                            if timer:
                                user32.KillTimer(None, timer)
                                timer = 0
                            if matcher.hold_deadline is not None:
                                timer = user32.SetTimer(None, 0, round(DICTATION_HOLD_SECONDS * 1000), None)
                        if mode:
                            emit(mode, now)
                        if matcher.allow_hold and code == "Escape":
                            if pressed and not escape_down:
                                emit("escape", now)
                            escape_down = pressed
                        matched = matcher.pending is not None and code in matcher.pending
                        defer_alt = False
                        if matcher.allow_hold and new_press and matched and code in ("AltLeft", "AltRight"):
                            # AltGr can have a synthetic left Ctrl that our
                            # physical shortcut matcher never sees.
                            untracked_control = any(
                                user32.GetAsyncKeyState(vk) < 0 and control_code not in matcher.pressed
                                for vk, control_code in ((0xa2, "ControlLeft"), (0xa3, "ControlRight"))
                            )
                            defer_alt = not untracked_control and external_foreground()
                        if alt_shortcuts.suppress(
                            code, pressed, (item.vk, item.scan, item.flags, item.extra),
                            defer_alt=defer_alt, matched=matched, replay=replay_alt_chord,
                        ):
                            return 1
                return forward(hook, action, message, data)

            message = win.MSG()
            user32.PeekMessageW(ct.byref(message), None, 0, 0, 0)
            self.thread_id = kernel32.GetCurrentThreadId()
            hook = install(13, observe, kernel32.GetModuleHandleW(None), 0)
            self.error = not hook
            self.ready.set()
            if hook:
                while get_message(ct.byref(message), None, 0, 0) > 0:
                    if message.message != 0x113 or not timer or message.wParam != timer:
                        continue
                    matcher = self.matcher
                    now = time.monotonic()
                    mode = matcher.held_mode(now)
                    if matcher.hold_deadline is None:
                        user32.KillTimer(None, timer)
                        timer = 0
                    else:
                        user32.SetTimer(None, timer, max(10, round((matcher.hold_deadline - now) * 1000)), None)
                    if mode:
                        emit(mode, now)
        except (OSError, AttributeError):
            self.error = True
        finally:
            if hook:
                release(hook)
            self.ready.set()

    def close(self):
        if self.thread_id is not None and self.thread.is_alive():
            post_quit = ct.WinDLL("user32", use_last_error=True).PostThreadMessageW
            post_quit.argtypes = (win.DWORD, win.UINT, win.WPARAM, win.LPARAM)
            post_quit(self.thread_id, 0x12, 0, 0)  # WM_QUIT
            self.thread.join(timeout=1.0)


PVOID = ct.c_void_p
PPOINTER = ct.POINTER(PVOID)
GUID = ct.c_ubyte * 16


def guid(value):
    return GUID.from_buffer_copy(UUID(value).bytes_le)


MMDEVICE_ENUMERATOR_CLASS = guid("bcde0395-e52f-467c-8e3d-c4579291692e")
MMDEVICE_ENUMERATOR = guid("a95664d2-9614-4f35-a746-de8db63617e6")
AUDIO_SESSION_MANAGER = guid("77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f")
AUDIO_SESSION_CONTROL = guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d")
SIMPLE_AUDIO_VOLUME = guid("87ce5498-68d6-44e5-9215-6da47ef883d8")


def com_method(interface, slot, result, *types):
    vtable = ct.cast(interface, ct.POINTER(PPOINTER)).contents
    return ct.WINFUNCTYPE(result, PVOID, *types)(vtable[slot])


def com_call(interface, slot, types, *arguments):
    value = com_method(interface, slot, ct.c_long, *types)(interface, *arguments)
    if value < 0:
        raise OSError(f"Windows 音频服务错误 0x{value & 0xffffffff:08x}。")
    return value


@contextmanager
def com_interface():
    interface = PVOID()
    try:
        yield interface, ct.byref(interface)
    finally:
        if interface:
            com_method(interface, 2, win.ULONG)(interface)  # IUnknown::Release


def adjust_audio_sessions(changed, mute):
    """Change mute state on render sessions. Track only sessions changed by the app."""
    ole = ct.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = (PVOID, win.DWORD)
    ole.CoInitializeEx.restype = ct.c_long
    ole.CoCreateInstance.argtypes = (ct.POINTER(GUID), PVOID, win.DWORD, ct.POINTER(GUID), PPOINTER)
    ole.CoCreateInstance.restype = ct.c_long
    ole.CoTaskMemFree.argtypes = (PVOID,)
    ole.CoTaskMemFree.restype = None
    if ole.CoInitializeEx(None, 0) < 0:
        raise OSError("无法连接 Windows 音频服务。")
    try:
        with ExitStack() as objects:
            enumerator, enum_out = objects.enter_context(com_interface())
            result = ole.CoCreateInstance(ct.byref(MMDEVICE_ENUMERATOR_CLASS), None, 1,
                                          ct.byref(MMDEVICE_ENUMERATOR), enum_out)
            if result < 0:
                raise OSError("无法连接 Windows 音频服务。")
            devices, devices_out = objects.enter_context(com_interface())
            # IMMDeviceEnumerator::EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)
            com_call(enumerator, 3, (ct.c_int, win.DWORD, PPOINTER), 0, 1, devices_out)
            device_count = win.UINT()
            com_call(devices, 3, (ct.POINTER(win.UINT),), ct.byref(device_count))
            for index in range(device_count.value):
                with com_interface() as (device, device_out):
                    com_call(devices, 4, (win.UINT, PPOINTER), index, device_out)
                    adjust_device_sessions(ole, device, changed, mute)
    finally:
        ole.CoUninitialize()


def audio_string(ole, interface, slot):
    value = PVOID()
    com_call(interface, slot, (PPOINTER,), ct.byref(value))
    try:
        return ct.wstring_at(value) if value else ""
    finally:
        ole.CoTaskMemFree(value)


def adjust_device_sessions(ole, device, changed, mute):
    device_id = audio_string(ole, device, 5)  # IMMDevice::GetId
    with ExitStack() as objects:
        manager, manager_out = objects.enter_context(com_interface())
        com_call(device, 3, (ct.POINTER(GUID), win.DWORD, PVOID, PPOINTER),
                 ct.byref(AUDIO_SESSION_MANAGER), 1, None, manager_out)  # IMMDevice::Activate
        sessions, sessions_out = objects.enter_context(com_interface())
        com_call(manager, 5, (PPOINTER,), sessions_out)  # IAudioSessionManager2::GetSessionEnumerator
        count = ct.c_int()
        com_call(sessions, 3, (ct.POINTER(ct.c_int),), ct.byref(count))
        for index in range(count.value):
            try:
                adjust_session(ole, sessions, index, device_id, changed, mute)
            except OSError:
                # A session can expire between enumeration and the volume call.
                continue


def adjust_session(ole, sessions, index, device_id, changed, mute):
    with ExitStack() as objects:
        session, session_out = objects.enter_context(com_interface())
        com_call(sessions, 4, (ct.c_int, PPOINTER), index, session_out)
        control, control_out = objects.enter_context(com_interface())
        com_call(session, 0, (ct.POINTER(GUID), PPOINTER), ct.byref(AUDIO_SESSION_CONTROL), control_out)
        session_id = audio_string(ole, control, 13)  # IAudioSessionControl2::GetSessionInstanceIdentifier
        identity = (device_id, session_id)
        if not session_id or (mute and identity in changed) or (not mute and identity not in changed):
            return

        volume, volume_out = objects.enter_context(com_interface())
        com_call(session, 0, (ct.POINTER(GUID), PPOINTER), ct.byref(SIMPLE_AUDIO_VOLUME), volume_out)
        current = win.BOOL()
        com_call(volume, 6, (ct.POINTER(win.BOOL),), ct.byref(current))  # ISimpleAudioVolume::GetMute
        if bool(current.value) != mute:
            com_call(volume, 5, (win.BOOL, ct.POINTER(GUID)), mute, None)
            if mute:
                changed.add(identity)
        if not mute:
            changed.discard(identity)


class WindowsIntegration:
    RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
    RUN_NAME = "AudioDraftCompare"

    def __init__(self, script_path=None, browser_port=0):
        self.available = os.name == "nt"
        self.frozen = bool(getattr(sys, "frozen", False))
        self.startup_path = Path(
            sys.executable if self.frozen else script_path or Path(__file__).with_name("server.py")
        ).resolve()
        self.browser_port = browser_port
        self._lock = threading.RLock()
        self._events: deque[tuple[float, str, list[int] | None]] = deque(maxlen=12)
        self._events_ready = threading.Condition()
        self._shortcut_generation = 0
        self._keys = None
        self._muted_sessions = set()
        self._muted_at = None
        self._last_poll = time.monotonic()
        self._watchdog = None
        self._closed = False

    def status(self):
        return {
            "available": self.available,
            "startup": self.available and self._startup_enabled(),
            "shortcuts": bool(self._keys and self._keys.active),
            "canMute": self.available,
            "mute": self._muted_at is not None,
        }

    def _publish_shortcut(self, now, mode, anchor):
        with self._events_ready:
            self._events.append((now, mode, anchor))
            self._events_ready.notify()

    def events(self):
        with self._events_ready:
            self._last_poll = time.monotonic()
            generation = self._shortcut_generation
            # notify() wakes immediately for a shortcut. Retain a heartbeat well
            # below the audio watchdog's 12-second limit while idle.
            self._events_ready.wait_for(
                lambda: self._events or self._closed or generation != self._shortcut_generation, timeout=4.0
            )
            if generation != self._shortcut_generation or self._closed:
                return {"events": []}
            now = time.monotonic()
            events = [{"mode": mode, "anchor": anchor} for received, mode, anchor in self._events
                      if now - received < 3]
            self._events.clear()
            keys = self._keys
            if keys is not None and keys.ready.is_set() and not keys.active:
                return {"events": events, "needsRegistration": True}
            return {"events": events}

    def action(self, payload):
        if not self.available:
            raise OSError("此设置需要 Windows。")
        if not isinstance(payload, dict):
            raise TypeError("设置格式无效。")
        with self._lock:
            if self._closed:
                raise OSError("应用正在退出。")
            action = payload.get("action")
            if action == "shortcuts":
                self._set_shortcuts(payload.get("bindings"))
            elif action == "startup" and type(payload.get("enabled")) is bool:
                self._set_startup(payload["enabled"])
            elif (action == "recording" and type(payload.get("active")) is bool
                  and type(payload.get("mute")) is bool):
                self._set_recording_mute(payload["active"] and payload["mute"])
            else:
                raise ValueError("无法应用此设置。")
            return self.status()

    def _set_shortcuts(self, bindings):
        matcher = ShortcutMatcher(bindings, allow_hold=self.frozen)
        with self._events_ready:
            # A pending request from the old WebView must not consume the first
            # shortcut after a reload or a settings change.
            self._shortcut_generation += 1
            self._events_ready.notify_all()
            self._events.clear()
            if self._keys and self._keys.matcher.held_chord:
                self._publish_shortcut(time.monotonic(), "reply-modes-cancel", None)
        if not matcher.bindings:
            if self._keys:
                self._keys.close()
                self._keys = None
            return
        if self._keys and self._keys.active:
            self._keys.matcher = matcher
            return
        self._keys = KeyboardListener(matcher, self._publish_shortcut)
        self._keys.ready.wait(timeout=2.0)
        if not self._keys.active:
            self._keys.close()
            self._keys = None
            raise OSError("无法启用 Windows 全局快捷键。")

    def _startup_enabled(self):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.RUN_KEY) as registry:
                command, _ = winreg.QueryValueEx(registry, self.RUN_NAME)
                return str(self.startup_path).casefold() in command.casefold()
        except (OSError, AttributeError):
            return False

    def _set_startup(self, enabled):
        if not enabled and not self._startup_enabled():
            return
        if self.frozen:
            arguments = [str(self.startup_path)]
        else:
            executable = Path(sys.executable)
            windowed = executable.with_name("pythonw.exe")
            arguments = [str(windowed if windowed.is_file() else executable), str(self.startup_path), "--browser"]
        if self.browser_port:
            arguments.extend(("--port", str(self.browser_port)))
        command = subprocess.list2cmdline(arguments)
        if enabled and len(command) > 260:
            raise ValueError("应用路径过长，Windows 无法将它加入启动项。")
        try:
            open_key = winreg.CreateKeyEx if enabled else winreg.OpenKey
            with open_key(winreg.HKEY_CURRENT_USER, self.RUN_KEY, 0, winreg.KEY_SET_VALUE) as registry:
                if enabled:
                    winreg.SetValueEx(registry, self.RUN_NAME, 0, winreg.REG_SZ, command)
                else:
                    winreg.DeleteValue(registry, self.RUN_NAME)
        except OSError:
            raise OSError("无法更改 Windows 开机启动设置。") from None

    def _set_recording_mute(self, enabled):
        if not enabled:
            if self._watchdog:
                self._watchdog.cancel()
                self._watchdog = None
            try:
                if self._muted_sessions:
                    adjust_audio_sessions(self._muted_sessions, False)
            except OSError:
                if not self._closed:
                    self._muted_at = time.monotonic() - MUTE_LIMIT_SECONDS - 1
                    self._schedule_watchdog()
                raise
            self._muted_at = None
            return
        if self._muted_at is not None:
            return

        # Start the watchdog before muting, so a partially successful operation is reversible.
        self._muted_at = self._last_poll = time.monotonic()
        self._schedule_watchdog()
        try:
            adjust_audio_sessions(self._muted_sessions, True)
        except OSError:
            self._set_recording_mute(False)
            raise

    def _schedule_watchdog(self):
        self._watchdog = threading.Timer(4.0, self._restore_if_unattended)
        self._watchdog.daemon = True
        self._watchdog.start()

    def _restore_if_unattended(self):
        with self._lock:
            if self._muted_at is None or self._closed:
                return
            now = time.monotonic()
            if now - self._last_poll > 12 or now - self._muted_at > MUTE_LIMIT_SECONDS:
                try:
                    self._set_recording_mute(False)
                except OSError:
                    pass  # A failed restoration schedules a retry.
            else:
                self._schedule_watchdog()

    def close(self):
        with self._lock:
            self._closed = True
            with self._events_ready:
                self._events_ready.notify_all()
            if self._keys:
                self._keys.close()
                self._keys = None
            try:
                self._set_recording_mute(False)
            except OSError:
                pass
