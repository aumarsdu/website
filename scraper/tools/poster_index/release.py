"""Offline, append-only candidate release. Formal indexes are read-only inputs."""

from __future__ import annotations

import copy
import ctypes
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import common, direction

DEFAULT_CANDIDATE = Path('/Users/liujunliang/Workspace/hlp-runtime/content-workbench/20261112_v2-dev/candidate/posters')
DEFAULT_CONTRACT = Path('/Users/liujunliang/Projects/河狸陪/07_产品与研发/03_研发工程/98_工具与自动化/xhs-cover-gen/lib/posters/contract.mjs')


def node_contract(contract: Path, documents: list[dict] | None = None) -> list:
    """Use the consumer's actual vocabulary and validator, without editing either."""
    script = """
import { readFileSync } from 'node:fs';
const { validateIndex } = await import(process.argv[1]);
const { DIRECTIONS } = await import(new URL('../sources.mjs', process.argv[1]));
const docs = JSON.parse(readFileSync(0, 'utf8'));
if (docs === null) console.log(JSON.stringify(DIRECTIONS));
else console.log(JSON.stringify(docs.map(d => ({supplier:d.supplier, items:validateIndex(d,d.supplier).length}))));
"""
    result = subprocess.run(['node', '--input-type=module', '-e', script, contract.resolve().as_uri()],
                            input=json.dumps(documents, ensure_ascii=False), text=True,
                            capture_output=True, timeout=60, check=True)
    return json.loads(result.stdout)


def _by_id(items: list[dict], supplier: str) -> dict[str, dict]:
    found = {}
    for item in items:
        rid = item.get('recordId')
        if item.get('supplier') != supplier or not isinstance(rid, str) or not rid.strip():
            raise ValueError(f'{supplier}: 无效供应商或 recordId')
        if rid in found and item != found[rid]:
            raise ValueError(f'{supplier}: 同一 recordId 内容冲突: {rid}')
        found[rid] = item
    return found


def merge_items(supplier: str, old: list[dict], incoming: list[dict], *,
                allowed: set[str], overrides: dict[str, str]) -> tuple[list[dict], list[dict], dict]:
    """Preserve valid historical rows; resolve only pending/invalid directions."""
    direction.validate_overrides(overrides)
    previous, additions = _by_id(old, supplier), _by_id(incoming, supplier)
    merged = {**previous, **{rid: row for rid, row in additions.items() if rid not in previous}}
    ignored = [{'recordId': rid, 'fields': sorted(k for k in set(row) | set(previous[rid])
                if row.get(k) != previous[rid].get(k))}
               for rid, row in additions.items() if rid in previous and row != previous[rid]]
    accepted, review = [], []
    for rid, original in merged.items():
        row = copy.deepcopy(original)
        basis = row.get('directionBasis') or {}
        label = basis.get('rawLabel')
        key = f'{supplier}:{rid}'
        needs_resolution = rid not in previous or row.get('direction') == '待确认' or row.get('direction') not in allowed
        resolved = direction.explicit_direction(key, label, overrides) if needs_resolution else None
        if resolved:
            source = direction.explicit_source(key, overrides)
            row.update(direction=resolved, directionSecondary=None,
                       subject=direction.direction_subject(resolved), subjectSource=source,
                       directionBasis={**basis, 'source': source, 'keyword': None, 'rawLabel': label})
        unmapped_label = (rid not in previous and bool(label) and not resolved and
                          not direction.label_is_mapped(label))
        if unmapped_label or row.get('direction') not in allowed:
            reason = ('unmapped_direction' if unmapped_label or row.get('direction') == '待确认' or
                      row.get('direction') not in direction.allowed_directions()
                      else 'consumer_direction_unsupported')
            review.append({'reason': reason, 'origin': 'old' if rid in previous else 'new',
                           'label': label, 'item': row, 'originalItem': original})
        else:
            accepted.append(row)
    current = {r['recordId']: r for r in accepted}
    removed = sorted(previous.keys() - current.keys())
    changed = [{'recordId': rid, 'fields': sorted(k for k in set(row) | set(previous[rid])
                if row.get(k) != previous[rid].get(k))}
               for rid, row in current.items() if rid in previous and row != previous[rid]]
    accounted = current.keys() | {r['item']['recordId'] for r in review}
    if previous.keys() - accounted:
        raise ValueError('合并丢失历史记录')
    report = {
        'old_count': len(previous), 'incoming_count': len(additions), 'candidate_count': len(accepted),
        'added_count': len(current.keys() - previous.keys()), 'deleted_count': len(removed),
        'changed_count': len(changed), 'deleted_ids': removed, 'changes': changed,
        'quarantined_count': len(review), 'lost_old_count': len(previous.keys() - accounted),
        'old_accounted_count': len(previous.keys() & accounted),
        'direction_counts_before': dict(Counter(r.get('direction') for r in previous.values())),
        'direction_counts_after': dict(Counter(r['direction'] for r in accepted)),
        'ignored_existing_updates': ignored,
        'unmapped_labels': dict(Counter(r['label'] or '(空标签)' for r in review
                                        if r['reason'] == 'unmapped_direction')),
        'consumer_unsupported_directions': dict(Counter(r['item'].get('direction') for r in review
                                                       if r['reason'] == 'consumer_direction_unsupported')),
    }
    return accepted, review, report


# 仅用于人工底稿，不参与 classify / merge 的任何放行判定。
_PROPOSALS = {
    '智慧城市与交通': ('建筑与城市规划', '标签涉及城市与交通规划'),
    '政治科学方向---（亚裔美国人）种族视角下的政治研究': ('社会学与公共政策', '标签涉及政治与族群研究'),
    '食品科学与工程': ('生物医学与健康', '食品营养可能与健康方向相关，须核验课题内容'),
    '慢性病': ('生物医学与健康', '标签涉及疾病与健康'),
    '传播与媒介研究': ('传媒与数字媒体', '标签涉及媒介传播'),
    '地理学': ('能源环境与地球科学', '地理可能属于地球科学，须区分人文地理'),
    '体育科学': ('生物医学与健康', '可能涉及运动健康，须区分数据建模与人体科学'),
    '传感和交互技术': ('电子电气与通信', '传感技术可能相关，须区分人机交互方向'),
    '国际经济与贸易': ('经济学', '标签涉及经济与贸易'),
    '学习科学': ('教育与语言学', '学习研究可能属于教育方向'),
    '中国古文化': ('文学历史与哲学', '标签涉及历史文化'),
    '运动生理学': ('生物医学与健康', '标签涉及人体生理与健康'),
    '短片拍摄': ('传媒与数字媒体', '短片制作可能属于媒介方向，须区分艺术创作'),
    '中企资本出海': ('金融与投资', '资本跨境活动可能涉及投资，须区分管理与经济'),
    '动物学': ('生命科学与神经科学', '动物研究可能属于生命科学'),
    '水域生态系统研究': ('能源环境与地球科学', '标签涉及水域生态环境'),
    '全球失衡': ('经济学', '可能涉及宏观经济，标签本身证据不足'),
    '运动生理学理论与实践': ('生物医学与健康', '标签涉及人体生理与健康'),
    '运动人体科学研究': ('生物医学与健康', '标签涉及人体运动与健康'),
    '资本市场定价': ('金融与投资', '标签涉及资本市场与资产定价'),
}


def suggestions(review: list[dict]) -> list[dict]:
    groups: dict[Any, list] = {}
    for entry in review:
        if entry['reason'] == 'unmapped_direction':
            groups.setdefault(entry['label'], []).append(entry['item'])
    out = []
    for label, rows in groups.items():
        proposed, reason = _PROPOSALS.get(label, (None, '标签未提供足够学科信息；请核验原课题后人工定向'))
        out.append({'label': label, 'count': len(rows), 'suggestedDirection': proposed,
                    'reason': reason, 'confidence': 0.5 if proposed else 0.0,
                    'status': 'pending_owner_confirmation',
                    'records': [{'supplier': r['supplier'], 'recordId': r['recordId'], 'title': r['title']}
                                for r in rows]})
    return out


def _write_json(path: Path, value: Any) -> None:
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '.', suffix='.tmp', delete=False) as fh:
            temp = Path(fh.name)
            json.dump(value, fh, ensure_ascii=False, indent=1)
            fh.write('\n')
            os.fchmod(fh.fileno(), 0o644)
        os.replace(temp, path)
    finally:
        if temp is not None and temp.exists():
            temp.unlink()


@contextmanager
def _candidate_lock(output_dir: Path):
    # Outside the swapped directory so every writer locks the same inode.
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with (output_dir.parent / f'.{output_dir.name}.lock').open('a') as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f'候选目录正在生成，拒绝并发写入: {output_dir}') from exc
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _replace_directory(staged: Path, output: Path) -> None:
    """Exchange whole generations atomically; never expose half a batch."""
    if not output.exists():
        os.replace(staged, output)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        args = (os.fsencode(staged), os.fsencode(output), 0x2)  # RENAME_SWAP
    elif sys.platform.startswith('linux'):
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        args = (-100, os.fsencode(staged), -100, os.fsencode(output), 0x2)  # RENAME_EXCHANGE
    else:
        raise OSError('当前平台不支持候选目录原子交换；原候选保持原样')
    rename.restype = ctypes.c_int
    if rename(*args) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(output))


def _aggregate(staged: Path, *, formal_dir: Path, output_dir: Path, contract: Path) -> dict:
    reports, validation, review, proposals = {}, [], [], {}
    for path in sorted(staged.glob('*.merge_report.json')):
        part = json.loads(path.read_text(encoding='utf-8'))
        supplier = path.name.removesuffix('.merge_report.json')
        reports[supplier] = part['suppliers'][supplier]
        validation.extend(part['contract_validation'])
        review.extend(json.loads((staged / f'{supplier}.review_items.json').read_text(encoding='utf-8')))
        for proposal in json.loads((staged / f'{supplier}.direction_suggestions.json').read_text(encoding='utf-8')):
            label = proposal['label']
            if label not in proposals:
                proposals[label] = proposal
            else:
                proposals[label]['count'] += proposal['count']
                proposals[label]['records'].extend(proposal['records'])
    missing = {supplier: report['build_report'].get('missing_inputs', [])
               for supplier, report in reports.items() if not report['input_complete']}
    summary = {'formal_dir': str(formal_dir), 'candidate_dir': str(output_dir),
               'contract': str(contract), 'contract_validation': validation,
               'requires_owner_confirmation': True, 'suppliers': reports,
               'input_complete': not missing, 'status': 'INCOMPLETE' if missing else 'COMPLETE',
               'missing_inputs': missing}
    _write_json(staged / 'direction_suggestions.json', list(proposals.values()))
    _write_json(staged / 'review_items.json', review)
    _write_json(staged / 'merge_report.json', summary)
    return summary


def generate(modules: dict, *, formal_dir: Path, output_dir: Path,
             contract: Path = DEFAULT_CONTRACT, incoming_dir: Path | None = None,
             allow_incomplete: bool = False) -> dict:
    output_dir = common.candidate_directory(output_dir)
    common.candidate_directory(output_dir, formal_dir=formal_dir)
    with _candidate_lock(output_dir):
        return _generate_locked(modules, formal_dir=formal_dir, output_dir=output_dir,
                                contract=contract, incoming_dir=incoming_dir,
                                allow_incomplete=allow_incomplete)


def _generate_locked(modules: dict, *, formal_dir: Path, output_dir: Path,
                     contract: Path, incoming_dir: Path | None, allow_incomplete: bool) -> dict:
    allowed = set(node_contract(contract))
    overrides = direction.load_direction_overrides()
    docs, reports, reviews = [], {}, {}
    for supplier, module in modules.items():
        old = json.loads((formal_dir / f'{supplier}.index.json').read_text(encoding='utf-8'))
        if old.get('supplier') != supplier or not isinstance(old.get('items'), list):
            raise ValueError(f'{supplier}: 正式索引结构无效')
        if incoming_dir is None:
            incoming, build_report = module.build()
        else:
            source = json.loads((incoming_dir / f'{supplier}.index.json').read_text(encoding='utf-8'))
            if source.get('supplier') != supplier or not isinstance(source.get('items'), list):
                raise ValueError(f'{supplier}: 新增索引结构无效')
            incoming = source['items']
            report_path = incoming_dir / f'{supplier}.report.json'
            build_report = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else {}
            # Either index or sidecar may carry the incomplete flag; neither can erase the other.
            incomplete = source.get('input_complete') is False or source.get('status') == 'INCOMPLETE'
            missing = list(dict.fromkeys([*source.get('missing_inputs', []), *build_report.get('missing_inputs', [])]))
            if incomplete:
                build_report['input_complete'] = False
            build_report.update(incoming_file=str(incoming_dir / f'{supplier}.index.json'), missing_inputs=missing)
        build_report = common.check_input_report(supplier, build_report, allow_incomplete=allow_incomplete)
        items, pending, report = merge_items(supplier, old['items'], incoming, allowed=allowed, overrides=overrides)
        status = {key: build_report[key] for key in ('input_complete', 'status')}
        docs.append({'schemaVersion': 1, 'supplier': supplier, 'items': items,
                     **status, 'missing_inputs': build_report.get('missing_inputs', [])})
        reports[supplier] = {**report, **status, 'build_report': build_report}
        reviews[supplier] = pending
    validation = node_contract(contract, docs)  # 全部校验通过才开始写候选
    with tempfile.TemporaryDirectory(prefix=f'.{output_dir.name}.stage-', dir=output_dir.parent) as tmp:
        staged = Path(tmp) / output_dir.name
        if output_dir.exists():
            shutil.copytree(output_dir, staged, symlinks=True)
        else:
            staged.mkdir()
        for doc in docs:
            supplier = doc['supplier']
            _write_json(staged / f'{supplier}.index.json', doc)
            _write_json(staged / f'{supplier}.report.json', reports[supplier])
            _write_json(staged / f'{supplier}.review_items.json', reviews[supplier])
            _write_json(staged / f'{supplier}.direction_suggestions.json', suggestions(reviews[supplier]))
            _write_json(staged / f'{supplier}.merge_report.json', {
                'suppliers': {supplier: reports[supplier]},
                'status': reports[supplier]['status'], 'input_complete': reports[supplier]['input_complete'],
                'contract_validation': [entry for entry in validation if entry['supplier'] == supplier]})
        summary = _aggregate(staged, formal_dir=formal_dir, output_dir=output_dir, contract=contract)
        # First all-run migrates old 0600 files; future single runs retain 0644.
        for path in staged.glob('*.json'):
            if path.is_symlink():
                raise ValueError(f'候选文件不允许符号链接: {path.name}')
            path.chmod(0o644)
        _replace_directory(staged, output_dir)
    return summary
