import csv
import errno
import io
import json
import runpy
import signal
from pathlib import Path
import sqlite3
from subprocess import CompletedProcess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import URLError
from zoneinfo import ZoneInfo

import gallery_poster as gallery
import poster_quality_check as quality
import reconcile_poster_cohorts as cohorts


class Download(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        data = self.root / 'data'
        data.mkdir()
        self.original = b'fixture-bytes'
        self.sha = gallery.digest(self.original)
        self.key = '测试:one'
        self.date = '2027-01-30'
        self.title = '同名项目'
        self.target = self.root / 'final.png'
        self.entry = dict(id=self.key, title=self.title, supplier='测试', startDate=self.date, sha256=self.sha,
                          originalPath='/api/poster?id=%E6%B5%8B%E8%AF%95%3Aone',
                          contentType='image/png', width=1080, height=1440)
        self.detail = dict(id=self.key, title=self.title, supplier='测试', starts=self.date,
                           canExportPoster=True, canFetchPoster=True, posterSha256=self.sha,
                           posterAdmission=dict(status='accepted', acceptedSha256=self.sha))
        self.row = dict(id=self.key, title=self.title, supplier='测试', starts=self.date, sha256=self.sha, result='served')
        self.index = data / 'index.json'
        self.batch = data / '正式-date-sweep.json'
        self.pointer = data / 'active-gallery.json'
        self.holds = data / 'holds.json'
        self.holds.write_text('{"holds":{}}')
        self.pointer.write_text(json.dumps({'qualifiedPosterIndex': 'data/index.json',
                                            'posterQualityHolds': 'data/holds.json'}))
        self.running_holds_sha = gallery.file_digest(self.holds)
        self.index_payload = dict(releaseId='version-1', candidate=False, coverageComplete=True, baseUrl=gallery.BASE,
                                  entries=[self.entry])
        self.write_release()

    def write_release(self, version='version-1'):
        self.index_payload['releaseId'] = version
        self.raw = json.dumps(self.index_payload).encode()
        self.index.write_bytes(self.raw)
        self.index.with_suffix('.sha256').write_text(gallery.digest(self.raw))
        self.batch.write_text(json.dumps(dict(release=version, indexSha256=gallery.digest(self.raw),
                                             cutoff='2026-12-01', records=[self.row])))

    def request(self, path):
        if path == '/api/qualified-posters':
            return self.raw, 'application/json'
        if path == '/api/facets':
            return json.dumps(dict(posterCounts=dict(formal=1))).encode(), 'application/json'
        data = (dict(releaseId=self.index_payload['releaseId'], pointerSha256=gallery.file_digest(self.pointer),
                     dateHoldsSha256=gallery.DATE_HASH,
                     indexSha256=gallery.digest(self.raw), holdsSha256=self.running_holds_sha)
                if path == '/api/release-status' else self.detail)
        return json.dumps(data).encode(), 'application/json'

    def invoke(self, body=None, interrupt=False):
        class ImageResponse(io.BytesIO):
            headers = type('Headers', (), {'get_content_type': lambda self: 'image/png'})()

            def read(self, size=-1):
                if interrupt and self.tell() > 0:
                    raise InterruptedError('connection stopped after writing bytes')
                return super().read(size)

        with patch.object(gallery, 'get', side_effect=self.request), patch.object(gallery, 'build_opener') as opener:
            opener.return_value.open.return_value = ImageResponse(self.original if body is None else body)
            return gallery.fetch(self.key, self.date, self.target, self.root)

    def test_pause_rejects_old_receipt_and_download(self):
        receipt = self.invoke()
        with patch.dict(gallery.DATE_HOLDS, {self.key: {}}):
            with self.assertRaisesRegex(gallery.Blocked, '日期差异'):
                self.invoke()
            with self.assertRaisesRegex(gallery.Blocked, '日期差异'):
                gallery.record_use(receipt, self.root / 'unused.json', self.root)

    def test_missing_formal_permission_rejects_fetch(self):
        self.detail.pop('canFetchPoster')
        with self.assertRaisesRegex(gallery.Blocked, '许可'):
            self.invoke()
        self.assertFalse(self.target.exists())

    def test_offline_is_not_started(self):
        refusal = URLError(ConnectionRefusedError(errno.ECONNREFUSED, 'offline'))
        with patch.object(gallery, 'get', side_effect=refusal):
            result = gallery.preflight(self.root)
        self.assertEqual(result['status'], '未启动')
        self.assertIsNone(result['releaseId'])
        self.assertFalse(result['available'])

    def test_stale_running_version(self):
        with patch.object(gallery, 'get', return_value=(b'old', 'application/json')):
            self.assertFalse(gallery.preflight(self.root)['available'])
            with self.assertRaisesRegex(gallery.Blocked, '版本切换'):
                gallery.fetch(self.key, self.date, self.target, self.root)

    def test_version_changes_during_fetch(self):
        requests = [self.request('/api/qualified-posters'), self.request('/api/release-status'),
                    self.request('/api/detail'), (b'changed', 'application/json'), self.request('/api/release-status')]
        with (patch.object(gallery, 'get', side_effect=requests),
              patch.object(gallery, 'build_opener') as opener):
            response = io.BytesIO(self.original)
            response.headers = type('Headers', (), {'get_content_type': lambda self: 'image/png'})()
            opener.return_value.open.return_value = response
            with self.assertRaisesRegex(gallery.Blocked, '版本切换'):
                gallery.fetch(self.key, self.date, self.target, self.root)
        self.assertFalse(self.target.exists())

    def test_detail_allows_but_image_fingerprint_differs(self):
        with self.assertRaisesRegex(gallery.Blocked, '下载字节'):
            self.invoke(b'wrong bytes')
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.glob('.gallery-*')))

    def test_interruption_and_retry(self):
        with self.assertRaises(InterruptedError):
            self.invoke(interrupt=True)
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.glob('.gallery-*')))
        receipt = self.invoke()
        self.assertTrue(receipt['states']['formalExportVerified'])
        self.assertFalse(receipt['states']['usedInNoteVersion'])
        self.assertEqual(self.target.read_bytes(), self.original)
        with self.assertRaises(FileExistsError):
            self.invoke()
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_held_even_if_detail_allows(self):
        self.row['result'] = 'held'
        self.write_release()
        with self.assertRaisesRegex(gallery.Blocked, '隔离'):
            self.invoke()
        self.assertFalse(self.target.exists())

    def test_wrong_cohort_for_same_title(self):
        self.detail['starts'] = '2027-05-15'
        with self.assertRaisesRegex(gallery.Blocked, '详情'):
            self.invoke()

    def test_hold_manifest_changes_while_index_is_same(self):
        self.holds.write_text(json.dumps({'holds': {self.key: {'reason': 'quality_failed'}}}))
        with patch.object(gallery, 'get', side_effect=self.request):
            self.assertFalse(gallery.preflight(self.root)['available'])
        with self.assertRaisesRegex(gallery.Blocked, '版本切换'):
            self.invoke()
        self.running_holds_sha = gallery.file_digest(self.holds)
        with self.assertRaisesRegex(gallery.Blocked, '隔离'):
            self.invoke()
        self.assertFalse(self.target.exists())

    def test_usage_rejects_stale_receipt_and_checks_package(self):
        receipt = self.invoke()
        manifest = self.root / 'posters.json'
        manifest.write_text(json.dumps({'noteId': 'A', 'noteVersion': '2',
                                        'posters': [dict(receipt, file=self.target.name)]}))
        with patch.object(gallery, 'get', side_effect=self.request):
            self.assertTrue(gallery.record_use(receipt, manifest, self.root)['states']['usedInNoteVersion'])
            self.target.write_bytes(b'tampered')
            with self.assertRaisesRegex(gallery.Blocked, '包内成品指纹'):
                gallery.record_use(receipt, manifest, self.root)
        self.write_release('version-2')
        with self.assertRaisesRegex(gallery.Blocked, '现行已验收版本'):
            gallery.record_use(receipt, manifest, self.root)

    def test_candidate_gate_binds_changed_image_to_exact_cohort(self):
        changed = b'changed finished image'
        sha = gallery.digest(changed)
        self.target.write_bytes(changed)
        entry = dict(self.entry, sha256=sha)
        variant = self.root / 'data'
        original_pointer = json.loads(self.pointer.read_bytes())
        (variant / 'active-bindings.json').write_text('[]')
        for name in ('active', 'candidate'):
            with sqlite3.connect(variant / (name + '.sqlite3')) as con:
                con.execute('CREATE TABLE projects (id,title,supplier,starts,poster,detail)')
                if name == 'candidate':
                    detail = {'posterSha256': sha, 'posterAdmission': {'status': 'accepted', 'acceptedSha256': sha}}
                    con.execute('INSERT INTO projects VALUES (?, ?, ?, ?, ?, ?)',
                                (self.key, self.title, '测试', self.date, str(self.target), json.dumps(detail)))
        self.pointer.write_text(json.dumps(dict(
            original_pointer, catalog='data/active.sqlite3', posterBindings='data/active-bindings.json',
            posterFileSha256={'qualifiedPosterIndex': gallery.file_digest(self.index),
                              'posterQualityHolds': gallery.file_digest(self.holds)},
            databaseSha256={'catalog': gallery.file_digest(variant / 'active.sqlite3')},
        )))
        candidate = variant / 'candidate.json'
        candidate_pointer = {'qualifiedPosterIndex': 'data/candidate-index.json',
                             'posterBindings': 'data/candidate-bindings.json',
                             'posterQualityHolds': 'data/holds.json',
                             'catalog': 'data/candidate.sqlite3'}
        candidate.write_text(json.dumps(candidate_pointer))
        (variant / 'candidate-index.json').write_text(json.dumps(
            dict(self.index_payload, entries=[entry], releaseId='version-2', candidate=True)))
        (variant / 'candidate-bindings.json').write_text(json.dumps([
            dict(entry=entry, posterPath=str(self.target), sourcePath=str(self.target), sourceSha256=sha)]))
        manifest = self.root / 'visual-receipts.json'
        manifest.write_text('{}')
        with self.assertRaisesRegex(gallery.Blocked, '海报集合'):
            quality.verify_release(candidate, manifest, self.root)
        manifest.write_text(json.dumps({self.key: 'visual.json'}))
        visual = dict.fromkeys(('wholeImage', 'originalSize', 'prohibitedCleared', 'validContentPreserved', 'readable'), True)
        visual['evidence'] = 'whole image and original size'
        review = dict(id=self.key, title=self.title, starts=self.date, reviewer='test', reviewedAt='today',
                      method='无需遮挡', standard=quality.STANDARD, sourceSha256=sha, finishSha256=sha, visual=visual)
        review_path = self.root / 'visual.json'
        review_path.write_text(json.dumps(review))
        scan = dict(sha256=sha, qrDecoded=False, qrGeometry=False, errors=[], ocrFindings=[])
        with patch.object(quality, 'scan', return_value=scan):
            self.assertEqual(quality.verify_release(candidate, manifest, self.root)['checkedImages'], 1)
            hold_bytes = self.holds.read_bytes()
            self.holds.write_text('{"holds": {}}')
            with self.assertRaisesRegex(gallery.Blocked, '隔离清单与正式指针'):
                quality.verify_release(candidate, manifest, self.root)
            self.holds.write_bytes(hold_bytes)
            review_path.write_text(json.dumps(dict(review, starts='2027-05-15')))
            with self.assertRaisesRegex(gallery.Blocked, '班期'):
                quality.verify_release(candidate, manifest, self.root)
            review_path.write_text(json.dumps(review))
            (variant / 'candidate-index.json').write_text(json.dumps(
                dict(self.index_payload, entries=[], releaseId='version-2', candidate=True)))
            manifest.write_text('{}')
            with self.assertRaisesRegex(gallery.Blocked, '绕过合格索引'):
                quality.verify_release(candidate, manifest, self.root)
            (variant / 'candidate-index.json').write_text(json.dumps(
                dict(self.index_payload, entries=[entry], releaseId='version-2', candidate=True)))
            manifest.write_text(json.dumps({self.key: 'visual.json'}))
            with sqlite3.connect(variant / 'candidate.sqlite3') as con:
                con.execute("UPDATE projects SET poster = 'incorrect.png'")
            with self.assertRaisesRegex(gallery.Blocked, '候选画廊库'):
                quality.verify_release(candidate, manifest, self.root)

    def test_empty_catalog_date_only_matches_undated_index_entry(self):
        entry = dict(title=self.title, supplier='测试', startDate=None, sha256=self.sha)
        row = dict(entry, startDate='', status='accepted', acceptedSha256=self.sha, posterPath=str(self.target))
        bindings = {self.key: dict(entry=entry, posterPath=str(self.target))}
        quality.check_catalog_coverage({self.key: row}, {self.key: entry}, bindings, {})
        entry['startDate'] = self.date
        with self.assertRaisesRegex(gallery.Blocked, '班期或成品准入绑定不一致'):
            quality.check_catalog_coverage({self.key: row}, {self.key: entry}, bindings, {})

    def test_formal_switch_requires_gate_and_uses_exact_candidate(self):
        import runpy

        directory = (Path(__file__).resolve().parents[1] / 'task_runs'
                     / '20261203-gallery-poster-content-completion')
        with patch.object(sys, 'path', [str(directory), *sys.path]):
            publisher = runpy.run_path(str(directory / 'activate_formal_release.py'))
        release = self.root / 'data/version-2'
        release.mkdir()
        index = release / 'qualified-poster-index.json'
        index.write_text(json.dumps(dict(self.index_payload, releaseId='version-2')))
        index.with_suffix('.sha256').write_text(gallery.file_digest(index))
        batch = release / '正式-date-sweep.json'
        batch.write_text(json.dumps({'release': 'version-2', 'indexSha256': gallery.file_digest(index),
                                     'cutoff': '2026-12-01', 'catalogTotal': 1,
                                     'records': [dict(self.row, poster=str(self.target))]}))
        paths = dict(qualifiedPosterIndex=index.name, catalog='catalog.sqlite3', structured='structured.sqlite3',
                     posterQualityHolds='holds.json', posterBindings='bindings.json', verification='verification.json')
        for name in set(paths.values()) - {index.name, 'catalog.sqlite3'}:
            (release / name).write_text('{}')
        (release / 'holds.json').write_text('{"holds":{}}')
        with sqlite3.connect(release / 'catalog.sqlite3') as con:
            con.execute('CREATE TABLE projects(id,title,supplier,starts,poster,detail)')
            con.execute('INSERT INTO projects VALUES(?,?,?,?,?,?)',
                        (self.key, self.title, '测试', self.date, str(self.target),
                         json.dumps({'posterSha256': self.sha})))
        proposed = release / 'release-pointer.json'
        candidate_paths = {k: str((release / name).relative_to(self.root)) for k, name in paths.items()}
        candidate_paths['posterFileSha256'] = {
            key: gallery.file_digest(release / paths[key]) for key in ('qualifiedPosterIndex', 'posterQualityHolds')}
        candidate_paths['databaseSha256'] = {
            key: gallery.file_digest(release / paths[key]) for key in ('catalog', 'structured')}
        updated = json.dumps(candidate_paths).encode()
        proposed.write_bytes(updated)
        original = self.pointer.read_bytes()
        manifest = self.root / 'visual-receipts.json'
        manifest.write_text('{}')
        switch = publisher['switch_after_quality_gate']
        scope = switch.__globals__
        with patch.dict(scope, {'verify_release': unittest.mock.Mock(side_effect=gallery.Blocked('缺逐图回执'))}):
            with self.assertRaisesRegex(gallery.Blocked, '缺逐图回执'):
                switch(release, self.pointer, original, updated, manifest)
            self.assertEqual(self.pointer.read_bytes(), original)
        database_path = release / 'catalog.sqlite3'
        database_bytes = database_path.read_bytes()
        with sqlite3.connect(database_path) as con:
            con.execute("UPDATE projects SET starts='2027-07-01'")
        with self.assertRaisesRegex(gallery.Blocked, '查询库和详情库必须绑定'):
            switch(release, self.pointer, original, updated, manifest)
        self.assertEqual(self.pointer.read_bytes(), original)
        database_path.write_bytes(database_bytes)
        gate = {'activePointerSha256': gallery.digest(original), 'candidatePointerSha256': gallery.digest(updated),
                'candidateIndexSha256': gallery.file_digest(index), 'checkedImages': 1}

        def drifting_gate(*args):
            batch.write_text('{}')
            return gate

        expected_batch = batch.read_text()
        batch.write_text(json.dumps({**json.loads(expected_batch), 'records': []}))
        with self.assertRaisesRegex(gallery.Blocked, '开课范围回执缺条目'):
            switch(release, self.pointer, original, updated, manifest)
        self.assertEqual(self.pointer.read_bytes(), original)
        batch.write_text(expected_batch)
        with patch.dict(scope, {'verify_release': drifting_gate}):
            with self.assertRaisesRegex(gallery.Blocked, '变化'):
                switch(release, self.pointer, original, updated, manifest)
            self.assertEqual(self.pointer.read_bytes(), original)
        batch.write_text(expected_batch)
        original_replace = scope['replace_pointer']

        def interrupt_after_replace(pointer, content):
            original_replace(pointer, content)
            if content == updated:
                raise KeyboardInterrupt()

        with patch.dict(scope, {'verify_release': unittest.mock.Mock(return_value=gate),
                                'replace_pointer': interrupt_after_replace}):
            with self.assertRaises(KeyboardInterrupt):
                switch(release, self.pointer, original, updated, manifest)
        self.assertEqual(self.pointer.read_bytes(), original)

        def terminate_after_replace(pointer, content):
            original_replace(pointer, content)
            if content == updated:
                publisher['interrupt_publication'](signal.SIGTERM, None)

        with patch.dict(scope, {'verify_release': unittest.mock.Mock(return_value=gate),
                                'replace_pointer': terminate_after_replace}):
            with self.assertRaisesRegex(InterruptedError, 'SIGTERM'):
                switch(release, self.pointer, original, updated, manifest)
        self.assertEqual(self.pointer.read_bytes(), original)
        with patch.dict(scope, {'verify_release': unittest.mock.Mock(return_value=gate)}):
            self.assertEqual(switch(release, self.pointer, original, updated, manifest), gate)
        self.assertEqual(self.pointer.read_bytes(), updated)


class Cohorts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = (Path(__file__).resolve().parents[1] / 'task_runs'
                     / '20261203-gallery-poster-content-completion')
        with patch.object(sys, 'path', [str(directory), *sys.path]):
            cls.publisher = runpy.run_path(str(directory / 'activate_formal_release.py'))

    def test_start_signal_keeps_child_handle_available_for_rollback(self):
        defer = self.publisher['defer_service_start_interrupts']
        child = object()
        for signum in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signum=signum):
                previous = signal.getsignal(signum)
                service = None

                def start_then_interrupt():
                    signal.raise_signal(signum)
                    return child

                with self.assertRaisesRegex(InterruptedError, signum.name):
                    with defer():
                        service = start_then_interrupt()
                self.assertIs(service, child)
                self.assertIs(signal.getsignal(signum), previous)

    def test_interrupted_candidate_start_restores_pointer_and_listener(self):
        self._interrupt_release('start')

    def test_interrupted_receipt_restores_pointer_and_invalidates_receipt(self):
        self._interrupt_release('receipt')

    def test_managed_gallery_rolls_back_through_supervisor(self):
        self._interrupt_release('managed')

    def test_keepalive_restarts_between_pointer_and_pid_check(self):
        self._interrupt_release('keepalive')

    def _interrupt_release(self, phase):
        activate = self.publisher['activate']
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / 'data'
            release = data / 'candidate'
            release.mkdir(parents=True)
            original = b'{"qualifiedPosterIndex":"data/old.json"}'
            updated = b'{"qualifiedPosterIndex":"data/candidate/index.json"}'
            pointer = data / 'active-gallery.json'
            pointer.write_bytes(original)
            (data / 'old.json').write_bytes(b'original index')
            (release / 'previous-active-gallery.json').write_bytes(original)
            (release / 'release-pointer.json').write_bytes(updated)
            (release / 'http-verification.json').write_text('{}')
            pid = 90
            child = unittest.mock.Mock(pid=91)
            child.poll.return_value = None
            restored = SimpleNamespace(pid=92)

            def stop(pid_to_stop, _signum=None):
                nonlocal pid
                self.assertEqual(pid_to_stop, pid)
                pid = None

            child.terminate.side_effect = lambda: stop(child.pid)

            def start(log_path):
                nonlocal pid
                self.assertIsNone(pid)
                if log_path.parent == release:
                    pid = child.pid
                    if phase == 'start':
                        signal.raise_signal(signal.SIGTERM)
                    return child
                self.assertEqual(pointer.read_bytes(), original)
                pid = restored.pid
                return restored

            def switch(_release, path, _old, new, *_checks):
                nonlocal pid
                path.write_bytes(new)
                if phase == 'keepalive':
                    pid = child.pid

            def managed_restart():
                nonlocal pid
                if pointer.read_bytes() == updated:
                    pid = child.pid
                else:
                    self.assertEqual(pointer.read_bytes(), original)
                    pid = restored.pid

            (release / 'qualified-poster-index.json').write_bytes(b'original index')
            def replace(path, content):
                path.write_bytes(content)
                if phase in ('receipt','managed') and path != pointer:
                    self.assertEqual(json.loads(content)['zipCount'], 0)
                    signal.raise_signal(signal.SIGTERM)

            args = SimpleNamespace(cohort_update=True, check_only=False, old_pid=90, visual_receipts=None)
            with patch.dict(activate.__globals__, {
                'GALLERY': data, 'get': lambda *_: b'original index', 'listening_pid': lambda: pid,
                'subprocess': SimpleNamespace(check_output=lambda *_a, **_k: 'python server.py'),
                'os': SimpleNamespace(kill=stop, fsync=lambda _fd: None),
                'switch_after_quality_gate': switch, 'start': start,
                'managed_pid': lambda: pid if phase in ('managed','keepalive') else None, 'restart_managed': managed_restart,
                'replace_pointer': replace, 'formal_cohort_readback': lambda *_: [{'result': 'held'}],
                'verify_cohort_scope': lambda *_: [{'result': 'held'}], 'snapshot_cohort_evidence': lambda *_: {},
                'wait_until': lambda ready: self.assertTrue(ready()),
            }):
                if phase == 'keepalive':
                    with self.assertRaisesRegex(gallery.Blocked, '进程发生变化'):
                        activate(args, release, pointer)
                else:
                    with self.assertRaisesRegex(InterruptedError, 'SIGTERM'):
                        activate(args, release, pointer)
            self.assertFalse(list(release.glob("正式端口*回读.json")))
            if phase in ('managed','keepalive'):
                child.terminate.assert_not_called()
            else:
                child.terminate.assert_called_once()
            self.assertEqual(pointer.read_bytes(), original)
            self.assertEqual(pid, restored.pid)

    def test_gate_cannot_substitute_a_different_visual_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'manifest.json'
            path.write_text('{"one":"a.json"}')
            snapshot = {path: gallery.file_digest(path), path.parent / 'a.json': 'a'}
            gate = {'records': [{'id': 'one', 'visualReceiptSha256': 'b'}]}
            with self.assertRaises(gallery.Blocked):
                self.publisher['verify_gate_manifest'](gate, path, snapshot)

    def test_local_snapshot_rejects_redirected_receipt(self):
        verify = self.publisher['verify_snapshot']
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            receipt = root / 'receipt.json'
            receipt.write_bytes(b'accepted')
            hashes = {receipt: gallery.file_digest(receipt)}
            target = root / 'another.json'
            receipt.rename(target)
            receipt.symlink_to(target)
            with self.assertRaises(gallery.Blocked):
                verify(hashes)

    def test_local_snapshot_blocks_changed_files_before_switch(self):
        switch = self.publisher['switch_after_quality_gate']
        with tempfile.TemporaryDirectory() as temp:
            pointer = Path(temp) / 'active.json'
            pointer.write_bytes(b'old')
            evidence = Path(temp).resolve() / 'receipt.json'
            evidence.write_bytes(b'checked')
            hashes = {evidence: gallery.file_digest(evidence)}
            with patch.dict(switch.__globals__, {'check_release_quality': lambda *_: {}}):
                evidence.write_bytes(b'changed')
                with self.assertRaises(gallery.Blocked):
                    switch(None, pointer, b'old', b'new', None, hashes)
                self.assertEqual(pointer.read_bytes(), b'old')
                evidence.write_bytes(b'checked')
                switch(None, pointer, b'old', b'new', None, hashes)
                self.assertEqual(pointer.read_bytes(), b'new')

    def test_publish_binds_official_sources_to_id_cohort_date_and_endpoints(self):
        verify = self.publisher['verify_supplier_cohort']
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence = root / 'evidence'
            evidence.mkdir()
            listed = evidence / 'listed.jsonl'
            details = evidence / 'detail.jsonl'
            list_url = 'https://gec-api.gecacademy.cn/souapi/soutools/v2/course/query/common'
            detail_url = 'https://gec-api.gecacademy.cn/souapi/course/query/share'

            def capture(list_url, detail_url, list_row, detail_row):
                listed.write_text(json.dumps(dict(url=list_url, state='ok', http=200, rows=[list_row])))
                details.write_text(json.dumps(dict(url=detail_url, state='exact_id', http=200, data=detail_row)))

            start = '2027-01-15'
            row = dict(id='集思未来:one', supplier='集思未来', cohort=start, starts=start,
                       listSource='evidence/listed.jsonl:1#1', detailSource='evidence/detail.jsonl:1')
            listed_row = dict(id='one', schoolBegins_utc='2027-01-14T16:00:00Z')
            detail_row = dict(id='one', schoolBegins='2027-01-15 00:00:00+08:00')
            capture(list_url, detail_url, listed_row, detail_row)
            verify(root, row, {})
            alias = evidence / 'alias.jsonl'
            alias.symlink_to(listed)
            with self.assertRaises(gallery.Blocked):
                verify(root, dict(row, listSource='evidence/alias.jsonl:1#1'), {})
            for invalid in (dict(row, id='集思未来:other'), dict(row, starts='2027-01-14', cohort='2027-01-14'),
                            dict(row, listSource='evidence/listed.jsonl:1'),
                            dict(row, detailSource='evidence/detail.jsonl:2'),
                            dict(row, listSource='evidence/../listed.jsonl:1#1')):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(gallery.Blocked, '公开清单和详情'):
                    verify(root, invalid, {})
            capture(list_url, detail_url + '/unrelated', listed_row, detail_row)
            with self.assertRaises(gallery.Blocked):
                verify(root, row, {})

            base = 'https://edu4-crm-api.neoschool.com/sdm/mtc/pubController'
            package = dict(courseExtendId='one', productPackageId='package-a', lectureCourseBeginTime=start)
            row.update(id='HIREP:one', supplier='HIREP', cohort='package-a')
            capture(base + '/aisCisPage', base + '/get', package, package)
            verify(root, row, {})
            capture(base + '/aisCisPage', base + '/get', package, dict(package, productPackageId='package-b'))
            with self.assertRaises(gallery.Blocked):
                verify(root, row, {})

    def test_campaign_keeps_courses_without_poster_in_scope(self):
        validate = self.publisher['validate_campaign']
        uid, start, cutoff = 'HIREP:blank', '2027-01-15', '2026-12-01'
        catalog = {uid: dict(title='待补图', supplier='HIREP', startDate=start, posterPath='', sha256=None)}
        batch = dict(release='new', indexSha256='sha', cutoff=cutoff, catalogTotal=1, records=[])
        with self.assertRaisesRegex(gallery.Blocked, '缺条目'):
            validate(batch, cutoff, 'new', 'sha', catalog, {}, {})
        batch['records'].append(dict(id=uid, title='待补图', supplier='HIREP', starts=start, poster='',
                                     sha256=None, result='missing'))
        self.assertEqual(set(validate(batch, cutoff, 'new', 'sha', catalog, {}, {})), {uid})

    def test_boundary_same_title_missing_conflict_rolling_and_stages(self):
        info = [
            ('boundary', '2027-04-10', '20261201', '2027-04-10', 'fixed', '排除'),
            ('first', '2027-01-30', '2027-01-30', '', 'fixed', '已覆盖'),
            ('second', '2027-05-15', '2027-05-15', '', 'fixed', '已覆盖'),
            ('missing', '2027-02-12', '2027-02-12', '', 'fixed', '缺采'),
            ('held', '2027-02-13', '2027-02-13', '', 'fixed', '隔离'),
            ('review', '2027-05-10', '2027-03-10', '', 'fixed', '已覆盖'),
            ('unknown', '', '', '', 'unknown', '待核'),
            ('rolling', '', '', '', 'rolling', '待核'),
            ('conflict', '2027-01-11', '2027-06-10', '', 'fixed', '待核'),
        ]
        public, official, catalog, proof, expected = [], [], {}, {}, {}
        holds = {'测试:held': {'reason': 'quality_failed'}}
        for ident, listed, starts, guidance, schedule, outcome in info:
            key = {'supplier': '测试', 'id': '测试:' + ident, 'cohort': 'package-' + ident,
                   'title': '各期同名'}
            uid = key['id']
            public.append(dict(key, listedDate=listed, source='public'))
            official.append(dict(key, lectureStart=starts, guidanceStart=guidance, schedule=schedule,
                                 reviewDate=listed if ident == 'review' else '', source='official'))
            if ident in ('first', 'second', 'review', 'unknown'):
                catalog[uid] = dict(key, starts=starts)
                proof[uid] = dict(key, starts=starts, result='served')
            expected[uid] = outcome
        result = list(cohorts.reconciled(public, official, catalog, holds, proof, '2026-12-01'))
        self.assertEqual({row['id']: row['outcome'] for row in result}, expected)

    def test_same_id_and_date_cannot_bind_two_packages(self):
        uid, starts = '测试:same', '2027-02-15'
        base = dict(id=uid, supplier='测试', title='同题同日', source='supplier')
        public = [dict(base, cohort=cohort, listedDate=starts) for cohort in ('A', 'B')]
        official = [dict(row, lectureStart=starts, schedule='fixed') for row in public]
        card = dict(base, starts=starts)
        result = list(cohorts.reconciled(public, official, {uid: card}, {},
                                         {uid: dict(card, result='served')}, '2026-12-01'))
        self.assertEqual([(row['cohort'], row['outcome']) for row in result], [('A', '待核'), ('B', '待核')])

    def test_historical_adapter_marks_same_day_multiple_packages_pending(self):
        uid, starts = 'HIREP:one', '2027-02-15'
        guidance = ('2027-03-01', '2027-03-08')
        schedule = [dict(productPackageId=pkg, lectureCourseBeginTime=starts, researchCourseBeginTime=day)
                    for pkg, day in zip(('A', 'B'), guidance)]
        row = {'供应商': 'HIREP', '稳定ID': uid, '官方列表日期': '', '官方排期字段': json.dumps(schedule),
               '正式班型ID': '', '采集原图路径': '', '采集原图SHA256': '', '公开列表来源': 'list',
               '官方列表题名': '同题', '官方详情来源': 'detail'}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'archived.csv'
            for listed in (starts, guidance[0]):
                with self.subTest(listed=listed):
                    with path.open('w', newline='') as file:
                        writer = csv.DictWriter(file, row.keys())
                        writer.writeheader()
                        writer.writerow(dict(row, 官方列表日期=listed))
                    public, detail = cohorts.historical(path, ZoneInfo('Asia/Singapore'))
                    card = {'id': uid, 'supplier': 'HIREP', 'title': '同题', 'starts': starts}
                    result, = cohorts.reconciled(public, detail, {uid: card}, {},
                                                  {uid: dict(card, result='served')}, '2026-12-01')
                    self.assertEqual(result['outcome'], '待核')
                    result, = cohorts.reconciled(public, detail, {uid: card}, {}, {}, starts)
                    self.assertEqual(result['outcome'], '排除')
                    self.assertTrue(result['packageAmbiguous'])


class Quality(unittest.TestCase):
    def test_unchanged_bytes_still_require_review_when_cohort_or_basis_changes(self):
        entry = {'id': 'HIREP:one', 'sha256': 'unmodified', 'startDate': '2027-02-15', 'reviewBasis': 'historic'}
        active = {entry['id']: entry}
        for changed in (dict(entry, startDate='2027-03-15'), dict(entry, reviewBasis=quality.STANDARD)):
            with self.subTest(changed=changed):
                self.assertEqual(quality.changed_images(active, {entry['id']: changed}, {}, {}), {entry['id']})

    def test_ocr_can_return_zero_on_language_load_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            poster = Path(temp) / 'poster.png'
            poster.write_bytes(b'fake input')
            ocr = CompletedProcess([], 0, b'English text', b'Failed loading language chi_sim')
            qr = CompletedProcess([], 4, b'', b'')
            with (patch.object(quality, 'run', side_effect=[ocr, qr]),
                  patch.object(quality, 'qr_geometry', return_value=False)):
                self.assertEqual(quality.scan(poster)['errors'], ['OCR 出错或无有效文字'])
            good_ocr = CompletedProcess([], 0, b'English text', b'')
            bad_qr = CompletedProcess([], 4, b'', b'image reader failed')
            with (patch.object(quality, 'run', side_effect=[good_ocr, bad_qr]),
                  patch.object(quality, 'qr_geometry', return_value=False)):
                self.assertEqual(quality.scan(poster)['errors'], ['二维码解码器报告异常'])

    def test_gate_requires_unique_visual_and_clean_scan_for_actual_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            poster = Path(temp) / 'poster.png'
            poster.write_bytes(b'object')
            sha = gallery.file_digest(poster)
            data = dict(sha256=sha, qrDecoded=False, qrGeometry=False, errors=[], ocrFindings=[])
            visual = {key: True for key in ('wholeImage', 'originalSize', 'prohibitedCleared',
                                            'validContentPreserved', 'readable')}
            receipt = dict(id='测试:one', title='标题', starts='2027-04-01', reviewer='test', reviewedAt='today',
                           visual=dict(visual, evidence='原尺寸右下角及全图'),
                           standard=quality.STANDARD, method='无需遮挡', receiptSha256='receipt',
                           sourceSha256=sha, finishSha256=sha)
            self.assertTrue(quality.verify(receipt, poster, poster, data)['states']['imagePassed'])
            for change in ({'errors': ['OCR 空白']}, {'qrGeometry': True}, {'qrDecoded': None},
                           {'ocrFindings': [{'id': 'ocr-1', 'match': 'Nature', 'level': 'review'}]}):
                with self.subTest(change=change), self.assertRaises(gallery.Blocked):
                    quality.verify(receipt, poster, poster, dict(data, **change))
            for field in visual:
                with self.subTest(field=field), self.assertRaises(gallery.Blocked):
                    quality.verify(dict(receipt, visual=dict(receipt['visual'], **{field: False})), poster, poster, data)
            with self.assertRaises(gallery.Blocked):
                quality.verify(dict(receipt, method='重制'), poster, poster, data)
            poster.write_bytes(b'different object')
            with self.assertRaises(gallery.Blocked):
                quality.verify(receipt, poster, poster, data)


class QRGeometryValidationTest(unittest.TestCase):
    def test_accepts_a_valid_perspective_quad(self):
        quad = [(12, 18), (86, 10), (92, 82), (18, 90)]
        self.assertTrue(quality._valid_qr_quad(quad, 100, 100))

    def test_rejects_out_of_bounds_quad(self):
        quad = [(-286, 507), (300, 500), (300, 550), (-286, 550)]
        self.assertFalse(quality._valid_qr_quad(quad, 720, 960))

    def test_rejects_repeated_vertices(self):
        quad = [(10, 10), (90, 10), (90, 90), (90, 90)]
        self.assertFalse(quality._valid_qr_quad(quad, 100, 100))

    def test_rejects_tiny_quad(self):
        quad = [(1, 1), (3, 1), (3, 3), (1, 3)]
        self.assertFalse(quality._valid_qr_quad(quad, 100, 100))

    def test_geometry_only_false_positive_is_not_positive_qr(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            poster = Path(folder) / 'poster.png'
            Image.new('RGB', (32, 32), 'white').save(poster)
            with patch('cv2.QRCodeDetector') as detector_type:
                detector = detector_type.return_value
                detector.detectAndDecode.return_value = ('', [(1, 1), (30, 1), (30, 30), (1, 30)], None)
                detector.detectAndDecodeMulti.return_value = (False, (), None, None)
                self.assertFalse(quality.qr_geometry(poster))

    def test_decoded_qr_is_positive(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            poster = Path(folder) / 'poster.png'
            Image.new('RGB', (32, 32), 'white').save(poster)
            with patch('cv2.QRCodeDetector') as detector_type:
                detector_type.return_value.detectAndDecode.return_value = (
                    'https://example.test', [(1, 1), (30, 1), (30, 30), (1, 30)], None)
                self.assertTrue(quality.qr_geometry(poster))


class OCRWarningClassificationTest(unittest.TestCase):
    def test_nonfatal_leptonica_warning_does_not_block_valid_ocr(self):
        with tempfile.TemporaryDirectory() as temp:
            poster = Path(temp) / 'poster.png'
            poster.write_bytes(b'fake input')
            ocr = CompletedProcess([], 0, b'English text', b'Error in boxClipToRectangle: box outside rectangle')
            qr = CompletedProcess([], 4, b'', b'')
            with (patch.object(quality, 'run', side_effect=[ocr, qr]),
                  patch.object(quality, 'qr_geometry', return_value=False)):
                result = quality.scan(poster)
            self.assertEqual(result['errors'], [])
            self.assertTrue(result['warnings'])
            self.assertIn('boxClipToRectangle', result['warnings'][0])


if __name__ == '__main__':
    unittest.main()
