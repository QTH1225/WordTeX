"""Tests for Phase 2 UX polish in preview_renderer.py and latex_catalog.py."""

from __future__ import annotations

import re

import lxml.etree as ET
import pytest

from wordtex import preview_renderer
from wordtex.config import DEFAULT_MACROS
from wordtex.latex_catalog import BUILTIN_ITEMS, synthesize_dynamic_completions
from wordtex.omml_engine import MML_NS, M_NS, OMMLEngine, find_mml2omml_xsl

requires_office_xsl = pytest.mark.skipif(
    find_mml2omml_xsl() is None,
    reason="Microsoft Office MML2OMML.XSL is not installed in this CI environment",
)

ENGINE_MODES = [
    pytest.param(False, marks=requires_office_xsl, id="office_xsl"),
    pytest.param(True, id="builtin_python"),
]

NEW_CATALOG_TRIGGERS = (
    r"\boxed", r"\cancel", r"\bcancel", r"\xcancel", r"\smallmatrix",
    r"\pmatrix*", r"\bmatrix*", r"\vmatrix*", r"\rcases", r"\dcases",
    r"\substack", r"\dddot", r"\mathring", r"\overleftrightarrow",
    r"\textbf", r"\textit", r"\textsf", r"\texttt", r"\emph",
    r"\llbracket", r"\rrbracket", r"\lvert", r"\rvert", r"\lVert", r"\rVert",
    r"\middle", r"\limits", r"\nolimits", r"\operatorname*",
    r"\dots", r"\dotsb", r"\dotsc", r"\dotsm",
    r"\oiint", r"\oiiint", r"\bmod", r"\pmod",
    r"\bigl", r"\bigr", r"\Bigl", r"\Bigr",
)


def test_preview_font_database_families_cached_and_invalidated(monkeypatch):
    calls = 0

    class _FakeFontDB:
        def families(self):
            nonlocal calls
            calls += 1
            return ["Latin Modern Math", "Cambria Math", "Microsoft YaHei UI"]

    monkeypatch.setattr(preview_renderer, "QFontDatabase", _FakeFontDB)
    preview_renderer.invalidate_preview_font_cache()

    chain1 = preview_renderer._get_preview_font_chain()
    assert calls == 1
    assert "Latin Modern Math" in chain1

    # Repeated queries (including with preferred_font override) reuse the cache
    chain2 = preview_renderer._get_preview_font_chain()
    assert chain2 == chain1
    token = preview_renderer._PREFERRED_MATH_FONT.set("Cambria Math")
    try:
        override_chain = preview_renderer._get_preview_font_chain()
        assert override_chain[0] == "Cambria Math"
    finally:
        preview_renderer._PREFERRED_MATH_FONT.reset(token)
    assert calls == 1

    # Explicit invalidation refreshes once
    preview_renderer.invalidate_preview_font_cache()
    preview_renderer._get_preview_font_chain()
    assert calls == 2

    # Leave cache clean for subsequent tests
    preview_renderer.invalidate_preview_font_cache()


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def test_live_preview_controller_forwards_font_and_display_style(qapp, monkeypatch):
    seen = []

    def _spy(latex, fg_hex="#e6edf3", macros=None, dpr=1.5, preferred_font=None, base_px=19.5, display_style=True):
        seen.append((latex, fg_hex, macros, dpr, preferred_font, display_style))
        return None, None

    monkeypatch.setattr(preview_renderer, "render_latex_preview_image", _spy)
    ctrl = preview_renderer.LivePreviewController(debounce_ms=1)
    ctrl.schedule(
        r"\sum_{i=1}^{n} x_i",
        "#ffffff",
        {r"\R": r"\mathbb{R}"},
        dpr=2.0,
        preferred_font="STIX Two Math",
        display_style=False,
    )
    ctrl._dispatch()
    assert seen == [(r"\sum_{i=1}^{n} x_i", "#ffffff", {r"\R": r"\mathbb{R}"}, 2.0, "STIX Two Math", False)]
    ctrl.shutdown()


def test_preview_render_respects_display_style(qapp, monkeypatch):
    captured = []
    orig = OMMLEngine.latex_to_mathml

    def _spy(cls, *args, **kwargs):
        root = orig(*args, **kwargs)
        captured.append((kwargs.get("display_style"), root))
        return root

    monkeypatch.setattr(OMMLEngine, "latex_to_mathml", classmethod(_spy))

    preview_renderer.render_latex_preview_image(r"\sum_{i=1}^{n} x_i", display_style=False)
    preview_renderer.render_latex_preview_image(r"\sum_{i=1}^{n} x_i", display_style=True)
    preview_renderer.render_latex_preview_image(r"\displaystyle \sum_{i=1}^{n} x_i", display_style=False)

    assert captured[0][0] is False
    assert captured[0][1].find(f".//{{{MML_NS}}}msubsup") is not None
    assert captured[1][0] is True
    assert captured[1][1].find(f".//{{{MML_NS}}}munderover") is not None
    # Explicit \displaystyle inside the formula overrides display_style=False
    assert captured[2][0] is True
    assert captured[2][1].find(f".//{{{MML_NS}}}munderover") is not None


@pytest.mark.parametrize(
    "cmd",
    [r"\boxed", r"\cancel", r"\bcancel", r"\xcancel", r"\boldsymbol", r"\bm", r"\xrightarrow", r"\xleftarrow"],
)
def test_heal_incomplete_latex_handles_trailing_ux_commands(cmd):
    healed = preview_renderer.heal_incomplete_latex(rf"\frac{{1}}{{2}} + {cmd}")
    assert healed == rf"\frac{{1}}{{2}} + {cmd}{{□}}"
    OMMLEngine.latex_to_mathml(healed)


def test_catalog_no_duplicates_and_new_items_present_and_previewable():
    triggers = [it.trigger for it in BUILTIN_ITEMS]
    assert len(triggers) == len(set(triggers)), "Duplicate triggers in BUILTIN_ITEMS"

    by_trigger = {it.trigger: it for it in BUILTIN_ITEMS}
    for trig in NEW_CATALOG_TRIGGERS:
        assert trig in by_trigger, f"Missing {trig!r} in BUILTIN_ITEMS"
        healed = preview_renderer.heal_incomplete_latex(by_trigger[trig].snippet, snippet_placeholders=True)
        OMMLEngine.latex_to_mathml(healed)

    # Fixed truncated badges
    assert by_trigger[r"\pfrac"].symbol == "∂𝑦/∂𝑥"
    assert by_trigger[r"\dfrac_d"].symbol == "d𝑦/d𝑥"


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_new_catalog_items_compile_in_both_modes(use_fallback_only):
    eng = OMMLEngine(use_fallback_only=use_fallback_only)
    by_trigger = {it.trigger: it for it in BUILTIN_ITEMS}
    for trig in NEW_CATALOG_TRIGGERS:
        s = by_trigger[trig].snippet.replace("$0", "")
        s = re.sub(r"\$\{(\d+):([^{}]*)\}", lambda m: m.group(2) or "a", s)
        s = re.sub(r"\$(\d+)", lambda m: "abcdefgh"[(int(m.group(1)) - 1) % 8], s)
        xml = eng.build_word_openxml(s, macros=DEFAULT_MACROS, display=False)
        root = ET.fromstring(xml.encode("utf-8"))
        assert len(list(root.iter(f"{{{M_NS}}}phant"))) == 0, trig
        for mt in root.iter(f"{{{M_NS}}}t"):
            assert "\\" not in (mt.text or ""), f"Raw backslash for {trig}: {mt.text!r}"


def test_dynamic_shorthands_biden_bmat_square_and_smat():
    biden = synthesize_dynamic_completions("biden3")
    assert len(biden) == 1
    assert biden[0].trigger == r"\biden3"
    assert biden[0].snippet == r"\begin{bmatrix} 1 & 0 & 0 \\ 0 & 1 & 0 \\ 0 & 0 & 1 \end{bmatrix}$0"

    iden = synthesize_dynamic_completions("iden3")
    assert len(iden) == 1 and r"\begin{pmatrix}" in iden[0].snippet

    bmat = synthesize_dynamic_completions("bmat3")
    assert len(bmat) == 1
    assert bmat[0].trigger == r"\bmat3"
    assert bmat[0].snippet == r"\begin{bmatrix} $1 & $2 & $3 \\ $4 & $5 & $6 \\ $7 & $8 & $9 \end{bmatrix}$0"

    smat = synthesize_dynamic_completions("smat23")
    assert len(smat) == 1
    assert smat[0].trigger == r"\smat23"
    assert smat[0].snippet == r"\begin{smallmatrix} $1 & $2 & $3 \\ $4 & $5 & $6 \end{smallmatrix}$0"
