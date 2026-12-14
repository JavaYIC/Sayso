from typing import ClassVar

class Color:
    @staticmethod
    def FromArgb(r: int, g: int, b: int) -> Color: ...

class FontStyle:
    Bold: ClassVar[FontStyle]

class Font:
    def __init__(self, name: str, size: float, style: FontStyle = ...) -> None: ...

class Icon:
    def __init__(self, path: str) -> None: ...

class Size:
    def __init__(self, width: int, height: int) -> None: ...

class Point:
    def __init__(self, x: int, y: int) -> None: ...

class Rectangle:
    Empty: ClassVar[Rectangle]
    Left: int
    Top: int
    Right: int
    Bottom: int
