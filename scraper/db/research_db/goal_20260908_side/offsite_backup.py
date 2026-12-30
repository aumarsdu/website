"""Offsite backup bundle for the research project database (Owner decision D5, 2026-12-30).

A backup must cover inputs as well as products (AGENTS.md §2.4: once the source files
are gone, index products alone are worthless — the 2026-12-10 中科 incident). Bundle layout:

  dumps/<db>-<label>.dump      pg_dump -Fc of candidate_full_1 / _2 / candidate_corpus
  inputs/<registry path>       every input registered in source_registry.json (current + superseded)
  sealed_batches/full_migration_1|_2   staging + sealed batches (T08 evidence)
  snapshot/projects.jsonl, summary.json  live web_preview data
  goal/…                       goal-dir code, config, migrations, evidence, ledger, task_state
  pipeline/…                   tools/research_pipeline (weekly runner)
  MANIFEST.sha256              per-member sha256 inside the bundle
  RECEIPT.json                 bundle sha256, size, member count, database digests

Usage:
  python3 -B offsite_backup.py --label 20261230 [--copy-to /Volumes/外置存储/scraper-archive]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import full_migration
import pg_candidate

SIDE = Path(__file__).resolve().parent
WORKSPACE = SIDE.parent.parent.parent
DATABASES = ("candidate_full_1", "candidate_full_2", "candidate_corpus")
GOAL_EXCLUDED_DIRS = {
    "candidate_pg",
    "candidate_data",
    "__pycache__",
    ".ruff_cache",
    ".pytest_cache",
}
BEIJING = ZoneInfo("Asia/Shanghai")


def sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def dump_database(database: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(pg_candidate.PG_BIN / "pg_dump"),
        "-Fc",
        "-h",
        pg_candidate.HOST,
        "-p",
        str(pg_candidate.PORT),
        "-U",
        pg_candidate.SUPERUSER,
        "-f",
        str(target),
        database,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"pg_dump {database} failed: {result.stderr[-300:]}")


def members(label: str, stage: Path) -> list[tuple[Path, str]]:
    """(filesystem path, arcname) of everything that goes into the bundle."""
    out: list[tuple[Path, str]] = []
    for dump in sorted((stage / "dumps").glob("*.dump")):
        out.append((dump, f"dumps/{dump.name}"))
    registry = json.loads((SIDE / "source_registry.json").read_text(encoding="utf-8"))
    missing_inputs = []
    for source in registry["sources"]:
        for role in ("inputs", "superseded_inputs"):
            for entry in source.get(role) or []:
                path = WORKSPACE / entry["relative_path"]
                if path.is_file():
                    out.append((path, f"inputs/{entry['relative_path']}"))
                else:
                    missing_inputs.append(
                        {
                            "source": source["source_code"],
                            "role": role,
                            "path": entry["relative_path"],
                        }
                    )
    for replay in ("full_migration_1", "full_migration_2"):
        root = SIDE / "candidate_data" / replay
        for path in sorted(root.rglob("*")):
            if path.is_file():
                out.append((path, f"sealed_batches/{replay}/{path.relative_to(root)}"))
    for name in ("projects.jsonl", "summary.json"):
        out.append(
            (
                WORKSPACE / "db" / "research_db" / "web_preview" / "data" / name,
                f"snapshot/{name}",
            )
        )
    for path in sorted(SIDE.rglob("*")):
        relative = path.relative_to(SIDE)
        if path.is_file() and not (set(relative.parts) & GOAL_EXCLUDED_DIRS):
            out.append((path, f"goal/{relative}"))
    pipeline = WORKSPACE / "tools" / "research_pipeline"
    for path in sorted(pipeline.rglob("*")):
        relative = path.relative_to(pipeline)
        if path.is_file() and not (set(relative.parts) & GOAL_EXCLUDED_DIRS):
            out.append((path, f"pipeline/{relative}"))
    if missing_inputs:
        raise SystemExit(
            f"registered inputs missing on disk, refuse to back up: {missing_inputs}"
        )
    return out


def build(label: str, stage: Path, out_dir: Path) -> dict:
    was_running = pg_candidate.is_running()
    digests = {}
    try:
        pg_candidate.init_cluster()
        for database in DATABASES:
            if not pg_candidate.database_exists(database):
                raise SystemExit(f"database missing: {database}")
            digests[database] = full_migration.database_digest(database)
            dump_database(database, stage / "dumps" / f"{database}-{label}.dump")
    finally:
        if not was_running:
            pg_candidate.stop_cluster()

    items = members(label, stage)
    manifest_lines = [f"{sha_file(path)}  {arcname}" for path, arcname in items]
    (stage / "MANIFEST.sha256").write_text(
        "\n".join(manifest_lines) + "\n", encoding="utf-8"
    )
    receipt = {
        "label": label,
        "built_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "database_digests": digests,
        "members": len(items) + 2,
        "inputs_registered": len([1 for _p, a in items if a.startswith("inputs/")]),
        "note": "digest = full_migration.database_digest; restore with tools: pg_restore -Fc into the candidate cluster",
    }
    (stage / "RECEIPT.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    bundle = out_dir / f"research_db_offsite_{label}.tar.gz"
    with tarfile.open(bundle, "w:gz") as tar:
        for path, arcname in items:
            tar.add(path, arcname=arcname, recursive=False)
        tar.add(stage / "MANIFEST.sha256", arcname="MANIFEST.sha256")
        tar.add(stage / "RECEIPT.json", arcname="RECEIPT.json")
    return {
        **receipt,
        "bundle": str(bundle),
        "bundle_sha256": sha_file(bundle),
        "bundle_bytes": bundle.stat().st_size,
    }


def copy_and_verify(bundle: Path, receipt_path: Path, copy_to: Path) -> dict:
    copy_to.mkdir(parents=True, exist_ok=True)
    copied = []
    for source in (bundle, receipt_path):
        target = copy_to / source.name
        shutil.copy2(source, target)
        if sha_file(target) != sha_file(source):
            raise SystemExit(f"copy verify failed: {target}")
        copied.append(str(target))
    return {"copied_to": copied, "verified": True}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Offsite backup bundle: dumps + registered inputs + sealed batches + snapshot"
    )
    parser.add_argument(
        "--label", default=datetime.now(BEIJING).date().strftime("%Y%m%d")
    )
    parser.add_argument(
        "--out-dir", type=Path, help="默认 candidate_data/backups/offsite-<label>"
    )
    parser.add_argument("--copy-to", type=Path, help="外置归档目录：拷出并核对 sha256")
    parser.add_argument("--rebuild", action="store_true", help="清掉同名 bundle 后重建")
    opts = parser.parse_args()
    out_dir = opts.out_dir or (
        SIDE / "candidate_data" / "backups" / f"offsite-{opts.label}"
    )
    bundle = out_dir / f"research_db_offsite_{opts.label}.tar.gz"
    if bundle.exists() and not opts.rebuild:
        raise SystemExit(f"bundle exists: {bundle} (pass --rebuild to replace)")
    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    receipt = build(opts.label, out_dir, out_dir)
    receipt_path = out_dir / f"research_db_offsite_{opts.label}.receipt.json"
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if opts.copy_to:
        receipt["offsite"] = copy_and_verify(bundle, receipt_path, opts.copy_to)
        receipt_path.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    receipt["elapsed_seconds"] = round(time.time() - started, 1)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
