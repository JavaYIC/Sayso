"""Verify authenticated GitHub update metadata and payload handling without networking."""
import base64
import hashlib
import hmac
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sayso"))
import app_update
import github_update


API = "https://api.github.com/repos/JavaYIC/Sayso/releases/latest"
RELEASE = "https://github.com/JavaYIC/Sayso/releases/download/v1.2/"
MANIFEST_URL = RELEASE + "Sayso.update.json"
EXE_URL = RELEASE + "Sayso.exe"
PAYLOAD = b"MZ fake Windows application binary"
TEST_KEY = b"mock verifier for test manifests"
RECORD = {
    "product": "shenggao-windows-x64",
    "name": "Sayso.exe",
    "version": "1.2.0",
    "sha256": hashlib.sha256(PAYLOAD).hexdigest(),
    "size": len(PAYLOAD),
}


def signature(data):
    return hmac.digest(TEST_KEY, app_update.canonical(data), "sha512")


def envelope(data, signed_data=None):
    return json.dumps({
        "release": data,
        "signature": base64.b64encode(signature(data if signed_data is None else signed_data)).decode("ascii"),
    }).encode("utf-8")


class Response(io.BytesIO):
    def __init__(self, url, content):
        super().__init__(content)
        self.url = url
        self.status = 200
        self.headers = {"Content-Length": str(len(content))}

    def geturl(self):
        return self.url


class GitHubUpdates(unittest.TestCase):
    def setUp(self):
        fake_verify = patch.object(
            app_update,
            "signed",
            side_effect=lambda body, received: hmac.compare_digest(
                hmac.digest(TEST_KEY, body, "sha512"),
                received,
            ),
        )
        fake_verify.start()
        self.addCleanup(fake_verify.stop)

    def releases(self, **overrides):
        return json.dumps({
            "tag_name": "v1.2",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": name,
                    "browser_download_url": RELEASE + name,
                    "size": size,
                    "state": "uploaded",
                }
                for name, size in (
                    ("Sayso.update.json", len(envelope(RECORD))),
                    ("Sayso.exe", len(PAYLOAD)),
                )
            ],
            **overrides,
        }).encode("utf-8")

    def transport(self, responses):
        return patch.object(
            github_update,
            "_open",
            side_effect=lambda url, **options: Response(url, responses[url]),
        )

    def test_manifest_is_signed_and_bound_to_sayso(self):
        self.assertEqual(github_update.read_manifest(envelope(RECORD)), RECORD)
        cases = (
            envelope({**RECORD, "size": 52}, signed_data=RECORD),
            envelope({**RECORD, "name": "unrelated.exe"}),
            envelope({**RECORD, "product": "another-app"}),
            envelope({**RECORD, "version": "1.2.0-rc1"}),
            envelope({**RECORD, "size": True}),
            envelope({**RECORD, "sha256": "not-a-checksum"}),
            envelope({**RECORD, "url": "https://example.invalid/other.exe"}),
            b'{"release":{},"signature":"not base64!"}',
        )
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(github_update.UpdateError):
                    github_update.read_manifest(raw)

    def test_discovery_selects_newer_stable_release(self):
        raw = envelope(RECORD)
        with self.transport({API: self.releases(), MANIFEST_URL: raw}) as transport:
            self.assertEqual(github_update.check("1.1.0", include_manifest=True), (RECORD, raw))
            self.assertEqual([call.args[0] for call in transport.call_args_list], [API, MANIFEST_URL])

    def test_discovery_does_not_download_a_draft_prerelease_or_old_manifest(self):
        for metadata, current in (
            (self.releases(draft=True), "1.1.0"),
            (self.releases(prerelease=True), "1.1.0"),
            (self.releases(), "1.2.0"),
            (self.releases(), "2.0.0"),
        ):
            with self.subTest(metadata=metadata, current=current):
                with self.transport({API: metadata}) as transport:
                    self.assertIsNone(github_update.check(current))
                    self.assertEqual([call.args[0] for call in transport.call_args_list], [API])

    def test_discovery_rejects_signed_manifest_for_a_different_tag(self):
        wrong_tag = envelope({**RECORD, "version": "1.3.0"})
        with self.transport({API: self.releases(), MANIFEST_URL: wrong_tag}):
            with self.assertRaises(github_update.UpdateError):
                github_update.check("1.1.0")

    def test_redirects_are_limited_to_github_https_asset_hosts(self):
        request = Request(EXE_URL)
        assets = github_update._ReleaseRedirects(True)
        valid = "https://release-assets.githubusercontent.com/path?token=sample"
        redirect = assets.redirect_request(request, None, 302, "Found", {}, valid)
        self.assertEqual(redirect.full_url, valid)
        for invalid in (
            "http://release-assets.githubusercontent.com/path",
            "https://release-assets.githubusercontent.com.evil.invalid/path",
            "https://example.invalid/path",
            "https://user@release-assets.githubusercontent.com/path",
            "https://release-assets.githubusercontent.com:8443/path",
            "https://release-assets.githubusercontent.com/path#fragment",
        ):
            with self.subTest(url=invalid), self.assertRaises(github_update.UpdateError):
                assets.redirect_request(request, None, 302, "Found", {}, invalid)
        no_redirects = github_update._ReleaseRedirects(False)
        with self.assertRaises(github_update.UpdateError):
            no_redirects.redirect_request(Request(API), None, 302, "Found", {}, valid)

    def test_download_checks_hash_size_and_windows_version(self):
        cases = (
            (PAYLOAD, "1.2.0", True),
            (b"?" + PAYLOAD[1:], "1.2.0", False),
            (PAYLOAD[:-1], "1.2.0", False),
            (PAYLOAD + b"!", "1.2.0", False),
            (PAYLOAD, "1.1.0", False),
        )
        for payload, version, works in cases:
            with self.subTest(length=len(payload), version=version, works=works):
                with tempfile.TemporaryDirectory() as folder:
                    destination = Path(folder) / "pending.exe"
                    with self.transport({EXE_URL: payload}), patch.object(
                        app_update, "windows_version", return_value=version
                    ):
                        if works:
                            github_update.download(RECORD, destination)
                            self.assertEqual(destination.read_bytes(), PAYLOAD)
                        else:
                            with self.assertRaises(github_update.UpdateError):
                                github_update.download(RECORD, destination)
                            self.assertFalse(destination.exists())

    def test_staged_package_is_reused_and_authenticated_before_install(self):
        previous = b"MZ current Windows application"
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "Sayso.exe"
            target.write_bytes(previous)
            with self.transport({EXE_URL: PAYLOAD}) as transport, patch.object(
                app_update, "windows_version",
                side_effect=lambda path: "1.1.0" if path == target else RECORD["version"],
            ) as version:
                staged = app_update.stage_github_offer(target, RECORD, envelope(RECORD))
                self.assertEqual(staged, target.parent / ".updates" / "github")
                self.assertEqual(app_update.stage_github_offer(target, RECORD, envelope(RECORD)), staged)
                self.assertEqual(transport.call_count, 1)
                offer = app_update.read_github_offer(staged, target)
                self.assertEqual(offer["from"], "1.1.0")
                self.assertEqual(offer["from_sha256"], hashlib.sha256(previous).hexdigest())
                version.side_effect = None
                version.return_value = RECORD["version"]
                with self.assertRaises(ValueError):
                    app_update.read_github_offer(staged, target)
                version.side_effect = lambda path: "1.1.0" if path == target else RECORD["version"]
                (staged / "pending.exe").write_bytes(b"?" + PAYLOAD[1:])
                with self.assertRaises(ValueError):
                    app_update.read_github_offer(staged, target)
                self.assertEqual(target.read_bytes(), previous)

    def test_failed_download_leaves_original_and_no_staged_offer(self):
        previous = b"MZ current Windows application"
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "Sayso.exe"
            target.write_bytes(previous)
            staged = target.parent / ".updates" / "github"
            with self.transport({EXE_URL: PAYLOAD[:-1]}), patch.object(
                app_update, "windows_version", return_value="1.1.0"
            ):
                with self.assertRaises(github_update.UpdateError):
                    app_update.stage_github_offer(target, RECORD, envelope(RECORD))
            self.assertEqual(target.read_bytes(), previous)
            self.assertEqual(list(staged.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
