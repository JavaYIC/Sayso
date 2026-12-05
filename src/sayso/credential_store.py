"""Protect a credential for the current Windows user before writing it to disk."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import tempfile


def valid_key(key):
    return isinstance(key, str) and re.fullmatch(r"[\x21-\x7e]{1,512}", key) is not None


class DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def crypt(data, *, protect):
    # Both APIs accept null optional description, entropy, reserved and prompt parameters.
    # CRYPTPROTECT_UI_FORBIDDEN keeps the operation noninteractive; the scope is current user.
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = [ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)]
    function.restype = wintypes.BOOL
    local_free = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p
    source = ctypes.create_string_buffer(data)
    source_blob = DataBlob(len(data), ctypes.addressof(source))
    output = DataBlob()
    try:
        if not function(ctypes.byref(source_blob), None, None, None, None, 1, ctypes.byref(output)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(source, 0, ctypes.sizeof(source))
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            local_free(output.data)


class CredentialFile:
    def __init__(self, provider="openai"):
        if provider not in ("openai", "deepseek"):
            raise ValueError("Unknown credential provider")
        self.provider = provider
        appdata = os.getenv("LOCALAPPDATA")
        self.path = (
            Path(appdata) / "Shenggao" / "Credentials" / f"{provider}.bin"
            if os.name == "nt" and appdata else None
        )

    def read(self):
        if self.path is None:
            return "", False
        try:
            with self.path.open("rb") as saved:
                blob = saved.read(16385)
        except FileNotFoundError:
            return "", False
        if not 0 < len(blob) <= 16384:
            raise ValueError("Invalid credential file")
        record = json.loads(crypt(blob, protect=False))
        if (not isinstance(record, dict) or record.get("v") != 1
                or record.get("provider", "openai") != self.provider
                or not valid_key(record.get("key")) or not isinstance(record.get("verified"), bool)):
            raise ValueError("Invalid credential record")
        return record["key"], record["verified"]

    def write(self, key, verified):
        if self.path is None:
            raise OSError("Windows account storage unavailable")
        record = json.dumps({
            "v": 1, "provider": self.provider, "key": key, "verified": verified,
        }).encode("ascii")
        encrypted = crypt(record, protect=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=f"{self.provider}-", suffix=".tmp", delete=False) as saved:
                temporary = Path(saved.name)
                saved.write(encrypted)
                saved.flush()
                os.fsync(saved.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def clear(self):
        if self.path is not None:
            self.path.unlink(missing_ok=True)
