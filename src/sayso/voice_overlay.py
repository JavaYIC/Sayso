"""Bridge the dictation UI to the native non-activating Windows overlay."""
from pathlib import Path


class VoiceOverlay:
    def __init__(self, form, on_stop, on_cancel, on_correction, on_correction_trace=None):
        import clr

        clr.AddReference(str(Path(__file__).resolve().parent / "native" / "VoiceOverlay.dll"))
        from Shenggao.Native import DictationOverlay
        from System import Action, String

        self._stop = Action[String](on_stop)
        self._cancel = Action[String](on_cancel)
        self._correction = Action[String](on_correction)
        self._correction_trace = Action[String](on_correction_trace) if on_correction_trace else None
        self._controller = DictationOverlay(form, self._stop, self._cancel, self._correction, self._correction_trace)

    def start(self, token, language="zh-CN", dark=False, pause_music=False):
        self._controller.Start(token, language == "en", dark, pause_music)

    def recording(self, token):
        self._controller.Recording(token)

    def level(self, token, value):
        self._controller.Level(token, value)

    def generating(self, token):
        self._controller.Generating(token)

    def finish(self, token, text, learn=False):
        return self._controller.Finish(token, text, learn)

    def no_speech(self, token):
        return self._controller.NoSpeech(token)

    def fail(self, token, message):
        self._controller.Fail(token, message)

    def cancel(self, token):
        self._controller.Cancel(token)

    def close(self):
        self._controller.Dispose()



class ReplyModeSelector:
    def __init__(self, form, select):
        from sqlite3 import Error as DatabaseError

        import clr

        clr.AddReference(str(Path(__file__).resolve().parent / "native" / "VoiceOverlay.dll"))
        from Shenggao.Native import ReplyModePicker
        from System import Boolean, Func, String

        def save(mode):
            try:
                select(mode)
                return True
            except (ValueError, OSError, DatabaseError):
                from System.Windows.Forms import MessageBox
                MessageBox.Show(form, "无法保存回复模式。", "Sayso")
                return False

        self._select = Func[String, Boolean](save)
        self._picker = ReplyModePicker(form, self._select)

    def show(self, mode, hwnd, language, dark, x=None, y=None):
        position = () if x is None or y is None else (int(x), int(y))
        self._picker.Show(mode, language == "en", dark, hwnd, *position)

    def hide(self):
        self._picker.Hide()

    def release(self, x=None, y=None):
        position = () if x is None or y is None else (int(x), int(y))
        self._picker.Release(*position)

    def close(self):
        self._picker.Dispose()
