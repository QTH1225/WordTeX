"""Regression tests for Phase 1 P2 fixes in omml_engine.py and latex_catalog.py."""

from __future__ import annotations

import lxml.etree as ET
import pytest

from wordtex.config import DEFAULT_MACROS
from wordtex.latex_catalog import BUILTIN_ITEMS, build_catalog, suggest_closest_command
from wordtex.omml_engine import LatexSyntaxError, M_NS, OMMLEngine, W_NS, find_mml2omml_xsl

requires_office_xsl = pytest.mark.skipif(
    find_mml2omml_xsl() is None,
    reason="Microsoft Office MML2OMML.XSL is not installed in this CI environment",
)

ENGINE_MODES = [
    pytest.param(False, marks=requires_office_xsl, id="office_xsl"),
    pytest.param(True, id="builtin_python"),
]


def _omml(use_fallback_only: bool, tex: str, **kwargs) -> ET._Element:
    return OMMLEngine(use_fallback_only=use_fallback_only).latex_to_omml_element(tex, **kwargs)


def _text(root: ET._Element) -> str:
    return "".join(t.text or "" for t in root.iter(f"{{{M_NS}}}t")).replace("\u2061", "")


def _column_aligns(root: ET._Element) -> list[str]:
    out: list[str] = []
    for mc in root.iter(f"{{{M_NS}}}mc"):
        cnt = int(mc.find(f"{{{M_NS}}}mcPr/{{{M_NS}}}count").get(f"{{{M_NS}}}val"))
        jc = mc.find(f"{{{M_NS}}}mcPr/{{{M_NS}}}mcJc").get(f"{{{M_NS}}}val")
        out.extend([jc] * cnt)
    return out


# ---------------------------------------------------------------------------
# 1. Array column alignments beyond row 1's length
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_array_preserves_alignments_beyond_first_row(use_fallback_only):
    root = _omml(use_fallback_only, r"\begin{array}{lcr} a \\ d & e & f \end{array}", display=True)
    assert _column_aligns(root) == ["left", "center", "right"]


# ---------------------------------------------------------------------------
# 2. SI/qty/unit/num optional [...] options and short unit macros
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_si_newton_power_with_default_macros(use_fallback_only):
    for tex in (
        r"\unit{\square\N}", r"\unit{\square\N\per\m}",
        r"\unit{\mathrm{\unit{\square\N\per\m}}}",
        r"\SI{2}{\square\N\per\m}", r"\qty[mode=text]{2}{\square\N\per\m}",
    ):
        root = _omml(use_fallback_only, tex, macros=DEFAULT_MACROS)
        power = root.find(f".//{{{M_NS}}}sSup")
        assert power is not None
        assert _text(power.find(f"{{{M_NS}}}e")) == "N"
        assert _text(power.find(f"{{{M_NS}}}sup")) == "2"
    assert OMMLEngine.expand_macros(r"\SI{\N}{\N}+\N", DEFAULT_MACROS) == r"\SI{\mathbb{N}}{\N}+\mathbb{N}"
    with pytest.raises(LatexSyntaxError):
        _omml(use_fallback_only, r"\unit{\square\per\m}", macros=DEFAULT_MACROS)


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
@pytest.mark.parametrize("unit", ["m", "mV"])
def test_si_digit_macro_keeps_superscript(use_fallback_only, unit):
    key = "\\" + unit + "2"
    macros = {key: "\\" + unit + r"\squared"}
    root = _omml(use_fallback_only, rf"\unit{{{key}}}", macros=macros)
    power = root.find(f".//{{{M_NS}}}sSup")
    assert power is not None
    assert _text(power.find(f"{{{M_NS}}}e")) == unit
    assert _text(power.find(f"{{{M_NS}}}sup")) == "2"


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_si_macros_inside_formatted_groups(use_fallback_only):
    macros = {**DEFAULT_MACROS, r"\m": "m"}
    tex = r"\SI{2}{\mathrm{\N}\per\m}"
    assert OMMLEngine.expand_macros(tex, macros) == r"\SI{2}{\mathrm{\mathbb{N}}\per\m}"
    assert "m" in _text(_omml(use_fallback_only, tex, macros=macros))
    for group in ("mathrm", "mathbf", "text"):
        formatted = rf"\unit{{\{group}{{\m}}}}"
        literal = rf"\unit{{\{group}{{m}}}}"
        assert OMMLEngine.expand_macros(formatted, macros) == literal
        assert _text(_omml(use_fallback_only, formatted, macros=macros)) == _text(_omml(use_fallback_only, literal))


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_si_optional_args_and_short_unit_macros(use_fallback_only):
    for tex, must_have in (
        (r"\SI[per-mode=symbol]{9.8}{m/s^2}", ["9.8", "m", "s", "2"]),
        (r"\SI{9.8}{\m\per\s\squared}", ["9.8", "m", "s", "2"]),
        (r"\qty[mode=text]{5}{\kPa}", ["5", "kPa"]),
        (r"\unit[per-mode=symbol]{\kg\m\per\s\cubed}", ["kg", "m", "s", "3"]),
        (r"\num[group-separator={,}]{1.5e-3}", ["1.5", "10", "3"]),
        (r"\unit{\g\cm\mm\km\um\nm}", ["g", "cm", "mm", "km", "μ", "m", "nm"]),
        (r"\unit{\Hz\kHz\MHz\GHz\N\Pa\MPa}", ["Hz", "kHz", "MHz", "GHz", "N", "Pa", "MPa"]),
        (r"\unit{\J\kJ\W\kW\V\mV\A\mA\ohm\K\mol\rad}", ["J", "kJ", "W", "kW", "V", "mV", "A", "mA", "Ω", "K", "mol", "rad"]),
    ):
        root = _omml(use_fallback_only, tex)
        txt = _text(root)
        assert "\\" not in txt, f"Raw command leaked in {tex}: {txt!r}"
        for tok in must_have:
            assert tok in txt, f"{tok!r} missing in {txt!r} for {tex}"


# ---------------------------------------------------------------------------
# 3. Comments stripped before \text{ extraction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_unclosed_text_inside_comment_is_stripped(use_fallback_only):
    root = _omml(use_fallback_only, "a + 1 % \\text{unclosed\n + b")
    assert _text(root).replace(" ", "") == "a+1+b"

    pct_root = _omml(use_fallback_only, r"\text{50\% off}")
    assert "50%" in _text(pct_root)

    with pytest.raises(LatexSyntaxError, match="百分号"):
        _omml(use_fallback_only, "a + 50% + b")


# ---------------------------------------------------------------------------
# 4. _parse_column_spec enforces _COLUMN_LIMIT on non-* columns
# ---------------------------------------------------------------------------


def test_parse_column_spec_enforces_limit_for_plain_columns():
    assert len(OMMLEngine._parse_column_spec("l" * 256)) == 256
    with pytest.raises(LatexSyntaxError, match="256"):
        OMMLEngine._parse_column_spec("l" * 300)
    with pytest.raises(LatexSyntaxError, match="256"):
        OMMLEngine._parse_column_spec("c" * 257)
    with pytest.raises(LatexSyntaxError, match="256"):
        OMMLEngine._parse_column_spec("*{300}{l}")


# ---------------------------------------------------------------------------
# 5. _format_ce_arrow_label preserves space after punctuation before \text
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_ce_arrow_label_keeps_space_after_comma_before_text(use_fallback_only):
    assert r",\," in OMMLEngine._format_ce_arrow_label(r"300℃, \text{cat}")
    root = _omml(use_fallback_only, r"\ce{A ->[300℃, \text{cat}] B}")
    txt = _text(root)
    assert ",\u2009cat" in txt, repr(txt)


# ---------------------------------------------------------------------------
# 6. OMML -> LaTeX decompiler glitches
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_decompiler_operatorname_star_text_sin_and_limsup(use_fallback_only):
    eng = OMMLEngine(use_fallback_only=use_fallback_only)

    pkg_op = eng.build_word_openxml(r"\operatorname*{arg\,max}_{x} f(x)", display=True, embed_metadata=False)
    dec_op = eng.omml_to_latex_fallback(pkg_op)
    assert dec_op is not None and r"\operatorname*{arg\,max}_{x}" in dec_op, dec_op

    pkg_txt = eng.build_word_openxml(r"\text{sin}", embed_metadata=False)
    assert eng.omml_to_latex_fallback(pkg_txt) == r"\text{sin}"

    pkg_sin = eng.build_word_openxml(r"\sin x", embed_metadata=False)
    dec_sin = eng.omml_to_latex_fallback(pkg_sin)
    assert dec_sin is not None and dec_sin.startswith(r"\sin "), dec_sin

    synthetic_func = (
        f'<w:p xmlns:m="{M_NS}" xmlns:w="{W_NS}"><m:oMath>'
        "<m:func><m:fName><m:r><m:t>lim sup</m:t></m:r></m:fName>"
        "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:func>"
        "</m:oMath></w:p>"
    )
    assert eng.omml_to_latex_fallback(synthetic_func) == r"\limsup x"


# ---------------------------------------------------------------------------
# 7. suggest_closest_command excludes snippet-only triggers
# ---------------------------------------------------------------------------


def test_suggest_closest_command_excludes_snippet_only_triggers():
    excluded = {r"\pu", r"\bf", r"\rm", r"\norm", r"\sumi", r"\inti", r"\limn", r"\begin", r"\bmatrix"}
    for bad in (r"\put", r"\bfx", r"\rmx", r"\norma", r"\begn"):
        hint = suggest_closest_command(bad)
        assert hint not in excluded, f"{bad!r} suggested snippet-only {hint!r}"

    assert suggest_closest_command(r"\frax") == r"\frac"
    assert suggest_closest_command(r"\bmx") == r"\bm"
    assert suggest_closest_command(r"\zzmacr", build_catalog({r"\zzmacro": "x"})) == r"\zzmacro"


# ---------------------------------------------------------------------------
# 8. \begin catalog snippet previews cleanly
# ---------------------------------------------------------------------------


def test_all_builtin_catalog_snippets_including_begin_preview_cleanly():
    from wordtex.preview_renderer import heal_incomplete_latex

    begin_item = next(it for it in BUILTIN_ITEMS if it.trigger == r"\begin")
    healed = heal_incomplete_latex(begin_item.snippet, snippet_placeholders=True)
    OMMLEngine.latex_to_mathml(healed)

    for item in BUILTIN_ITEMS:
        h = heal_incomplete_latex(item.snippet, snippet_placeholders=True)
        if h:
            OMMLEngine.latex_to_mathml(h)
