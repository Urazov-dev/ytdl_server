"""The web page served by GET / : paste no longer auto-submits, Enter/button and /?url= still work."""
import re

import pytest

from download.presets import QUALITY
from web.page import render_page


@pytest.fixture(scope="module")
def html():
    # Same string GET / returns (the route only calls render_page; no HTTP client needed).
    return render_page(QUALITY, "test", False)


def test_no_paste_listener_or_auto_submit(html):
    assert "paste" not in html.lower()
    assert "requestSubmit" not in html


def test_form_submit_handler_still_starts_download(html):
    assert '<form id="f">' in html
    assert re.search(r"\$\('#f'\)\.onsubmit\s*=\s*async\s+e\s*=>\s*\{\s*e\.preventDefault\(\)", html)
    assert re.search(r"await add\(\$\('#url'\)\.value,\s*\$\('#q'\)\.value\)", html)


def test_url_query_autostart_still_present(html):
    assert re.search(r"if\(qs\.get\('url'\)\)\s*\{\s*add\(qs\.get\('url'\)", html)
    assert "history.replaceState(null,'','/')" in html
