"""Page rendering (web/page.py): placeholders, quality options, Whisper flag and the form's start rules."""

import re

import pytest

from download.presets import QUALITY
from web.page import render_page


@pytest.fixture(scope="module")
def html():
    # Same string GET / returns (the route only calls render_page; no HTTP client needed).
    return render_page(QUALITY, "test", False)


def test_render_fills_every_placeholder():
    html = render_page(QUALITY, "2026.1.1", True)
    # CSS legitimately contains "}}", so check the four real placeholder tokens only.
    for token in ("{{STYLE}}", "{{OPTIONS}}", "{{VERSION}}", "{{WHISPER}}"):
        assert token not in html
    assert "2026.1.1" in html


def test_render_lists_every_quality_as_option_in_order():
    html = render_page(QUALITY, "v", False)
    values = re.findall(r'<option value="([^"]+)">', html)
    assert values == list(QUALITY.keys())
    assert QUALITY["mp3"]["label"] in html


def test_render_whisper_flag_is_js_boolean_literal():
    on = render_page(QUALITY, "v", True)
    off = render_page(QUALITY, "v", False)
    assert "true" in on and "{{WHISPER}}" not in on
    assert off != on


def test_no_paste_listener_or_auto_submit(html):
    # Regression (PR #1): pasting a link must not start a download.
    assert "paste" not in html.lower()
    assert "requestSubmit" not in html


def test_download_still_starts_by_form_submit_and_url_query(html):
    assert '<form id="f">' in html
    assert re.search(r"\$\('#f'\)\.onsubmit\s*=\s*async\s+e\s*=>\s*\{\s*e\.preventDefault\(\)", html)
    assert re.search(r"await add\(\$\('#url'\)\.value,\s*\$\('#q'\)\.value\)", html)
    assert re.search(r"if\(qs\.get\('url'\)\)\s*\{\s*add\(qs\.get\('url'\)", html)
    assert "history.replaceState(null,'','/')" in html


def test_own_styles_come_after_the_shared_ones(html):
    # Risk: in another order the page loses its width, or the script breaks out of the style element.
    assert html.index("--page-width: 1200px") < html.index("--page-width: 800px") < html.index("</style>")
    assert html.count("</style>") == 1


def test_every_class_of_the_page_has_a_style(html):
    # Risk: a renamed class of the shared design leaves a control without a look.
    style, page = html.split("</style>")
    names = {name for group in re.findall(r'class="([^"]*)"', page) for name in re.sub(r"\$\{.*?\}", "", group).split()}
    assert "btn" in names
    assert {name for name in names if not re.search(rf"\.{re.escape(name)}\b", style)} == set()
