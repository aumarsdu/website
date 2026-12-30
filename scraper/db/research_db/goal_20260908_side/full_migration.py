"""Full-candidate migration (Owner-approved 2026-09-27; mapping v2 2026-12-30).

Pipeline per approved application draft (evidence/full_migration_application_draft.md):
  registered inputs -> T04-style adaptation (mapping v2) -> T08 seal (<=500/batch)
  -> T09 import (idempotent, committed receipts) -> set-based current-pointer update
  -> A5 candidate-identity materialization -> reconciliation + projection consistency
  + double-replay digest comparison.

Authorization: see AUTHORIZATION. Real-target switch (8790 snapshot swap) is a
separate step (evidence/switch_runbook.md).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pg_candidate
from stage_validator import validate_and_seal

SIDE = Path(__file__).resolve().parent
WORKSPACE = SIDE.parent.parent.parent
REGISTRY_PATH = SIDE / "source_registry.json"
CHUNK = 500
DERIVATIVE_SOURCES = ("yanqu_ocr", "yinzhi_public", "tabs")
BEIJING = ZoneInfo("Asia/Shanghai")
MAPPING_VERSION = "full-v2"
AUTHORIZATION = (
    "Owner 2026-12-30『全部按照推荐执行』：体检方案 S9 映射修复后重导双库（D4）；"
    "同日 D7/S15 重采 HIREP 与集思未来后再次重建（登记册现行输入），"
    "并把周任务追加导入造成的多快照累积恢复为单快照替换口径；"
    "首次全量迁移的授权为 Owner 确认申请草案（'确认，继续执行'，2026-09-27）"
)


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def load_registry() -> dict:
    """Read on every call: the weekly collector re-registers inputs in the same process."""
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


def source_inputs(source_code: str) -> list[dict]:
    src = next(s for s in load_registry()["sources"] if s["source_code"] == source_code)
    return src["inputs"]


FIELDS = {
    "jisi_future_sou_tools": {
        "title": ("name",),
        # v2 (2026-12-30): raw.teacherName / raw.teacherSchool are 100% populated;
        # the former dTeacher* mapping was populated on ~1% / 0% of rows.
        "instructor": ("raw.teacherName", "raw.dTeacherNickName"),
        "institution": ("raw.teacherSchool", "raw.dTeacherSchool"),
        "start_date": ("raw.schoolBegins",),
        "duration": ("raw.cycle",),
    },
    "jisi_future_domestic": {
        "title": ("name",),
        "instructor": ("raw.teacherName", "raw.dTeacherNickName"),
        "institution": ("raw.teacherSchool", "raw.dTeacherSchool"),
        "start_date": ("raw.schoolBegins",),
        "duration": ("raw.cycle",),
    },
    "zhongke": {
        "title": ("title",),
        "category": ("category",),
        "instructor": ("teacher",),
        "institution": ("university",),
        # v2: raw.startTime (YYYY-MM-DD) is 100% populated but was never mapped.
        "start_date": ("raw.startTime",),
        "enrollment_status": ("raw.courseStatus",),
        "slot_status": ("raw.courseSlotStatus",),
    },
    "hirep": {
        "title": ("title",),
        "category": ("category",),
        "instructor": ("professor",),
        "institution": ("university",),
        # v2 (Owner 2026-12-30: three dates coexist, display takes the first class):
        # start_date = first class, lecture/research dates kept as their own fields.
        "start_date": ("first_course_begin_time", "lecture_course_begin_time"),
        "lecture_start_date": ("lecture_course_begin_time",),
        "lecture_end_date": ("lecture_course_end_time",),
        "research_start_date": ("research_course_begin_time",),
        "research_end_date": ("research_course_end_time",),
        "enrollment_status": ("raw.detail.enrollmentStatus",),
    },
}
DATE_FIELDS = {
    "start_date",
    "lecture_start_date",
    "lecture_end_date",
    "research_start_date",
    "research_end_date",
}
_ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_DOTTED_DATE = re.compile(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})$")


def normalize_date(value: object) -> str | None:
    """Calendar date in the supplier's own timezone (UTC+8).

    '2027-02-12T16:00:00.000Z' -> '2027-02-13'; '2026.10.17' -> '2026-10-17'.
    Anything else is returned stripped; empty input -> None.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if _ISO_UTC.match(text):
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return moment.astimezone(BEIJING).date().isoformat()
    dotted = _DOTTED_DATE.match(text)
    if dotted:
        try:
            return date(int(dotted[1]), int(dotted[2]), int(dotted[3])).isoformat()
        except ValueError:
            return text
    return text


def hirep_enrollment(value: object) -> str | None:
    """Source rule shared with HIREP/scripts/import_pbl_to_lark_base.py: 1 = 招生中, else 截止."""
    try:
        code = int(value)  # type: ignore[arg-type]  # source values are int/str; anything else -> None
    except (TypeError, ValueError):
        return None
    return "招生中" if code == 1 else "截止"


def coerce(value: object, target: str, source: str) -> str | None:
    """Normalize one raw value into a staged string (or None when empty)."""
    if target in DATE_FIELDS:
        return normalize_date(value)
    if target == "enrollment_status" and source == "hirep":
        return hirep_enrollment(value)
    if isinstance(value, str):
        return value if value.strip() else None
    return str(value)


def resolve(record: dict, dotted: str):
    cur = record
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def first_value(record: dict, paths: tuple[str, ...]):
    """First non-empty value among the dotted paths (empty strings never win)."""
    for dotted in paths:
        value = resolve(record, dotted)
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def iter_structured(source: str):
    for entry in source_inputs(source):
        path = WORKSPACE / entry["relative_path"]
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield entry["relative_path"], json.loads(line)


def iter_yanqu():
    import csv

    csv_path = WORKSPACE / "盐趣/盐趣7-9月项目合集/海报文字识别_PP-OCRv6.csv"
    collection = WORKSPACE / "盐趣/盐趣7-9月项目合集"
    with open(csv_path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            poster_rel = row["poster_path"]
            image = collection / poster_rel
            if image.is_file():
                poster_id = "poster-" + sha_file(image)[:32]
            else:
                poster_id = "poster-" + sha_bytes(poster_rel.encode())[:32]
            category = row.get("\ufeffcategory") or row.get("category", "")
            yield {
                "id": poster_id,
                "category": category,
                "poster_text": (row.get("poster_text") or "")[:4000],
                "text_block_count": row.get("text_block_count", ""),
            }


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def iter_yinzhi():
    from yinzhi_segment import segment_file

    path = WORKSPACE / source_inputs("yinzhi_public")[0]["relative_path"]
    result = segment_file(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    for entry in result["entries"]:
        body = lines[entry["content_lines"][0] - 1] if entry["content_lines"] else ""
        yield {
            "id": f"entry-{entry['anchor_line']}",
            "title": entry["title"],
            "body_text": body.strip()[:500],
        }


def collect_tabs():
    """Per-page TABS (泰博斯) units; empty upstream pages are reported, not rows."""
    from tabs_segment import segment_file

    rows, skipped = [], []
    for entry in source_inputs("tabs"):
        parsed = segment_file(WORKSPACE / entry["relative_path"])
        if not parsed["has_content"]:
            skipped.append(
                {"relative_path": entry["relative_path"], "role": entry.get("role")}
            )
            continue
        code = parsed["code"] or Path(entry["relative_path"]).stem
        row = {
            "id": f"tabs-{code}",
            "title": parsed["title"],
            "body_text": parsed["body_text"],
        }
        row.update(parsed["fields"])
        rows.append(row)
    return rows, skipped


def write_text_atomic(path: Path, text: str) -> None:
    """Write via temp file + os.replace so a hardlinked twin never sees an in-place write."""
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def batch_plan(source: str, rows: list[dict]) -> list[tuple[str, str, list[dict]]]:
    """(name, batch_id, chunk) per <=500-row batch.

    A batch id carries the crawl date: a later crawl is a new batch (T09 rejects
    reusing an id with a different manifest digest), while re-importing the same
    crawl stays a no-op. Derivative sources carry no crawled_at and keep undated ids.
    """
    stamps = sorted(str(r["crawled_at"])[:10] for r in rows if r.get("crawled_at"))
    suffix = f"-{stamps[-1].replace('-', '')}" if stamps else ""
    return [
        (f"{source}-{idx:03d}", f"full-{source}-{idx:03d}{suffix}", chunk_rows)
        for idx, chunk_rows in enumerate(chunks(rows, CHUNK), 1)
    ]


def write_and_seal(
    name: str,
    batch_id: str,
    source: str,
    rows: list[dict],
    coverage: str,
    work: Path,
    candidate_identities: bool,
):
    staging = work / name / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    write_text_atomic(
        staging / "records.jsonl",
        "".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows
        ),
    )
    data = (staging / "records.jsonl").read_bytes()
    captured = sorted(str(r["crawled_at"]) for r in rows if r.get("crawled_at"))
    manifest = {
        "contract_version": "1",
        "batch_id": batch_id,
        "source_code": source,
        "capture_mode": "full" if mode_of(source) == "structured" else mode_of(source),
        "captured_at": captured[-1] if captured else "unknown",
        "observed_order": "unknown",
        "coverage": coverage,
        "adapter_version": MAPPING_VERSION,
        "mapping_version": MAPPING_VERSION,
        "hash_version": "h1",
        "scope": {"entry": source, "candidate_identities": candidate_identities},
        "input_files": [
            {
                "relative_path": "records.jsonl",
                "sha256": sha_bytes(data),
                "byte_size": len(data),
                "row_count": len(rows),
                "format": "jsonl",
                "role": "fact",
            }
        ],
    }
    write_text_atomic(
        staging / "manifest.json",
        json.dumps(manifest, ensure_ascii=False, sort_keys=True) + "\n",
    )
    sealed = work / name / "sealed"
    if sealed.exists():
        import shutil

        shutil.rmtree(sealed)
    verdict = validate_and_seal(staging, sealed)
    return staging, sealed, verdict


def mode_of(source: str) -> str:
    return {
        "yanqu_ocr": "ocr",
        "yinzhi_public": "archive",
        "tabs": "archive",
    }.get(source, "full")


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


def collect_all():
    """Return {source: {"rows": [...], "coerced": int, "rejected": int}}."""
    out = {}
    structured = ("jisi_future_sou_tools", "jisi_future_domestic", "zhongke", "hirep")
    for source in structured:
        rows, coerced, rejected = [], 0, 0
        for _path, row in iter_structured(source):
            native = row.get("id") or row.get("business_id")
            if not native:
                rejected += 1
                continue
            staged = {"id": str(native)}
            for target, paths in FIELDS[source].items():
                raw = first_value(row, paths)
                if raw is None:
                    continue
                value = coerce(raw, target, source)
                if value is None:
                    continue
                if not isinstance(raw, str):
                    coerced += 1
                staged[target] = value
            if row.get("crawled_at"):
                staged["crawled_at"] = row["crawled_at"]
            rows.append(staged)
        out[source] = {"rows": rows, "coerced": coerced, "rejected": rejected}
    ya = list(iter_yanqu())
    out["yanqu_ocr"] = {"rows": ya, "coerced": 0, "rejected": 0}
    yz = list(iter_yinzhi())
    out["yinzhi_public"] = {"rows": yz, "coerced": 0, "rejected": 0}
    tb, tb_skipped = collect_tabs()
    out["tabs"] = {"rows": tb, "coerced": 0, "rejected": 0, "skipped_empty": tb_skipped}
    return out


def database_digest(database: str) -> str:
    """Replay-comparison digest over observations (identity, payload, order, context)
    and current-pointer statuses; two databases with the same content share it."""
    digest_input = pg_candidate.psql(
        database,
        "SELECT r.identity_key, p.payload_hash, o.order_key, o.context_key "
        "FROM observations o "
        "JOIN content_payloads p ON p.payload_id = o.payload_id "
        "JOIN source_records r ON r.source_record_id = o.source_record_id "
        "ORDER BY 1,2,3,4;",
    ).stdout.splitlines()
    current_map = pg_candidate.psql(
        database,
        "SELECT r.identity_key, c.status FROM source_record_current c "
        "JOIN source_records r ON r.source_record_id = c.source_record_id "
        "ORDER BY 1;",
    ).stdout.splitlines()
    return hashlib.sha256(
        (
            "\n".join(sorted(digest_input)) + "\n" + "\n".join(sorted(current_map))
        ).encode("utf-8")
    ).hexdigest()


def table_counts(database: str) -> dict[str, int]:
    return {
        t: int(pg_candidate.psql(database, f"SELECT count(*) FROM {t};").stdout.strip())
        for t in ("source_records", "observations", "conflicts")
    }


def replay(corpus: dict, replay_index: int) -> dict:
    """Drop, recreate, migrate and re-import one replay database from sealed batches.

    The A5 candidate-identity layer is a derived table set: it is re-materialized
    after every rebuild (2026-12-22 rebuild had silently emptied it)."""
    import shutil

    import importer
    import run_migrations

    db = f"candidate_full_{replay_index}"
    pg_candidate.drop_database(db)
    pg_candidate.create_database(db)

    assert (
        run_migrations.run(db, SIDE / "migrations", sys.stdout)
        == run_migrations.EXIT_OK
    )
    work = SIDE / "candidate_data" / f"full_migration_{replay_index}"
    if work.exists():
        shutil.rmtree(work)
    receipts = []
    for source, data in corpus.items():
        cand = source in DERIVATIVE_SOURCES
        for name, batch_id, chunk_rows in batch_plan(source, data["rows"]):
            staging, sealed, verdict = write_and_seal(
                name, batch_id, source, chunk_rows, "complete", work, cand
            )
            if not verdict["sealed"]:
                raise SystemExit(f"{batch_id} seal failed: {verdict}")

            receipt = importer.import_sealed(staging, sealed, db, max_rows=CHUNK)
            if receipt["status"] != "committed":
                raise SystemExit(f"{batch_id} import failed: {receipt}")
            receipts.append(
                {
                    "batch": batch_id,
                    "rows": len(chunk_rows),
                    "inserted": receipt["counts"]["inserted_observations"],
                    "unchanged": receipt["counts"]["unchanged_observations"],
                }
            )
    digest = database_digest(db)
    import a5_identity_merge
    import projection

    consistency = projection.rebuild_consistency(db)
    total_rows = sum(r["rows"] for r in receipts)
    total_obs = sum(r["inserted"] for r in receipts)
    return {
        "digest": digest,
        "total_rows": total_rows,
        "total_observations": total_obs,
        "counts": table_counts(db),
        "consistency": consistency,
        "a5_materialization": a5_identity_merge.ensure_materialized(db),
        "receipts": receipts,
    }


def main() -> int:
    started = time.time()
    pg_candidate.init_cluster()
    corpus = collect_all()
    totals = {s: len(d["rows"]) for s, d in corpus.items()}
    print("collected:", json.dumps(totals, ensure_ascii=False))

    results = {
        "candidate_full_1": replay(corpus, 1),
        "candidate_full_2": replay(corpus, 2),
    }
    for db, result in results.items():
        print(
            db,
            "digest:",
            result["digest"][:16],
            "rows:",
            result["total_rows"],
            "consistent:",
            result["consistency"]["consistent"],
        )

    identical = (
        results["candidate_full_1"]["digest"] == results["candidate_full_2"]["digest"]
        and results["candidate_full_1"]["counts"]
        == results["candidate_full_2"]["counts"]
    )
    elapsed = round(time.time() - started, 1)
    report = {
        "executed_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "authorization": AUTHORIZATION,
        "mapping_version": MAPPING_VERSION,
        "totals_collected": totals,
        "coercions_to_str": {s: d["coerced"] for s, d in corpus.items()},
        "rejected_missing_id": {s: d["rejected"] for s, d in corpus.items()},
        "replay_1": {
            k: v for k, v in results["candidate_full_1"].items() if k != "receipts"
        },
        "replay_2": {
            k: v for k, v in results["candidate_full_2"].items() if k != "receipts"
        },
        "identical": identical,
        "elapsed_seconds": elapsed,
        "batch_receipts_replay_1": results["candidate_full_1"]["receipts"],
    }
    write_text_atomic(
        SIDE / "evidence" / "full_migration_report.json",
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(
        json.dumps({"identical": identical, "elapsed_s": elapsed}, ensure_ascii=False)
    )
    return 0 if identical else 1


if __name__ == "__main__":
    raise SystemExit(main())
