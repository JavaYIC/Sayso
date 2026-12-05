"""Signed local updates for an installed single-file Windows app."""
import base64
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as w
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

from update_public import RELEASE_PUBLIC

DEFAULT_PORT = 8767
_LOCK = threading.Lock()
_CACHE = None


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,5}(?:\.\d{1,5}){2,3}", value):
        raise ValueError("Invalid release number")
    fields = [int(field) for field in value.split(".")]
    return tuple((fields + [0])[:4])


def windows_version(path):
    version = ct.WinDLL("version")
    ignored = w.DWORD()
    size = version.GetFileVersionInfoSizeW(str(path), ct.byref(ignored))
    if not size:
        raise ValueError("Executable has no file version")
    data = ct.create_string_buffer(size)
    pointer, length = ct.c_void_p(), w.UINT()
    if not version.GetFileVersionInfoW(str(path), 0, size, data) or not version.VerQueryValueW(
        data, "\\", ct.byref(pointer), ct.byref(length)
    ) or length.value < 16:
        raise ValueError("Invalid file version")
    fixed = ct.cast(pointer, ct.POINTER(w.DWORD))
    if fixed[0] != 0xFEEF04BD:
        raise ValueError("Invalid file version")
    parts = [fixed[2] >> 16, fixed[2] & 65535, fixed[3] >> 16, fixed[3] & 65535]
    return ".".join(map(str, parts if parts[-1] else parts[:3]))


def signed(data, signature):
    if len(signature) != 64:
        return False
    bcrypt = ct.WinDLL("bcrypt")
    alg, key = ct.c_void_p(), ct.c_void_p()
    if bcrypt.BCryptOpenAlgorithmProvider(ct.byref(alg), "ECDSA_P256", None, 0):
        return False
    try:
        # BCRYPT_ECCPUBLIC_BLOB: "ECS1", little-endian coordinate size, big-endian X and Y.
        blob = b"ECS1\x20\x00\x00\x00" + RELEASE_PUBLIC
        if bcrypt.BCryptImportKeyPair(alg, None, "ECCPUBLICBLOB", ct.byref(key), blob, len(blob), 0):
            return False
        hashed = hashlib.sha256(data).digest()
        return bcrypt.BCryptVerifySignature(key, None, hashed, len(hashed), signature, len(signature), 0) == 0
    finally:
        if key.value:
            bcrypt.BCryptDestroyKey(key)
        bcrypt.BCryptCloseAlgorithmProvider(alg, 0)


def read_offer(folder, expected_target=None):
    meta, payload = folder / "release.json", folder / "pending.exe"
    if folder.name != ".updates" or folder.is_junction() or any(p.is_symlink() for p in (folder, meta, payload)):
        raise ValueError("Unexpected update directory")
    with meta.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("Release manifest too large")
    envelope = json.loads(raw)
    data = envelope["release"]
    if not isinstance(data, dict) or not signed(canonical(data), base64.b64decode(envelope["signature"], validate=True)):
        raise ValueError("Invalid release signature")
    name = data["name"]
    if (data["product"] != "shenggao-windows-x64" or Path(name).name != name or ":" in name
            or Path(name).suffix.lower() != ".exe" or version_tuple(data["version"]) <= version_tuple(data["from"])):
        raise ValueError("Invalid release target")
    target = folder.parent / name
    if target.is_symlink() or (expected_target is not None and target != expected_target):
        raise ValueError("Unexpected installed file")
    if digest(target) != data["from_sha256"] or digest(payload) != data["sha256"]:
        raise ValueError("Release has changed")
    return data


def available(server):
    global _CACHE
    if not getattr(sys, "frozen", False) or server.fixture:
        return None
    target = Path(sys.executable).resolve()
    folder = target.parent / ".updates"
    try:
        stamps = tuple((s.st_mtime_ns, s.st_size) for s in
                       (p.stat() for p in (target, folder/"release.json", folder/"pending.exe")))
    except OSError:
        return None
    with _LOCK:
        identity = (target, stamps)
        if _CACHE and _CACHE[0] == identity:
            return _CACHE[1]
        try:
            offer = {"version": read_offer(folder, target)["version"]}
        except (OSError, ValueError, KeyError, TypeError):
            offer = None
        _CACHE = (identity, offer)
        return offer


def launch(path, args):
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return subprocess.Popen([str(path), *args], env=env, cwd=str(path.parent), creationflags=subprocess.CREATE_NO_WINDOW)


def begin(server, window):
    if not available(server):
        return False
    target = Path(sys.executable).resolve()
    folder = target.parent / ".updates"
    try:
        read_offer(folder, target)
        launch(folder/"pending.exe", ["--apply-update", "--port", str(server.server_port)])
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def target_windows(target):
    user = ct.WinDLL("user32")
    kernel = ct.WinDLL("kernel32")
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ct.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]
    user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ct.c_int]
    found = []
    @ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(hwnd, _):
        title = ct.create_unicode_buffer(120)
        user.GetWindowTextW(hwnd, title, len(title))
        if title.value not in ("Sayso", "有话直输", "声稿", "Shenggao"):
            return True
        owner = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, ct.byref(owner))
        handle = kernel.OpenProcess(0x1000, False, owner.value)
        if handle:
            try:
                path = ct.create_unicode_buffer(32768)
                size = w.DWORD(len(path))
                if kernel.QueryFullProcessImageNameW(handle, 0, path, ct.byref(size)) and Path(path.value) == target:
                    found.append(hwnd)
            finally:
                kernel.CloseHandle(handle)
        return True
    user.EnumWindows(visit, 0)
    return found


def close_window(target):
    post = ct.WinDLL("user32").PostMessageW
    post.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    for hwnd in target_windows(target):
        post(hwnd, 0x10, 0, 0)  # normal WM_CLOSE; never terminate the user's existing application


@contextmanager
def mutex(target, purpose):
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ct.c_void_p, w.BOOL, w.LPCWSTR]
    kernel.CreateMutexW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    name = "Local\\Shenggao-" + purpose + "-" + hashlib.sha256(str(target).casefold().encode()).hexdigest()[:24]
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        raise OSError("不能创建更新锁。")
    exists = ct.get_last_error() == 183
    try:
        yield not exists
    finally:
        kernel.CloseHandle(handle)


def replace_retry(source, destination, timeout=35):
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.25)


def notify_shell_update(target):
    try:
        notify = ct.WinDLL("shell32").SHChangeNotify
        notify.argtypes = (w.LONG, w.UINT, w.LPCWSTR, ct.c_void_p)
        notify.restype = None
        # SHCNE_UPDATEITEM with SHCNF_PATHW refreshes only the affected items.
        notify(0x2000, 0x0005, str(target), None)
        shortcut = target.with_suffix(".lnk")
        if shortcut.is_file():
            notify(0x2000, 0x0005, str(shortcut), None)
    except (AttributeError, OSError):
        pass


def running_version(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=.75)
    try:
        connection.request("GET", "/api/status")
        reply = connection.getresponse()
        if reply.status == 200:
            status = json.loads(reply.read(4096))
            if status.get("app") == "voice-compare.windows" and not status.get("fixture"):
                return status.get("version")
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        connection.close()
    return None


@contextmanager
def scratch_files(folder):
    # Keep the install folder's inherited ACL on the executable being moved
    # into place. A Python private temp directory limits it to the worker owner.
    transaction = folder / ("install-" + uuid.uuid4().hex)
    transaction.mkdir()
    replacement = transaction / "next.bin"
    original = transaction / "before.bin"
    try:
        yield replacement, original
    finally:
        replacement.unlink(missing_ok=True)
        original.unlink(missing_ok=True)
        transaction.rmdir()


def apply(folder, port):
    data = read_offer(folder)
    target = folder.parent / data["name"]
    with mutex(target, "apply") as unique:
        if not unique:
            return
        args = ["--port", str(port)] if port != DEFAULT_PORT else []
        with scratch_files(folder) as (staged, backup):
            rollback = folder / "previous.bin"
            shutil.copyfile(folder/"pending.exe", staged)
            shutil.copyfile(target, backup)
            if digest(staged) != data["sha256"] or digest(backup) != data["from_sha256"]:
                raise ValueError("安装文件已改变，请重新提供更新。")
            os.replace(backup, rollback)
            was_open = bool(target_windows(target))
            close_window(target)
            try:
                replace_retry(staged, target)
            except OSError as error:
                if was_open and not target_windows(target) and target.exists():
                    launch(target, args)
                raise RuntimeError("未能替换程序，原版本已保留。请稍后重试。") from error
        try:
            new = launch(target, args)
            deadline = time.monotonic() + 50
            while time.monotonic() < deadline:
                if running_version(port) == data["version"] and target_windows(target):
                    notify_shell_update(target)
                    return
                if new.poll() is not None and new.returncode != 0:
                    break
                time.sleep(.3)
        except OSError:
            pass
        close_window(target)
        try:
            replace_retry(rollback, target)
        except OSError as exc:
            raise RuntimeError("新版未就绪。请关闭 Sayso，原版本已备份到 .updates/previous.bin。") from exc
        launch(target, args)
        raise RuntimeError("新版未能启动，已恢复并重新打开之前的版本。")


def message(text):
    ct.windll.user32.MessageBoxW(None, text, "Sayso 更新", 0x30 | 0x40000)


def run_update_command(args):
    path = Path(sys.executable).resolve()
    flags = {"--offer-update", "--apply-update"}
    if not args and path.parent.name == ".updates" and path.name == "pending.exe":
        args = ["--offer-update"]
    if not args or args[0] not in flags:
        return False
    try:
        if (path.parent.name != ".updates" or path.name.lower() != "pending.exe" or
                (len(args) != 1 and not (len(args) == 3 and args[1] == "--port" and args[2].isdigit()))):
            raise ValueError("更新参数无效。")
        port = int(args[2]) if len(args) == 3 else DEFAULT_PORT
        if not 0 < port < 65536:
            raise ValueError("更新端口无效。")
        if args[0] == "--offer-update":
            from update_offer import show_offer
            data = read_offer(path.parent)
            with mutex(path.parent.parent/data["name"], "offer") as unique:
                if unique:
                    show_offer(path, data, port)
        else:
            apply(path.parent, port)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        message(str(error) if isinstance(error, RuntimeError) else "更新包未通过验证，或安装目录暂不可写。当前版本仍可使用。")
    return True
