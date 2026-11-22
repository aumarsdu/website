"""W1 离线回归：历史保全、人工建议、契约和正式目录边界。"""

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from poster_index import cli, common, direction, release, zhongke


def item(rid='1', label='心理学', value='心理学'):
    return {'supplier': 'HIREP', 'recordId': rid, 'title': f'{label}专题：研究',
            'direction': value, 'directionBasis': {'source': 'corpus', 'rawLabel': label},
            'subject': '人文社科', 'subjectSource': 'corpus', 'instructors': [],
            'posterPath': '/accepted/poster.png', 'posterSha256': 'accepted-sha'}


class MergeTest(unittest.TestCase):
    def merge(self, old, incoming, overrides=None, allowed=None):
        return release.merge_items('HIREP', old, incoming,
                                   allowed=allowed or {'心理学', '管理与商业分析'},
                                   overrides=overrides or {})

    def test_keep_old_and_append_unique_new(self):
        old = [item(), item('2')]
        incoming = [dict(item(), posterPath='/recomputed.png'), item('3'), item('3')]
        rows, review, report = self.merge(old, incoming)
        self.assertEqual(rows, old + [item('3')])
        self.assertEqual(review, [])
        self.assertEqual((report['added_count'], report['deleted_count'], report['changed_count']), (1, 0, 0))
        self.assertEqual(report['old_accounted_count'], 2)
        self.assertEqual(report['ignored_existing_updates'][0]['fields'], ['posterPath'])

    def test_unmapped_old_cannot_be_reclassified_by_incoming(self):
        old = item(label='未知学科', value='待确认')
        incoming = dict(old, direction='心理学')
        before = copy.deepcopy(old)
        rows, review, report = self.merge([old], [incoming])
        self.assertEqual(rows, [])
        self.assertEqual(review[0]['originalItem'], before)
        self.assertEqual(report['lost_old_count'], 0)
        self.assertEqual(report['deleted_count'], 1)
        self.assertEqual(report['unmapped_labels'], {'未知学科': 1})
        proposal = release.suggestions(review)[0]
        self.assertEqual(proposal['count'], 1)
        self.assertEqual(proposal['status'], 'pending_owner_confirmation')
        self.assertEqual(old, before)

    def test_suggestions_group_unique_records_across_suppliers(self):
        review = [{'reason': 'unmapped_direction', 'label': '食品科学与工程', 'item': item(str(i))}
                  for i in range(2)]
        proposal = release.suggestions(review)[0]
        self.assertEqual(proposal['count'], 2)
        self.assertTrue(proposal['reason'])
        self.assertIsInstance(proposal['confidence'], float)

    def test_unknown_label_never_guessed(self):
        rows, review, _ = self.merge([], [item(label='未知学科', value='待确认')])
        self.assertEqual(rows, [])
        self.assertIsNone(release.suggestions(review)[0]['suggestedDirection'])

    def test_unlabelled_new_rows_keep_valid_title_and_corpus_classification(self):
        cases = [
            ('本项目围绕心理学开展长期研究并通过实证方法探索人类行为及认知机制', '', 'title'),
            ('本项目开展跨领域长期研究并采用系统方法探索有关现象的形成过程及未来发展趋势',
             '本项目关注心理学和认知心理学的实证研究', 'corpus'),
        ]
        for title, corpus, source in cases:
            with self.subTest(source=source):
                tagged = direction.classify(title, corpus=corpus, overrides={})
                self.assertIsNone(tagged['directionBasis']['rawLabel'])
                self.assertEqual(tagged['directionBasis']['source'], source)
                incoming = {**item(), **tagged, 'title': title, 'subjectSource': source}
                rows, review, report = self.merge([], [incoming])
                self.assertEqual(rows, [incoming])
                self.assertEqual(review, [])
                self.assertEqual(report['added_count'], 1)

    def test_unconfirmed_new_label_cannot_be_laundered_by_title(self):
        tagged = direction.classify('未知学科专题：机器学习', overrides={})
        self.assertEqual(tagged['direction'], '待确认')
        # 即便 --incoming-dir 的预生成输入带有合法猜测，也必须独立拦截。
        incoming = item(label='未知学科', value='心理学')
        rows, review, _ = self.merge([], [incoming])
        self.assertEqual(rows, [])
        self.assertEqual(release.suggestions(review)[0]['label'], '未知学科')
        rows, review, _ = self.merge([], [incoming], {'HIREP:1': '心理学'})
        self.assertEqual(rows[0]['direction'], '心理学')
        self.assertEqual(review, [])

    def test_esg_applies_to_old_items_without_touching_assets(self):
        old = item(label='ESG', value='待确认')
        rows, review, report = self.merge([old], [])
        self.assertEqual(rows[0]['direction'], '管理与商业分析')
        self.assertEqual(rows[0]['directionBasis']['source'], 'approved_label_map')
        self.assertEqual(rows[0]['subjectSource'], 'approved_label_map')
        self.assertEqual(rows[0]['posterPath'], old['posterPath'])
        self.assertEqual(report['changed_count'], 1)
        self.assertEqual(review, [])

    def test_confirmed_record_override_has_priority(self):
        rows, _, _ = self.merge([item(label='ESG', value='待确认')], [], {'HIREP:1': '心理学'})
        self.assertEqual(rows[0]['direction'], '心理学')

    def test_valid_esg_old_rows_preserve_all_provenance(self):
        for source in ['label', 'title', 'corpus', 'override']:
            old = item(label='ESG', value='管理与商业分析')
            old['subjectSource'] = source
            old['directionBasis'].update(source=source, keyword='可持续发展')
            rows, review, report = self.merge([old], [], {'HIREP:1': '心理学'})
            self.assertEqual(rows, [old])
            self.assertEqual(review, [])
            self.assertEqual(report['changed_count'], 0)

    def test_invalid_old_direction_can_receive_record_override(self):
        old = item(value='旧非法值')
        rows, review, _ = self.merge([old], [], {'HIREP:1': '心理学'})
        self.assertEqual(rows[0]['directionBasis']['source'], 'override')
        self.assertEqual(review, [])

    def test_career_preserved_for_w2_without_remapping(self):
        old = item(value='职业与实习')
        rows, review, _ = self.merge([old], [])
        self.assertEqual(rows, [])
        self.assertEqual(review[0]['reason'], 'consumer_direction_unsupported')
        self.assertEqual(review[0]['item'], old)
        self.assertEqual(release.suggestions(review), [])
        rows, review, _ = self.merge([old], [], allowed={'职业与实习'})
        self.assertEqual(rows, [old])
        self.assertEqual(review, [])

    def test_conflicting_duplicate_fails(self):
        with self.assertRaises(ValueError):
            self.merge([], [item(), dict(item(), title='冲突')])


class OverridesTest(unittest.TestCase):
    def test_local_product_prefix_does_not_hide_academic_label(self):
        result = direction.classify('探微计划：工业工程专题：大数据运筹工程研究', overrides={})
        self.assertEqual(result['directionBasis']['rawLabel'], '工业工程')
        self.assertEqual(result['directionBasis']['source'], 'label')
        self.assertEqual(result['direction'], '机械航空与机器人')
        for prefix in ['探微计划', '致理计划']:
            for colon in [':', '：']:
                self.assertEqual(direction.raw_label(f'{prefix}{colon}心理学专题：研究'), '心理学')

    def test_read_confirmed_override_from_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'direction_overrides.json'
            path.write_text(json.dumps({'overrides': {'HIREP:1': '心理学'}}))
            with patch.object(direction, 'DIRECTION_OVERRIDES_PATH', path):
                result = direction.classify('ESG专题：研究', override_key='HIREP:1')
            self.assertEqual(result['direction'], '心理学')
            self.assertEqual(result['directionBasis']['source'], 'override')

    def test_esg_approved_and_unknown_label_pending(self):
        result = direction.classify('ESG专题：从股东到我们', overrides={})
        self.assertEqual(result['direction'], '管理与商业分析')
        self.assertEqual(result['directionBasis']['source'], 'approved_label_map')
        self.assertEqual(direction.classify('未知学科专题：研究', overrides={})['direction'], '待确认')

    def test_all_bare_label_keys_are_listed_and_rejected(self):
        overrides = {'ESG': '管理与商业分析', '体育科学': '心理学'}
        with self.assertRaises(ValueError) as caught:
            direction.explicit_direction('HIREP:1', 'ESG', overrides)
        for key in overrides:
            self.assertIn(key, str(caught.exception))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'direction_overrides.json'
            path.write_text(json.dumps({'overrides': overrides}))
            with patch.object(direction, 'DIRECTION_OVERRIDES_PATH', path):
                with self.assertRaisesRegex(ValueError, 'ESG.*体育科学'):
                    direction.load_direction_overrides()

    def test_malformed_or_unconfirmed_override_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'direction_overrides.json'
            for text in ['{', '[]', '{"overrides":{"HIREP:1":"待确认"}}']:
                path.write_text(text)
                with patch.object(direction, 'DIRECTION_OVERRIDES_PATH', path):
                    with self.assertRaises(ValueError):
                        direction.load_direction_overrides()


class BoundaryTest(unittest.TestCase):
    def test_schema_version_written(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(common, 'OUTPUT_DIR', Path(tmp)):
            index, _ = common.write_index_and_report('HIREP', [item()], {})
            doc = json.loads(index.read_text())
            self.assertEqual(doc['schemaVersion'], 1)
            self.assertEqual(doc['supplier'], 'HIREP')
            self.assertEqual(index.stat().st_mode & 0o777, 0o644)

    def test_formal_ancestors_descendants_and_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            formal = Path(tmp) / 'formal'
            formal.mkdir()
            alias = Path(tmp) / 'alias'
            alias.symlink_to(formal, target_is_directory=True)
            for output in [formal, formal / 'nested', formal.parent, alias, alias / 'nested']:
                with self.assertRaises(ValueError):
                    common.candidate_directory(output, formal_dir=formal)

    def test_index_cannot_write_default_formal_directory(self):
        with patch.object(common, 'OUTPUT_DIR', common.FORMAL_DIR):
            with self.assertRaises(ValueError):
                common.write_index_and_report('HIREP', [], {})

    def test_case_variant_formal_and_ancestors_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / 'MiXeD'
            formal = parent / 'PoStErS'
            formal.mkdir(parents=True)
            variant = Path(tmp) / 'mixed' / 'posters'
            if not variant.exists():
                self.skipTest('本文件系统大小写敏感，无真实大小写别名')
            self.assertTrue(os.path.samefile(formal, variant))
            for output in [variant, variant / 'nested', variant.parent]:
                with self.subTest(output=output), self.assertRaises(ValueError):
                    common.candidate_directory(output, formal_dir=formal)

    def test_merge_cli_rejects_formal_before_build(self):
        with patch.object(release, 'node_contract') as node, patch.object(cli.hirep, 'build') as build:
            with self.assertRaises(ValueError):
                cli.main(['merge-release', '--supplier', 'HIREP', '--output-dir', str(common.FORMAL_DIR)])
            node.assert_not_called()
            build.assert_not_called()

    def test_generate_preserves_formal_and_writes_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            formal, incoming, output = [Path(tmp) / n for n in ['formal', 'incoming', 'candidate']]
            formal.mkdir(); incoming.mkdir()
            old = [item(), item('2', label='未知学科', value='待确认')]
            path = formal / 'HIREP.index.json'
            path.write_text(json.dumps({'supplier': 'HIREP', 'items': old}))
            before = (path.read_bytes(), path.stat().st_mtime_ns)
            (incoming / path.name).write_text(json.dumps({'supplier': 'HIREP', 'items': [item('3')]}))
            with patch.object(release, 'node_contract', side_effect=[['心理学'], [{'supplier': 'HIREP', 'items': 2}]]):
                report = release.generate({'HIREP': None}, formal_dir=formal, output_dir=output, incoming_dir=incoming)
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
            self.assertEqual(json.loads((output / path.name).read_text())['items'], [item(), item('3')])
            self.assertEqual(json.loads((output / 'direction_suggestions.json').read_text())[0]['label'], '未知学科')
            self.assertEqual(report['suppliers']['HIREP']['lost_old_count'], 0)
            self.assertEqual(json.loads((output / 'review_items.json').read_text())[0]['originalItem'], old[1])

    def test_validation_failure_writes_no_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            formal = Path(tmp) / 'formal'; formal.mkdir()
            output = Path(tmp) / 'candidate'
            (formal / 'HIREP.index.json').write_text(json.dumps({'supplier': 'HIREP', 'items': [item()]}))
            with patch.object(release, 'node_contract', side_effect=[['心理学'], ValueError('invalid')]), \
                 patch.object(cli.hirep, 'build', return_value=([], {})):
                with self.assertRaises(ValueError):
                    release.generate({'HIREP': cli.hirep}, formal_dir=formal, output_dir=output)
            self.assertFalse(output.exists())


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.formal = Path(self.tmp.name) / 'formal'
        self.output = Path(self.tmp.name) / 'candidate'
        self.formal.mkdir()
        self.modules = {name: unittest.mock.Mock() for name in cli.SUPPLIERS}
        for name, module in self.modules.items():
            valid = dict(item(), supplier=name)
            pending = dict(item('2', label='未知学科', value='待确认'), supplier=name)
            (self.formal / f'{name}.index.json').write_text(json.dumps({'supplier': name, 'items': [valid, pending]}))
            module.build.return_value = ([], {})

    @staticmethod
    def contract(_path, documents=None):
        if documents is None:
            return ['心理学', '管理与商业分析']
        return [{'supplier': doc['supplier'], 'items': len(doc['items'])} for doc in documents]

    def generate(self, modules=None, **kwargs):
        with patch.object(release, 'node_contract', side_effect=self.contract):
            return release.generate(modules or self.modules, formal_dir=self.formal, output_dir=self.output, **kwargs)

    def snapshot(self):
        return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.output.iterdir()}

    def test_all_then_hirep_keeps_other_supplier_files_and_aggregates(self):
        self.generate()
        before = self.snapshot()
        summary = self.generate({'HIREP': self.modules['HIREP']})
        after = self.snapshot()
        for name, contents in before.items():
            if name.startswith(('集思未来.', '中科浩博.')):
                self.assertEqual(after[name], contents)
        self.assertEqual(set(summary['suppliers']), set(cli.SUPPLIERS))
        self.assertEqual(len(summary['contract_validation']), 3)
        review = json.loads((self.output / 'review_items.json').read_text())
        proposal = json.loads((self.output / 'direction_suggestions.json').read_text())[0]
        self.assertEqual(len(review), 3)
        self.assertEqual(proposal['count'], 3)
        self.assertEqual(len(proposal['records']), 3)
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o644 for p in self.output.iterdir()))

    def test_stage_failure_keeps_entire_previous_generation(self):
        self.generate()
        before = self.snapshot()
        write = release._write_json
        calls = []
        def fail_after_first(path, value):
            calls.append(path)
            if len(calls) == 2:
                raise OSError('injected stage failure')
            write(path, value)
        with patch.object(release, '_write_json', side_effect=fail_after_first):
            with self.assertRaisesRegex(OSError, 'injected'):
                self.generate()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list(self.output.parent.glob('.candidate.stage-*')), [])

    def test_exchange_failure_keeps_entire_previous_generation(self):
        self.generate()
        before = self.snapshot()
        with patch.object(release, '_replace_directory', side_effect=OSError('injected exchange failure')):
            with self.assertRaisesRegex(OSError, 'injected'):
                self.generate()
        self.assertEqual(self.snapshot(), before)

    def test_directory_exchange_swaps_entire_batch(self):
        self.generate()
        before_inode = self.output.stat().st_ino
        self.generate({'HIREP': self.modules['HIREP']})
        self.assertNotEqual(self.output.stat().st_ino, before_inode)

    def test_process_lock_prevents_concurrent_writer(self):
        self.generate()
        before = self.snapshot()
        code = """
import sys
from pathlib import Path
from poster_index.release import _candidate_lock
try:
    with _candidate_lock(Path(sys.argv[1])):
        sys.exit(9)
except ValueError as exc:
    print(exc)
"""
        with release._candidate_lock(self.output):
            result = subprocess.run([sys.executable, '-c', code, str(self.output)],
                                    cwd=Path(__file__).resolve().parents[2],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('拒绝并发写入', result.stdout)
            with self.assertRaisesRegex(ValueError, '拒绝并发写入'):
                self.generate()
        self.assertEqual(self.snapshot(), before)
        self.generate()  # lock is released after the batch.

    def test_merge_incomplete_default_refuses_and_opt_in_marks_all_outputs(self):
        missing = '/local/missing-input.jsonl'
        self.modules['中科浩博'].build.return_value = ([], {'input_complete': False, 'missing_inputs': [missing]})
        with self.assertRaisesRegex(common.IncompleteInputError, missing):
            self.generate()
        self.assertFalse(self.output.exists())
        summary = self.generate(allow_incomplete=True)
        self.assertEqual(summary['status'], 'INCOMPLETE')
        self.assertEqual(summary['missing_inputs'], {'中科浩博': [missing]})
        for name in ['merge_report.json', '中科浩博.merge_report.json', '中科浩博.report.json', '中科浩博.index.json']:
            self.assertEqual(json.loads((self.output / name).read_text())['status'], 'INCOMPLETE')
        # A subsequent complete supplier run must retain the other supplier's warning.
        summary = self.generate({'HIREP': self.modules['HIREP']})
        self.assertEqual(summary['status'], 'INCOMPLETE')

    def test_merge_cli_nonzero_stderr_and_allow_incomplete_stdout(self):
        module = self.modules['HIREP']
        module.build.return_value = ([], {'input_complete': False, 'missing_inputs': ['/missing/hirep.jsonl']})
        args = ['merge-release', '--supplier', 'HIREP', '--formal-dir', str(self.formal), '--output-dir', str(self.output)]
        with patch.dict(cli.SUPPLIERS, {'HIREP': module}), patch.object(release, 'node_contract', side_effect=self.contract):
            err, out = io.StringIO(), io.StringIO()
            with redirect_stderr(err), redirect_stdout(out):
                status = cli.main(args)
            self.assertNotEqual(status, 0)
            self.assertIn('/missing/hirep.jsonl', err.getvalue())
            self.assertFalse(self.output.exists())
            with redirect_stdout(out):
                self.assertEqual(cli.main(args + ['--allow-incomplete']), 0)
            self.assertEqual(json.loads(out.getvalue())['status'], 'INCOMPLETE')

    def test_incoming_dir_cannot_erase_incomplete_metadata(self):
        incoming = Path(self.tmp.name) / 'incoming'; incoming.mkdir()
        for carrier in ['index', 'report']:
            source = {'supplier': 'HIREP', 'items': []}
            report = {}
            target = source if carrier == 'index' else report
            target.update(input_complete=False, missing_inputs=['/missing/local.jsonl'])
            (incoming / 'HIREP.index.json').write_text(json.dumps(source))
            (incoming / 'HIREP.report.json').write_text(json.dumps(report))
            with self.assertRaisesRegex(common.IncompleteInputError, '/missing/local.jsonl'):
                self.generate({'HIREP': None}, incoming_dir=incoming)
            summary = self.generate({'HIREP': None}, incoming_dir=incoming, allow_incomplete=True)
            self.assertEqual(summary['status'], 'INCOMPLETE')


class MissingInputTest(unittest.TestCase):
    def test_index_cli_incomplete_default_refuses_before_writing_any_supplier(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'candidate'
            module = unittest.mock.Mock()
            module.build.return_value = ([], {'input_complete': False, 'missing_inputs': ['/missing/zhongfang.jsonl']})
            err, out = io.StringIO(), io.StringIO()
            with patch.dict(cli.SUPPLIERS, {'中科浩博': module}), patch.object(common, 'OUTPUT_DIR'), \
                 redirect_stderr(err), redirect_stdout(out):
                # Other suppliers are complete; none may be written when the last supplier is incomplete.
                with patch.object(cli.jisi, 'build', return_value=([], {})), patch.object(cli.hirep, 'build', return_value=([], {})):
                    code = cli.main(['index', '--supplier', 'all', '--output-dir', str(output)])
            self.assertNotEqual(code, 0)
            self.assertIn('/missing/zhongfang.jsonl', err.getvalue())
            self.assertEqual(out.getvalue(), '')
            self.assertFalse(output.exists())

    def test_index_cli_opt_in_marks_stdout_index_and_report(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(common, 'OUTPUT_DIR'):
            report = {'input_complete': False, 'missing_inputs': ['/missing/zhongfang.jsonl']}
            out = io.StringIO()
            with patch.object(cli.zhongke, 'build', return_value=([], report)), redirect_stdout(out):
                code = cli.main(['index', '--supplier', '中科浩博', '--output-dir', tmp, '--allow-incomplete'])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())['status'], 'INCOMPLETE')
            for suffix in ['index', 'report']:
                doc = json.loads((Path(tmp) / f'中科浩博.{suffix}.json').read_text())
                self.assertFalse(doc['input_complete'])
                self.assertEqual(doc['status'], 'INCOMPLETE')

    def test_missing_historical_zhongfang_input_reported(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(zhongke, 'NEW_PROCESSED', Path(tmp) / 'missing.jsonl'), \
             patch.object(zhongke, '_load_records', return_value=[]), \
             patch.object(zhongke, '_poster_stem_map', return_value={'exact': {}, 'norm': {}}), \
             patch.object(zhongke, '_site_poster_map', return_value={}):
            _, report = zhongke.build()
        self.assertFalse(report['input_complete'])
        self.assertEqual(len(report['missing_inputs']), 1)

    def test_missing_required_source_still_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                zhongke._load_records(Path(tmp) / 'missing.jsonl', ('id',))
