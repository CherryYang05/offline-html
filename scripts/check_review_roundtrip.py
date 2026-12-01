#!/usr/bin/env python3
"""Run offline Chromium regressions on temporary copies of the full report.

From the repo root:
    python -m pip install playwright
    python -m playwright install chromium
    python scripts/check_review_roundtrip.py

For an installed Chromium, pass --chromium /path/to/chrome. Only the file
picker in the widget connection check is simulated. Exports are real downloads.
"""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote

from playwright.sync_api import expect, sync_playwright


REPORT = Path(__file__).resolve().parents[1] / "offline-report.html"
REVIEW = re.compile(r'(<script id="rsi-review-data"[^>]*>)(.*?)(</script>)', re.S)


def replace_once(html, old, new):
    if old not in html:
        raise AssertionError(f"Report fixture anchor missing: {old!r}")
    return html.replace(old, new, 1)


def first_topic(html, markup):
    start = '<p class="lead-conclusion"'
    return replace_once(html, start, markup + "\n" + start)


def with_reviews(html, payload):
    result, count = REVIEW.subn(lambda match: match[1] + payload + match[3], html)
    assert count == 1, "Expected one review data script"
    return result


@contextmanager
def open_report(browser, path, html, *, mock_picker=False):
    path.write_text(html, encoding="utf-8")
    context = browser.new_context(offline=True, reduced_motion="reduce")
    errors = []
    try:
        if mock_picker:
            context.expose_binding("testFileBytes", lambda _: html)
            context.add_init_script("""window.showOpenFilePicker = async () => {
              window.testPickerCalls = (window.testPickerCalls || 0) + 1;
              const name = decodeURIComponent(location.pathname.split('/').pop());
              return [{name, queryPermission: async () => 'granted',
                getFile: async () => new File([await window.testFileBytes()], name,
                  {type: 'text/html', lastModified: Date.parse(document.lastModified)})}];
            };""")
        page = context.new_page()
        page.set_default_timeout(4000)
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(path.as_uri())
        expect(page.locator("#review-count")).to_be_visible()
        yield page
        assert not errors, errors
    finally:
        context.close()


def download(page, selector):
    with page.expect_download() as event:
        page.locator(selector).click()
    return Path(event.value.path()).read_text(encoding="utf-8")


def copy_html(page):
    page.locator("#review-save-menu > summary").click()
    return download(page, "#review-download")


def revision_groups(page):
    if not page.locator("#review-panel").is_visible():
        page.locator("#review-toggle").click()
    page.locator(".review-export-menu > summary").click()
    return json.loads(download(page, "#review-ai-export"))


def comment(page, selector, excerpt, message):
    target = page.locator(selector)
    target.scroll_into_view_if_needed()
    target.evaluate("""(el, excerpt) => {
      const node = el.firstChild;
      const start = node.textContent.indexOf(excerpt);
      if (start < 0 || node.nodeType !== Node.TEXT_NODE) throw Error('Bad selection fixture');
      const range = document.createRange();
      range.setStart(node, start);
      range.setEnd(node, start + excerpt.length);
      const selection = getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      document.dispatchEvent(new Event('selectionchange'));
    }""", excerpt)
    page.keyboard.press("Control+Alt+m")
    expect(page.locator("#review-draft-quote")).to_have_text(excerpt)
    page.locator("#review-draft").fill(message)
    page.locator("#review-composer button[type=submit]").click()
    expect(page.locator("#review-composer")).to_be_hidden()
    page.locator("#review-close").click()


def chart_widths(browser, folder, html):
    table = re.search(r'<figure class="rsi-chart">.*?(<tbody>.*?</tbody>)', html, re.S)
    assert table, "Expected a chart data table"
    for values in ([1, 10, 1000], [0.01, 0.1, 0.5], [0, 0, 0]):
        rows = "".join(f"<tr><td>{i}</td><td>{value}</td></tr>" for i, value in enumerate(values))
        fixture = html[:table.start(1)] + "<tbody>" + rows + "</tbody>" + html[table.end(1):]
        with open_report(browser, folder / "chart.html", fixture) as page:
            widths = page.locator(".rsi-chart").first.locator(".rsi-chart-row").evaluate_all(
                """rows => rows.map(row => ['.rsi-chart-bar', '.rsi-chart-track']
                  .map(selector => row.querySelector(selector).getBoundingClientRect().width))"""
            )
            assert len(widths) == len(values), widths
            for value, (bar, track) in zip(values, widths):
                expected = value / max(values) if max(values) else 0
                assert track > 0 and abs(bar - expected * track) <= 0.06, (value, bar, track, expected)


def code_anchors(browser, folder, html):
    markup = ('<pre id="explicit" data-review-block="existing-code"><code>dp_size = 8</code></pre>'
              '<pre id="new-code"><code>latency = 42</code></pre>')
    fixture = first_topic(html, markup)
    with open_report(browser, folder / "code.html", fixture) as page:
        comment(page, "#explicit code", "dp_size", "existing block note")
        comment(page, "#new-code code", "latency", "new block note")
        saved = copy_html(page)
    with open_report(browser, folder / "code-copy.html", saved) as page:
        groups = revision_groups(page)
        records = {r["messages"][0]["text"]: r["anchors"] for r in groups["change"]}
        for selector, message, quote_text in [("#explicit", "existing block note", "dp_size"),
                                               ("#new-code", "new block note", "latency")]:
            anchors = records[message]
            block = page.locator(selector).get_attribute("data-review-block")
            assert len(anchors) == 1 and block and anchors[0]["blockId"] == block, anchors
            assert anchors[0]["linked"] and anchors[0]["currentQuote"] == quote_text, anchors
        expect(page.locator("#explicit")).to_have_attribute("data-review-block", "existing-code")


def protected_reviews(browser, folder, html):
    for payload in ('{"version":4,"threads":[],}', '{"version":4,"threads":"bad"}'):
        fixture = with_reviews(html, payload)
        with open_report(browser, folder / "malformed.html", fixture, mock_picker=True) as page:
            expect(page.locator("#review-count")).to_have_text("异常")
            for control in ("#review-edit", "#review-toggle", "#review-download", "#review-save", "#review-blank"):
                expect(page.locator(control)).to_be_disabled()
            page.keyboard.press("Control+s")
            assert page.evaluate("window.testPickerCalls || 0") == 0
            assert page.locator("#rsi-review-data").text_content() == payload
            page.locator("#present").click()
            page.locator("#next").click()
            expect(page.locator(".topic.current")).to_have_attribute("id", "background-offline")
    with open_report(browser, folder / "empty.html", with_reviews(html, '{"version":4,"threads":[]}')) as page:
        expect(page.locator("#review-count")).to_have_text("0")
        expect(page.locator("#review-edit")).to_be_enabled()
        saved = copy_html(page)
        assert json.loads(REVIEW.search(saved)[2])["threads"] == []


def deleted_paragraph(browser, folder, html):
    # Remove the paragraph from the actual sample, leaving every stored thread untouched.
    threads = json.loads(REVIEW.search(html)[2])["threads"]
    thread = next(t for t in threads if not t["resolved"] and len(t["messages"]) > 1)
    anchor, = thread["anchors"]
    block_id = re.escape(anchor["blockId"])
    paragraph = re.compile(rf'<p\b[^>]*data-review-block="{block_id}"[^>]*>.*?</p>', re.S)
    edited, removed = paragraph.subn("", html)
    assert removed == 1, anchor["blockId"]
    messages = [message["text"] for message in thread["messages"]]

    with open_report(browser, folder / "deleted-paragraph.html", edited) as page:
        pending_count = sum(1 for item in threads if not item.get("resolved"))
        expect(page.locator("#review-count")).to_have_text(str(pending_count))
        expect(page.locator("#review-edit")).to_be_enabled()
        page.locator("#review-toggle").click()
        card = page.locator(f'#review-thread-{thread["id"]}')
        expect(card.locator(".review-quote")).to_have_text(anchor["originalQuote"])
        expect(card.locator(".review-message-main > p")).to_have_text(messages[0])
        expect(card.get_by_role("button", name="重新选区")).to_be_visible()
        card.locator(".review-discussion > summary").click()
        for reply in messages[1:]:
            expect(card.get_by_text(reply, exact=True)).to_be_visible()
        groups = revision_groups(page)
        record, = (r for r in groups["needsRelinking"] if r["threadId"] == thread["id"])
        assert [message["text"] for message in record["messages"]] == messages
        exported, = record["anchors"]
        assert not exported["linked"] and exported["originalQuote"] == anchor["originalQuote"]


def numeric_retarget(browser, folder, html):
    before = "基线方案的延迟为 20 ms，优化方案的延迟为 15 ms。"
    quote_text = "20 ms"
    fixture = first_topic(html, f'<p id="metric" data-review-block="metric">{before}</p>')
    with open_report(browser, folder / "metric.html", fixture) as page:
        comment(page, "#metric", quote_text, "Check baseline")
        original = copy_html(page)
    for updated, group, linked in [
        ("基线方案的延迟为 18 ms，优化方案的延迟为 20 ms。", "needsRelinking", False),
        ("第一轮实验中，基线方案的延迟为 20 ms，优化方案的延迟为 13 ms。", "change", True),
    ]:
        with open_report(browser, folder / "metric-edited.html", replace_once(original, before, updated)) as page:
            groups = revision_groups(page)
            record, = (r for r in groups[group] if r["messages"][0]["text"] == "Check baseline")
            anchor, = record["anchors"]
            assert anchor["linked"] is linked and anchor["originalQuote"] == quote_text, record
            if linked:
                start = updated.index(quote_text)
                assert (anchor["start"], anchor["end"]) == (start, start + len(quote_text))


def presentation_links(browser, folder, html):
    for topic, fragment in [("validation-zoom", "results-detail"), ("实验结果.2", "测量依据.3")]:
        destination = ('<details><summary>Evidence</summary>'
                       f'<p id="{fragment}">Target evidence</p></details>')
        fixture = replace_once(html, '<p data-review-block="b0079">', destination + '<p data-review-block="b0079">')
        fixture = replace_once(fixture, 'id="validation-zoom"', f'id="{topic}"')
        fixture = first_topic(fixture, f'<p><a id="jump" href="#{quote(fragment)}">Jump to evidence</a></p>')
        with open_report(browser, folder / "links.html", fixture) as page:
            page.locator("#present").click()
            page.locator("#jump").click()
            expect(page.locator(".topic.current")).to_have_attribute("id", topic)
            current = page.locator('#report-sidebar a[aria-current="location"]')
            assert current.evaluate("el => decodeURIComponent(el.hash.slice(1))") == topic
            expect(page.locator(f'[id="{fragment}"]')).to_be_in_viewport()
            page.go_back()
            expect(page.locator(".topic.current")).to_have_attribute("id", "background-main")
            page.go_forward()
            expect(page.locator(f'[id="{fragment}"]')).to_be_in_viewport()


def widget_roundtrip(browser, folder, html):
    fixture = first_topic(html, """<p id="static-metric">Reference measurement</p>
<div id="metrics" data-rsi-render></div>
<script>
  const metric = document.createElement('span');
  metric.className = 'sample-value';
  metric.textContent = 'TTFT 25 ms';
  document.querySelector('#metrics').append(metric);
</script>""")
    for i in range(3):
        with open_report(browser, folder / f"widget-{i}.html", fixture, mock_picker=True) as page:
            expect(page.locator("#metrics .sample-value")).to_have_text(["TTFT 25 ms"])
            expect(page.locator("#static-metric")).to_have_text("Reference measurement")
            page.locator("#review-connect").click()
            expect(page.locator("#review-connect")).to_have_attribute("data-connected", "true")
            if i < 2:
                fixture = copy_html(page)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--chromium", help="path to an existing Chromium executable")
    args = parser.parse_args()
    html = REPORT.read_text(encoding="utf-8")
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chromium)
        try:
            checks = (chart_widths, code_anchors, protected_reviews, deleted_paragraph, numeric_retarget,
                      presentation_links, widget_roundtrip)
            for check in checks:
                check(browser, Path(directory), html)
                print(f"PASS {check.__name__}", flush=True)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
