"""Regression tests for engine, fallback, and preview P0/P1 fixes."""

from __future__ import annotations

import lxml.etree as ET
import pytest

from wordtex.omml_engine import M_NS, OMMLEngine, W_NS, find_mml2omml_xsl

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


def _count(root: ET._Element, tag: str) -> int:
    return len(list(root.iter(f"{{{M_NS}}}{tag}")))


def _joined_text(root: ET._Element) -> str:
    return "".join(t.text or "" for t in root.iter(f"{{{M_NS}}}t")).replace("\u2061", "").replace("\u2009", "")


# ---------------------------------------------------------------------------
# P0 #1: Stale parent_map in _promote_inline_display_style
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
@pytest.mark.parametrize("strip_strut", [False, True])
def test_nested_big_operators_inline_display_style(use_fallback_only, strip_strut):
    cases = [
        (r"\sum_{i=1}^{n} \sum_{j=1}^{m} a_{ij}", 2, 2, ["a", "i", "j", "m", "n"]),
        (r"\sum_{i=1}^{n} \prod_{j=1}^{m} x_{ij}", 2, 2, ["x", "i", "j", "m", "n"]),
        (r"\sum_{i=1}^{n} \sum_{j=1}^{m} \sum_{k=1}^{p} a_{ijk}", 3, 3, ["a", "i", "j", "k", "m", "n", "p"]),
        (r"\sum_{i=1}^{n} \int_{0}^{1} f(x)\,dx", 1, 1, ["f", "x", "0", "1"]),
        (r"\int_{0}^{1} \sum_{j=1}^{m} a_j\,dx", 1, 1, ["a", "j", "0", "1"]),
    ]
    for tex, exp_low, exp_upp, expected_tokens in cases:
        root = _omml(
            use_fallback_only,
            tex,
            display=False,
            display_math_style=True,
            strip_nary_height_strut=strip_strut,
        )
        assert _count(root, "phant") == 0, tex
        assert (_count(root, "limLow"), _count(root, "limUpp")) == (exp_low, exp_upp), tex
        txt = _joined_text(root)
        for tok in expected_tokens:
            assert tok in txt, f"{tok!r} missing from {txt!r} for {tex}"

    # An operator nested inside a subscript stays compact (not promoted to limLow/limUpp)
    sub_root = _omml(
        use_fallback_only,
        r"\sum_{k=\sum_{i=1}^{m} i}^{n} x_k",
        display=False,
        display_math_style=True,
        strip_nary_height_strut=strip_strut,
    )
    assert (_count(sub_root, "limLow"), _count(sub_root, "limUpp")) == (1, 1)


# ---------------------------------------------------------------------------
# P1 #8: has_explicit_displaystyle / tag_dfrac after macro expansion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_macros_expanding_to_dfrac_or_displaystyle_keep_sizing(use_fallback_only):
    macros = {
        r"\myfrac": r"\dfrac",
        r"\outerfrac": r"\myfrac",
        r"\myds": r"\displaystyle",
    }

    def _num_sz(tex: str) -> str:
        root = _omml(use_fallback_only, tex, macros=macros, display=False, font_size_pt=12.0)
        sz = root.find(f".//{{{M_NS}}}f/{{{M_NS}}}num//{{{W_NS}}}sz")
        assert sz is not None, tex
        return sz.get(f"{{{W_NS}}}val")

    assert _num_sz(r"\myfrac{1}{2}") == "34"
    assert _num_sz(r"$\myfrac{1}{2}$") == "34"
    assert _num_sz(r"\outerfrac{1}{2}") == "34"
    assert _num_sz(r"\myds \frac{1}{2}") == "34"
    assert _num_sz(r"\frac{1}{2}") == "24"

    int_root = _omml(use_fallback_only, r"\myds \int_{0}^{1} x\,dx", macros=macros, display=False, font_size_pt=12.0)
    grow = int_root.find(f".//{{{M_NS}}}naryPr/{{{M_NS}}}grow")
    assert grow is not None and grow.get(f"{{{M_NS}}}val") == "1"


# ---------------------------------------------------------------------------
# P1 #12: _promote_inline_display_style respects \nolimits (limLoc="subSup")
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_inline_display_style_respects_nolimits(use_fallback_only):
    for tex in (
        r"\sum\nolimits_{i=1}^{n} x_i",
        r"\prod\nolimits_{i=1}^{n} x_i",
        r"\bigcup\nolimits_{i=1}^{n} A_i",
    ):
        root = _omml(use_fallback_only, tex, display=False, display_math_style=True)
        assert (_count(root, "limLow"), _count(root, "limUpp")) == (0, 0), tex
        nary_pr = root.find(f".//{{{M_NS}}}naryPr")
        assert nary_pr is not None, tex
        lim_loc = nary_pr.find(f"{{{M_NS}}}limLoc")
        assert lim_loc is not None and lim_loc.get(f"{{{M_NS}}}val") == "subSup", tex
        grow = nary_pr.find(f"{{{M_NS}}}grow")
        assert grow is not None and grow.get(f"{{{M_NS}}}val") == "1", tex

    # Control: without \nolimits, inline display-math mode still stacks limits
    stacked = _omml(use_fallback_only, r"\sum_{i=1}^{n} x_i", display=False, display_math_style=True)
    assert (_count(stacked, "limLow"), _count(stacked, "limUpp")) == (1, 1)

    # Mixed nested: outer keeps side limits, inner still promotes to stacked limits
    mixed = _omml(use_fallback_only, r"\sum\nolimits_{i=1}^{n} \sum_{j=1}^{m} a_{ij}", display=False, display_math_style=True)
    assert (_count(mixed, "limLow"), _count(mixed, "limUpp")) == (1, 1)


# ---------------------------------------------------------------------------
# P1 #13: CFF accent fixes apply in builtin_python mode too
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_cff_accents_fixed_in_both_modes(use_fallback_only):
    positive_width = {
        r"\hat{x}": "\u02c6",
        r"\tilde{x}": "\u02dc",
        r"\breve{x}": "\u02d8",
        r"\check{x}": "\u02c7",
        r"\mathring{x}": "\u02da",
    }
    for tex, expected_chr in positive_width.items():
        root = _omml(use_fallback_only, tex, math_font="Latin Modern Math")
        chr_el = root.find(f".//{{{M_NS}}}accPr/{{{M_NS}}}chr")
        assert chr_el is not None, tex
        assert chr_el.get(f"{{{M_NS}}}val") == expected_chr, tex

    gpos_marks = {
        r"\vec{x}": "\u20d7",
        r"\overleftarrow{x}": "\u20d6",
        r"\dot{x}": "\u0307",
        r"\ddot{x}": "\u0308",
        r"\dddot{x}": "\u20db",
        r"\ddddot{x}": "\u20dc",
        r"\grave{x}": "\u0300",
        r"\acute{x}": "\u0301",
    }
    for tex, expected_mark in gpos_marks.items():
        root = _omml(use_fallback_only, tex, math_font="Latin Modern Math")
        assert _count(root, "acc") == 0, f"<m:acc> left unfixed for {tex}"
        texts = [t.text or "" for t in root.iter(f"{{{M_NS}}}t")]
        assert f"x{expected_mark}" in texts, f"Expected x{expected_mark!r} in {texts!r} for {tex}"

    # Cambria Math stays untouched (no rewrite to GPOS combining run)
    cambria = _omml(use_fallback_only, r"\vec{x}", math_font="Cambria Math")
    assert _count(cambria, "acc") == 1


# ---------------------------------------------------------------------------
# P1 #14: Upright uppercase Greek in builtin_python fallback
# ---------------------------------------------------------------------------


def test_builtin_python_uppercase_greek_is_upright():
    commands = (
        r"\Gamma", r"\Delta", r"\Theta", r"\Lambda", r"\Xi",
        r"\Pi", r"\Sigma", r"\Upsilon", r"\Phi", r"\Psi", r"\Omega",
    )
    for cmd in commands:
        root = _omml(True, cmd)
        run = root.find(f".//{{{M_NS}}}r")
        assert run is not None, cmd
        sty = run.find(f"{{{M_NS}}}rPr/{{{M_NS}}}sty")
        assert sty is not None and sty.get(f"{{{M_NS}}}val") == "p", cmd

    # Explicit italic and lowercase Greek stay italic
    for cmd in (r"\mathit{\Gamma}", r"\gamma"):
        root = _omml(True, cmd)
        sty = root.find(f".//{{{M_NS}}}r/{{{M_NS}}}rPr/{{{M_NS}}}sty")
        assert sty is not None and sty.get(f"{{{M_NS}}}val") == "i", cmd


# ---------------------------------------------------------------------------
# P1 #15: No empty script base for \unit{\celsius}/\degree/\fahrenheit/\square\mathrm{m}
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_si_units_emit_no_empty_script_base(use_fallback_only):
    from wordtex.omml_engine import LatexSyntaxError

    cases = [
        (r"\unit{\celsius}", ["∘", "C"]),
        (r"\unit{\degreeCelsius}", ["∘", "C"]),
        (r"\unit{\fahrenheit}", ["∘", "F"]),
        (r"\unit{\degree}", ["∘"]),
        (r"\SI{25}{\celsius}", ["25", "∘", "C"]),
        (r"\unit{\square\mathrm{m}}", ["m", "2"]),
        (r"\unit{\cubic\mathrm{cm}}", ["cm", "3"]),
        (r"\unit{\square\mathrm{m}\per\second}", ["m", "2", "s"]),
        (r"\unit{\square m}", ["m", "2"]),
    ]
    for tex, expected_tokens in cases:
        root = _omml(use_fallback_only, tex)
        for tag in ("sSup", "sSub", "sSubSup"):
            for script in root.iter(f"{{{M_NS}}}{tag}"):
                e_el = script.find(f"{{{M_NS}}}e")
                assert e_el is not None and not OMMLEngine._is_omml_arg_empty(e_el), (
                    f"Empty <m:e> base inside <m:{tag}> for {tex}: {ET.tostring(root, encoding='unicode')}"
                )
        txt = _joined_text(root)
        assert "\\" not in txt, f"Raw command leaked for {tex}: {txt!r}"
        for tok in expected_tokens:
            assert tok in txt, f"{tok!r} missing from {txt!r} for {tex}"

    # Verify \unit{\square\mathrm{m}} places 'm' as the base of superscript '2'
    sq_root = _omml(use_fallback_only, r"\unit{\square\mathrm{m}}")
    ssup = sq_root.find(f".//{{{M_NS}}}sSup")
    assert ssup is not None
    assert _joined_text(ssup.find(f"{{{M_NS}}}e")) == "m"
    assert _joined_text(ssup.find(f"{{{M_NS}}}sup")) == "2"

    # Verify \unit{\square\mathrm{m}\per\second} preserves m^2 / s (linear <m:f> in XSLT or slash in fallback)
    per_root = _omml(use_fallback_only, r"\unit{\square\mathrm{m}\per\second}")
    frac = per_root.find(f".//{{{M_NS}}}f")
    if frac is not None:
        assert _joined_text(frac.find(f"{{{M_NS}}}num")) == "m2"
        assert _joined_text(frac.find(f"{{{M_NS}}}den")) == "s"
    else:
        assert _joined_text(per_root) == "m2/s"

    # Dangling \square emits no empty base superscript (normalizes to empty)
    assert OMMLEngine._format_si_unit(r"\square") == ""
    with pytest.raises(LatexSyntaxError):
        _omml(use_fallback_only, r"\unit{\square}")


# ---------------------------------------------------------------------------
# P1 #16: Missing stretchy delimiters and \overleftrightarrow in preview
# ---------------------------------------------------------------------------


def _count_ink_pixels(img) -> int:
    count = 0
    for y in range(img.height()):
        for x in range(img.width()):
            if img.pixelColor(x, y).alpha() > 0:
                count += 1
    return count


def test_preview_draws_missing_delimiters_and_overleftrightarrow():
    from PyQt5.QtGui import QColor, QImage, QPainter
    from wordtex import preview_renderer

    color = QColor(0, 0, 0, 255)
    for delim in ("⟦", "⟧", "⟮", "⟯", "⌜", "⌝", "⌞", "⌟"):
        img = QImage(32, 64, QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor(0, 0, 0, 0))
        p = QPainter(img)
        preview_renderer._draw_stretchy_delimiter(p, delim, 4.0, 4.0, 56.0, 2.0, color, 14.0)
        p.end()
        assert _count_ink_pixels(img) > 0, f"Delimiter {delim!r} rendered 0 px"

    for arrow in ("↔", "⟷"):
        img = QImage(48, 20, QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor(0, 0, 0, 0))
        p = QPainter(img)
        preview_renderer._draw_horizontal_accent(p, arrow, 2.0, 2.0, 44.0, 14.0, 2.0, color)
        p.end()
        assert _count_ink_pixels(img) > 0, f"Accent {arrow!r} rendered 0 px"

    # End-to-end render check via render_latex_preview_image
    from PyQt5.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    assert _app is not None

    base_frac, base_err = preview_renderer.render_latex_preview_image(r"\frac{a}{b}")
    assert base_err is None and base_frac is not None
    base_ink = _count_ink_pixels(base_frac)
    for tex in (
        r"\left\llbracket \frac{a}{b} \right\rrbracket",
        r"\left\lgroup \frac{a}{b} \right\rgroup",
        r"\left\ulcorner \frac{a}{b} \right\urcorner",
        r"\left\llcorner \frac{a}{b} \right\lrcorner",
    ):
        img, err = preview_renderer.render_latex_preview_image(tex)
        assert err is None and img is not None, f"{tex}: {err}"
        assert _count_ink_pixels(img) > base_ink, f"Preview delimiters missing for {tex}"

    base_ab, err1 = preview_renderer.render_latex_preview_image("AB")
    over_ab, err2 = preview_renderer.render_latex_preview_image(r"\overleftrightarrow{AB}")
    assert err1 is None and err2 is None and base_ab is not None and over_ab is not None
    assert _count_ink_pixels(over_ab) > _count_ink_pixels(base_ab)
