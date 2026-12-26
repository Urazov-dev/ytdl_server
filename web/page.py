"""Render the web page: fill page.html placeholders with the styles, the quality list, yt-dlp version, Whisper flag.

Layer: service (pure rendering; the template and the styles are read once from the files next to this one).
Exports: render_page(qualities, version, whisper_enabled).
page.html holds the HTML and JS of the whole UI; placeholders: {{STYLE}}, {{OPTIONS}}, {{VERSION}}, {{WHISPER}}.
Easy to break: every value the page script inserts into HTML must go through esc() in page.html;
labels inserted here come from download/presets.py only (trusted constants). tokens.css and components.css are
copies of a shared design (ui-kit.json) and are not edited here; page.css comes last and holds the own part.
"""

from functools import lru_cache
from pathlib import Path

_FOLDER = Path(__file__).parent
_STYLES = ("tokens.css", "components.css", "page.css")


@lru_cache(maxsize=1)
def _template() -> str:
    styles = "".join((_FOLDER / name).read_text(encoding="utf-8") for name in _STYLES)
    return (_FOLDER / "page.html").read_text(encoding="utf-8").replace("{{STYLE}}", styles)


def render_page(qualities: dict, version: str, whisper_enabled: bool) -> str:
    opts = "".join(f'<option value="{k}">{v["label"]}</option>' for k, v in qualities.items())
    return (
        _template()
        .replace("{{OPTIONS}}", opts)
        .replace("{{VERSION}}", version)
        .replace("{{WHISPER}}", "true" if whisper_enabled else "false")
    )
