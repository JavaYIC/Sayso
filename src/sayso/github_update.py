"""Check and download signed Sayso releases from the public GitHub repository."""

import base64
import hashlib
from http.client import HTTPException
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

LATEST_URL = "https://api.github.com/repos/JavaYIC/Sayso/releases/latest"
ASSET_BASE = "https://github.com/JavaYIC/Sayso/releases/download"
MANIFEST_NAME = "Sayso.update.json"
ASSET_NAME = "Sayso.exe"
PRODUCT = "shenggao-windows-x64"
MAX_MANIFEST_BYTES = 4096
MAX_ASSET_BYTES = 256 * 1024 * 1024
_MAX_RELEASE_JSON = 1024 * 1024
_CHUNK_SIZE = 64 * 1024
_TAG_PATTERN = re.compile(r"v(0|[1-9][0-9]{0,4})\.[0-9]")
_CDN_HOSTS = {
    "github-releases.githubusercontent.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}


class UpdateError(RuntimeError):
    """An update error with a short message safe to show in the UI."""


class _ReleaseRedirects(HTTPRedirectHandler):
    max_redirections = 4
    max_repeats = 1

    def __init__(self, allowed):
        self.allowed = allowed

    def redirect_request(self, request, response, code, message, headers, new_url):
        try:
            parsed = urlsplit(new_url)
        except ValueError:
            raise UpdateError("GitHub 更新地址无效。") from None
        # The initial URL is derived locally. Only GitHub's release CDNs may
        # receive redirects, and the exact netloc forbids user info and ports.
        if (not self.allowed or parsed.scheme != "https" or parsed.netloc.lower() not in _CDN_HOSTS
                or parsed.fragment):
            raise UpdateError("GitHub 更新地址无效。")
        return super().redirect_request(request, response, code, message, headers, new_url)


def _open(url, *, redirects=False):
    headers = {
        "Accept": "application/octet-stream" if redirects else "application/vnd.github+json",
        "User-Agent": "Sayso-Updates",
    }
    return build_opener(_ReleaseRedirects(redirects)).open(Request(url, headers=headers), timeout=10)


def _response_size(response, max_bytes):
    if response.status != 200:
        raise UpdateError("GitHub 返回了异常的更新响应。")
    length = response.headers.get("Content-Length")
    if length is None:
        return None
    if not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > max_bytes:
        raise UpdateError("GitHub 更新数据大小无效。")
    return int(length)


def _chunks(response, max_bytes, timeout):
    deadline = time.monotonic() + timeout
    remaining = max_bytes
    while time.monotonic() < deadline:
        chunk = response.read1(min(_CHUNK_SIZE, remaining + 1))
        if not chunk:
            return
        remaining -= len(chunk)
        if remaining < 0:
            raise UpdateError("GitHub 更新数据超过大小限制。")
        yield chunk
    raise UpdateError("读取 GitHub 更新超时，请稍后重试。")


def _fetch(url, max_bytes, *, redirects=False):
    with _open(url, redirects=redirects) as response:
        expected = _response_size(response, max_bytes)
        content = b"".join(_chunks(response, max_bytes, 15))
        if expected is not None and len(content) != expected:
            raise UpdateError("GitHub 更新数据不完整。")
        return content


def _valid_tag(tag):
    match = _TAG_PATTERN.fullmatch(tag) if isinstance(tag, str) else None
    return match is not None and int(match[1]) <= 65535


def _release_tag(data):
    version = data["version"]
    return f"v{version[:-2]}"


def _validate_release(data):
    fields = {"product", "name", "version", "sha256", "size"}
    if not isinstance(data, dict) or data.keys() != fields:
        raise UpdateError("更新清单格式无效。")
    version = data["version"]
    sha256 = data["sha256"]
    size = data["size"]
    if (data["product"] != PRODUCT or data["name"] != ASSET_NAME
            or not isinstance(version, str) or not version.endswith(".0") or not _valid_tag(_release_tag(data))
            or not isinstance(sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", sha256)
            or type(size) is not int or not 0 < size <= MAX_ASSET_BYTES):
        raise UpdateError("更新清单内容无效。")


def _json_object(raw):
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise UpdateError("GitHub 更新数据格式无效。") from None
    if not isinstance(value, dict):
        raise UpdateError("GitHub 更新数据格式无效。")
    return value


def read_manifest(raw):
    from app_update import canonical, signed

    if not isinstance(raw, bytes) or len(raw) > MAX_MANIFEST_BYTES:
        raise UpdateError("更新清单大小无效。")
    envelope = _json_object(raw)
    if envelope.keys() != {"release", "signature"} or not isinstance(envelope["signature"], str):
        raise UpdateError("更新清单格式无效。")
    data = envelope["release"]
    _validate_release(data)
    try:
        signature = base64.b64decode(envelope["signature"], validate=True)
    except ValueError:
        raise UpdateError("更新签名无效。") from None
    if len(signature) != 64 or not signed(canonical(data), signature):
        raise UpdateError("更新签名无效。")
    return data


def check(current_version, *, include_manifest=False):
    from app_update import version_tuple

    try:
        release = _json_object(_fetch(LATEST_URL, _MAX_RELEASE_JSON))
        tag = release.get("tag_name")
        if release.get("draft") is not False or release.get("prerelease") is not False or not _valid_tag(tag):
            return None
        version = f"{tag[1:]}.0"
        if version_tuple(version) <= version_tuple(current_version):
            return None
        raw = _fetch(f"{ASSET_BASE}/{tag}/{MANIFEST_NAME}", MAX_MANIFEST_BYTES, redirects=True)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        raise UpdateError("暂时无法检查 GitHub 更新。") from error
    except (OSError, HTTPException) as error:
        raise UpdateError("暂时无法检查 GitHub 更新。") from error
    data = read_manifest(raw)
    if data["version"] != version:
        raise UpdateError("更新清单与发布版本不一致。")
    return (data, raw) if include_manifest else data


def download(data, destination):
    """Download a verified manifest's executable to a new staging file."""
    from app_update import windows_version

    _validate_release(data)
    expected = data["size"]
    url = f"{ASSET_BASE}/{_release_tag(data)}/{ASSET_NAME}"
    created = False
    finished = False
    sha256 = hashlib.sha256()
    size = 0
    try:
        with _open(url, redirects=True) as response:
            length = _response_size(response, expected)
            if length is not None and length != expected:
                raise UpdateError("下载文件大小与更新清单不一致。")
            with destination.open("xb") as output:
                created = True
                for chunk in _chunks(response, expected, 180):
                    output.write(chunk)
                    sha256.update(chunk)
                    size += len(chunk)
        if size != expected or sha256.hexdigest() != data["sha256"]:
            raise UpdateError("下载文件校验失败，请重新下载。")
        if windows_version(destination) != data["version"]:
            raise UpdateError("下载文件的版本与更新清单不一致。")
        finished = True
    except HTTPError as error:
        error.close()
        raise UpdateError("无法从 GitHub 下载更新，请稍后重试。") from error
    except (OSError, HTTPException, ValueError) as error:
        raise UpdateError("无法下载或校验更新，请稍后重试。") from error
    finally:
        if created and not finished:
            destination.unlink(missing_ok=True)
