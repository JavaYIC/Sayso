"""Subset of CLR bindings used by the Sayso Python bridge."""

import builtins
from collections.abc import Callable
from typing import Generic, TypeVar

String = str
Int64 = int
Boolean = bool
_T = TypeVar("_T")
_R = TypeVar("_R")

class Exception(builtins.Exception): ...

class Action(Generic[_T]):
    def __init__(self, callback: Callable[[_T], None] | Callable[[], None]) -> None: ...

class Func(Generic[_T, _R]):
    def __init__(self, callback: Callable[[_T], _R]) -> None: ...

class IntPtr:
    def __init__(self, value: int) -> None: ...
    def ToInt64(self) -> int: ...
