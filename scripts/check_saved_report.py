#!/usr/bin/env python3
"""只读检查离线汇报的正文、目录、批注和内嵌媒体。"""

import argparse
import base64
import hashlib
import json
import sys
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote


VOID = set('area base br col embed hr img input link meta param source track wbr'.split())


@dataclass
class Frame:
    tag: str = ''
    reading: bool = False
    sidebar: bool = False
    nav: bool = False
    sheet: str = ''
    block: str = ''


class Report(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.ids = set()
        self.sheets = set()
        self.topics = set()
        self.toc_links = []
        self.blocks = {}
        self.review_data = []
        self.components = []
        self.inserted_components = []
        self.gif_bytes = 0
        self.in_review_data = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = (attrs.get('class') or '').split()
        ident = attrs.get('id')
        if ident:
            if ident in self.ids:
                raise ValueError(f'重复的元素 ID：{ident}')
            self.ids.add(ident)
        if ident == 'review-panel' or 'data-rsi-runtime' in attrs or 'contenteditable' in attrs:
            raise ValueError('保存文件残留运行时编辑界面')

        # Inherit only the bits of DOM ancestry used by the template.
        parent = self.stack[-1] if self.stack else Frame()
        reading = parent.reading or 'reading' in classes
        sidebar = parent.sidebar or 'sidebar' in classes
        nav = parent.nav or (sidebar and tag == 'nav')
        sheet, block = parent.sheet, ''
        if nav and tag == 'a' and (attrs.get('href') or '').startswith('#'):
            self.toc_links.append(unquote(attrs['href'][1:]))
        if reading and ('sheet' in classes or 'topic' in classes):
            if not ident:
                raise ValueError('章和小节需要可供目录引用的 ID')
            if 'sheet' in classes:
                sheet = ident
                self.sheets.add(ident)
            if 'topic' in classes:
                if not sheet:
                    raise ValueError(f'小节 {ident} 未放在章内')
                self.topics.add(ident)
        if reading and 'data-review-block' in attrs:
            block = attrs['data-review-block']
            if not block or block in self.blocks:
                raise ValueError(f'正文块 ID 为空或重复：{block!r}')
            self.blocks[block] = []
        kind = attrs.get('data-rsi-added') or attrs.get('data-authored-widget')
        if reading and kind:
            self.components.append(kind)
            if attrs.get('data-rsi-added'):
                self.inserted_components.append(kind)
        if tag == 'script' and ident == 'rsi-review-data' and attrs.get('type') != 'application/json':
            raise ValueError('rsi-review-data 应为 application/json')
        if 'data-rsi-src' in attrs:
            self.gif_bytes += check_gif(attrs['data-rsi-src'])
        for attr in ('src', 'poster'):
            if tag in ('img', 'audio', 'video', 'source', 'script') and attr in attrs:
                if not (attrs[attr] or '').lower().startswith('data:'):
                    raise ValueError(f'{tag} 的 {attr} 引用了外部文件')
        if tag not in VOID:
            self.stack.append(Frame(tag, reading, sidebar, nav, sheet, block))
        if tag == 'script':
            self.in_review_data = ident == 'rsi-review-data'

    def handle_endtag(self, tag):
        if tag == 'script':
            self.in_review_data = False
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        for frame in self.stack:
            if frame.block:
                self.blocks[frame.block].append(data)
        if self.in_review_data:
            self.review_data.append(data)


def check_gif(url):
    if not (url or '').lower().startswith('data:image/gif;base64,'):
        raise ValueError('延迟加载的 GIF 未内嵌')
    gif = base64.b64decode(''.join(url.split(',', 1)[1].split()), validate=True)
    if gif[:6] not in (b'GIF89a', b'GIF87a') or gif[-1:] != b';':
        raise ValueError('GIF 数据损坏')
    return len(gif)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def optional_strings(record, keys):
    return all(record.get(key) is None or isinstance(record[key], str) for key in keys)


def timestamp(value):
    return value is None or isinstance(value, str) or (
        type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max
    )


def anchor_quote(anchor, ident):
    if not isinstance(anchor, dict) or not nonempty(anchor.get('blockId')):
        raise ValueError(f'批注 {ident} 中有无效的锚点')
    if not optional_strings(anchor, ('quote', 'originalQuote', 'prefix', 'suffix', 'chapterId', 'textHash', 'reason')):
        raise ValueError(f'批注 {ident} 的锚点包含类型错误的文本字段')
    for key in ('edited', 'repeated', 'orphaned'):
        if anchor.get(key) is not None and not isinstance(anchor[key], bool):
            raise ValueError(f'批注 {ident} 的锚点 {key} 必须是布尔值')
    for key in ('start', 'end'):
        value = anchor.get(key)
        if value is not None and not (
            type(value) in (int, float) and 0 <= value <= 2**53 - 1 and value == int(value)
        ):
            raise ValueError(f'批注 {ident} 的锚点 {key} 必须是 JavaScript 可精确表示的非负整数')
    quote = anchor.get('quote') or anchor.get('originalQuote')
    if not isinstance(quote, str) or not quote:
        raise ValueError(f'批注 {ident} 未保留引文')
    return quote


def check_reviews(report, state):
    if not isinstance(state, dict) or not isinstance(state.get('threads'), list):
        raise ValueError('批注 JSON 的 threads 必须是数组')
    if state.get('preferences') is not None and not isinstance(state['preferences'], dict):
        raise ValueError('批注 JSON 的 preferences 必须是对象')
    threads = state['threads']
    ids = set()
    anchor_notes = []
    for thread in threads:
        if not isinstance(thread, dict) or not nonempty(thread.get('id')):
            raise ValueError('批注缺少有效 ID')
        ident = thread['id']
        if ident in ids:
            raise ValueError(f'重复的批注 ID：{ident}')
        ids.add(ident)
        if (not optional_strings(thread, ('chapterId', 'chapterTitle', 'intent'))
                or (thread.get('resolved') is not None and not isinstance(thread['resolved'], bool))
                or not timestamp(thread.get('resolvedAt'))):
            raise ValueError(f'批注 {ident} 的元数据格式错误')
        for field in ('messages', 'anchors'):
            if not isinstance(thread.get(field), list) or not thread[field]:
                raise ValueError(f'批注 {ident} 的 {field} 缺少内容')
        for message in thread['messages']:
            if not isinstance(message, dict) or not nonempty(message.get('text')):
                raise ValueError(f'批注 {ident} 中有空白留言')
            if (not optional_strings(message, ('id',)) or not timestamp(message.get('createdAt'))
                    or not timestamp(message.get('editedAt'))):
                raise ValueError(f'批注 {ident} 的留言元数据格式错误')
        history = thread.get('anchorHistory')
        if history is not None:
            if not isinstance(history, list):
                raise ValueError(f'批注 {ident} 的 anchorHistory 必须是数组')
            for entry in history:
                if not isinstance(entry, dict) or not isinstance(entry.get('anchors'), list):
                    raise ValueError(f'批注 {ident} 的历史锚点格式错误')
                for old_anchor in entry['anchors']:
                    anchor_quote(old_anchor, ident)
        for anchor in thread['anchors']:
            quote = anchor_quote(anchor, ident)
            block = anchor['blockId']
            if anchor.get('orphaned') is True:
                status = 'previously_unlinked'
            elif block not in report.blocks:
                status = 'original_block_missing'
            elif quote not in ''.join(report.blocks[block]):
                status = 'quote_changed'
            else:
                continue
            anchor_notes.append({'thread_id': ident, 'block_id': block, 'status': status})
    return anchor_notes


def check_legacy_fixture(report, threads):
    marker = '把一份文档，变成可讲、可改、可讨论的汇报。'
    expected = '请保留这句结论。示例内容可以替换成自己的项目。'
    if len(threads) != 1 or threads[0].get('intent') != 'keep' or threads[0]['messages'][0]['text'] != expected:
        raise ValueError('历史样例的单条“请保留”批注未保留')
    anchor = threads[0]['anchors'][0]
    if anchor.get('quote') != marker or marker not in ''.join(report.blocks.get(anchor['blockId'], [])):
        raise ValueError('历史样例正文引文未保留')
    if sorted(report.inserted_components) != ['columns', 'details']:
        raise ValueError('历史样例应含一组双栏和一组折叠内容')
    texts = {''.join(parts).strip() for parts in report.blocks.values()}
    if not {'内容原位编辑', '讨论就在正文旁', '使用提示'} <= texts:
        raise ValueError('历史样例的组件内容未保留')


def invalid_json_number(value):
    raise ValueError(f'批注 JSON 中含有无效的数字：{value}')


def check(path, legacy_fixture=False):
    raw = path.read_bytes()
    report = Report()
    report.feed(raw.decode('utf-8-sig'))
    report.close()
    if not report.topics:
        raise ValueError('缺少可汇报的小节（.reading > .sheet 内的 .topic）')
    if not report.toc_links:
        raise ValueError('缺少正文目录链接')
    missing = set(report.toc_links) - report.ids
    if missing:
        raise ValueError('目录链接目标不存在：' + '、'.join(sorted(missing)))
    if not report.review_data:
        raise ValueError('缺少内嵌批注 JSON')
    state = json.loads(''.join(report.review_data), parse_constant=invalid_json_number)
    anchor_notes = check_reviews(report, state)
    if legacy_fixture:
        check_legacy_fixture(report, state['threads'])
    return {'passed': True, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(),
            'chapters': len(report.sheets), 'topics': len(report.topics),
            'threads': len(state['threads']), 'components': report.components,
            'messages': sum(len(thread['messages']) for thread in state['threads']),
            'gif_bytes': report.gif_bytes, 'anchor_notes': anchor_notes}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('html', type=Path, help='当前模板、从空白模板创作的报告或导出的副本')
    parser.add_argument('--legacy-fixture', action='store_true', help='额外对照 v1 通用演示中的固定正文与批注')
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.html, args.legacy_fixture), ensure_ascii=False, indent=2))
    except (ValueError, OSError) as error:
        parser.exit(1, f'核对失败：{error}\n')
