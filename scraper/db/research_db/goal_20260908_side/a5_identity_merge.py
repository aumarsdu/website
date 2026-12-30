"""A5 candidate-identity adjudication — materialize the decision into the DB.

Owner-approved rule set (2026-12-19, 「你给规则，我自动合并落库」):

  R1 yinzhi_public's 64 candidate records are 32 ordered (CN, EN) bilingual
     pairs — yinzhi_segment entries taken two-by-two in file order
     (entries[2k] = Chinese, entries[2k+1] = its English translation). Each
     pair is one project  ->  MERGE.
  R2 yanqu_ocr's 192 candidate records are independent identities (poster-hash
     native ids, no pairing structure, no cross-source overlap)  ->  KEEP.
  R3 No cross-source merge: normalized-title exact overlap between these
     candidates and any confirmed record is empty.

Materialization (reversible; identity_status stays 'candidate' — that field
describes the identity as derived/non-native, not the adjudication):

  provider_projects          one row per resolved project
                             (192 yanqu + 32 merged yinzhi pairs = 224)
  project_source_links       link_basis='candidate'
                             (192 + 64 = 256 links)
  identity_links             action='merge', 32 rows, author-tagged

2026-12-30 (Owner decision D3): the layer is derived, so it is re-materialized
automatically after every rebuild or weekly import — `ensure_materialized`,
called from full_migration.replay() and the weekly pipeline. The 2026-12-22
drop+create rebuild had silently emptied it. All inserts are ON CONFLICT DO
NOTHING / NOT EXISTS, so re-running is idempotent and a rule change needs only
a re-run, never a re-import.

Rollback: DELETE FROM project_source_links WHERE project_source_link_id IN
          (SELECT ...); the three tables carry no immutability trigger, and every
          A5 row is tagged by author / basis so the whole layer can be removed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import contract
import full_migration
import pg_candidate
import yinzhi_segment

SIDE = Path(__file__).resolve().parent
WORKSPACE = SIDE.parent.parent.parent
DEFAULT_DATABASES = ("candidate_full_1", "candidate_full_2")
AUTHOR = "A5 identity session 2026-12-19"
MERGE_BASIS_PREFIX = "bilingual_pair_entry_anchor"

SOURCES = ("yanqu_ocr", "yinzhi_public")


def sq(value: str) -> str:
    """Single-quote a text literal (standard_conforming_strings is on)."""
    return "'" + value.replace("'", "''") + "'"


def q(database: str, sql: str) -> list[str]:
    return [
        ln for ln in pg_candidate.psql(database, sql).stdout.splitlines() if ln.strip()
    ]


def scalar(database: str, sql: str) -> str:
    return pg_candidate.psql(database, sql).stdout.strip()


def build_groups(database: str) -> dict:
    rows = q(
        database,
        "SELECT r.source_record_id || '|' || s.source_code || '|' || r.identity_key "
        "FROM source_records r JOIN sources s USING (source_id) "
        "WHERE r.identity_status = 'candidate' "
        "AND s.source_code IN ('yanqu_ocr','yinzhi_public') "
        "ORDER BY s.source_code, r.source_record_id;",
    )
    by_source: dict[str, dict[str, int]] = {"yanqu_ocr": {}, "yinzhi_public": {}}
    for line in rows:
        sr_id, code, ikey = line.split("|", 2)
        if code not in by_source:
            raise SystemExit(f"unexpected source in candidate set: {code}")
        by_source[code][ikey] = int(sr_id)

    groups = []

    # R2: each yanqu candidate is its own independent project.
    for ikey, sr_id in sorted(by_source["yanqu_ocr"].items(), key=lambda kv: kv[1]):
        native = json.loads(ikey)["native_id"]
        groups.append(
            {
                "source_code": "yanqu_ocr",
                "native_project_key": native,
                "display_title": None,
                "sr_ids": [sr_id],
                "merge": False,
                "merge_basis": None,
            }
        )

    # R1: yinzhi candidates pair up in yinzhi_segment entry order (registered input).
    registered = full_migration.source_inputs("yinzhi_public")[0]["relative_path"]
    entries = yinzhi_segment.segment_file(WORKSPACE / registered)["entries"]
    if len(entries) % 2 != 0:
        raise SystemExit(f"yinzhi entries not even: {len(entries)}")
    for k in range(0, len(entries), 2):
        cn, en = entries[k], entries[k + 1]
        cn_key = contract.identity_key("yinzhi_public", f"entry-{cn['anchor_line']}")
        en_key = contract.identity_key("yinzhi_public", f"entry-{en['anchor_line']}")
        if cn_key not in by_source["yinzhi_public"]:
            continue  # not a candidate in this database (nothing to merge)
        if en_key not in by_source["yinzhi_public"]:
            raise SystemExit(f"yinzhi pair entry missing from candidate set: {en_key}")
        groups.append(
            {
                "source_code": "yinzhi_public",
                "native_project_key": f"entry-{cn['anchor_line']}",
                "display_title": cn["title"],
                "sr_ids": [
                    by_source["yinzhi_public"][cn_key],
                    by_source["yinzhi_public"][en_key],
                ],
                "merge": True,
                "merge_basis": (
                    f"{MERGE_BASIS_PREFIX}:entry-{cn['anchor_line']}"
                    f"+entry-{en['anchor_line']}"
                ),
            }
        )

    return {"by_source": by_source, "groups": groups}


def execute(database: str, groups: list[dict]) -> dict:
    if not groups:
        return {
            "provider_projects_before": 0,
            "provider_projects": int(
                scalar(database, "SELECT count(*) FROM provider_projects;")
            ),
            "project_source_links": int(
                scalar(database, "SELECT count(*) FROM project_source_links;")
            ),
            "identity_links": int(
                scalar(database, "SELECT count(*) FROM identity_links;")
            ),
            "links_by_basis": "",
        }

    # provider_id per source.
    prov: dict[str, int] = {}
    for line in q(
        database,
        "SELECT s.source_code || '|' || s.provider_id "
        "FROM sources s JOIN providers p USING (provider_id) "
        "WHERE s.source_code IN ('yanqu_ocr','yinzhi_public');",
    ):
        code, pid = line.split("|", 1)
        prov[code] = int(pid)

    # 1) provider_projects (one per resolved project).
    values = []
    for g in groups:
        pid = prov[g["source_code"]]
        title = "NULL" if g["display_title"] is None else sq(g["display_title"])
        values.append(f"({pid}, {sq(g['native_project_key'])}, {title})")
    pending_before = int(scalar(database, "SELECT count(*) FROM provider_projects;"))
    pg_candidate.psql(
        database,
        "INSERT INTO provider_projects (provider_id, native_project_key, display_title) "
        "VALUES "
        + ", ".join(values)
        + " ON CONFLICT (provider_id, native_project_key) "
        "DO NOTHING;",
    )

    # Map (provider_id, native_project_key) -> provider_project_id.
    pp_map: dict[tuple[int, str], int] = {}
    for line in q(
        database,
        "SELECT provider_id || '|' || native_project_key || '|' || provider_project_id "
        "FROM provider_projects WHERE provider_id IN ("
        + ",".join(str(v) for v in sorted(set(prov.values())))
        + ");",
    ):
        pid_s, key, pp_id = line.split("|", 2)
        pp_map[(int(pid_s), key)] = int(pp_id)

    # 2) project_source_links (link_basis='candidate').
    link_values = []
    for g in groups:
        pp_id = pp_map[(prov[g["source_code"]], g["native_project_key"])]
        for sr_id in g["sr_ids"]:
            link_values.append(f"({pp_id}, {sr_id}, 'candidate')")
    pg_candidate.psql(
        database,
        "INSERT INTO project_source_links "
        "(provider_project_id, source_record_id, link_basis) VALUES "
        + ", ".join(link_values)
        + " ON CONFLICT (provider_project_id, source_record_id) DO NOTHING;",
    )

    # 3) identity_links (merge audit).
    merges = [g for g in groups if g["merge"]]
    merge_values = []
    for g in merges:
        pp_id = pp_map[(prov[g["source_code"]], g["native_project_key"])]
        merge_values.append(f"({pp_id}, {sq(g['merge_basis'])})")
    if merge_values:
        pg_candidate.psql(
            database,
            "INSERT INTO identity_links "
            "(action, from_provider_project_id, to_provider_project_id, basis, author) "
            "SELECT 'merge', NULL, v.pp, v.basis, " + sq(AUTHOR) + " "
            "FROM (VALUES " + ", ".join(merge_values) + ") AS v(pp, basis) "
            "WHERE NOT EXISTS (SELECT 1 FROM identity_links il "
            "WHERE il.action = 'merge' AND il.to_provider_project_id = v.pp "
            "AND il.basis = v.basis);",
        )

    return {
        "provider_projects_before": pending_before,
        "provider_projects": int(
            scalar(database, "SELECT count(*) FROM provider_projects;")
        ),
        "project_source_links": int(
            scalar(database, "SELECT count(*) FROM project_source_links;")
        ),
        "identity_links": int(scalar(database, "SELECT count(*) FROM identity_links;")),
        "links_by_basis": scalar(
            database,
            "SELECT string_agg(link_basis || '=' || c, ', ' ORDER BY link_basis) "
            "FROM (SELECT link_basis, count(*) c FROM project_source_links "
            "GROUP BY link_basis) t;",
        ),
    }


def integrity(database: str) -> dict:
    """Every candidate source_record linked exactly once."""
    return {
        "candidate_source_records_unlinked": int(
            scalar(
                database,
                "SELECT count(*) FROM source_records r JOIN sources s USING (source_id) "
                "WHERE r.identity_status = 'candidate' "
                "AND s.source_code IN ('yanqu_ocr','yinzhi_public') "
                "AND NOT EXISTS (SELECT 1 FROM project_source_links l "
                "WHERE l.source_record_id = r.source_record_id);",
            )
        ),
        "source_records_with_multiple_links": int(
            scalar(
                database,
                "SELECT count(*) FROM (SELECT source_record_id FROM project_source_links "
                "GROUP BY source_record_id HAVING count(*) > 1) t;",
            )
        ),
    }


def ensure_materialized(database: str) -> dict:
    """(Re)build the A5 layer for one database; idempotent, fails loudly on broken integrity."""
    built = build_groups(database)
    groups = built["groups"]
    counts = execute(database, groups)
    checks = integrity(database)
    if (
        checks["candidate_source_records_unlinked"]
        or checks["source_records_with_multiple_links"]
    ):
        raise RuntimeError(f"A5 materialization integrity check failed: {checks}")
    yanqu = [g for g in groups if g["source_code"] == "yanqu_ocr"]
    yinzhi = [g for g in groups if g["source_code"] == "yinzhi_public"]
    return {
        **counts,
        **checks,
        "candidate_records": {
            "yanqu_ocr": len(yanqu),
            "yinzhi_public": sum(len(g["sr_ids"]) for g in yinzhi),
        },
        "resolved_projects": {
            "yanqu_ocr": len(yanqu),
            "yinzhi_public": len(yinzhi),
            "total": len(groups),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A5 candidate-identity adjudication: (re)materialize the merge layer"
    )
    parser.add_argument(
        "--database", action="append", default=[], help="目标库（可多次；默认两库）"
    )
    parser.add_argument("--evidence", type=Path, help="可选：把结果写成 JSON 证据")
    opts = parser.parse_args(argv)
    databases = opts.database or list(DEFAULT_DATABASES)
    pg_candidate.init_cluster()
    report = {
        "executed_at_note": "re-materialized via ensure_materialized",
        "databases": {},
    }
    ok = True
    for database in databases:
        result = ensure_materialized(database)
        report["databases"][database] = result
        print(database, json.dumps(result, ensure_ascii=False))
        ok = ok and result["candidate_source_records_unlinked"] == 0
    if opts.evidence:
        opts.evidence.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
