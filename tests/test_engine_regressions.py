"""Regression tests for silent formula corruption, preview/insert mismatches and decompiler round-trips."""

import re
import time

import lxml.etree as ET
import pytest

from wordtex.config import DEFAULT_MACROS
from wordtex.latex_catalog import BUILTIN_ITEMS, synthesize_dynamic_completions
from wordtex.omml_engine import M_NS, W_NS, OMMLEngine, find_mml2omml_xsl

ENGINES = [
    pytest.param(
        False,
        marks=pytest.mark.skipif(find_mml2omml_xsl() is None, reason="MML2OMML.XSL is not installed"),
        id="office_xsl",
    ),
    pytest.param(True, id="builtin_python"),
]


@pytest.fixture(params=ENGINES)
def eng(request):
    return OMMLEngine(use_fallback_only=request.param)


@pytest.fixture(scope="module")
def qapp():
    """The offscreen platform has no fonts: load the bundled one so images really contain glyphs."""
    from PyQt5.QtGui import QFontDatabase
    from PyQt5.QtWidgets import QApplication

    from wordtex import preview_renderer
    from wordtex.config import bundled_font_path

    app = QApplication.instance() or QApplication([])
    font_path = bundled_font_path("Latin Modern Math")
    assert font_path is not None and QFontDatabase.addApplicationFont(str(font_path)) >= 0
    preview_renderer._PREVIEW_MATH_CHAIN_BOX[0] = None
    img = preview_renderer.render_latex_preview_image("x")[0]
    assert any(img.pixelColor(x, y).alpha() for x in range(img.width()) for y in range(img.height()))
    yield app


def m(tag):
    return f"{{{M_NS}}}{tag}"


def compile_(eng, tex, **kw):
    kw.setdefault("macros", DEFAULT_MACROS)
    kw.setdefault("display", True)
    return eng.latex_to_omml_element(tex, **kw)


def text(root):
    return "".join(t.text or "" for t in root.iter(m("t"))).replace("\u2061", "")


def rows(root):
    """Row count of the first multi-row structure (`<m:m>` or `<m:eqArr>`)."""
    for el in root.iter(m("m"), m("eqArr")):
        return len(el.findall(m("mr")) or el.findall(m("e")))
    return 0


def delims(root):
    out = []
    for d in root.iter(m("d")):
        pr = d.find(m("dPr"))
        beg, end = pr.find(m("begChr")), pr.find(m("endChr"))
        out.append((
            "(" if beg is None else beg.get(m("val")),
            ")" if end is None else end.get(m("val")),
        ))
    return out


def syntax_error():
    from wordtex.omml_engine import LatexSyntaxError

    return LatexSyntaxError


# --------------------------------------------------------------------------- 1. macros vs row breaks


@pytest.mark.parametrize(
    "tex",
    [r"a\\R", r"a\\T&R", r"a\\omega", r"a\\o", r"\begin{pmatrix}R&T\\T&R\end{pmatrix}"],
)
def test_expand_macros_never_touches_row_breaks(tex):
    assert OMMLEngine.expand_macros(tex, DEFAULT_MACROS) == tex


def test_expand_macros_after_real_row_break_and_nested():
    assert OMMLEngine.expand_macros(r"a\\\R", DEFAULT_MACROS) == r"a\\\mathbb{R}"
    macros = {r"\outerlong": r"\in x", r"\in": r"\alpha", r"\sh": r"\outerlong", r"\hel4": "He"}
    assert OMMLEngine.expand_macros(r"\outerlong", macros) == r"\alpha x"
    assert OMMLEngine.expand_macros(r"\sh", macros) == r"\alpha x"
    assert OMMLEngine.expand_macros(r"\hel4x", macros) == "Hex"


def test_expand_macros_recursion_terminates():
    assert OMMLEngine.expand_macros(r"\vec x", {r"\vec": r"\mathbf{\vec}"}) == r"\mathbf{\vec} x"
    swap = {r"\phi": r"\varphi", r"\varphi": r"\phi"}
    assert OMMLEngine.expand_macros(r"\phi\varphi", swap) == r"\varphi\phi"
    names = [rf"\m{chr(97 + i)}" for i in range(20)]
    bomb = {n: "".join(names) for n in names}
    started = time.perf_counter()
    OMMLEngine.expand_macros(names[0], bomb)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    "tex, expected, n_rows",
    [
        (r"\begin{pmatrix}R&T\\T&R\end{pmatrix}", "RTTR", 2),
        (r"\begin{bmatrix}A&B\\C&D\end{bmatrix}", "ABCD", 2),
        (r"\begin{matrix}a\\o\end{matrix}", "ao", 2),
        (r"\begin{matrix}a\\bm\end{matrix}", "abm", 2),
        (r"\begin{matrix}a\\dd\end{matrix}", "add", 2),
    ],
)
def test_matrix_rows_starting_with_macro_letters(eng, tex, expected, n_rows):
    root = compile_(eng, tex)
    assert text(root) == expected
    assert rows(root) == n_rows


# --------------------------------------------------------------------------- 2. empty delimiters


@pytest.mark.parametrize("display", [True, False])
@pytest.mark.parametrize(
    "tex, expected, delim",
    [
        (r"\left.\begin{array}{l}a\\b\end{array}\right\}", "ab", ("", "}")),
        (r"x=\left.\begin{array}{ll}a&b\\c&d\end{array}\right\}+1", "x=abcd+1", ("", "}")),
        (r"\left.\begin{matrix}a\\b\end{matrix}\right|", "ab", ("", "|")),
        (r"\left.\frac{a}{b}\right|_{x=0}", "abx=0", ("", "|")),
        (r"\left\{\frac{a}{b}\right.", "ab", ("{", "")),
        (r"\left.\frac{a}{b}\right|_{0}^{1}+c", "ab01+c", ("", "|")),
    ],
)
def test_one_sided_delimiters_keep_content_and_stretch(eng, tex, expected, delim, display):
    root = compile_(eng, tex, display=display)
    assert text(root) == expected
    assert delims(root) == [delim]


def test_middle_delimiter(eng):
    root = compile_(eng, r"\left(\frac{a}{b}\middle|c\right)")
    assert delims(root) == [("(", ")")]
    assert len(next(root.iter(m("d"))).findall(m("e"))) == 2
    assert text(root) == "abc"


@pytest.mark.parametrize(
    "tex, delim",
    [
        (r"\left<\frac{a}{b}\right>", ("\u27e8", "\u27e9")),
        (r"\left\lbrace\frac{a}{b}\right\rbrace", ("{", "}")),
        (r"\left\lbrack\frac{a}{b}\right\rbrack", ("[", "]")),
        (r"\left\lvert\frac{a}{b}\right\rvert", ("|", "|")),
        (r"\bigl< a b \bigr>", ("\u27e8", "\u27e9")),
    ],
)
def test_delimiter_aliases(eng, tex, delim):
    root = compile_(eng, tex)
    assert delims(root) == [delim]
    assert text(root) == "ab"


# --------------------------------------------------------------------------- 3 / 8. unbraced arguments


@pytest.mark.parametrize(
    "short, full",
    [
        (r"\sqrt\frac{1}{2}", r"\sqrt{\frac{1}{2}}"),
        (r"\sqrt\frac12", r"\sqrt{\frac{1}{2}}"),
        (r"\sqrt\mathbf{x}", r"\sqrt{\mathbf{x}}"),
        (r"\sqrt[3]\frac12", r"\sqrt[3]{\frac{1}{2}}"),
        (r"\sqrt2", r"\sqrt{2}"),
        (r"\sqrt x", r"\sqrt{x}"),
        (r"\frac\mathrm{d}{x}", r"\frac{\mathrm{d}}{x}"),
        (r"\frac{dy}\mathrm{dx}", r"\frac{dy}{\mathrm{dx}}"),
        (r"\frac\text{a}{b}", r"\frac{\text{a}}{b}"),
        (r"\frac\pi8", r"\frac{\pi}{8}"),
        (r"\frac5{12}", r"\frac{5}{12}"),
        (r"\frac ab", r"\frac{a}{b}"),
        (r"\frac{\sqrt2}2", r"\frac{\sqrt{2}}{2}"),
        (r"\frac\sqrt2\frac12", r"\frac{\sqrt{2}}{\frac{1}{2}}"),
        (r"\cfrac\pi2", r"\cfrac{\pi}{2}"),
        (r"\binom nk", r"\binom{n}{k}"),
    ],
)
def test_unbraced_arguments_equal_braced(eng, qapp, short, full):
    from wordtex.preview_renderer import render_latex_preview_image

    assert ET.tostring(compile_(eng, short)) == ET.tostring(compile_(eng, full))
    assert render_latex_preview_image(short)[0] == render_latex_preview_image(full)[0]


@pytest.mark.parametrize(
    "short, full",
    [(r"\dfrac12", r"\dfrac{1}{2}"), (r"\dfrac\pi2", r"\dfrac{\pi}{2}"), (r"\dfrac ab", r"\dfrac{a}{b}")],
)
def test_unbraced_dfrac_is_scaled_inline(eng, short, full):
    a, b = (ET.tostring(compile_(eng, t, display=False)).decode() for t in (short, full))
    assert a == b
    assert 'w:sz w:val="34"' in a or 'val="34"' in a


# --------------------------------------------------------------------------- 4. SI units


@pytest.mark.parametrize(
    "tex, expected",
    [
        (r"\SI{5}{\kilo\meter}", "5km"),
        (r"\SI{5}{\milli\second}", "5ms"),
        (r"\SI{5}{\centi\metre}", "5cm"),
        (r"\SI{300}{\nano\meter}", "300nm"),
        (r"\SI{1}{\mega\hertz}", "1MHz"),
        (r"\SI{1}{\kilo\ohm}", "1kΩ"),
        (r"\SI{5}{\micro\meter}", "5μm"),
        (r"\unit{\kilo\gram}", "kg"),
        (r"\unit{\kilogram}", "kg"),
        (r"\unit{\kilo\gram\per\cubic\meter}", "kg/m3"),
        (r"\unit{\square\meter}", "m2"),
        (r"\unit{\cubic\centi\meter}", "cm3"),
        (r"\unit{m/s\squared}", "m/s2"),
        (r"\SI{25}{\celsius}", "25∘C"),
        (r"\SI{9.8}{m/s^2}", "9.8m/s2"),
    ],
)
def test_si_prefix_and_unit_combinations(eng, tex, expected):
    root = compile_(eng, tex)
    got = re.sub(r"[\s\u2009\u00a0]", "", text(root))
    if "/" in expected and "/" not in got:  # Office emits a linear <m:f> instead of a literal slash
        assert next(root.iter(m("type"))).get(m("val")) == "lin"
        expected = expected.replace("/", "")
    assert got == expected


def test_si_powers_are_superscripts_and_adjacent_units_are_separated(eng):
    assert len(list(compile_(eng, r"\unit{\cubic\meter}").iter(m("sSup")))) == 1
    assert "m\u2009s" in text(compile_(eng, r"\unit{\meter\second}"))


# --------------------------------------------------------------------------- 5. syntax errors


@pytest.mark.parametrize("tex", [r"\undefinedcmd x", r"x+\frax{a}{b}", r"\text{a \undefinedcmd b}", r"\SI{5}{\foobar}"])
def test_unknown_commands_raise(eng, tex):
    with pytest.raises(syntax_error(), match="未知命令"):
        compile_(eng, tex)


def test_unknown_command_suggests_macros_and_is_value_error(eng):
    with pytest.raises(ValueError, match=r"\\frax.*\\frac"):
        compile_(eng, r"\frax{1}{2}")
    with pytest.raises(ValueError, match=r"\\zzmacro"):
        compile_(eng, r"\zzmacr", macros={r"\zzmacro": "x"})


@pytest.mark.parametrize(
    "tex",
    [
        "", "a & b", "x^{a}^{b}", "x_a_b", r"\frac", r"\sqrt", r"\left(a", "50% + x", "a\x01b",
        r"\begin{matrix}a", r"\begin{foo}a\\b\end{foo}", r"\middle|", r"\begin{matrix", "{",
        r"\frac{1}{" * 400 + "x" + "}" * 400,
    ],
)
def test_bad_input_only_raises_readable_chinese_errors(eng, tex):
    try:
        compile_(eng, tex)
    except syntax_error() as exc:
        assert re.search(r"[\u4e00-\u9fff]", str(exc))
        assert "xml" not in str(exc).lower() and "Error" not in str(exc)
    else:
        assert tex == r"\left(a"  # healed on purpose


def test_label_is_ignored_and_backslash_is_allowed(eng):
    assert text(compile_(eng, r"\label{eq:a}x=1")) == "x=1"
    assert text(compile_(eng, r"A \backslash B")) in ("A\\B", "A∖B")


def test_all_shipped_content_compiles_without_false_positives(eng, qapp):
    from wordtex.preview_renderer import render_latex_preview_image

    samples = [
        re.sub(r"\$(\d+)", lambda k: "abcdefgh"[int(k[1]) % 8],
               re.sub(r"\$\{\d+:([^{}]*)\}", r"\1", it.snippet.replace("$0", "")))
        for it in [
            *BUILTIN_ITEMS,
            *(i for n in ("bmat34", "pmat23", "vmat33", "Bmat22", "cases3", "aligned3", "iden4")
              for i in synthesize_dynamic_completions(n)),
        ]
    ]
    samples += [f"x{name}" for name in DEFAULT_MACROS]
    samples += [
        r"\ce{H2O + SO3 -> H2SO4}", r"\ce{N2 + 3H2 <=>[高温][催化剂] 2NH3}", r"\ce{A ->[\Delta] B}",
        r"\ce{A ->[\text{加热 50\%}] B}", r"\text{中文 abc, 1/2 (x_1) a^b "+"\"" + r"q'}",
    ]
    for tex in samples:
        try:
            compile_(eng, tex)
        except ValueError as exc:
            pytest.fail(f"{tex!r}: {exc}")
        img, err = render_latex_preview_image(tex, macros=DEFAULT_MACROS)
        assert err is None and (img is not None or not tex.strip()), (tex, err)


# --------------------------------------------------------------------------- 6. environments and text


@pytest.mark.parametrize(
    "tex, expected, n_rows",
    [
        (r"\begin{gather}a=1\\b=2\end{gather}", "a=1b=2", 2),
        (r"\begin{gather*}a=1\\b=2\end{gather*}", "a=1b=2", 2),
        (r"\begin{gathered}a\\b\\c\end{gathered}", "abc", 3),
        (r"\begin{multline}a\\b\end{multline}", "ab", 2),
        (r"\begin{rcases}a&b\\c&d\end{rcases}", "abcd", 2),
        (r"\begin{dcases}a&b\\c&d\end{dcases}", "abcd", 2),
        (r"\begin{eqnarray}a&=&b\\c&=&d\end{eqnarray}", "a=bc=d", 2),
        (r"\begin{alignat}{2}a&=b\\c&=d\end{alignat}", "a=bc=d", 2),
        (r"\begin{alignedat}{2}a&=b\\c&=d\end{alignedat}", "a=bc=d", 2),
        (r"\begin{equation}\begin{aligned}[t]a&=b\\c&=d\end{aligned}\end{equation}", "a=bc=d", 2),
        (r"\begin{align}a&=b\nonumber\\c&=d\label{e}\end{align}", "a=bc=d", 2),
        (r"\begin{matrix}a\\[4pt]b\end{matrix}", "ab", 2),
        (r"\begin{cases}a\\[ -0.5 em ]b\end{cases}", "ab", 2),
        (r"\begin{matrix}a\\[1]\end{matrix}", "a[1]", 2),
    ],
)
def test_multiline_environments(eng, tex, expected, n_rows):
    root = compile_(eng, tex)
    assert text(root) == expected
    assert rows(root) == n_rows


@pytest.mark.parametrize(
    "tex, expected",
    [
        (r"\text{50\%}", "50%"),
        (r"\text{%x}", "%x"),
        (r"\text{R\&D}", "R&D"),
        (r"\text{a & b}", "a & b"),
        (r"\text{a<b}", "a<b"),
        (r"\text{\$10}", "$10"),
        (r"\text{A\_B\#\{1\}}", "A_B#{1}"),
        (r"\text{a{b}c}", "abc"),
        (r"\text{if $x_1>0$ then}", "if x1>0 then"),
        (r"\textbf{R\&D}", "R&D"),
        (r"\text{\textbf{R}\&D}", "R&D"),
        (r"\text{angle \alpha}", "angle α"),
        (r'\text{Schr\"odinger}', "Schrödinger"),
        (r"\mathrm{kg\,m}", "kg\u2009m"),
        (r"\mathrm{x_1}", "x1"),
        (r"\& \% \# \$", "&%#$"),
    ],
)
def test_text_escapes(eng, tex, expected):
    root = compile_(eng, tex)
    assert text(root).replace("\u00a0", " ") == expected


def test_percent_comment_before_newline_is_dropped(eng):
    assert text(compile_(eng, "a % note\n+ b")) == "a+b"
    with pytest.raises(syntax_error(), match=r"\\%"):
        compile_(eng, "50% + x")


# --------------------------------------------------------------------------- 7. preview parity


@pytest.mark.parametrize(
    "tex, strikes", [(r"\cancel{x}", {"strikeBLTR"}), (r"\xcancel{x}", {"strikeBLTR", "strikeTLBR"}), (r"\boxed{x}", set())]
)
def test_enclosures_are_inserted_like_the_preview_draws_them(eng, tex, strikes):
    box = next(compile_(eng, tex).iter(m("borderBox")))
    tags = {ET.QName(el).localname for el in box.find(m("borderBoxPr"))}
    assert {t for t in tags if t.startswith("strike")} == strikes
    assert ("hideTop" in tags) == bool(strikes)


def test_preview_draws_enclosures_and_hides_phantoms(qapp):
    from wordtex.preview_renderer import render_latex_preview_image as render

    plain = render("x")[0]
    seen = [plain]
    for tex in (r"\boxed{x}", r"\cancel{x}", r"\bcancel{x}", r"\xcancel{x}"):
        img, err = render(tex)
        assert err is None and all(img != other for other in seen), tex
        seen.append(img)
    ph, full = render(r"\phantom{x}y")[0], render("xy")[0]
    assert ph != full and abs(ph.width() - full.width()) <= 1


def test_preview_keeps_escaped_dollar_and_shared_delimiters(qapp):
    from wordtex.preview_renderer import heal_incomplete_latex
    from wordtex.preview_renderer import render_latex_preview_image as render

    assert heal_incomplete_latex(r"\$10") == r"\$10"
    assert heal_incomplete_latex(r"\frac{$1}{$2}") == r"\frac{□}{□}"
    assert heal_incomplete_latex(r"a\\$1") == r"a\\□"
    ref = render(r"\left|\frac{a}{b}\right|")[0]
    assert render(r"\left\lvert\frac{a}{b}\right\rvert")[0] == ref
    assert render(r"\left<\frac{a}{b}\right>")[0] == render(r"\left\langle\frac{a}{b}\right\rangle")[0]
    assert render(r"\left\lbrace\frac{a}{b}\right\rbrace")[0] == render(r"\left\{\frac{a}{b}\right\}")[0]


@pytest.mark.parametrize(
    "tex", [r"\undefinedcmd x", r"\text{\undefinedcmd}", "a & b", "x^{a}^{b}", r"\begin{foo}a\\b\end{foo}"]
)
def test_preview_and_insert_report_the_same_error(eng, qapp, tex):
    from wordtex.preview_renderer import render_latex_preview_image

    with pytest.raises(syntax_error()) as exc:
        compile_(eng, tex)
    img, err = render_latex_preview_image(tex, macros=DEFAULT_MACROS)
    assert img is None and err == str(exc.value)


# --------------------------------------------------------------------------- 8. long formulas


@pytest.mark.parametrize("tex, tail", [("x+" * 1000 + "x", "x"), (r"\sum_{i} x_i (a+b)+" * 150 + "1", "1")])
def test_long_formula_stays_fast_and_complete(eng, tex, tail):
    started = time.perf_counter()
    got = text(compile_(eng, tex))
    assert time.perf_counter() - started < 5
    assert got.count("+") == tex.count("+") and got.endswith(tail)


@pytest.mark.skipif(find_mml2omml_xsl() is None, reason="MML2OMML.XSL is not installed")
@pytest.mark.parametrize(
    "unit",
    ["x+", r"\sum_{i=1}^{n} x_i + ", r"(a+b)/c=", r"\int_0^1 f\,\mathrm{d}x-", r"\sin x + |y| ,", r"[a,b)+\frac12 +"],
)
def test_row_chunking_does_not_change_office_output(monkeypatch, unit):
    eng = OMMLEngine()

    def shape(root):
        """OMML structure with adjacent plain runs merged (run splitting is not visible in Word)."""
        def walk(el):
            out = []
            for ch in el:
                tag = ET.QName(ch).localname
                if tag == "r":
                    pr = ch.find(m("rPr"))
                    key = ET.tostring(pr) if pr is not None else b""
                    if out and out[-1][0] == ("r", key):
                        out[-1] = (("r", key), out[-1][1] + text(ch))
                    else:
                        out.append((("r", key), text(ch)))
                elif not tag.endswith("Pr"):
                    out.append((tag, walk(ch)))
            return out
        return walk(root)

    chunked = shape(compile_(eng, unit * 30 + "z"))
    monkeypatch.setattr(OMMLEngine, "_chunk_long_rows", staticmethod(lambda root: None))
    assert chunked == shape(compile_(eng, unit * 30 + "z"))


# --------------------------------------------------------------------------- 9. decompiler


@pytest.mark.parametrize("display", [True, False])
@pytest.mark.parametrize(
    "tex",
    [
        r"50\%", r"\text{R\&D 50\%}", r"\$10+\#+\&", r"\left\{1,2\right\}", r"\sin x", r"\ln x", r"\lim_{x\to 0} f",
        r"\limsup_{n} a", r"\operatorname{rank} A", r"\operatorname{arg\,max}_{x} f", r"\boxed{x}", r"\cancel{x}",
        r"\hat{x}", r"\vec{v}", r"\dot{x}", r"\ddot{x}", r"\acute{a}", r"\grave{a}", r"\breve{a}", r"\check{a}",
        r"\tilde{x}", r"\bar{x}", r"\mathring{a}", r"\widehat{AB}", r"\overrightarrow{AB}", r"\overline{AB}",
        r"\hat{\mathbf{x}}", r"\mathrm{d}x", r"\mathbf{x}", r"\mathbb{R}", r"\mathcal{L}", r"\mathfrak{g}",
        r"\text{abc def}", r"\binom{n}{k}", r"{}^{4}_{2}\mathrm{He}", r"\left.\frac{a}{b}\right|_{x=0}",
        r"\left\langle a \right\rangle", r"\left(a\middle|b\right)", r"\begin{cases}a&b\\c&d\end{cases}",
        r"\begin{matrix}a\\b\end{matrix}", r"\overset{a}{=}", r"f'(x)", r"\overbrace{a+b}^{n}", r"\sum_{i=1}^{n} x_i",
        r"\ce{SO4^2-}", r"A \backslash B",
    ],
)
def test_decompiled_source_reproduces_the_same_formula(eng, tex, display):
    kw = dict(macros=None, display=display, embed_metadata=False)
    first = eng.build_word_openxml(tex, **kw)
    source = eng.omml_to_latex_fallback(first)
    second = eng.build_word_openxml(source, **kw)

    def norm(xml):
        root = ET.fromstring(xml.encode("utf-8"))
        tags = [ET.QName(e).localname for e in root.iter()
                if e.tag.startswith(f"{{{M_NS}}}") and ET.QName(e).localname
                not in ("r", "t", "rPr", "sty", "nor", "scr") and not ET.QName(e).localname.endswith("Pr")]
        chars = [e.get(m("val")) for e in root.iter(m("chr"), m("begChr"), m("endChr"))]
        return re.sub(r"[\s\u2009\u00a0]", "", text(root)), tags, chars

    assert norm(second) == norm(first), source


@pytest.mark.parametrize(
    "tex, expected",
    [
        (r"50\%", r"50\%"), (r"\vec{v}", r"\vec{v}"), (r"\dot{x}", r"\dot{x}"), (r"\acute{a}", r"\acute{a}"),
        (r"\sin x", r"\sin x"), (r"\boxed{x}", r"\boxed{x}"), (r"\widehat{AB}", r"\widehat{AB}"),
        (r"\overrightarrow{AB}", r"\overrightarrow{AB}"), (r"\lim_{x} f", r"\lim_{x} f"),
    ],
)
def test_decompiled_source_is_canonical(eng, tex, expected):
    source = eng.omml_to_latex_fallback(eng.build_word_openxml(tex, embed_metadata=False))
    assert re.sub(r"\s+", " ", source).strip() == expected


def test_decompile_escapes_braces_and_keeps_separators(eng):
    source = eng.omml_to_latex_fallback(eng.build_word_openxml(r"\{1,2\}", embed_metadata=False))
    # Office stores the comma as a delimiter separator, the built-in converter as text
    assert re.sub(r"\\left|\\right|\s", "", source) == r"\{1,2\}"


def test_decompile_word_native_equation_array_and_prescript():
    def r(t):
        return f"<m:r><m:t>{t}</m:t></m:r>"

    xml = (
        f'<w:p xmlns:w="{W_NS}" xmlns:m="{M_NS}"><m:oMath>'
        f"<m:eqArr><m:e>{r('a&amp;=1')}</m:e><m:e>{r('b&amp;=2')}</m:e></m:eqArr>"
        f"<m:sPre><m:sub>{r('2')}</m:sub><m:sup>{r('4')}</m:sup><m:e>{r('X')}</m:e></m:sPre>"
        "</m:oMath></w:p>"
    )
    got = OMMLEngine.omml_to_latex_fallback(xml)
    assert got == r"\begin{aligned} a&=1 \\ b&=2 \end{aligned}{}_{2}^{4}X"


# --------------------------------------------------------------------------- 10. content lost or misplaced


def visible(root):
    """All characters shown in Word in document order, delimiters included."""
    out = []

    def walk(el):
        tag = ET.QName(el).localname
        if tag == "t":
            out.append(el.text or "")
        elif tag == "d":
            (beg, end), parts = delims(el)[0], el.findall(m("e"))
            sep = el.find(f"{m('dPr')}/{m('sepChr')}")
            for i, part in enumerate(parts):
                out.append(beg if i == 0 else "|" if sep is None else sep.get(m("val")))
                walk(part)
            out.append(end)
        elif not tag.endswith("Pr"):
            for ch in el:
                walk(ch)

    walk(root)
    return re.sub(r"[\s\u2009\u00a0\u2061]", "", "".join(out))


def run_isolated(code, timeout=30):
    """Run code that could hang or eat all memory in a child process that is killed after `timeout` seconds."""
    import subprocess
    import sys
    from pathlib import Path

    res = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code], cwd=Path(__file__).resolve().parents[1],
        capture_output=True, encoding="utf-8", timeout=timeout,
    )
    assert res.returncode == 0, res.stderr
    return res.stdout


@pytest.mark.parametrize(
    "tex, expected",
    [
        (r"|a||b|", "|a||b|"),
        (r"\|a\|\|b\|", "‖a‖‖b‖"),
        (r"\frac{x}{|a||b|}", "x|a||b|"),
        (r"|a|+|b|", "|a|+|b|"),
        (r"|a|^2|b|^2", "|a|2|b|2"),
        (r"|a|b|", "|a|b|"),
        (r"(a)+(b)", "(a)+(b)"),
        (r"(a(b)", "(a(b)"),
        (r"( ( \alpha", "((α"),
        (r"[ [ a", "[[a"),
        (r"! ! x )", "!!x)"),
        (r"( ( x !", "((x!"),
        (r"\left(|a||b|\right)", "(|a||b|)"),
        ("|a|" * 30, "|a|" * 30),
    ],
)
def test_repeated_delimiters_keep_their_content(eng, tex, expected):
    assert visible(compile_(eng, tex)) == expected


@pytest.mark.skipif(find_mml2omml_xsl() is None, reason="MML2OMML.XSL is not installed")
@pytest.mark.parametrize(
    "tex, expected",
    [
        ("|a|", [("|", "|")]), ("(a|b)", [("(", ")")]), ("(x,y)", [("(", ")")]), ("(a+b)^2", [("(", ")")]),
        ("((a)+(b))", [("(", ")")]), ("(a)(b)", []), ("|a||b|", []),
    ],
)
def test_only_genuine_bracket_pairs_become_office_delimiters(tex, expected):
    assert delims(compile_(OMMLEngine(), tex)) == expected


@pytest.mark.parametrize(
    "tex, script, base",
    [
        (r"\binom{n}{k}^2", "sSup", "(nk)"),
        (r"\binom{n}{k}_i^2", "sSubSup", "(nk)"),
        (r"\begin{pmatrix}a&b\\c&d\end{pmatrix}^T", "sSup", "(abcd)"),
        (r"x+\begin{vmatrix}a&b\\c&d\end{vmatrix}_i+y", "sSub", "|abcd|"),
        (r"\pmod{n}^2", "sSup", "(mod\u2005n)"),
        (r"x^\binom{n}{k}", "sSup", "x"),
    ],
)
def test_scripts_attach_to_the_whole_bracketed_group(eng, tex, script, base):
    el = next(compile_(eng, tex).iter(m(script)))
    assert visible(el.find(m("e"))).replace("\u2003", "") == base.replace("\u2005", "")
    assert visible(compile_(eng, r"\sqrt[\binom nk]{x}")) == "(nk)x"


def test_preview_attaches_scripts_like_the_braced_form(qapp):
    from wordtex.preview_renderer import render_latex_preview_image as render

    for tex in (r"\binom{n}{k}", r"\begin{pmatrix}a&b\\c&d\end{pmatrix}"):
        assert render(tex + "^2")[0] == render(f"{{{tex}}}^2")[0]
    assert render(r"x^\binom{n}{k}")[0] == render(r"x^{\binom{n}{k}}")[0]


@pytest.mark.parametrize(
    "tex, expected, n_rows",
    [
        (r"\begin{matrix}a&b\\c&\end{matrix}", "abc", 2),
        (r"\begin{pmatrix}a&b\\c& \displaystyle \end{pmatrix}", "abc", 2),
        (r"\begin{aligned}a&=b\\c&\end{aligned}", "a=bc", 2),
        (r"\begin{cases}a&b\\&\end{cases}", "ab", 2),
        (r"\begin{matrix}a&b\\c&d\\\end{matrix}", "abcd", 2),
    ],
)
def test_last_row_with_empty_last_cell_is_kept(eng, qapp, tex, expected, n_rows):
    from wordtex.preview_renderer import render_latex_preview_image as render

    root = compile_(eng, tex)
    assert text(root) == expected and rows(root) == n_rows
    one_row = tex.split(r"\\")[0] + tex[tex.rindex(r"\end"):]
    assert render(tex)[0].height() > render(one_row)[0].height()


def test_macro_definitions_inside_a_formula_are_rejected():
    out = run_isolated(
        "from wordtex.omml_engine import OMMLEngine, LatexSyntaxError\n"
        "from wordtex.preview_renderer import render_latex_preview_image\n"
        "for tex in (r'\\newcommand{\\foo}[1]{\\foo{#1#1}}\\foo{x}', r'\\def\\foo#1{\\foo{#1#1}}\\foo{x}',\n"
        "            r'\\text{\\def\\foo#1{\\foo{#1#1}}\\foo{x}}', r'\\DeclareMathOperator{\\foo}{x}'):\n"
        "    try:\n"
        "        OMMLEngine.latex_to_mathml(tex)\n"
        "    except LatexSyntaxError as exc:\n"
        "        assert render_latex_preview_image(tex) == (None, str(exc))\n"
        "        print(exc)\n"
    )
    assert out.count("公式内不能定义宏") == 4


def test_commands_starting_like_a_definition_are_not_rejected(eng):
    assert text(compile_(eng, r"\begin{matrix}a\\def\end{matrix}")) == "adef"
    assert text(compile_(eng, r"\definite", macros={r"\definite": "x"})) == "x"
    assert text(compile_(eng, r"\def", macros={r"\def": "y"})) == "y"
    with pytest.raises(syntax_error(), match="未知命令"):
        compile_(eng, r"\letter")


# --------------------------------------------------------------------------- 11. macro growth and long input


def test_nested_macros_expand_in_bounded_time_and_size():
    out = run_isolated(
        "from wordtex.omml_engine import OMMLEngine, LatexSyntaxError\n"
        "from wordtex.preview_renderer import render_latex_preview_image\n"
        "names = ['\\\\m' + chr(97 + i) for i in range(10)]\n"
        "bomb = {a: b * 10 for a, b in zip(names, names[1:])} | {names[-1]: 'x'}\n"
        "assert OMMLEngine.expand_macros(names[-3], bomb) == 'x' * 100\n"
        "assert len(OMMLEngine.expand_macros(names[0] * 1000, bomb)) < 1000000\n"
        "for fallback in (False, True):\n"
        "    try:\n"
        "        OMMLEngine(use_fallback_only=fallback).latex_to_omml_element(names[0], macros=bomb)\n"
        "    except LatexSyntaxError as exc:\n"
        "        assert render_latex_preview_image(names[0], macros=bomb) == (None, str(exc))\n"
        "        print(exc)\n"
    )
    assert out.count("公式过长") == 2


def test_nested_macro_expansion_keeps_its_meaning(eng):
    macros = {r"\phi": r"\varphi", r"\varphi": r"\phi", r"\vec": r"\mathbf{\vec}", r"\both": r"\phi\varphi\vec{a}"}
    assert OMMLEngine.expand_macros(r"\both", macros) == r"\varphi\phi\mathbf{\vec}{a}"
    chain = {rf"\c{chr(97 + i)}": rf"{i}\c{chr(98 + i)}" for i in range(12)}
    # Nesting stops at the same depth as before
    assert OMMLEngine.expand_macros(r"\ca", chain) == r"012345678\cj"
    assert text(compile_(eng, r"\aa+\aa", macros={r"\aa": r"\bb\bb", r"\bb": "xy"})) == "xyxy+xyxy"


def test_environment_mapping_is_linear():
    out = run_isolated(
        "import time\n"
        "from wordtex.omml_engine import OMMLEngine, LatexSyntaxError\n"
        "for tex in (r'\\begin{foo}x' * 4000, r'\\begin{foo}x' * 8000, r'\\begin{array}{c' * 3000):\n"
        "    for call in (OMMLEngine._map_environments, OMMLEngine.latex_to_mathml):\n"
        "        started = time.perf_counter()\n"
        "        try:\n"
        "            call(tex)\n"
        "        except LatexSyntaxError as exc:\n"
        "            print(exc)\n"
        "        assert time.perf_counter() - started < 2\n"
    )
    assert "公式过长" in out and "缺少右花括号" in out


def test_environment_rows_are_checked_up_to_the_matching_end(eng):
    assert text(compile_(eng, r"\begin{matrix}\begin{foo}a\end{foo}&b\end{matrix}")) == "ab"
    for tex in (r"\begin{foo}a&b\end{foo}", r"\begin{foo}a\\b\end{foo}", r"\begin{foo}a\&b&c"):
        with pytest.raises(syntax_error(), match="未知环境 foo"):
            compile_(eng, tex)


# --------------------------------------------------------------------------- 12. matrix and array formats


def column_aligns(matrix):
    """Alignment of every column of an `<m:m>`."""
    out = []
    for mc in matrix.find(m("mPr")).iter(m("mc")):
        out += [next(mc.iter(m("mcJc"))).get(m("val"))] * int(next(mc.iter(m("count"))).get(m("val")))
    return out


@pytest.mark.parametrize(
    "name, fence",
    [("pmatrix*", ("(", ")")), ("bmatrix*", ("[", "]")), ("Bmatrix*", ("{", "}")), ("vmatrix*", ("|", "|")),
     ("Vmatrix*", ("‖", "‖"))],
)
def test_starred_matrices_keep_brackets_and_alignment(eng, name, fence):
    for spec, aligns in (("[r]", ["right", "right"]), ("[lr]", ["left", "right"]), ("", ["center", "center"])):
        root = compile_(eng, rf"\begin{{{name}}}{spec}1&2\\3&4\end{{{name}}}")
        assert text(root) == "1234" and delims(root) == [fence]
        assert column_aligns(next(root.iter(m("m")))) == aligns


@pytest.mark.parametrize(
    "spec, aligns",
    [
        ("c@{}c", ["center", "center"]), (r"@{}l@{\quad}r@{\hspace{1em}}", ["left", "right"]),
        ("*{2}{c}", ["center", "center"]), ("*2r", ["right", "right"]), (r"*{1}{r@{\,}l}", ["right", "left"]),
        ("p{2cm}m{1cm}", ["left", "left"]), (r">{\displaystyle}c!{}b{3em}", ["center", "left"]),
        ("w{r}{2cm}c", ["right", "center"]), (" l  r ", ["left", "right"]),
    ],
)
def test_array_column_format_never_reaches_the_cells(eng, qapp, spec, aligns):
    from wordtex.preview_renderer import render_latex_preview_image as render

    tex = rf"\begin{{array}}[t]{{{spec}}}a&b\\x&y\end{{array}}"
    root = compile_(eng, tex)
    assert text(root) == "abxy"
    assert column_aligns(next(root.iter(m("m")))) == aligns
    plain = "".join(a[0] for a in aligns)
    assert render(tex)[0] == render(rf"\begin{{array}}{{{plain}}}a&b\\x&y\end{{array}}")[0]


@pytest.mark.parametrize(
    "spec, message",
    [("c@{=}c", "无法插入 Word"), ("cX", "不支持 X"), ("cp", "缺少花括号参数"), ("*{x}{c}", "不支持"),
     ("*{9999}{*{9999}{c}}", "列数过多")],
)
def test_unsupported_array_column_format_is_reported(eng, qapp, spec, message):
    from wordtex.preview_renderer import render_latex_preview_image as render

    tex = rf"\begin{{array}}{{{spec}}}a&b\end{{array}}"
    with pytest.raises(syntax_error(), match=message):
        compile_(eng, tex)
    assert message in render(tex)[1]


def test_preview_draws_no_table_rules_that_word_would_drop(eng, qapp):
    from wordtex.preview_renderer import render_latex_preview_image as render

    plain = r"\begin{array}{cccc}1&0&0&a\\0&1&0&b\end{array}"
    for ruled in (plain.replace("cccc", "ccc|c"), plain.replace("cccc", "|c|c|c||c|"),
                  plain.replace(r"\\", r"\\\hline ")):
        # A Word matrix cannot store rules: both sides show the same table without them
        assert ET.tostring(compile_(eng, ruled)) == ET.tostring(compile_(eng, plain))
        assert render(ruled)[0] == render(plain)[0]


@pytest.mark.parametrize("env", ["bmatrix", "matrix", "cases"])
def test_one_column_matrix_keeps_the_outer_alignment(eng, env):
    tex = rf"\begin{{aligned}}y&=\begin{{{env}}}1\\2\end{{{env}}}\\&=\begin{{pmatrix*}}[lr]3&4\end{{pmatrix*}}\end{{aligned}}"
    matrices = [el for el in compile_(eng, tex).iter(m("m")) if len(el.find(m("mr"))) == 2]
    assert [column_aligns(el) for el in matrices] == [["right", "left"], ["left", "right"]]


@pytest.mark.parametrize("spec, align", [("r", "right"), ("l", "left")])
def test_one_column_alignment_is_kept(eng, spec, align):
    for tex in (rf"\begin{{pmatrix*}}[{spec}]1\\-2\end{{pmatrix*}}", rf"x+\begin{{array}}{{{spec}}}1\\-2\end{{array}}"):
        assert column_aligns(next(compile_(eng, tex).iter(m("m")))) == [align]


@pytest.mark.parametrize("env, align", [("cases", "left"), ("aligned", "right")])
def test_one_column_environment_is_aligned_like_the_builtin_converter(eng, env, align):
    root = compile_(eng, rf"\begin{{{env}}}a\\b+c\end{{{env}}}")
    assert text(root) == "ab+c" and column_aligns(next(root.iter(m("m")))) == [align]


# --------------------------------------------------------------------------- 13. Office stylesheet only


@pytest.mark.parametrize(
    "tex, upright",
    [
        (r"K^2+\mathrm{K_d}", [False, True]), (r"\mathrm{K_d}+K", [True, False]),
        (r"\frac{K}{\mathrm{K_d}}K", [False, True, False]), (r"\mathrm{K}K", [True, False]),
    ],
)
def test_upright_style_never_spreads_to_the_same_letter(eng, tex, upright):
    def is_upright(run):
        pr = run.find(m("rPr"))
        sty = pr.find(m("sty")) if pr is not None else None
        return pr is not None and (pr.find(m("nor")) is not None or (sty is not None and sty.get(m("val")) == "p"))

    runs = [r for r in compile_(eng, tex).iter(m("r")) if "K" in (r.findtext(m("t")) or "")]
    assert [is_upright(r) for r in runs] == upright


@pytest.mark.parametrize(
    "content",
    ["", "<xsl:stylesheet", "<root/>",
     '<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform"><xsl:bad/></xsl:stylesheet>'],
)
def test_damaged_office_stylesheet_falls_back_to_the_builtin_converter(tmp_path, caplog, content):
    xsl = tmp_path / "MML2OMML.XSL"
    xsl.write_text(content, encoding="utf-8")
    with caplog.at_level("WARNING", logger="wordtex"):
        engine = OMMLEngine(xsl)
    assert engine.engine_mode == "builtin_python" and engine.xsl_path is None
    assert "改用内置转换器" in caplog.text
    assert text(compile_(engine, r"\frac{a}{b}")) == "ab"
