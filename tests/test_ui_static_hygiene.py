"""The static workspace stays offline, strict-CSP clean and free of dead element references."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "mathfax_agent" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "styles.css").read_text(encoding="utf-8")
SCRIPTS = {p.name: p.read_text(encoding="utf-8") for p in STATIC.glob("*.js")}
OWN = {"index.html": HTML, "styles.css": CSS, **SCRIPTS,
       **{p.name: p.read_text(encoding="utf-8") for p in STATIC.glob("*.svg")}}
IDS = re.findall(r'\bid="([^"]+)"', HTML)


@pytest.mark.parametrize("name", sorted(OWN))
def test_no_external_urls(name) -> None:
    for url in re.findall(r"""(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}[^\s"')]*""", OWN[name], re.I):
        assert url.startswith("http://www.w3.org/"), f"{name}: {url}"
    assert "@import" not in OWN[name]


def test_markup_has_no_inline_code_or_style() -> None:
    assert re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", HTML) == []
    assert re.findall(r"\son[a-z]+\s*=", HTML) == [] and re.findall(r"\sstyle\s*=", HTML) == []
    assert "<style" not in HTML and "javascript:" not in HTML


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_scripts_stay_inside_the_policy(name) -> None:
    source = SCRIPTS[name]
    for pattern in (r"\beval\s*\(", r"new\s+Function\b", r"setAttribute\(\s*['\"]style", r"cssText", r"\.style\b",
                    r"\.on[a-z]+\s*=[^=]", r"insertAdjacentHTML|outerHTML|document\.write",
                    r"set(?:Timeout|Interval)\(\s*['\"`]"):
        assert re.search(pattern, source) is None, f"{name}: {pattern}"


def test_the_only_html_sink_is_the_escaping_markdown_renderer() -> None:
    sinks = [(n, line.strip()) for n, s in SCRIPTS.items() for line in s.splitlines() if "innerHTML =" in line]
    assert len(sinks) == 1 and sinks[0][0] == "inspector.js" and "marked.parse" in sinks[0][1]
    inspector = SCRIPTS["inspector.js"]
    for hook in ("renderer.html", "renderer.image", "renderer.link"):
        assert hook in inspector
    assert "trust: false" in inspector


def test_every_referenced_element_exists() -> None:
    assert len(IDS) == len(set(IDS))
    for name, source in SCRIPTS.items():
        for wanted in re.findall(r"""(?<![\w.])\$\(\s*["']([^"'$`]+)["']\s*\)""", source):
            assert wanted in IDS, f"{name}: #{wanted}"
    listed = re.search(r"COMPOSER_IDS = \[([^\]]+)\]", SCRIPTS["app.js"]).group(1)
    assert set(re.findall(r'"([^"]+)"', listed)) <= set(IDS)
    for tab in re.findall(r'data-tab="([^"]+)"', HTML):
        assert f"panel-{tab}" in IDS and f"tab-{tab}" in IDS


def test_head_wiring_and_assets_exist() -> None:
    assert '<meta name="theme-color" content="#0A0D18" />' in HTML
    assert 'rel="icon" type="image/svg+xml" href="/favicon.svg"' in HTML
    assert 'rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png"' in HTML
    for ref in re.findall(r'(?:src|href)="/([^"#?]+)"', HTML):
        assert (STATIC / ref).is_file(), ref
    for ref in re.findall(r"url\(([^)]+)\)", (STATIC / "vendor/katex/katex.min.css").read_text()):
        if ref.strip("\"'").endswith(".woff2"):
            assert (STATIC / "vendor/katex" / ref.strip("\"'")).is_file(), ref
    assert (STATIC / "favicon.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"


def test_logo_is_vector_and_transparent() -> None:
    for name in ("mathfax-emblem.svg", "favicon.svg"):
        svg = (STATIC / name).read_text()
        assert "<image" not in svg and "base64" not in svg and "<rect" not in svg
        for colour in ("#8B5CF6", "#F1F5F9", "#38BDF8"):
            assert colour in svg, (name, colour)


def test_brand_and_verdict_tokens() -> None:
    for token in ("#070912", "#0A0D18", "#0E1222", "#13182B", "#1A2138", "#7C3AED", "#A78BFA", "#38BDF8", "#C084FC",
                  "#F59E0B", "@keyframes mathfax-stage-pulse"):
        assert token in CSS, token
    assert "#000000" not in CSS and "backdrop-filter" not in CSS


def test_nothing_is_filled_in_or_run_for_the_user() -> None:
    for name, source in OWN.items():
        assert not re.search(r"auto[-_ ]?fill(?!,)", source, re.I), name
        assert not re.search(r"chassis|SBML|PATHWAY_DOSSIER|SYNTHESIS_DOSSIER|redheffer", source, re.I), name


def test_vendored_files_match_their_checksums() -> None:
    lines = (STATIC / "vendor" / "CHECKSUMS.sha256").read_text().split("\n")
    entries = [line.split(maxsplit=1) for line in lines if line.strip()]
    assert entries
    for digest, name in entries:
        assert hashlib.sha256((STATIC / "vendor" / name.strip()).read_bytes()).hexdigest() == digest, name


def test_every_css_variable_in_use_is_defined() -> None:
    used = set(re.findall(r"var\((--[\w-]+)\s*[,)]", CSS))
    assert not used - set(re.findall(r"(--[\w-]+)\s*:", CSS))
