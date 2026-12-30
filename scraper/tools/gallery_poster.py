"""Fail-closed consumer for the local gallery's current, verified poster batch."""

import argparse
from datetime import date
import errno
import hashlib
import json
import os
from pathlib import Path
import re
from socket import timeout
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

GALLERY = Path(__file__).resolve().parents[1] / 'task_runs/20261021-topic-gallery'
BASE = 'http://127.0.0.1:8766'
SHA256 = re.compile(r'[0-9a-f]{64}')
LEGACY_RELEASE = '9472087eb46bf9b3d98dab2c5e09140932d4601a0d3e5aaeece78e7693b47b05'
LEGACY_POSTER_HASHES = {
    'qualifiedPosterIndex': '2396334e4324765343431671996604ce37b8c5070e164a9120b2b97f21378773',
    'posterQualityHolds': '1d9c1025c35ff40a08d861a79d8fbfe53a35953ba1b50d6a67c8173a7c036333',
}
LEGACY_DATABASE_HASHES = {
    'catalog': '6136dbf7f3fcd446cbfbb6501369f16690d20bc4777120eecde62594759aad08',
    'structured': '5598e146b8dd6b68e685798711b1df0ae671e35e7501d07a0f8e2997f1f97152',
}


class Blocked(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def digest(data):
    return hashlib.sha256(data).hexdigest()


# Keep a pause attached to the stable card until explicit reconciliation. Even
# if a future delivery replaces its image, never re-enable it by accident.
DATE_FILE = Path(__file__).resolve().with_name('gallery_date_holds.json')
DATE_HASH = 'a87577f0a132300642c288bcce1810bdefb60d598866fdc7b8b96b9745960df1'


def read_date_holds():
    raw = DATE_FILE.read_bytes()
    if digest(raw) != DATE_HASH:
        raise Blocked('日期复核清单指纹不符，暂停正式取图')
    return json.loads(raw)['records']


DATE_HOLDS = read_date_holds()


def require_clear_date(uid):
    if uid in DATE_HOLDS:
        raise Blocked('班期存在日期差异，暂停笔记正式取图和用图登记，仅供内部预览和下载')


def database_hashes(paths, pointer):
    return LEGACY_DATABASE_HASHES if digest(pointer) == LEGACY_RELEASE else paths.get('databaseSha256') or {}


def verify_poster_files(paths, pointer, loaded):
    expected = LEGACY_POSTER_HASHES if digest(pointer) == LEGACY_RELEASE else paths.get('posterFileSha256')
    if loaded != expected or loaded.keys() != LEGACY_POSTER_HASHES.keys():
        raise Blocked('海报索引或隔离清单与正式指针的指纹不一致')


def file_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def gallery_path(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to((root / 'data').resolve()):
        raise Blocked('版本文件必须位于画廊 data 目录')
    return path


def unique(rows):
    result = {row['id']: row for row in rows}
    if len(result) != len(rows):
        raise Blocked('索引或批次包含重复的稳定 ID')
    return result


def local_release(root=GALLERY):
    pointer = (root / 'data/active-gallery.json').read_bytes()
    paths = json.loads(pointer)
    index_path = gallery_path(root, paths['qualifiedPosterIndex'])
    raw = index_path.read_bytes()
    index_hash = digest(raw)
    index = json.loads(raw)
    if (index.get('candidate') is not False or index.get('coverageComplete') is not True
            or index.get('baseUrl') != BASE or not index.get('releaseId')
            or index_hash != index_path.with_suffix('.sha256').read_text().split()[0]):
        raise Blocked('本机指针所指索引不是完整的正式版本')
    # Earlier releases used this adjacent filename before the pointer gained an explicit receipt key.
    receipt_path = gallery_path(root, paths['dateSweepReceipt']) if 'dateSweepReceipt' in paths else (
        index_path.parent / '正式-date-sweep.json')
    receipt = json.loads(receipt_path.read_bytes())
    if receipt.get('release') != index['releaseId'] or receipt.get('indexSha256') != index_hash:
        raise Blocked('批次回执与当前索引版本或指纹不一致')
    date.fromisoformat(receipt['cutoff'])
    return pointer, paths, raw, index, receipt


def get(path):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(BASE + path, timeout=20) as response:
        return response.read(), response.headers.get_content_type()


def assert_live(root, pointer, raw):
    live, _ = get('/api/qualified-posters')
    if live != raw:
        raise Blocked('版本切换：运行中的索引与正式版本不一致')
    status, _ = get('/api/release-status')
    running = json.loads(status)
    if running.get('dateHoldsSha256') != DATE_HASH:
        raise Blocked('版本切换：运行中的日期复核清单不一致')
    if file_digest(DATE_FILE) != DATE_HASH:
        raise Blocked('日期复核清单发生变化，请重新预检')
    hold_path = gallery_path(root, json.loads(pointer)['posterQualityHolds'])
    if (running.get('pointerSha256') != digest(pointer) or running.get('indexSha256') != digest(raw)
            or running.get('holdsSha256') != file_digest(hold_path)
            or running.get('releaseId') != json.loads(raw)['releaseId']):
        raise Blocked('版本切换：运行中的指针或索引与正式版本不一致')


def check_current(root, pointer, raw):
    assert_live(root, pointer, raw)
    current = local_release(root)
    if current[0] != pointer or current[2] != raw:
        raise Blocked('版本切换：取图期间正式指针或索引变化')
    return current


def preflight(root=GALLERY):
    try:
        pointer, _, raw, index, receipt = local_release(root)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        # Distinguish an unavailable entry even when its local release cannot be read.
        try:
            get('/api/qualified-posters')
        except URLError as error:
            if getattr(error.reason, 'errno', None) == errno.ECONNREFUSED:
                return {'available': False, 'status': '未启动', 'entry': BASE,
                        'releaseId': None, 'batch': None, 'reason': str(exc)}
        except timeout:
            return {'available': False, 'status': '不可达', 'entry': BASE,
                    'releaseId': None, 'batch': None}
        return {'available': False, 'status': '版本待核', 'entry': BASE,
                'releaseId': None, 'batch': None, 'reason': str(exc)}
    result = {'entry': BASE, 'releaseId': None, 'pointerReleaseId': index['releaseId'],
              'indexSha256': digest(raw), 'batch': {'cutoffExclusive': receipt['cutoff']}}
    try:
        counts = {}
        for row in unique(receipt['records']).values():
            if row['result'] == 'served' and row['starts'] > receipt['cutoff']:
                counts[row['supplier']] = counts.get(row['supplier'], 0) + 1
        result['batch']['recordedBySupplier'] = counts
        unique(index['entries'])
        levels = json.loads(get('/api/facets')[0])['posterCounts']
        check_current(root, pointer, raw)
        result['batch']['datePaused'] = levels.get('date_pending', 0)
        result['batch']['formalAvailable'] = levels.get('formal', 0)
    except HTTPError as error:
        return dict(result, available=False, status='版本待核' if error.code in (404, 409) else '不可达')
    except URLError as error:
        status = '未启动' if getattr(error.reason, 'errno', None) == errno.ECONNREFUSED else '不可达'
        return dict(result, available=False, status=status)
    except timeout:
        return dict(result, available=False, status='不可达')
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        return dict(result, available=False, status='版本待核', reason=str(error))
    return dict(result, available=True, status='可用', releaseId=index['releaseId'])


def fetch(uid, starts, target, root=GALLERY):
    date.fromisoformat(starts)
    pointer, paths, raw, index, receipt = local_release(root)
    assert_live(root, pointer, raw)
    require_clear_date(uid)
    record = unique(receipt['records']).get(uid)
    entry = unique(index['entries']).get(uid)
    if (not record or record['result'] != 'served' or starts <= receipt['cutoff']
            or not entry or held(root, paths, uid)):
        raise Blocked('该记录不在本版可导出的已验收批次（含隔离记录）')
    if record['starts'] != starts or entry['startDate'] != starts:
        raise Blocked('班期不一致')
    detail_raw, _ = get('/api/detail?' + urlencode({'id': uid}))
    detail = json.loads(detail_raw)
    for field in ('id', 'title', 'supplier'):
        if detail[field] != entry[field] or record[field] != entry[field]:
            raise Blocked(f'详情、索引和回执的 {field} 不一致')
    admission = detail.get('posterAdmission') or {}
    sha = entry['sha256']
    if (detail['starts'] != starts or uid.partition(':')[0] != entry['supplier']
            or detail.get('canExportPoster') is not True
            or detail.get('canFetchPoster') is not True
            or admission.get('status') != 'accepted'
            or admission.get('acceptedSha256') != sha or record['sha256'] != sha
            or not SHA256.fullmatch(sha)):
        raise Blocked('详情、成品指纹或导出许可不一致')
    original = urlsplit(entry['originalPath'])
    if (original.scheme or original.netloc or original.fragment or original.path != '/api/poster'
            or parse_qs(original.query, keep_blank_values=True, strict_parsing=True) != {'id': [uid]}):
        raise Blocked('原尺寸海报地址无效')
    target = target.absolute()
    temp = None
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(BASE + entry['originalPath'], timeout=20) as response:
            if response.headers.get_content_type() != entry['contentType']:
                raise Blocked('成品媒体类型不一致')
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.gallery-', suffix='.part',
                                             delete=False) as stream:
                temp = Path(stream.name)
                while chunk := response.read(128 * 1024):
                    stream.write(chunk)
                stream.flush()
                os.fsync(stream.fileno())
        if file_digest(temp) != sha:
            raise Blocked('下载字节与验收指纹不一致')
        current = check_current(root, pointer, raw)
        if current[4] != receipt or held(root, current[1], uid):
            raise Blocked('下载期间批次回执或隔离状态变化')
        os.link(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    original_first = entry.get('reviewBasis') == 'quality_standard_2026_12_03_original_first'
    return {'id': uid, 'title': entry['title'], 'supplier': entry['supplier'], 'starts': starts,
            'releaseId': index['releaseId'], 'indexSha256': digest(raw), 'sha256': sha,
            'originalPath': entry['originalPath'], 'width': detail.get('posterWidth', entry['width']),
            'height': detail.get('posterHeight', entry['height']),
            'imageReviewBasis': entry.get('reviewBasis'),
            'imagePassedCurrentRevision': True if original_first else None,
            'file': str(target), 'states': {'imagePassed': True, 'inGallery': True,
                                          'formalExportVerified': True, 'usedInNoteVersion': False}}


def held(root, paths, uid):
    manifest = gallery_path(root, paths['posterQualityHolds'])
    return uid in json.loads(manifest.read_bytes())['holds']


def record_use(receipt, manifest_path, root=GALLERY):
    pointer, paths, raw, index, batch = local_release(root)
    require_clear_date(receipt['id'])
    entry = unique(index['entries']).get(receipt['id'])
    approved = unique(batch['records']).get(receipt['id'])
    if (not entry or not approved or approved['result'] != 'served' or held(root, paths, receipt['id'])
            or receipt['releaseId'] != index['releaseId'] or receipt['indexSha256'] != digest(raw)
            or receipt['starts'] != entry['startDate'] or receipt['starts'] != approved['starts']
            or receipt['sha256'] != entry['sha256'] or receipt['sha256'] != approved['sha256']):
        raise Blocked('笔记取图回执不属于现行已验收版本')
    detail = json.loads(get('/api/detail?' + urlencode({'id': receipt['id']}))[0])
    if (detail.get('canFetchPoster') is not True or detail.get('id') != receipt['id']
            or detail.get('starts') != receipt['starts'] or detail.get('posterSha256') != receipt['sha256']):
        raise Blocked('当前海报不可正式取图，不能登记笔记用图')
    manifest = json.loads(manifest_path.read_bytes())
    if not manifest.get('noteId') or not manifest.get('noteVersion'):
        raise Blocked('必须给出笔记 ID 和版本')
    expected = ('id', 'starts', 'releaseId', 'sha256')
    matching = [item for item in manifest['posters']
                if all(item.get(field) == receipt[field] for field in expected)]
    if len(matching) != 1 or receipt.get('states', {}).get('formalExportVerified') is not True:
        raise Blocked('笔记配图未唯一匹配已验证的班期、版本和指纹')
    path = (manifest_path.parent / matching[0]['file']).resolve()
    if not path.is_relative_to(manifest_path.parent.resolve()) or file_digest(path) != receipt['sha256']:
        raise Blocked('笔记包内成品指纹与取图回执不一致')
    current = check_current(root, pointer, raw)
    if current[4] != batch or held(root, current[1], receipt['id']):
        raise Blocked('核对期间批次或隔离状态变化')
    return dict(receipt, noteId=manifest['noteId'], noteVersion=manifest['noteVersion'],
                noteFile=matching[0]['file'],
                states=dict(receipt['states'], usedInNoteVersion=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    status = commands.add_parser('preflight')
    status.add_argument('--markdown', action='store_true')
    download = commands.add_parser('fetch')
    download.add_argument('--id', required=True)
    download.add_argument('--start', required=True)
    download.add_argument('--output', required=True, type=Path)
    usage = commands.add_parser('record-use')
    usage.add_argument('--receipt', required=True, type=Path)
    usage.add_argument('--manifest', required=True, type=Path)
    opts = parser.parse_args()
    try:
        if opts.command == 'preflight':
            result = preflight()
            if opts.markdown:
                batch = result['batch'] or {}
                counts = '、'.join(f'{key} {value}' for key, value in batch.get('recordedBySupplier', {}).items())
                print(f"- 入口状态：{result['status']}\n- 实际版本：{result['releaseId'] or '未验证'}")
                print(f"- 指针版本：{result.get('pointerReleaseId') or '未验证'}")
                scope = f"严格晚于 {batch['cutoffExclusive']} 开课" if batch.get('cutoffExclusive') else '未验证'
                print(f"- 适用批次：{scope}")
                print(f"- 本版批次回执记录：{counts or '未验证'}")
                if 'formalAvailable' in batch:
                    print(f"- 日期差异暂停 {batch['datePaused']} 张，当前可正式取图 {batch['formalAvailable']} 张")
            else:
                print(json.dumps(result, ensure_ascii=False))
            return 0 if result['available'] else 2
        result = (fetch(opts.id, opts.start, opts.output) if opts.command == 'fetch'
                  else record_use(json.loads(opts.receipt.read_bytes()), opts.manifest))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(f'未完成：{exc}', file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
