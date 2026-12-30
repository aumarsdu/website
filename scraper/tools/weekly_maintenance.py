#!/usr/bin/env python3
"""scraper 周维护（com.liujunliang.weekly-maintenance，周日 04:00）。

阶段 1：素材库硬链接去重（tools/dedup_materials_hardlink.py，豁免区清单内置于该脚本）。
阶段 2：task_runs 冷归档滚动——mtime >14 天且不在保护清单的目录，rsync 到外置盘
        + 全量文件数校验通过后释放本地；校验失败即保留本地并记录。

保护规则（缺一不可）：
  · PROTECT_ALWAYS：活动管线与豁免区目录（research-pipeline 周任务工作区、
    topic-gallery 画廊工作区整体——其内部快照滚动需人工按保留链执行，不自动）；
  · mtime ≤ 14 天的一切目录；
  · 当前指针引用与候选目录不参与（由 PROTECT_ALWAYS 覆盖）。
删除永不触碰 task_runs 之外的路径。日志：task_runs/weekly-maintenance/log-YYYYMMDD.txt
回执：task_runs/weekly-maintenance/rolling-manifest-YYYYMMDD.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import time
from pathlib import Path

SCRAPER = Path('/Users/liujunliang/Workspace/knowledge-legacy/scraper')
ARCHIVE = Path('/Volumes/外置存储/scraper-archive/task_runs')
RUNS = SCRAPER / 'task_runs'
DEDUP = SCRAPER / 'tools/dedup_materials_hardlink.py'
PY = '/Users/liujunliang/.local/share/mise/installs/python/3.12.12/bin/python3'
AGE_DAYS = 14
PROTECT_ALWAYS = {'research-pipeline', '20261021-topic-gallery', '20261215-poster-local-release',
                  '20261229-gallery-check', 'weekly-maintenance'}
DATA_VOL = '/System/Volumes/Data'


def df_avail_g() -> float:
    out = subprocess.check_output(['df', '-g', DATA_VOL], text=True).splitlines()[-1]
    return float(out.split()[3])


def count(p: Path) -> int:
    return sum(1 for _ in p.rglob('*') if _.is_file())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true', help='只扫描与生成清单，不执行滚动')
    ap.add_argument('--skip-dedup', action='store_true')
    args = ap.parse_args()

    stamp = time.strftime('%Y%m%d')
    log_dir = RUNS / 'weekly-maintenance'
    log_dir.mkdir(exist_ok=True)
    log = log_dir / f'log-{stamp}.txt'

    def say(msg):
        line = f'{time.strftime("%H:%M:%S")} {msg}'
        print(line, flush=True)
        with log.open('a', encoding='utf-8') as fh:
            fh.write(line + '\n')

    avail0 = df_avail_g()
    say(f'=== 周维护开始（dry_run={args.dry_run}）数据卷可用 {avail0:.0f}G')

    # ---- 阶段 1：去重
    if not args.skip_dedup:
        say('阶段 1：硬链接去重开始')
        r = subprocess.run([PY, '-B', str(DEDUP)], capture_output=True, text=True, timeout=14400)
        say(f'阶段 1：去重 rc={r.returncode}；{r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "(无输出)"}')
        if r.returncode:
            say('阶段 1 失败，跳过滚动（保守策略）')
            return 1
    else:
        say('阶段 1：按参数跳过')

    # ---- 阶段 2：冷归档滚动扫描
    cutoff = time.time() - AGE_DAYS * 86400
    candidates = []
    for d in sorted(RUNS.iterdir()):
        if not d.is_dir() or d.name in PROTECT_ALWAYS:
            continue
        mtime = d.stat().st_mtime
        if mtime > cutoff:
            continue
        candidates.append(d)
    manifest = {'date': stamp, 'dry_run': args.dry_run,
                'candidates': [], 'done': [], 'failed': []}
    for d in candidates:
        n = count(d)
        manifest['candidates'].append({'name': d.name, 'files': n})
    say(f'阶段 2：滚动候选 {len(candidates)} 项（>{AGE_DAYS} 天且不在保护清单）')

    if not args.dry_run:
        for d in candidates:
            rel = d.name
            dest = ARCHIVE / rel
            n_local = count(d)
            rs = subprocess.run(['rsync', '-aH', f'{d}/', f'{dest}/'],
                                capture_output=True, text=True, timeout=14400)
            n_ext = count(dest)
            if rs.returncode == 0 and n_local == n_ext:
                import shutil
                shutil.rmtree(d)
                manifest['done'].append({'name': rel, 'files': n_local})
                say(f'滚动 ✓ {rel}（{n_local} 文件）可用 {df_avail_g():.0f}G')
            else:
                manifest['failed'].append({'name': rel, 'rc': rs.returncode,
                                           'local': n_local, 'ext': n_ext})
                say(f'滚动 ✗ {rel}（rc={rs.returncode} local={n_local} ext={n_ext}），本地保留')

    manifest['avail_after_g'] = df_avail_g()
    out = log_dir / f'rolling-manifest-{stamp}.json'
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')
    say(f'=== 周维护结束 可用 {manifest["avail_after_g"]:.0f}G；清单 {out.name}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
