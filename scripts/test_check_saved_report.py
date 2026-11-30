"""Regression cases for AI-authored reports and exported review data."""

import json
import tempfile
import unittest
from pathlib import Path

from check_saved_report import check


class SavedReportTest(unittest.TestCase):
    def check_content(self, threads, body='<p data-review-block="evidence">测量结果</p>',
                      destination='result', raw_review=None, **state):
        review = json.dumps(dict(threads=threads, **state), ensure_ascii=False) if raw_review is None else raw_review
        html = f'''<!doctype html><aside class="sidebar"><nav><a href="#{destination}">结果</a></nav></aside>
          <article class="reading"><section class="sheet" id="experiment">
          <div class="topic" id="result">{body}</div></section></article>
          <script type="application/json" id="rsi-review-data">{review}</script>'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.html'
            path.write_text(html, encoding='utf-8')
            summary = check(path)
            self.assertEqual(path.read_bytes(), html.encode('utf-8'))
            return summary

    @staticmethod
    def thread():
        return {'id': 't1', 'messages': [{'text': '请补上负载条件'}],
                'anchors': [{'blockId': 'evidence', 'quote': '测量结果'}]}

    def test_arbitrary_report_without_demo_components_or_optional_metadata(self):
        report = self.check_content([])
        self.assertEqual((report['chapters'], report['topics'], report['threads']), (1, 1, 0))
        self.assertEqual(report['components'], [])

    def test_inline_markup_and_shifted_offsets(self):
        thread = self.thread()
        thread['anchors'][0].update(start=0, end=4)
        report = self.check_content([thread], body='<p data-review-block="evidence">新版本中，<em>测量</em>结果</p>')
        self.assertEqual(report['anchor_notes'], [])

    def test_removed_paragraph_retains_discussion_without_pre_marking(self):
        thread = self.thread()
        thread['messages'].append({'text': '已核对实验条件'})
        body = '<p>讨论过的段落已删去</p>'
        report = self.check_content([thread], body=body)
        self.assertTrue(report['passed'])
        self.assertEqual((report['threads'], report['messages']), (1, 2))
        self.assertEqual(report['anchor_notes'], [
            {'thread_id': 't1', 'block_id': 'evidence', 'status': 'original_block_missing'}])

        thread['anchors'][0]['orphaned'] = True
        report = self.check_content([thread], body=body)
        self.assertTrue(report['passed'])
        self.assertEqual(report['messages'], 2)
        self.assertEqual(report['anchor_notes'][0]['status'], 'previously_unlinked')

    def test_changed_quote_is_a_normal_edit(self):
        report = self.check_content([self.thread()], body='<p data-review-block="evidence">已更新</p>')
        self.assertTrue(report['passed'])
        self.assertEqual(report['anchor_notes'][0]['status'], 'quote_changed')

    def test_duplicate_block_and_broken_toc(self):
        with self.assertRaisesRegex(ValueError, '正文块 ID'):
            self.check_content([], body='<p data-review-block="same">A</p><p data-review-block="same">B</p>')
        with self.assertRaisesRegex(ValueError, '目录链接'):
            self.check_content([], destination='undefined')

    def test_malformed_anchor_metadata(self):
        for key, value in [('prefix', {}), ('quote', []), ('start', True), ('end', 2**53), ('orphaned', 'false')]:
            with self.subTest(field=key):
                thread = self.thread()
                thread['anchors'][0][key] = value
                with self.assertRaisesRegex(ValueError, '锚点'):
                    self.check_content([thread])

    def test_unreadable_json_fails(self):
        with self.assertRaises(json.JSONDecodeError):
            self.check_content([], raw_review='{"threads":[')

    def test_invalid_history_and_preferences(self):
        thread = self.thread()
        thread['messages'][0]['createdAt'] = {}
        with self.assertRaisesRegex(ValueError, '留言元数据'):
            self.check_content([thread])
        thread = self.thread()
        thread['anchorHistory'] = [{'anchors': [None]}]
        with self.assertRaisesRegex(ValueError, '锚点'):
            self.check_content([thread])
        with self.assertRaisesRegex(ValueError, 'preferences'):
            self.check_content([], preferences='list')


if __name__ == '__main__':
    unittest.main()
