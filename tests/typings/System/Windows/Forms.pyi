from collections.abc import Callable
from typing import ClassVar, Self

from System import IntPtr
from System.Drawing import Color, Font, Icon, Point, Rectangle, Size

class _Event:
    def __iadd__(self, callback: Callable[[object, object], None]) -> Self: ...

class _Disposable:
    def Dispose(self) -> None: ...

class ApplicationContext(_Disposable):
    def ExitThread(self) -> None: ...

class Application:
    @staticmethod
    def EnableVisualStyles() -> None: ...
    @staticmethod
    def Run(context: ApplicationContext) -> None: ...

class MessageBox:
    @staticmethod
    def Show(owner: Form, message: str, title: str) -> object: ...

class _Control(_Disposable):
    Location: Point
    Text: str
    Font: Font
    Size: Size
    ForeColor: Color
    BackColor: Color
    Enabled: bool
    AutoSize: bool
    Click: _Event

class _Children:
    def Add(self, item: _Control) -> None: ...

class Label(_Control): ...

class FlatStyle:
    Flat: ClassVar[FlatStyle]

class _FlatAppearance:
    BorderSize: int

class Button(_Control):
    FlatStyle: FlatStyle
    FlatAppearance: _FlatAppearance

class FormBorderStyle: ...
class FormStartPosition:
    Manual: ClassVar[FormStartPosition]

class Form(_Control):
    Handle: IntPtr
    ClientSize: Size
    FormBorderStyle: FormBorderStyle
    StartPosition: FormStartPosition
    ShowInTaskbar: bool
    Icon: Icon
    Left: int
    Top: int
    Width: int
    Height: int
    DeviceDpi: int
    Visible: bool
    Controls: _Children
    def Show(self) -> None: ...
    def Hide(self) -> None: ...

class Screen:
    WorkingArea: Rectangle
    @staticmethod
    def FromHandle(hwnd: IntPtr) -> Screen: ...

class CloseReason:
    UserClosing: ClassVar[CloseReason]

class _MenuItems:
    def Add(self, text: str) -> _Control: ...

class ContextMenuStrip(_Disposable):
    Items: _MenuItems

class NotifyIcon(_Disposable):
    Text: str
    Visible: bool
    Icon: Icon
    ContextMenuStrip: ContextMenuStrip
    DoubleClick: _Event

class Timer(_Disposable):
    Interval: int
    Tick: _Event
    def Start(self) -> None: ...
