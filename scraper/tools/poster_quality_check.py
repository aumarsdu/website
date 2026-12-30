"""Scan each actual poster and verify its signed-off visual evidence before intake."""

import argparse
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import unicodedata

from gallery_poster import (
    Blocked, GALLERY, database_hashes, digest, file_digest, gallery_path, local_release, unique, verify_poster_files,
)

STANDARD = '2026-12-03 原图优先修订'
DEFINITE = re.compile(r'课题|課題|论文|論文')
REVIEW = re.compile(r'开课|開課|开班|開班|报名截止|報名截止|开始日期|開始日期|'
                    r'上课时段|上課時段|开课时间|開課時間|扫码|掃碼|集思未来|集思未來|中科浩博|'
                    r'期刊|刊发|刊發|见刊|見刊|检索|檢索|收录|收錄|'
                    r'\b(?:journal|publication|nature|scopus|h[ .-]*i[ .-]*r[ .-]*e[ .-]*p|'
                    r's[ .-]*s[ .-]*c[ .-]*i|s[ .-]*c[ .-]*i|e[ .-]*i|c[ .-]*p[ .-]*c[ .-]*i)\b|'
                    r'\d{1,2}\s*月\s*\d{1,2}\s*[日号號]|'
                    r'\d{1,2}[:：]\d{2}\s*[-–至到]\s*\d{1,2}[:：]\d{2}', re.I)
OCR_FATAL = re.compile(r'failed loading language|failed to load|could not load|couldn.t load|error opening data file|error in pixread|pixread.*error|error during processing|no such file or directory|not found', re.I)


def run(command, *, stdin=None):
    return subprocess.run(command, stdin=stdin, capture_output=True, timeout=90, check=False)


def _valid_qr_quad(points, width, height):
    import numpy as np

    if points is None:
        return False
    try:
        quad = np.asarray(points, dtype=float).reshape(-1, 2)
    except (TypeError, ValueError):
        return False
    if quad.shape != (4, 2) or not np.isfinite(quad).all():
        return False
    if ((quad[:, 0] < 0).any() or (quad[:, 0] >= width).any()
            or (quad[:, 1] < 0).any() or (quad[:, 1] >= height).any()):
        return False
    if any(np.linalg.norm(quad[left] - quad[right]) < 2.0
           for left in range(4) for right in range(left + 1, 4)):
        return False

    center = quad.mean(axis=0)
    order = np.argsort(np.arctan2(quad[:, 1] - center[1], quad[:, 0] - center[0]))
    ordered = quad[order]
    edges = np.roll(ordered, -1, axis=0) - ordered
    lengths = np.linalg.norm(edges, axis=1)
    if lengths.min() < 4.0 or lengths.max() / lengths.min() > 8.0:
        return False
    crosses = [edges[index, 0] * edges[(index + 1) % 4, 1]
               - edges[index, 1] * edges[(index + 1) % 4, 0] for index in range(4)]
    if any(abs(value) < 1.0 for value in crosses):
        return False
    if not (all(value > 0 for value in crosses) or all(value < 0 for value in crosses)):
        return False

    area = abs(sum(ordered[index, 0] * ordered[(index + 1) % 4, 1]
                   - ordered[(index + 1) % 4, 0] * ordered[index, 1]
                   for index in range(4))) / 2
    box_width = float(quad[:, 0].max() - quad[:, 0].min())
    box_height = float(quad[:, 1].max() - quad[:, 1].min())
    if area < 64.0 or min(box_width, box_height) < 8.0:
        return False
    if max(box_width, box_height) / min(box_width, box_height) > 6.0:
        return False
    return True


def qr_geometry(path):
    """Return a positive QR signal only when OpenCV decodes a payload.

    Geometry-only detections are not reliable on photographic poster artwork:
    the same image can alternate between large, invalid quadrilaterals and no
    detection at all. ZBar decoding is checked independently by scan(); visual
    original-size review remains mandatory for every accepted poster.
    """
    from PIL import Image, ImageOps
    import cv2
    import numpy as np

    detector = cv2.QRCodeDetector()
    with Image.open(path) as image:
        if getattr(image, 'n_frames', 1) != 1:
            raise Blocked('质检必须使用单张海报')
        pixels = cv2.cvtColor(np.asarray(ImageOps.exif_transpose(image).convert('RGB')), cv2.COLOR_RGB2GRAY)
    height, width = pixels.shape
    crops = [pixels]
    # Overlapping regions keep small or off-centre symbols at their original pixel size.
    for y in (0, height // 3):
        for x in (0, width // 3):
            crops.append(pixels[y:y + height * 2 // 3, x:x + width * 2 // 3])
    for crop in crops:
        try:
            decoded, points, _ = detector.detectAndDecode(crop)
            if isinstance(decoded, str) and decoded.strip():
                return True
            multi = detector.detectAndDecodeMulti(crop)
            if (isinstance(multi, tuple) and len(multi) >= 2 and multi[0]
                    and multi[1] is not None
                    and any(isinstance(value, str) and value.strip() for value in multi[1])):
                return True
        except cv2.error:
            continue
    return False


def scan(path):
    before = file_digest(path)
    errors = []
    warnings = []
    findings = []
    try:
        with path.open('rb') as image:
            ocr = run(['tesseract', 'stdin', 'stdout', '-l', 'chi_sim+chi_tra+eng', '--psm', '11'], stdin=image)
        ocr_stderr = ocr.stderr.decode(errors='replace')
        ocr_text = unicodedata.normalize('NFKC', ocr.stdout.decode(errors='replace')).strip()
        if (ocr.returncode or OCR_FATAL.search(ocr_stderr)
                or not any(char.isalnum() for char in ocr_text)):
            errors.append('OCR 出错或无有效文字')
        else:
            if ocr_stderr.strip():
                warnings.append('OCR 非致命诊断：' + ' | '.join(line.strip() for line in ocr_stderr.splitlines()
                                                                  if line.strip())[:500])
            explicit = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', ocr_text)
            for regex, level, value in ((DEFINITE, 'blocked', explicit), (REVIEW, 'review', ocr_text)):
                for match in regex.finditer(value):
                    findings.append({'id': f'ocr-{len(findings) + 1}', 'level': level,
                                     'match': match.group(), 'offset': match.start()})
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        errors.append(f'OCR 无法执行：{type(exc).__name__}')
    decoded = None
    try:
        qr = run(['zbarimg', '--quiet', '--raw', '-Sdisable', '-Sqrcode.enable', str(path)])
        if qr.stderr.strip():
            errors.append('二维码解码器报告异常')
        elif qr.returncode == 0 and qr.stdout.strip():
            decoded = True
        elif qr.returncode == 4 and not qr.stdout.strip():
            decoded = False
        else:
            errors.append('二维码解码器返回异常')
    except (OSError, subprocess.SubprocessError) as exc:
        errors.append(f'二维码解码器无法执行：{type(exc).__name__}')
    located = None
    try:
        located = qr_geometry(path)
    except Exception as exc:
        errors.append(f'二维码图形检测失败：{type(exc).__name__}')
    if file_digest(path) != before:
        errors.append('扫描期间输入图片发生变化')
    return {'sha256': before, 'errors': errors, 'warnings': warnings, 'ocrFindings': findings,
            'qrDecoded': decoded, 'qrGeometry': located}


def scoped(value, fields):
    return (isinstance(value, dict)
            and all(isinstance(value.get(field), str) and value[field].strip() for field in fields))


def verify(receipt, source, finish, result):
    requires = ('id', 'reviewer', 'reviewedAt', 'title', 'starts')
    if not scoped(receipt, requires) or receipt.get('standard') != STANDARD:
        raise Blocked('缺逐图身份、验收人、记录时间或标准版本')
    date.fromisoformat(receipt['starts'])
    source_sha = file_digest(source) if source is not None else None
    if source is None and (receipt.get('method') != '重制'
                           or not scoped(receipt.get('missingSourceEvidence'), ('source', 'reason'))):
        raise Blocked('无采集原图时，须记录检索依据和缺图原因，并按重制验收')
    if (receipt.get('sourceSha256') != source_sha
            or receipt.get('finishSha256') != file_digest(finish)
            or result['sha256'] != receipt['finishSha256']):
        raise Blocked('原图、成品或扫描指纹与目视回执不一致')
    if result['errors'] or result['qrDecoded'] is not False or result['qrGeometry'] is not False:
        raise Blocked('初筛空白、执行失败或仍有二维码迹象')
    visual = receipt.get('visual') or {}
    if (any(visual.get(key) is not True for key in ('wholeImage', 'originalSize', 'prohibitedCleared',
                                                  'validContentPreserved', 'readable'))
            or not scoped(visual, ('evidence',))):
        raise Blocked('缺整图及原尺寸逐项目视证据')
    decisions = receipt.get('ocrDecisions') or {}
    for finding in result['ocrFindings']:
        decision = decisions.get(finding['id'])
        if (finding['level'] == 'blocked' or not scoped(decision, ('evidence',))
                or decision.get('decision') != 'false_positive' or decision.get('match') != finding['match']):
            raise Blocked(f'仍有未解决的 OCR 命中：{finding["id"]}')
    method = receipt.get('method')
    same = receipt['sourceSha256'] == receipt['finishSha256']
    if method == '无需遮挡' and same:
        pass
    elif method == '原图遮挡' and not same:
        regions = receipt.get('regions')
        if not isinstance(regions, list) or not regions or not all(scoped(r, ('location', 'reason')) for r in regions):
            raise Blocked('局部修补须逐处记录实际位置和命中原因')
        if visual.get('patchBlends') is not True:
            raise Blocked('局部修补缺邻近背景衔接验收')
    elif method == '重制' and not same:
        fields = receipt.get('contentEvidence') or {}
        if (not scoped(receipt, ('redesignReason',))
                or any(not scoped(fields.get(key), ('source', 'verifiedContent'))
                       for key in ('title', 'instructors', 'research'))):
            raise Blocked('重制须有试修失败原因，以及题名、真实授课身份、科研内容的逐项依据')
    else:
        raise Blocked('处理方式与原图、成品关系不符')
    return {'id': receipt['id'], 'title': receipt['title'], 'starts': receipt['starts'],
            'standard': STANDARD, 'method': method, 'sha256': result['sha256'],
            'visualReceiptSha256': receipt['receiptSha256'],
            'states': {'imagePassed': True, 'inGallery': None, 'formalExportVerified': None,
                       'usedInNoteVersion': None}}

def verify_files(visual_path, source, finish):
    raw = visual_path.read_bytes()
    receipt = json.loads(raw)
    receipt['receiptSha256'] = digest(raw)
    return verify(receipt, source, finish, scan(finish))


def changed_images(active, proposed, old_holds, new_holds):
    return {uid for uid, entry in proposed.items() if uid not in new_holds and (
        entry != active.get(uid) or uid in old_holds)}


def catalog_posters(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        records = {}
        for row in conn.execute('SELECT id,title,supplier,starts,poster,detail FROM projects'):
            detail = json.loads(row['detail'])
            admission = detail.get('posterAdmission') or {}
            records[row['id']] = {'id': row['id'], 'title': row['title'], 'supplier': row['supplier'],
                                  'startDate': row['starts'], 'posterPath': row['poster'],
                                  'status': admission.get('status'), 'sha256': detail.get('posterSha256'),
                                  'acceptedSha256': admission.get('acceptedSha256'),
                                  'ownerAccepted': admission.get('ownerAccepted'),
                                  'admittedToGallery': admission.get('admittedToGallery')}
        return records


def poster_bindings(records):
    return unique([dict(binding, id=binding['entry']['id']) for binding in records])


def check_catalog_coverage(catalog, entries, bindings, holds):
    missing = {uid for uid, row in catalog.items() if row['posterPath']} - entries.keys() - holds.keys()
    if missing:
        raise Blocked(f'候选画廊库存在绕过合格索引的可访问海报：{min(missing)}')
    if bindings.keys() != entries.keys():
        raise Blocked('候选索引与成品绑定清单覆盖不一致')
    for uid, entry in entries.items():
        if uid in holds:
            continue
        row = catalog.get(uid, {})
        binding = bindings[uid]
        catalog_date = row.get('startDate')
        if catalog_date == '':
            catalog_date = None  # The catalog stores an undated offering as empty text; the index uses JSON null.
        if (binding['entry'] != entry or row.get('status') != 'accepted'
                or row.get('ownerAccepted') is False or row.get('admittedToGallery') is False
                or row.get('acceptedSha256') != entry['sha256']
                or catalog_date != entry['startDate']
                or any(row.get(field) != entry[field] for field in ('title', 'supplier', 'sha256'))
                or not row.get('posterPath') or row['posterPath'] != binding['posterPath']):
            raise Blocked(f'候选画廊库的班期或成品准入绑定不一致：{uid}')


def verify_release(pointer_path, receipt_list, root=GALLERY):
    active_pointer, active_paths, active_raw, active_index, _ = local_release(root)
    pointer_path = gallery_path(root, pointer_path.resolve())
    snapshots = {}

    def read(path):
        raw = path.read_bytes()
        if snapshots.setdefault(path, raw) != raw:
            raise Blocked('验收期间版本文件发生变化')
        return json.loads(raw)

    pointer = read(pointer_path)
    index_path = gallery_path(root, pointer['qualifiedPosterIndex'])
    candidate = read(index_path)
    if (candidate.get('coverageComplete') is not True or not candidate.get('releaseId')
            or candidate['releaseId'] == active_index['releaseId']):
        raise Blocked('必须使用完整的候选海报索引')
    previous_bindings = poster_bindings(read(gallery_path(root, active_paths['posterBindings'])))
    by_id = poster_bindings(read(gallery_path(root, pointer['posterBindings'])))
    old_hold_path = gallery_path(root, active_paths['posterQualityHolds'])
    old_holds = read(old_hold_path)['holds']
    verify_poster_files(active_paths, active_pointer, {
        'qualifiedPosterIndex': digest(active_raw), 'posterQualityHolds': digest(snapshots[old_hold_path]),
    })
    new_holds = read(gallery_path(root, pointer['posterQualityHolds']))['holds']
    receipts = read(receipt_list)
    catalog_path = gallery_path(root, pointer['catalog'])
    active_catalog_path = gallery_path(root, active_paths['catalog'])
    catalog_hashes = {path: file_digest(path) for path in (catalog_path, active_catalog_path)}
    if catalog_hashes[active_catalog_path] != database_hashes(active_paths, active_pointer).get('catalog'):
        raise Blocked('基线画廊查询库与正式指针的指纹不一致')
    before, after = catalog_posters(active_catalog_path), catalog_posters(catalog_path)
    proposed = unique(candidate['entries'])
    check_catalog_coverage(after, proposed, by_id, new_holds)
    changes = changed_images(unique(active_index['entries']), proposed, old_holds, new_holds)
    fields = ('posterPath', 'sourcePath', 'sourceSha256')
    changes.update(uid for uid in proposed.keys() - new_holds.keys() if before.get(uid) != after.get(uid)
                   or any(previous_bindings.get(uid, {}).get(field) != by_id.get(uid, {}).get(field) for field in fields))
    if changes != receipts.keys():
        raise Blocked('目视回执与新增、替换或解除质量隔离的海报集合不一致')
    results = []
    for uid in sorted(changes):
        binding, entry = by_id[uid], proposed[uid]
        source = Path(binding['sourcePath']) if binding.get('sourcePath') else None
        finish = Path(binding['posterPath'])
        visual_path = (receipt_list.parent / receipts[uid]).resolve()
        result = verify_files(visual_path, source, finish)
        if (binding.get('sourceSha256') != (file_digest(source) if source else None)
                or any(result[a] != entry[b] for a, b in (
                        ('id', 'id'), ('title', 'title'), ('starts', 'startDate'), ('sha256', 'sha256')))):
            raise Blocked(f'候选题名、班期、原图或成品绑定与逐图验收不一致：{uid}')
        snapshots[visual_path] = visual_path.read_bytes()
        if digest(snapshots[visual_path]) != result['visualReceiptSha256']:
            raise Blocked(f'复核期间目视回执发生变化：{uid}')
        results.append(result)
    checked_paths = {}
    for uid in proposed.keys() - new_holds.keys():
        path = Path(by_id[uid]['posterPath'])
        if path not in checked_paths:
            checked_paths[path] = file_digest(path)
        if checked_paths[path] != proposed[uid]['sha256']:
            raise Blocked(f'成品文件与合格索引指纹不一致：{uid}')
    current = local_release(root)
    if (current[0] != active_pointer or current[2] != active_raw
            or any(file_digest(path) != expected for path, expected in catalog_hashes.items())
            or any(path.read_bytes() != content for path, content in snapshots.items())
            or catalog_posters(active_catalog_path) != before or catalog_posters(catalog_path) != after):
        raise Blocked('验收期间版本、证据或海报发生变化，请重新核验')
    return {'candidateReleaseId': candidate['releaseId'], 'activeReleaseId': active_index['releaseId'],
            'activePointerSha256': digest(active_pointer),
            'candidatePointerSha256': digest(snapshots[pointer_path]),
            'candidateIndexSha256': digest(snapshots[index_path]),
            'candidateCatalogSha256': catalog_hashes[catalog_path],
            'checkedImages': len(results), 'records': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('scan').add_argument('image', type=Path)
    finish_gate = commands.add_parser('verify')
    finish_gate.add_argument('--source', type=Path)
    for name in ('finish', 'receipt'):
        finish_gate.add_argument('--' + name, type=Path, required=True)
    release_gate = commands.add_parser('verify-release')
    release_gate.add_argument('--candidate-pointer', required=True, type=Path)
    release_gate.add_argument('--visual-receipts', required=True, type=Path)
    opts = parser.parse_args()
    try:
        if opts.action == 'scan':
            result = scan(opts.image)
            print(json.dumps(result, ensure_ascii=False))
            return 2 if result['errors'] or result['qrDecoded'] or result['qrGeometry'] or result['ocrFindings'] else 0
        result = (verify_release(opts.candidate_pointer, opts.visual_receipts)
                  if opts.action == 'verify-release' else verify_files(opts.receipt, opts.source, opts.finish))
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(f'待核或返修：{error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
