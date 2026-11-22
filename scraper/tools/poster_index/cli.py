"""poster_index CLI: index / find (需求文档 4.3)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import common, direction, hirep, jisi, release, zhongke

SUPPLIERS = {"集思未来": jisi, "HIREP": hirep, "中科浩博": zhongke}


def cmd_index(args: argparse.Namespace) -> int:
    if args.output_dir:
        common.OUTPUT_DIR = Path(args.output_dir).expanduser().resolve()
    names = list(SUPPLIERS) if args.supplier == "all" else [args.supplier]
    common.candidate_directory(common.OUTPUT_DIR)
    builds = []
    for name in names:
        module = SUPPLIERS.get(name)
        if module is None:
            print(f"未知供应商: {name}", file=sys.stderr)
            return 2
        items, report = module.build()
        report = common.check_input_report(name, report, allow_incomplete=args.allow_incomplete)
        builds.append((name, items, report))
    for name, items, report in builds:
        index_path, report_path = common.write_index_and_report(name, items, report)
        print(json.dumps({
            "status": report["status"],
            "input_complete": report["input_complete"],
            "missing_inputs": report.get("missing_inputs", []),
            "supplier": name,
            "index": str(index_path),
            "report": str(report_path),
            "items": len(items),
            "total_courses": report.get("total_courses"),
        }, ensure_ascii=False))
    return 0


def _load_items(supplier: str) -> list[dict[str, Any]]:
    path = common.OUTPUT_DIR / f"{supplier}.index.json"
    if not path.exists():
        raise FileNotFoundError(f"索引不存在: {path}，请先运行 index --supplier {supplier}")
    return json.loads(path.read_text(encoding="utf-8"))["items"]


def cmd_find(args: argparse.Namespace) -> int:
    names = list(SUPPLIERS) if args.supplier == "all" else [args.supplier]
    items = []
    for name in names:
        items.extend(_load_items(name))
    matched = common.find_in_index(
        items,
        subject=args.subject,
        direction=args.direction,
        project_type=args.type,
        begins_from=args.begins_from,
        begins_to=args.begins_to,
        open_only=args.open_only,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps(matched, ensure_ascii=False, indent=1, default=str))
        return 0
    print(f"{'供应商':<6} {'学科':<10} {'细分方向':<12} {'开课':<12} 课题 / 海报")
    for item in matched:
        begins = item.get("schoolBegins") or "—"
        print(f"{item['supplier']:<6} {item['subject']:<10} {item.get('direction', ''):<12} {begins:<12} "
              f"{item['title'][:36]}  {item['posterPath']}")
    print(f"-- 共 {len(matched)} 条", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="poster_index", description="供应商课题海报统一索引")
    sub = parser.add_subparsers(dest="command", required=True)

    p_index = sub.add_parser("index", help="生成或重建索引与报告")
    p_index.add_argument("--supplier", choices=[*SUPPLIERS, "all"], required=True)
    p_index.add_argument("--output-dir", default=Path(__file__).resolve().parents[1] / "candidates",
                        help="Candidate directory; index never defaults to overwriting formal indexes")
    p_index.add_argument('--allow-incomplete', action='store_true', help='显式允许缺失输入，输出标记 INCOMPLETE')

    p_merge = sub.add_parser('merge-release', help='旧 items + 新增，保留历史海报映射，只写候选')
    p_merge.add_argument('--supplier', choices=[*SUPPLIERS, 'all'], default='all')
    p_merge.add_argument('--formal-dir', type=Path, default=common.FORMAL_DIR)
    p_merge.add_argument('--output-dir', type=Path, default=release.DEFAULT_CANDIDATE)
    p_merge.add_argument('--incoming-dir', type=Path, help='读取已生成本地新增索引；省略则调用本地生成器')
    p_merge.add_argument('--contract', type=Path, default=release.DEFAULT_CONTRACT)
    p_merge.add_argument('--allow-incomplete', action='store_true', help='显式允许缺失输入，输出标记 INCOMPLETE')

    p_find = sub.add_parser("find", help="按条件列出课题")
    p_find.add_argument("--supplier", choices=[*SUPPLIERS, "all"], required=True)
    p_find.add_argument("--subject", choices=common.SUBJECTS, default=None)
    p_find.add_argument("--direction", choices=list(direction.allowed_directions()), default=None, help="细分方向（受控词表）")
    p_find.add_argument("--type", dest="type", default=None, help="项目类型精确匹配")
    p_find.add_argument("--begins-from", default=None, help="YYYY-MM-DD")
    p_find.add_argument("--begins-to", default=None, help="YYYY-MM-DD")
    p_find.add_argument("--open-only", action="store_true", help="只列开课在今天之后的")
    p_find.add_argument("--limit", type=int, default=None)
    p_find.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except common.IncompleteInputError as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "index":
        return cmd_index(args)
    if args.command == "find":
        return cmd_find(args)
    if args.command == 'merge-release':
        modules = SUPPLIERS if args.supplier == 'all' else {args.supplier: SUPPLIERS[args.supplier]}
        report = release.generate(modules, formal_dir=args.formal_dir, output_dir=args.output_dir,
                                  incoming_dir=args.incoming_dir, contract=args.contract,
                                  allow_incomplete=args.allow_incomplete)
        print(json.dumps({'candidate_dir': report['candidate_dir'],
                          'status': report['status'], 'input_complete': report['input_complete'],
                          'missing_inputs': report['missing_inputs'],
                          'validation': report['contract_validation']}, ensure_ascii=False))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
