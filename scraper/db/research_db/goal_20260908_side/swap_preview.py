"""Atomic swap of the live web_preview/data snapshot (evidence/switch_runbook.md §2).

Same procedure as the 2026-12-22 A6 swap, made repeatable:

  1. export candidate_full_1 into a build directory OUTSIDE the served tree
     (candidate_data/rollbacks/build-<label>/) with the candidate exporter;
  2. verify the build against the database (row count, summary, field contract);
  3. copy the live files to candidate_data/rollbacks/pre_switch-<label>/ (rollback point);
  4. os.replace both files (same volume -> atomic); the build keeps its own inodes
     (plain copy, never a hardlink — see AGENTS.md §2.3.1);
  5. verify over HTTP (8790) and record evidence/switch_execution_<label>.json;
     any failed verification rolls back from the rollback directory and exits 2.

Usage: python3 -B swap_preview.py --label s9-20261230
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import full_migration
import pg_candidate

SIDE = Path(__file__).resolve().parent
WORKSPACE = SIDE.parent.parent.parent
TOOLS = WORKSPACE / "tools"
LIVE_DIR = WORKSPACE / "db" / "research_db" / "web_preview" / "data"
ROLLBACKS = SIDE / "candidate_data" / "rollbacks"
PREVIEW_URL = "http://127.0.0.1:8790/data"
BEIJING = ZoneInfo("Asia/Shanghai")
FILES = ("projects.jsonl", "summary.json")
REQUIRED_CARD_KEYS = {
    "id",
    "title",
    "provider",
    "source",
    "status",
    "readiness",
    "project_type",
    "summary",
    "topic_info",
    "duration",
    "start_date_text",
    "enrollment_status",
    "instructors",
    "institutions",
    "taxonomy",
    "suitable_grades",
    "prerequisite_courses",
    "quality_issue_count",
    "asset_count",
    "source_url",
    "poster_sha256",
    "poster_start_date",
}


def sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def verify_build(build: Path, database: str) -> dict:
    sys.path.insert(0, str(TOOLS))
    from research_db_export_preview_candidate import export_dataset

    was_running = pg_candidate.is_running()
    try:
        pg_candidate.init_cluster()
        url = f"postgresql://{pg_candidate.SUPERUSER}@{pg_candidate.HOST}:{pg_candidate.PORT}/{database}"
        export_result = export_dataset(url, build)
        digest = full_migration.database_digest(database)
        db_rows = int(
            pg_candidate.psql(
                database, "SELECT count(*) FROM source_records;"
            ).stdout.strip()
        )
    finally:
        if not was_running:
            pg_candidate.stop_cluster()
    cards = [
        json.loads(line)
        for line in (build / "projects.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    summary = json.loads((build / "summary.json").read_text(encoding="utf-8"))
    missing_keys = (
        sorted(set().union(*(REQUIRED_CARD_KEYS - set(c) for c in cards)))
        if cards
        else []
    )
    checks = {
        "rows_match_database": len(cards) == db_rows,
        "summary_project_count_matches": summary["project_count"] == db_rows,
        "card_contract_complete": not missing_keys,
        "unique_ids": len({c["id"] for c in cards}) == len(cards),
    }
    return {
        "database": database,
        "digest": digest,
        "db_rows": db_rows,
        "cards": len(cards),
        "source_counts": summary["source_counts"],
        "provider_counts": summary["provider_counts"],
        "poster_bound_count": summary.get("poster_bound_count"),
        "export": export_result,
        "missing_card_keys": missing_keys,
        "checks": checks,
        "ok": all(checks.values()),
    }


def verify_live(expected_summary: dict, expected_rows: int) -> dict:
    with urllib.request.urlopen(f"{PREVIEW_URL}/summary.json", timeout=10) as response:
        live_summary = json.loads(response.read().decode("utf-8"))
    with urllib.request.urlopen(
        f"{PREVIEW_URL}/projects.jsonl", timeout=60
    ) as response:
        live_rows = sum(
            1 for line in response.read().decode("utf-8").splitlines() if line.strip()
        )
    checks = {
        "http_summary_matches": live_summary == expected_summary,
        "http_rows_match": live_rows == expected_rows,
    }
    return {
        "rows": live_rows,
        "project_count": live_summary.get("project_count"),
        "checks": checks,
        "ok": all(checks.values()),
    }


def swap(label: str, database: str) -> int:
    started = datetime.now(BEIJING)
    build = ROLLBACKS / f"build-{label}"
    backup = ROLLBACKS / f"pre_switch-{label}"
    if build.exists() or backup.exists():
        raise SystemExit(
            f"label {label} already used: {build if build.exists() else backup}"
        )
    build.mkdir(parents=True)
    built = verify_build(build, database)
    evidence = {
        "label": label,
        "started_at": started.isoformat(timespec="seconds"),
        "authorization": full_migration.AUTHORIZATION,
        "build": {k: v for k, v in built.items() if k != "export"},
        "poster_bindings": built["export"]["poster_bindings"],
        "gallery_release": built["export"]["release"],
        "rollback": False,
    }
    if not built["ok"]:
        evidence["finished_at"] = datetime.now(BEIJING).isoformat(timespec="seconds")
        _write_evidence(label, evidence)
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
        return 2

    backup.mkdir(parents=True)
    live_before = {}
    for name in FILES:
        shutil.copy2(LIVE_DIR / name, backup / name)
        live_before[name] = sha_file(backup / name)
    evidence["backup"] = {name: live_before[name] for name in FILES}
    for name in FILES:
        (LIVE_DIR / name).chmod(0o644)
        (build / name).replace(LIVE_DIR / name)
    evidence["live_sha256"] = {name: sha_file(LIVE_DIR / name) for name in FILES}

    live = verify_live(
        json.loads((LIVE_DIR / "summary.json").read_text(encoding="utf-8")),
        built["cards"],
    )
    evidence["live_verification"] = live
    if not live["ok"]:
        for name in FILES:
            shutil.copy2(backup / name, LIVE_DIR / name)
        evidence["rollback"] = True
        evidence["failed_at"] = datetime.now(BEIJING).isoformat(timespec="seconds")
        _write_evidence(label, evidence)
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
        return 2
    evidence["finished_at"] = datetime.now(BEIJING).isoformat(timespec="seconds")
    _write_evidence(label, evidence)
    print(
        json.dumps(
            {k: evidence[k] for k in ("label", "live_verification", "rollback")},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _write_evidence(label: str, evidence: dict) -> None:
    (SIDE / "evidence" / f"switch_execution_{label}.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Atomic swap of the live preview snapshot"
    )
    parser.add_argument("--label", required=True, help="如 s9-20261230")
    parser.add_argument("--database", default="candidate_full_1")
    opts = parser.parse_args()
    return swap(opts.label, opts.database)


if __name__ == "__main__":
    raise SystemExit(main())
