"""Sign a drop-folder CSV or XML export with IMPORT_HMAC_KEY from .env (R14 helper)."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets

from app.config import get_settings
from app.security import sign_manifest_dict, utc_now_iso


def create_signed_manifest(file_path: Path, source: str, record_count: int, hmac_key: str) -> Path:
    sha256 = hashlib.sha256(file_path.read_bytes()).hexdigest()
    body = {
        "file": file_path.name,
        "source": source,
        "sha256": sha256,
        "record_count": record_count,
        "created_at": utc_now_iso(),
        "nonce": secrets.token_hex(16),
    }
    body["signature"] = sign_manifest_dict(body, hmac_key)
    manifest_path = Path(str(file_path) + ".manifest.json")
    manifest_path.write_text(json.dumps(body, indent=2), encoding="utf-8")
    return manifest_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Create an HMAC-SHA256 signed manifest for a drop file.")
    parser.add_argument("file", type=Path, help="Path to CSV or XML file")
    parser.add_argument("--source", required=True, choices=["library", "accounting"])
    parser.add_argument("--records", required=True, type=int)
    args = parser.parse_args()

    settings = get_settings()
    out = create_signed_manifest(args.file, args.source, args.records, settings.import_hmac_key)
    print(f"Signed manifest created: {out}")


if __name__ == "__main__":
    main()
