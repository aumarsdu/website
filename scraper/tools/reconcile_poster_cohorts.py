"""Reconcile captured public listings, same-cohort details and the active gallery."""

import argparse
from collections import Counter
from contextlib import closing
import csv
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo

from gallery_poster import Blocked, GALLERY, gallery_path, local_release, unique


def calendar_date(value, calendar):
    if not value:
        return ''
    try:
        return date.fromisoformat(value.replace('.', '-')).isoformat()
    except ValueError:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return ''
        return parsed.astimezone(calendar).date().isoformat() if parsed.tzinfo else ''


def keyed(rows):
    result = {}
    for row in rows:
        key = (row['supplier'], row['id'], row['cohort'])
        if (not all(key) or not key[1].startswith(key[0] + ':')
                or not row.get('source') or key in result):
            raise Blocked(f'重复或缺少证据的班期键：{key}')
        result[key] = row
    return result


def iso_day(value):
    return date.fromisoformat(value).isoformat() if value else ''


def reconciled(public_rows, details, gallery, holds, approved, cutoff):
    public = keyed(public_rows)
    official = keyed(details)
    cohort_counts = Counter((supplier, uid, iso_day(detail.get('lectureStart')))
                            for (supplier, uid, _), detail in official.items()
                            if detail.get('schedule') == 'fixed' and detail.get('lectureStart'))
    seen = set()
    for key in sorted(public.keys() | official.keys()):
        listing = public.get(key, {})
        detail = official.get(key, {})
        supplier, uid, cohort = key
        lecture = iso_day(detail.get('lectureStart'))
        guidance = iso_day(detail.get('guidanceStart'))
        review = iso_day(detail.get('reviewDate'))
        schedule = detail.get('schedule', 'unknown')
        list_date = iso_day(listing.get('listedDate'))
        alias = detail.get('galleryAlias') or {}
        exclusion = detail.get('exclusion') or {}
        target_id = alias['id'] if alias.get('id') and alias.get('source') else uid
        if not target_id.startswith(supplier + ':'):
            raise Blocked(f'别名不能跨供应商：{uid}')
        card = gallery.get(target_id)
        proof = approved.get(target_id)
        match = card and card['supplier'] == supplier and iso_day(card['starts']) == lecture
        if match or (card and target_id == uid and not lecture):
            seen.add(target_id)
        if list_date and list_date != lecture and list_date not in (guidance, review):
            schedule = 'conflict' if schedule == 'fixed' else schedule
        if target_id in holds or (proof and proof['result'] == 'held'):
            outcome, reason = '隔离', (holds.get(target_id) or {}).get('reason', '正式回执隔离')
        elif not listing or not detail:
            outcome, reason = '待核', '缺少公开列表或同班期详情'
        elif exclusion.get('source') and exclusion.get('reason'):
            outcome, reason = '排除', exclusion['reason']
        elif (detail.get('packageAmbiguous') and lecture and lecture <= cutoff
              and (not list_date or list_date in (lecture, guidance, review))):
            outcome, reason = '排除', '各匹配班型的讲授起始日均在边界日或此前，班型仍未确认'
        elif detail.get('packageAmbiguous'):
            outcome, reason = '待核', '同一稳定 ID 与讲授日期对应多个班型，缺正式班型绑定'
        elif schedule != 'fixed' or not lecture:
            outcome, reason = '待核', {'fixed': '讲授日期不明', 'unknown': '日期不明',
                                    'conflict': '日期冲突', 'rolling': '滚动开课'}[schedule]
        elif lecture <= cutoff:
            outcome, reason = '排除', '讲授起始日在边界日或此前'
        elif not card:
            outcome, reason = (('待核', '已有采集原图，正式画廊无同班期记录')
                               if listing.get('sourcePoster') else
                               ('缺采', '同班期未找到正式记录或采集原图证据'))
        elif not match:
            outcome, reason = '待核', '画廊班期或供应商与官方详情不符'
        elif any(cohort_counts[supplier, ident, lecture] > 1 for ident in (uid, target_id)):
            outcome, reason = '待核', '同一稳定 ID 与讲授日期对应多个班型，缺正式班型绑定'
        elif (not proof or proof['result'] != 'served' or proof['starts'] != lecture
              or proof['title'] != card['title'] or proof['supplier'] != supplier):
            outcome, reason = '待核', '缺当前同班期正式成品通过回执'
        else:
            outcome, reason = '已覆盖', '公开清单、同班期详情及正式馆藏回执一致'
        yield {'supplier': supplier, 'id': uid, 'cohort': cohort,
               'title': listing.get('title') or detail.get('title') or (card or {}).get('title'),
               'listedDate': list_date, 'lectureStart': lecture, 'guidanceStart': guidance,
               'reviewDate': review, 'schedule': schedule, 'packageAmbiguous': bool(detail.get('packageAmbiguous')),
               'galleryId': target_id if card else '',
               'galleryStart': (card or {}).get('starts'), 'outcome': outcome, 'reason': reason,
               'listSource': listing.get('source'), 'detailSource': detail.get('source'),
               'aliasSource': alias.get('source'), 'exclusionSource': exclusion.get('source'),
               'sourcePoster': listing.get('sourcePoster')}
    for uid, card in sorted(gallery.items()):
        if uid not in seen:
            held = holds.get(uid)
            yield {'supplier': card['supplier'], 'id': uid, 'cohort': card['starts'] or '待核',
                   'title': card['title'], 'galleryId': uid, 'galleryStart': card['starts'],
                   'outcome': '隔离' if held else '待核',
                   'reason': held['reason'] if held else '本次输入缺同班期供应商证据'}


def historical(path, calendar):
    """Read the 2026-12-06 comparison capture without reusing its conclusions or title aliases."""
    public, official = [], []
    with path.open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            supplier = row['供应商']
            uid = row['稳定ID']
            listed = calendar_date(row['官方列表日期'], calendar)
            schedule = json.loads(row['官方排期字段'] or '[]')
            ambiguous_package = False
            # HIREP's course ID sometimes exposes several packages. Use the exact package when
            # captured, or require the package candidates matching a listed stage to agree.
            if supplier == 'HIREP':
                batch = row['正式班型ID']
                lecture_key, guidance_key = 'lectureCourseBeginTime', 'researchCourseBeginTime'
                exact = [entry for entry in schedule if batch and entry.get('productPackageId') == batch]
                candidates = [entry for entry in schedule if listed and listed in
                              (calendar_date(entry.get(lecture_key), calendar),
                               calendar_date(entry.get(guidance_key), calendar))]
                selected = exact if batch else candidates
                package = {entry.get('productPackageId') for entry in selected}
                candidate_lectures = {calendar_date(entry.get(lecture_key), calendar) for entry in selected} - {''}
                # The gallery only exposes the lecture date. A guidance date can narrow the
                # official candidates while still leaving the gallery-side package ambiguous.
                shared_lecture_packages = {entry.get('productPackageId') for entry in schedule
                                           if calendar_date(entry.get(lecture_key), calendar) in candidate_lectures}
                ambiguous_package = not batch and len(package | shared_lecture_packages) > 1
                schedule = selected
                cohort = batch or (next(iter(package)) if len(package) == 1 and None not in package else listed)
            else:
                lecture_key, guidance_key = {'集思未来': ('schoolBegins', 'guidanceStart'),
                                             '中科浩博': ('startTime', 'guidanceStart')}[supplier]
                cohort = listed
            base = {'supplier': supplier, 'id': uid, 'cohort': cohort or '待核'}
            raw_poster = row['采集原图路径'] if row['采集原图SHA256'] else ''
            public.append(dict(base, source=row['公开列表来源'], title=row['官方列表题名'],
                               listedDate=listed, sourcePoster=raw_poster))
            if row['官方详情来源'] and schedule:
                def values(key):
                    return {calendar_date(entry.get(key), calendar) for entry in schedule}
                lectures, guidance, review = (values(key) for key in (lecture_key, guidance_key, 'reviewDate'))
                lecture = next(iter(lectures)) if len(lectures) == 1 else ''
                official.append(dict(base, source=row['官方详情来源'], lectureStart=lecture,
                                     guidanceStart=next(iter(guidance)) if len(guidance) == 1 else '',
                                     reviewDate=next(iter(review)) if len(review) == 1 else '',
                                     packageAmbiguous=ambiguous_package,
                                     schedule=('conflict' if ambiguous_package or len(lectures) > 1 else
                                               'fixed' if lecture else 'unknown')))
    return public, official


def audit(public, details, cutoff, root=GALLERY):
    pointer, paths, raw, index, receipt = local_release(root)
    if cutoff != receipt['cutoff']:
        raise Blocked('查询边界与该版本回读批次不一致')
    db = gallery_path(root, paths['catalog'])
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        gallery = unique([dict(row) for row in conn.execute('SELECT id,supplier,title,starts FROM projects')])
    hold_path = gallery_path(root, paths['posterQualityHolds'])
    hold_snapshot = hold_path.read_bytes()
    holds = json.loads(hold_snapshot)['holds']
    qualified = unique(index['entries'])
    approved = {}
    for uid, proof in unique(receipt['records']).items():
        entry = qualified.get(uid)
        if proof['result'] == 'held' or (entry and all(entry[left] == proof[right] for left, right in (
                ('supplier', 'supplier'), ('title', 'title'), ('startDate', 'starts'), ('sha256', 'sha256')))):
            approved[uid] = proof
    records = list(reconciled(public, details, gallery, holds, approved, cutoff))
    final = local_release(root)
    if (final[0] != pointer or final[2] != raw or final[4] != receipt
            or hold_snapshot != hold_path.read_bytes()):
        raise Blocked('复算期间正式版本切换，请重试')
    return {'cutoffExclusive': cutoff, 'releaseId': index['releaseId'], 'indexSha256': receipt['indexSha256'],
            'counts': Counter(row['outcome'] for row in records), 'records': records}


def jsonl(path):
    with path.open() as stream:
        return [json.loads(line) for line in stream if line.strip()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--historical-csv', type=Path)
    source.add_argument('--public', type=Path)
    parser.add_argument('--details', type=Path)
    parser.add_argument('--cutoff', type=date.fromisoformat, required=True)
    parser.add_argument('--calendar', default='Asia/Singapore')
    parser.add_argument('--supplement', type=Path, help='逐条已复核的来源补证 JSON，包含 public 与 details')
    args = parser.parse_args()
    if bool(args.public) != bool(args.details):
        parser.error('--public 与 --details 必须同时提供')
    try:
        calendar = ZoneInfo(args.calendar)
        sources = historical(args.historical_csv, calendar) if args.historical_csv else (
            jsonl(args.public), jsonl(args.details))
        if args.supplement:
            extra = json.loads(args.supplement.read_bytes())
            sources = tuple(list((keyed(rows) | keyed(extra[name])).values())
                            for name, rows in zip(('public', 'details'), sources))
        report = audit(*sources, args.cutoff.isoformat())
        report['calendar'] = calendar.key
        report['inputs'] = [str(path) for path in
                            (args.historical_csv, args.public, args.details, args.supplement) if path]
        json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
        print()
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        parser.exit(2, f'对账中止：{error}\n')


if __name__ == '__main__':
    main()
