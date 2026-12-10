"""R1 + R14: Automation script to verify manifests, import drop-folder files, log results, and archive processed files."""

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import shutil
import sqlite3
from typing import Any

from app.config import get_settings
from app.db import db_session, init_db
from app.importers.accounting_csv import import_accounting_csv
from app.importers.library_xml import import_library_xml
from app.security import ManifestError, record_manifest_outcome, verify_import_manifest


def _unique_dest(dest_dir: Path, filename: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return dest_dir / f"{stamp}_{filename}"


def _move_with_manifest(file_path: Path, dest_dir: Path) -> None:
    shutil.move(str(file_path), str(_unique_dest(dest_dir, file_path.name)))
    manifest_path = Path(str(file_path) + ".manifest.json")
    if manifest_path.exists():
        shutil.move(str(manifest_path), str(_unique_dest(dest_dir, manifest_path.name)))


def process_drop_folder(
    drop_dir: Path,
    conn: sqlite3.Connection,
    hmac_key: str,
    log_dir: Path,
    actor_username: str = "automation_script",
) -> dict[str, Any]:
    """Process all .xml and .csv files in drop_dir, writing a timestamped log and archiving/rejecting."""
    drop_dir.mkdir(parents=True, exist_ok=True)
    archive_dir = drop_dir / "archive"
    rejected_dir = drop_dir / "rejected"
    log_dir.mkdir(parents=True, exist_ok=True)

    run_ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    batch_id = f"batch-{run_ts}"
    log_lines: list[str] = [f"[{datetime.now(timezone.utc).isoformat()}] Starting drop-folder batch {batch_id}"]

    files = sorted(
        p for p in drop_dir.iterdir()
        if p.is_file() and p.suffix.lower() in {".xml", ".csv"}
    )

    summary: dict[str, Any] = {
        "batch_id": batch_id,
        "files_found": len(files),
        "processed": [],
        "rejected_files": [],
        "log_file": str(log_dir / f"import_{run_ts}.log"),
    }

    for file_path in files:
        manifest_path = Path(str(file_path) + ".manifest.json")
        try:
            manifest = verify_import_manifest(file_path, manifest_path, hmac_key, conn)
        except ManifestError as exc:
            reason = str(exc)
            log_lines.append(f"REJECTED FILE {file_path.name}: {reason}")
            file_hash = hashlib.sha256(file_path.read_bytes()).hexdigest()
            # Record rejected manifest if nonce is not already recorded
            try:
                import json
                if manifest_path.exists():
                    m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                    nonce = str(m_data.get("nonce", f"missing-{run_ts}-{file_path.name}"))
                    existing = conn.execute(
                        "SELECT 1 FROM processed_manifests WHERE nonce = ?",
                        (nonce,),
                    ).fetchone()
                    if existing is None:
                        record_manifest_outcome(
                            conn,
                            nonce=nonce,
                            file_name=file_path.name,
                            source=str(m_data.get("source", "unknown")),
                            file_sha256=file_hash,
                            record_count=int(m_data.get("record_count", 0)),
                            status="REJECTED",
                            reason=reason,
                        )
            except Exception:
                pass
            _move_with_manifest(file_path, rejected_dir)
            summary["rejected_files"].append({"file": file_path.name, "reason": reason})
            continue

        source = str(manifest["source"]).strip().lower()
        try:
            if source == "library" or file_path.suffix.lower() == ".xml":
                counts = import_library_xml(file_path, conn, batch_id=batch_id, actor_username=actor_username)
            elif source == "accounting" or file_path.suffix.lower() == ".csv":
                counts = import_accounting_csv(file_path, conn, batch_id=batch_id, actor_username=actor_username)
            else:
                raise ValueError(f"Unsupported import source '{source}' for {file_path.name}")
        except Exception as exc:
            reason = f"Importer failure: {exc}"
            log_lines.append(f"FAILED IMPORT {file_path.name}: {reason}")
            _move_with_manifest(file_path, rejected_dir)
            summary["rejected_files"].append({"file": file_path.name, "reason": reason})
            continue

        record_manifest_outcome(
            conn,
            nonce=str(manifest["nonce"]),
            file_name=file_path.name,
            source=source,
            file_sha256=str(manifest["sha256"]),
            record_count=int(manifest["record_count"]),
            status="ACCEPTED",
            reason=f"accepted={counts['accepted']}, rejected={counts['rejected']}",
        )
        _move_with_manifest(file_path, archive_dir)
        log_lines.append(
            f"PROCESSED {file_path.name} (source={source}): "
            f"total={counts['total']}, accepted={counts['accepted']}, rejected={counts['rejected']} -> moved to archive/"
        )
        summary["processed"].append({"file": file_path.name, "source": source, **counts})

    if not files:
        log_lines.append("No .xml or .csv files found in drop_folder.")

    log_path = Path(summary["log_file"])
    log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    settings = get_settings()
    init_db(settings.db_path)
    with db_session(settings.db_path) as conn:
        result = process_drop_folder(
            drop_dir=settings.drop_folder_path,
            conn=conn,
            hmac_key=settings.import_hmac_key,
            log_dir=settings.log_dir,
        )
    print(f"Batch {result['batch_id']} complete. Log: {result['log_file']}")
    print(f"  Processed files: {len(result['processed'])}")
    print(f"  Rejected files : {len(result['rejected_files'])}")
    for item in result["processed"]:
        print(f"    + {item['file']}: accepted={item['accepted']}, rejected={item['rejected']}")
    for item in result["rejected_files"]:
        print(f"    ! {item['file']}: {item['reason']}")


if __name__ == "__main__":
    main()
