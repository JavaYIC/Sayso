"""Create the signed portable manifest for a GitHub Release."""

import argparse
import base64
from pathlib import Path
import sys

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "sayso"))

from app_update import canonical, digest, windows_version
from credential_store import crypt
from github_update import MANIFEST_NAME, read_manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=Path, required=True, help="Path to the DPAPI-protected release signing key")
    args = parser.parse_args()
    dist = ROOT / "dist"
    candidate = dist / "Sayso.exe"
    version = (ROOT / "VERSION").read_text(encoding="ascii").strip() + ".0"
    if windows_version(candidate) != version:
        parser.exit(1, "Sayso.exe does not match VERSION. Rebuild before signing.\n")

    release = {
        "product": "shenggao-windows-x64",
        "name": candidate.name,
        "version": version,
        "sha256": digest(candidate),
        "size": candidate.stat().st_size,
    }
    private = serialization.load_der_private_key(crypt(args.key.read_bytes(), protect=False), None)
    der = private.sign(canonical(release), ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(der)
    signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    manifest = canonical({"release": release, "signature": base64.b64encode(signature).decode("ascii")})
    if read_manifest(manifest) != release:
        parser.exit(1, "The signing key does not match the published verification key.\n")
    (dist / MANIFEST_NAME).write_bytes(manifest)
    print(f"Signed {candidate.name} {version}.")


if __name__ == "__main__":
    main()
