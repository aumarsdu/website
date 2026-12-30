"""清理清单准入检查：目录进入「可删除」清单前，先确认代码没有硬编码引用它。

背景（2026-12-10 中科源文件丢失事件）：
    `中科/output_check_20260703/` 被写进 `docs/cleanup-dry-run-2026-09-26.md`
    的 Tier B 可删除清单（标注为「7 月核对副本」），随后整个目录被删除；
    但 `tools/poster_index/zhongke.py` 把该目录里的 JSONL 写死为中方课题分支
    的唯一输入。结果是 1141 条中方课题的源数据消失，只能重新采集。

    根因不是删除操作本身，而是「目录进入清理清单前没有做代码引用检查」。
    本脚本把这一步变成可执行的闸门。

判定方式：
    代码里的路径字面量先按「该文件所属供应商作用域」解析成素材库内路径，
    再与候选路径比较。解析后落在候选目录之内 = 硬编码引用（BLOCK）；
    只在目录名层面同名、归属无法确认 = 需人工确认（WARN）。
    2026-12-30 起同时检查两类「非代码引用」：
    · db/research_db/goal_20260908_side/source_registry.json 登记的输入（现行 + 被取代）
      落在候选路径内 = BLOCK；
    · 候选路径与证据 / 数据库目录（封存批次、集群数据、线上快照、备份、周任务工作区）
      重叠 = BLOCK。
    清单模式下还把登记输入并入「唯一源在位巡检」：现行输入缺失即退出码 2。

用法：
    # 检查清理清单里的全部 Tier 条目
    python3 tools/check_cleanup_references.py

    # 只检查某几个 Tier
    python3 tools/check_cleanup_references.py --tier A --tier B

    # 检查单个路径（用于新增清单条目前）
    python3 tools/check_cleanup_references.py --path 中科/output_check_20260703

    # 机器可读输出
    python3 tools/check_cleanup_references.py --json

退出码：
    0  没有发现硬编码引用（可以进入可删除清单）
    2  发现硬编码引用（禁止进入可删除清单，或先解除引用再议）
    1  用法错误 / 清单文件缺失
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

SCRAPER_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LIST = SCRAPER_ROOT / "docs" / "cleanup-dry-run-2026-09-26.md"
# 科研数据库管线登记的输入：只经 JSON 配置引用，不在代码字面量里（2026-12-30 补盲区——
# 五源唯一源目录此前一律返回「未发现引用」，与 12-10 中科源丢失事故同构）
REGISTRY_FILE = (
    SCRAPER_ROOT / "db" / "research_db" / "goal_20260908_side" / "source_registry.json"
)
# 证据 / 数据库目录：删除即毁证据或数据库，任何候选路径覆盖其一即 BLOCK
PROTECTED_EVIDENCE_DIRS = (
    "db/research_db/goal_20260908_side/candidate_data",
    "db/research_db/goal_20260908_side/candidate_pg",
    "db/research_db/web_preview/data",
    "data_staging/research_db/archives",
    "data_staging/research_db/postgres_cluster",
    "task_runs/research-pipeline",
)

# 扫描代码时的排除目录：历史副本与临时产物不构成长期依赖
SKIP_DIR_PARTS = {
    "task_runs",
    "tmp",
    "__pycache__",
    ".venv",
    "node_modules",
    ".git",
    "backups",
    "candidates",
}
CODE_SUFFIXES = {".py", ".sh"}

# 供应商根目录定义，例如 ROOT = SCRAPER_ROOT / "中科"
ROOT_CONTEXT_RE = re.compile(
    r"""(?:ROOT|SUPPLIER_ROOT|SCRAPER)\s*=\s*[^/\n]*?/\s*["']([^"'/]+)["']"""
)
# 字符串字面量
LITERAL_RE = re.compile(r"""["']([^"'\n]{2,240})["']""")

# 纯通配模式（如 **、*/*、**/*.json）不指向具体目录，视为噪音
PURE_WILDCARD_RE = re.compile(r"^(?:\*\*?/?)+$|^(?:\*\*?/\*\*?)+(?:\.[A-Za-z0-9]+)?$")

TIERS = ("Tier A", "Tier B", "Tier C")
PROTECTED_TIER = "Tier B-0"

SUPPLIERS = {
    "中科",
    "集思未来",
    "HIREP",
    "盐趣",
    "asidan",
    "dianlu",
    "引知",
    "zpp",
    "xdf",
    "飞书美本规划局",
}


@dataclass
class Candidate:
    """清理清单里的一个删除目标。"""

    tier: str
    path: str
    segments: list[str]
    scope: str | None
    references: list[dict] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return any(ref["strength"] == "BLOCK" for ref in self.references)

    @property
    def warned(self) -> bool:
        return any(ref["strength"] == "WARN" for ref in self.references)


@dataclass
class CodeFile:
    """一个参与扫描的代码文件。"""

    path: Path
    scope: str | None
    literals: list[tuple[str, int]]


# --------------------------------------------------------------------------
# 清单解析
# --------------------------------------------------------------------------


def normalize_path(text: str) -> str:
    return text.strip().strip("`").rstrip("/")


def split_sections(markdown: str) -> dict[str, str]:
    """按 '## Tier X' 标题切分清单文档。

    标题里的 'Tier A' / 'Tier B' / 'Tier C' 必须整词结束，避免
    '## Tier B-0：…' 或 '## Tier B 前置检查：…' 这类小节把真正的
    Tier B 表格段覆盖掉。
    """
    sections: dict[str, str] = {}
    current = ""
    buffer: list[str] = []
    for line in markdown.splitlines():
        heading = re.match(r"^##\s+(Tier\s+[A-C](?:-[0-9]+)?)(?![\w-])", line.strip())
        if heading:
            if current:
                sections[current] = "\n".join(buffer)
            current = heading.group(1)
            buffer = []
            continue
        if current:
            buffer.append(line)
    if current:
        sections[current] = "\n".join(buffer)
    return sections


def split_table_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def iter_candidates(sections: dict[str, str]) -> Iterable[Candidate]:
    """从各 Tier 段落里抽出删除目标路径。"""
    for tier in TIERS:
        body = sections.get(tier)
        if not body:
            continue
        for line in body.splitlines():
            line = line.strip()
            if not line.startswith("|"):
                continue
            cells = split_table_cells(line)
            if not cells:
                continue
            first = cells[0]
            if not first or set(first) <= set("-: "):
                continue
            paths = [normalize_path(p) for p in re.findall(r"`([^`]+)`", first)]
            if not paths:
                continue
            first_scope = paths[0].split("/")[0] if paths[0] in SUPPLIERS else None
            for index, path in enumerate(paths):
                if not path:
                    continue
                if index > 0 and "/" not in path and first_scope:
                    # 同一条目里的第二个目标常省略供应商前缀
                    path = f"{first_scope}/{path}"
                segments = [s for s in path.split("/") if s]
                scope = segments[0] if segments and segments[0] in SUPPLIERS else None
                yield Candidate(tier=tier, path=path, segments=segments, scope=scope)


def iter_protected(sections: dict[str, str]) -> Iterable[Candidate]:
    """从 Tier B-0（不可删除区）里抽出必须始终在位的唯一源。"""
    body = sections.get(PROTECTED_TIER)
    if not body:
        return
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = split_table_cells(line)
        if not cells:
            continue
        first = cells[0]
        if not first or set(first) <= set("-: "):
            continue
        for path in re.findall(r"`([^`]+)`", first):
            path = normalize_path(path)
            if not path:
                continue
            segments = [s for s in path.split("/") if s]
            scope = segments[0] if segments and segments[0] in SUPPLIERS else None
            yield Candidate(
                tier=PROTECTED_TIER, path=path, segments=segments, scope=scope
            )


# --------------------------------------------------------------------------
# 代码扫描
# --------------------------------------------------------------------------


def iter_code_files(root: Path) -> Iterable[Path]:
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in CODE_SUFFIXES:
            continue
        if set(path.relative_to(root).parts) & SKIP_DIR_PARTS:
            continue
        yield path


def file_scope(path: Path, text: str) -> str | None:
    """代码文件的作用域：优先取 ROOT 常量，其次取所在供应商目录。"""
    match = ROOT_CONTEXT_RE.search(text)
    if match and match.group(1) in SUPPLIERS:
        return match.group(1)
    relative = path.relative_to(SCRAPER_ROOT).parts
    if relative and relative[0] in SUPPLIERS:
        return relative[0]
    return None


def scan_code_file(path: Path) -> CodeFile:
    text = path.read_text(encoding="utf-8", errors="replace")
    scope = file_scope(path, text)
    literals: list[tuple[str, int]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        for literal in LITERAL_RE.findall(line):
            literal = literal.strip()
            if not literal or "/" not in literal:
                continue
            if literal.startswith(("http://", "https://", "/tmp/", "/Users/")):
                continue
            if any(ch.isspace() for ch in literal):
                continue
            if PURE_WILDCARD_RE.match(literal):
                continue
            literals.append((literal, line_no))
    return CodeFile(path=path, scope=scope, literals=literals)


def resolve_variants(literal: str, scope: str | None) -> list[str]:
    """把代码字面量解析成素材库内的相对路径（可能有多种解释）。"""
    literal = literal.strip("/")
    if not literal:
        return []
    variants = [literal]
    if scope and not literal.startswith(f"{scope}/"):
        variants.insert(0, f"{scope}/{literal}")
    return variants


def exists_on_disk(relative: str) -> bool:
    return (SCRAPER_ROOT / relative).exists()


def is_inside(candidate: Candidate, resolved: str) -> bool:
    """resolved 是否落在候选路径之内。"""
    if resolved == candidate.path:
        return True
    return resolved.startswith(candidate.path + "/")


def match_candidate(candidate: Candidate, code: CodeFile) -> dict | None:
    """判断一条代码字面量是否引用了候选路径。

    BLOCK：字面量解析后落在候选目录内，且该路径在磁盘上确实存在
           —— 说明代码把候选目录当成真实输入，删除会直接打断代码。
    WARN ：字面量解析后落在候选目录内，但目标文件已不存在
           —— 说明代码仍指望着这份输入，只是当前已经缺失（索引会判为不完整输入）。
    路径已完全不存在的陈旧字面量不计入（那属于清单条目过期，应单独核对）。
    """
    for literal, line_no in code.literals:
        for resolved in resolve_variants(literal, code.scope):
            if not is_inside(candidate, resolved):
                continue
            if exists_on_disk(resolved):
                return {
                    "strength": "BLOCK",
                    "file": str(code.path),
                    "line": line_no,
                    "literal": literal,
                    "resolved": resolved,
                    "why": "代码字面量解析后落在候选路径内，且该路径真实存在",
                }
            if exists_on_disk(candidate.path):
                return {
                    "strength": "WARN",
                    "file": str(code.path),
                    "line": line_no,
                    "literal": literal,
                    "resolved": resolved,
                    "why": "代码仍指向该路径下的文件，但文件已不存在（索引会判为缺失输入）",
                }
        if wildcard_hits(candidate, literal):
            return {
                "strength": "BLOCK",
                "file": str(code.path),
                "line": line_no,
                "literal": literal,
                "resolved": literal,
                "why": "代码中的通配模式覆盖候选路径",
            }
    return None


def wildcard_hits(candidate: Candidate, literal: str) -> bool:
    """通配模式（如 output_pbl_*）是否覆盖候选路径。"""
    if "*" not in literal:
        return False
    prefix = literal.split("*", 1)[0].strip("/")
    if len(prefix) < 3:
        return False
    target = candidate.path
    if not target.startswith(prefix):
        return False
    return fnmatch.fnmatch(target, literal) or fnmatch.fnmatch(target + "/x", literal)


def iter_registry_inputs() -> list[dict]:
    """source_registry.json 里登记（含被取代）的输入 → [{path, source, role}]；登记缺失/损坏返回 []。"""
    if not REGISTRY_FILE.is_file():
        return []
    try:
        data = json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    out: list[dict] = []
    for source in data.get("sources", []):
        for role in ("inputs", "superseded_inputs"):
            for entry in source.get(role) or []:
                relative = entry.get("relative_path")
                if relative:
                    out.append(
                        {
                            "path": normalize_path(relative),
                            "source": source.get("source_code"),
                            "role": role,
                        }
                    )
    return out


def config_references(candidate: Candidate) -> list[dict]:
    """配置引用：登记输入落在候选路径内、或候选路径覆盖证据/数据库目录 → BLOCK。"""
    hits: list[dict] = []
    for item in iter_registry_inputs():
        if is_inside(candidate, item["path"]):
            hits.append(
                {
                    "strength": "BLOCK",
                    "file": str(REGISTRY_FILE),
                    "line": 0,
                    "literal": item["path"],
                    "resolved": item["path"],
                    "why": f"数据库登记输入（{item['source']} / {item['role']}）位于候选路径内",
                }
            )
    for protected in PROTECTED_EVIDENCE_DIRS:
        if is_inside(candidate, protected) or is_inside(
            Candidate(tier="", path=protected, segments=[], scope=None), candidate.path
        ):
            hits.append(
                {
                    "strength": "BLOCK",
                    "file": "tools/check_cleanup_references.py",
                    "line": 0,
                    "literal": protected,
                    "resolved": protected,
                    "why": "候选路径与证据 / 数据库目录重叠（封存批次、集群数据、线上快照、备份、周任务工作区）",
                }
            )
    return hits


def registry_protected() -> list[Candidate]:
    """登记输入作为唯一源在位巡检条目：现行输入 tier=registry（缺失即退出码 2），
    被取代的历史输入 tier=registry-superseded（只报在位，不影响退出码）。"""
    out: list[Candidate] = []
    for item in iter_registry_inputs():
        segments = [s for s in item["path"].split("/") if s]
        tier = "registry" if item["role"] == "inputs" else "registry-superseded"
        out.append(
            Candidate(tier=tier, path=item["path"], segments=segments, scope=None)
        )
    return out


def analyse(candidates: list[Candidate], root: Path) -> None:
    code_files = [scan_code_file(path) for path in iter_code_files(root)]
    for candidate in candidates:
        for code in code_files:
            for literal, line_no in code.literals:
                sub = CodeFile(
                    path=code.path, scope=code.scope, literals=[(literal, line_no)]
                )
                hit = match_candidate(candidate, sub)
                if hit:
                    candidate.references.append(hit)
        candidate.references.extend(config_references(candidate))


# --------------------------------------------------------------------------
# 输出
# --------------------------------------------------------------------------


def report(
    candidates: list[Candidate], protected: list[Candidate] | None = None
) -> str:
    lines = ["清理清单准入检查（代码硬编码引用）", "=" * 46]
    for candidate in candidates:
        if not candidate.references:
            continue
        mark = "BLOCK" if candidate.blocked else "WARN "
        lines.append(f"[{mark}] {candidate.tier}  {candidate.path}")
        for ref in candidate.references:
            rel = ref["file"].replace(str(SCRAPER_ROOT) + "/", "")
            lines.append(f"        {rel}:{ref['line']}  {ref['literal']}")
            lines.append(f"        └ {ref['why']} → {ref['resolved']}")
    blocked = [c for c in candidates if c.blocked]
    warned = [c for c in candidates if c.warned and not c.blocked]
    clean = len(candidates) - len(blocked) - len(warned)
    lines.append("-" * 46)
    lines.append(
        f"候选 {len(candidates)} 条：BLOCK {len(blocked)} 条，WARN {len(warned)} 条，无引用 {clean} 条"
    )
    if blocked:
        lines.append(
            "结论：存在被代码引用的目录，禁止进入可删除清单（或先解除引用再议）。"
        )
    else:
        lines.append("结论：未发现硬编码引用。")

    if protected is not None:
        lines.append("-" * 46)
        lines.append("不可删除项（唯一源）在位检查：")
        missing = 0
        for candidate in protected:
            present = exists_on_disk(candidate.path)
            if not present:
                missing += 1
            lines.append(f"  [{'在位' if present else '缺失'}] {candidate.path}")
        if missing:
            lines.append(f"结论：{missing} 个唯一源目录缺失，需立即恢复或重新采集。")
        elif protected:
            lines.append("结论：唯一源目录均在位。")
    return "\n".join(lines)


def to_json(
    candidates: list[Candidate], protected: list[Candidate] | None = None
) -> str:
    payload = {
        "scraper_root": str(SCRAPER_ROOT),
        "candidates": [
            {
                "tier": c.tier,
                "path": c.path,
                "blocked": c.blocked,
                "warned": c.warned,
                "references": c.references,
            }
            for c in candidates
        ],
        "blocked_count": sum(1 for c in candidates if c.blocked),
        "warn_count": sum(1 for c in candidates if c.warned and not c.blocked),
    }
    if protected is not None:
        payload["protected"] = [
            {
                "tier": c.tier,
                "path": c.path,
                "present": exists_on_disk(c.path),
            }
            for c in protected
        ]
        payload["protected_missing_count"] = sum(
            1 for c in protected if not exists_on_disk(c.path)
        )
    return json.dumps(payload, ensure_ascii=False, indent=2)


def candidates_from_paths(paths: list[str]) -> list[Candidate]:
    candidates = []
    for raw in paths:
        path = normalize_path(raw)
        segments = [s for s in path.split("/") if s]
        scope = segments[0] if segments and segments[0] in SUPPLIERS else None
        candidates.append(
            Candidate(tier="CLI", path=path, segments=segments, scope=scope)
        )
    return candidates


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="清理清单准入检查（代码硬编码引用）")
    parser.add_argument(
        "--list", type=Path, default=DEFAULT_LIST, help="清理清单 markdown 路径"
    )
    parser.add_argument(
        "--tier", action="append", choices=list(TIERS), help="只检查指定 Tier"
    )
    parser.add_argument(
        "--path", action="append", default=[], help="直接检查指定路径（可多次）"
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument(
        "--skip-protected",
        action="store_true",
        help="跳过唯一源（Tier B-0）在位检查",
    )
    args = parser.parse_args(argv)

    protected: list[Candidate] | None = None
    if args.path:
        candidates = candidates_from_paths(args.path)
    else:
        if not args.list.is_file():
            print(f"清理清单不存在：{args.list}", file=sys.stderr)
            return 1
        sections = split_sections(args.list.read_text(encoding="utf-8"))
        if args.tier:
            sections = {k: v for k, v in sections.items() if k in set(args.tier)}
        candidates = list(iter_candidates(sections))
        if not candidates:
            print("清单里没有解析到候选路径。", file=sys.stderr)
            return 1
        if not args.skip_protected:
            protected = list(iter_protected(sections)) + registry_protected()

    analyse(candidates, SCRAPER_ROOT)

    if args.json:
        print(to_json(candidates, protected))
    else:
        print(report(candidates, protected))

    missing = sum(
        1
        for c in (protected or [])
        if c.tier != "registry-superseded" and not exists_on_disk(c.path)
    )
    if any(c.blocked for c in candidates) or missing:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
