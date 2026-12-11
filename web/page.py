"""Render the web page: fill page.html placeholders with the quality list, yt-dlp version, Whisper flag.

Layer: service (pure rendering; the template is read once from page.html next to this file).
Exports: render_page(qualities, version, whisper_enabled).
page.html holds the HTML, CSS and JS of the whole UI; placeholders: {{OPTIONS}}, {{VERSION}}, {{WHISPER}}.
Easy to break: every value the page script inserts into HTML must go through esc() in page.html;
labels inserted here come from download/presets.py only (trusted constants).
"""

from functools import lru_cache
from pathlib import Path

_TEMPLATE = Path(__file__).with_name("page.html")


@lru_cache(maxsize=1)
def _template() -> str:
    return _TEMPLATE.read_text(encoding="utf-8")


def render_page(qualities: dict, version: str, whisper_enabled: bool) -> str:
    opts = "".join(f'<option value="{k}">{v["label"]}</option>' for k, v in qualities.items())
    return (
        _template()
        .replace("{{OPTIONS}}", opts)
        .replace("{{VERSION}}", version)
        .replace("{{WHISPER}}", "true" if whisper_enabled else "false")
    )
