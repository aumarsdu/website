"""Restore drill for an offsite backup bundle (Owner decision D5 / S13, 2026-12-30).

Proves that a bundle is actually restorable — from the offsite copy, not from the
live data directory (2026-12-27 recovery targets: RPO <= 24h, restore <= 4 working hours):

  1. verify every bundle member against MANIFEST.sha256 (inputs, sealed batches, snapshot, goal);
  2. pg_restore each dump into a scratch database on the candidate cluster;
  3. recompute full_migration.database_digest and the A5 layer counts for each restored
     database and compare with the digests recorded in the bundle's RECEIPT.json;
  4. drop the scratch databases; write evidence/restore_drill_<label>.json with the RTO.

Usage:
  python3 -B restore_drill.py --bundle /Volumes/外置存储/scraper-archive/research_db_offsite_20261230-preS9.tar.gz
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import full_migration
import pg_candidate

SIDE = Path(__file__).resolve().parent
BEIJING = ZoneInfo("Asia/Shanghai")
SCRATCH_PREFIX = "drill_restore_"


def sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def verify_members(bundle: Path, work: Path) -> dict:
    """Extract the bundle and verify every MANIFEST line."""
    with tarfile.open(bundle, "r:gz") as tar:
        tar.extractall(work, filter="data")
    manifest = [
        line.split("  ", 1)
        for line in (work / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    bad = [
        name
        for expected, name in manifest
        if not (work / name).is_file() or sha_file(work / name) != expected
    ]
    return {
        "members": len(manifest),
        "verified": len(manifest) - len(bad),
        "failed": bad[:10],
    }


def restore_one(dump: Path, scratch: str) -> None:
    if pg_candidate.database_exists(scratch):
        pg_candidate.drop_database(scratch)
    pg_candidate.create_database(scratch)
    cmd = [
        str(pg_candidate.PG_BIN / "pg_restore"),
        "-h",
        pg_candidate.HOST,
        "-p",
        str(pg_candidate.PORT),
        "-U",
        pg_candidate.SUPERUSER,
        "-d",
        scratch,
        "--no-owner",
        "--no-privileges",
        "--exit-on-error",
        str(dump),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"pg_restore {dump.name} failed: {result.stderr[-400:]}")


def a5_counts(database: str) -> str:
    return pg_candidate.psql(
        database,
        "SELECT (SELECT count(*) FROM provider_projects)||'|'||(SELECT count(*) FROM project_source_links)"
        "||'|'||(SELECT count(*) FROM identity_links);",
    ).stdout.strip()


def drill(bundle: Path, label: str) -> dict:
    started = time.time()
    was_running = pg_candidate.is_running()
    work = Path(tempfile.mkdtemp(prefix="rdb_restore_drill_"))
    try:
        members = verify_members(bundle, work)
        receipt = json.loads((work / "RECEIPT.json").read_text(encoding="utf-8"))
        pg_candidate.init_cluster()
        restored = {}
        suffix = f"-{receipt['label']}.dump"  # dumps are named <database>-<label>.dump
        for dump in sorted((work / "dumps").glob("*.dump")):
            if not dump.name.endswith(suffix):
                raise SystemExit(
                    f"unexpected dump name {dump.name} (label {receipt['label']})"
                )
            database = dump.name[: -len(suffix)]
            scratch = SCRATCH_PREFIX + database
            try:
                restore_one(dump, scratch)
                digest = full_migration.database_digest(scratch)
                expected = receipt["database_digests"].get(database)
                restored[database] = {
                    "dump": dump.name,
                    "digest": digest,
                    "expected": expected,
                    "digest_matches": digest == expected,
                    "a5_counts_provider_projects|links|identity_links": a5_counts(
                        scratch
                    ),
                    "rows": int(
                        pg_candidate.psql(
                            scratch, "SELECT count(*) FROM source_records;"
                        ).stdout.strip()
                    ),
                }
            finally:
                if pg_candidate.database_exists(scratch):
                    pg_candidate.drop_database(scratch)
    finally:
        if not was_running:
            pg_candidate.stop_cluster()
        shutil.rmtree(work, ignore_errors=True)
    ok = members["failed"] == [] and all(r["digest_matches"] for r in restored.values())
    return {
        "evidence": "restore drill from offsite bundle",
        "executed_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "label": label,
        "bundle": str(bundle),
        "bundle_sha256": sha_file(bundle),
        "members": members,
        "restored": restored,
        "scratch_databases_dropped": not any(
            pg_candidate.database_exists(SCRATCH_PREFIX + d)
            for d in ("candidate_full_1", "candidate_full_2", "candidate_corpus")
        )
        if pg_candidate.is_running()
        else True,
        "rto_seconds": round(time.time() - started, 1),
        "ok": ok,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Restore drill: verify a bundle member by member and restore every dump into scratch databases"
    )
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument(
        "--label", default=datetime.now(BEIJING).date().strftime("%Y%m%d")
    )
    opts = parser.parse_args()
    result = drill(opts.bundle, opts.label)
    out = SIDE / "evidence" / f"restore_drill_{opts.label}.json"
    out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
