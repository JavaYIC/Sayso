"""Verify, stage and apply signed updates for the installed Windows app."""
import base64
import ctypes as ct
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path

from local_health import read_running_status
from update_public import RELEASE_PUBLIC

DEFAULT_PORT = 8767
_LOCK = threading.Lock()
_CACHE = None
_GITHUB_LOCK = threading.Lock()
_GITHUB_CHECK_EVERY = 300
_GITHUB_RETRY_AFTER = 60
_github_release = None
_github_checking = False
_github_check_after = 0.0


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
    # The frozen bundle contains a data file named VERSION. On Windows its
    # case-insensitive name can shadow a DLL lookup without an extension.
    version = ct.WinDLL("version.dll", winmode=0x00000800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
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
    try:
        envelope = json.loads(raw)
        data = envelope["release"]
        signature = base64.b64decode(envelope["signature"], validate=True)
        valid = isinstance(data, dict) and signed(canonical(data), signature)
    except (KeyError, TypeError, RecursionError, ValueError):
        raise ValueError("Invalid release manifest") from None
    if not valid:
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


def local_offer(target):
    global _CACHE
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
            offer = {"version": read_offer(folder, target)["version"], "source": "local"}
        except (OSError, ValueError, KeyError, TypeError):
            offer = None
        _CACHE = (identity, offer)
        return offer


def github_target(target):
    # The portable signature authorizes the standard executable name only.
    return target.name.lower() == "sayso.exe"


def refresh_github_offer(target):
    global _github_release, _github_checking, _github_check_after
    from github_update import check

    delay = _GITHUB_RETRY_AFTER
    try:
        release = check(windows_version(target), include_manifest=True)
        with _GITHUB_LOCK:
            _github_release = release
        delay = _GITHUB_CHECK_EVERY
    except (OSError, ValueError, RuntimeError):
        # Keep the last signed offer across temporary network failures.
        pass
    finally:
        with _GITHUB_LOCK:
            _github_check_after = time.monotonic() + delay
            _github_checking = False


def github_offer(target):
    global _github_checking
    if not github_target(target):
        return None
    with _GITHUB_LOCK:
        if not _github_checking and time.monotonic() >= _github_check_after:
            _github_checking = True
            threading.Thread(target=refresh_github_offer, args=(target,), daemon=True).start()
        return _github_release


def available(server):
    if not getattr(sys, "frozen", False) or server.fixture:
        return None
    target = Path(sys.executable).resolve()
    local = local_offer(target)
    github = github_offer(target)
    if github and (not local or version_tuple(github[0]["version"]) > version_tuple(local["version"])):
        return {"version": github[0]["version"].removesuffix(".0"), "source": "github"}
    return local


def github_folder(target):
    return target.parent / ".updates" / "github"


def github_install(folder):
    return folder.name == "github" and folder.parent.name == ".updates"


def install_target(folder, name):
    installed_directory = folder.parent.parent if github_install(folder) else folder.parent
    return installed_directory / name


def reject_redirects(*paths):
    if any(path.is_symlink() or path.is_junction() for path in paths):
        raise ValueError("Unexpected update path")


def read_github_offer(folder, expected_target=None):
    from github_update import read_manifest

    if not github_install(folder):
        raise ValueError("Unexpected GitHub update directory")
    payload, manifest = folder / "pending.exe", folder / "release.json"
    reject_redirects(folder.parent, folder, payload, manifest)
    with manifest.open("rb") as stream:
        release = read_manifest(stream.read(4097))
    target = install_target(folder, release["name"])
    reject_redirects(target)
    if expected_target is not None and target != expected_target:
        raise ValueError("Unexpected installed file")
    current = windows_version(target)
    if (
        version_tuple(release["version"]) <= version_tuple(current)
        or not payload.is_file()
        or payload.stat().st_size != release["size"]
        or digest(payload) != release["sha256"]
        or windows_version(payload) != release["version"]
    ):
        raise ValueError("GitHub update is stale or has changed")
    return {**release, "from": current, "from_sha256": digest(target)}


def read_install_offer(folder):
    return read_github_offer(folder) if github_install(folder) else read_offer(folder)


def stage_github_offer(target, release, manifest):
    from github_update import download

    folder = github_folder(target)
    reject_redirects(folder.parent, folder)
    folder.mkdir(parents=True, exist_ok=True)
    reject_redirects(folder.parent, folder, folder / "pending.exe", folder / "release.json")
    try:
        already_staged = read_github_offer(folder, target)
    except (OSError, ValueError, RuntimeError):
        already_staged = None
    if already_staged and (
        already_staged["version"], already_staged["sha256"]
    ) == (release["version"], release["sha256"]):
        return folder

    with scratch_files(folder) as (incoming, metadata):
        download(release, incoming)
        metadata.write_bytes(manifest)
        os.replace(incoming, folder / "pending.exe")
        os.replace(metadata, folder / "release.json")
    read_github_offer(folder, target)
    return folder


def launch(path, args):
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return subprocess.Popen([str(path), *args], env=env, cwd=str(path.parent), creationflags=subprocess.CREATE_NO_WINDOW)


def begin(server, window):
    offer = available(server)
    if not offer:
        return False
    target = Path(sys.executable).resolve()
    try:
        with mutex(target, "download") as unique:
            if not unique:
                return False
            if offer["source"] == "github":
                with _GITHUB_LOCK:
                    selected = _github_release
                if selected is None:
                    return False
                release, metadata = selected
                folder = stage_github_offer(target, release, metadata)
            else:
                folder = target.parent / ".updates"
                read_offer(folder, target)
            if not window.evaluate_js("Boolean(window.canRestartForUpdate?.())"):
                raise RuntimeError("当前操作还没结束，请完成后再升级。")
            launch(folder / "pending.exe", ["--apply-update", "--port", str(server.server_port)])
            return True
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("更新包未通过验证，或安装目录暂不可写。请稍后重试。") from exc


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


def mutex_name(target, purpose):
    path_hash = hashlib.sha256(str(target).casefold().encode()).hexdigest()[:24]
    return "Local\\Shenggao-" + purpose + "-" + path_hash


def is_applying(target):
    kernel = ct.WinDLL("kernel32")
    kernel.OpenMutexW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
    kernel.OpenMutexW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.OpenMutexW(0x100000, False, mutex_name(target, "apply"))  # SYNCHRONIZE
    if not handle:
        return False
    kernel.CloseHandle(handle)
    return True


@contextmanager
def mutex(target, purpose):
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ct.c_void_p, w.BOOL, w.LPCWSTR]
    kernel.CreateMutexW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.CreateMutexW(None, False, mutex_name(target, purpose))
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
    status = read_running_status(port, timeout=.75)
    return status["version"] if status and not status["fixture"] else None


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
    data = read_install_offer(folder)
    target = install_target(folder, data["name"])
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
            backup_path = rollback.relative_to(target.parent).as_posix()
            raise RuntimeError(f"新版未就绪。请关闭 Sayso，原版本已备份到 {backup_path}。") from exc
        launch(target, args)
        raise RuntimeError("新版未能启动，已恢复并重新打开之前的版本。")


def message(text):
    ct.windll.user32.MessageBoxW(None, text, "Sayso 更新", 0x30 | 0x40000)


def run_update_command(args):
    path = Path(sys.executable).resolve()
    flags = {"--offer-update", "--apply-update"}
    in_update_folder = path.parent.name == ".updates" or github_install(path.parent)
    if not args and in_update_folder and path.name == "pending.exe":
        args = ["--offer-update"]
    if not args or args[0] not in flags:
        return False
    try:
        if (not in_update_folder or path.name.lower() != "pending.exe" or
                (len(args) != 1 and not (len(args) == 3 and args[1] == "--port" and args[2].isdigit()))):
            raise ValueError("更新参数无效。")
        port = int(args[2]) if len(args) == 3 else DEFAULT_PORT
        if not 0 < port < 65536:
            raise ValueError("更新端口无效。")
        if args[0] == "--offer-update":
            from update_offer import show_offer
            data = read_install_offer(path.parent)
            with mutex(install_target(path.parent, data["name"]), "offer") as unique:
                if unique:
                    show_offer(path, data, port)
        else:
            apply(path.parent, port)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        message(str(error) if isinstance(error, RuntimeError) else "更新包未通过验证，或安装目录暂不可写。当前版本仍可使用。")
    return True
