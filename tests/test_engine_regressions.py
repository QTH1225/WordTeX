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
