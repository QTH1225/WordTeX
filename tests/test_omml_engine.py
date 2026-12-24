"""Unit tests for OMMLEngine: LaTeX compilation, stretchy matrix brackets,
OpenType Math font injection, macro expansion, and round-trip metadata."""

import pytest

from wordtex.config import DEFAULT_MACROS
from wordtex.omml_engine import OMMLEngine, find_mml2omml_xsl

requires_office_xsl = pytest.mark.skipif(
    find_mml2omml_xsl() is None,
    reason="Microsoft Office MML2OMML.XSL is not installed in this CI environment",
)

ENGINE_MODES = [
    pytest.param(False, marks=requires_office_xsl, id="office_xsl"),
    pytest.param(True, id="builtin_python"),
]


def test_macro_expansion_respects_boundaries():
    expanded = OMMLEngine.expand_macros(r"x \in \R^n \Rightarrow \dd x", DEFAULT_MACROS)
    assert r"\mathbb{R}" in expanded
    assert r"\mathrm{d}" in expanded
    # Must NOT corrupt \Rightarrow when expanding \R
    assert r"\Rightarrow" in expanded


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_matrix_stretchy_delimiter_with_siblings(use_fallback_only):
    eng = OMMLEngine(use_fallback_only=use_fallback_only)
    tex = r"\mathbf{A} = \begin{bmatrix} \alpha & \beta \\ \gamma & \delta \end{bmatrix} + \mathbf{I}"
    pkg = eng.build_word_openxml(tex, math_font="Latin Modern Math", macros=DEFAULT_MACROS)
    assert '<m:begChr m:val="["/>' in pkg
    assert '<m:endChr m:val="]"/>' in pkg
    assert 'w:ascii="Latin Modern Math"' in pkg


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_piecewise_cases_and_lossless_roundtrip(use_fallback_only):
    eng = OMMLEngine(use_fallback_only=use_fallback_only)
    tex = r"f(x) = \begin{cases} x^2, & x \geq 0 \\ -x, & x < 0 \end{cases}"
    pkg = eng.build_word_openxml(tex, math_font="STIX Two Math", display=True)
    assert 'w:ascii="STIX Two Math"' in pkg
    assert "<m:oMathPara>" in pkg
    recovered = eng.extract_latex_from_openxml(pkg)
    assert recovered == tex


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_legacy_omml_fallback_decompiler(use_fallback_only):
    eng = OMMLEngine(use_fallback_only=use_fallback_only)
    pkg = eng.build_word_openxml(r"\frac{\alpha + 1}{\sqrt{x^2 + 1}}", embed_metadata=False)
    assert eng.extract_latex_from_openxml(pkg) is None
    decompiled = eng.omml_to_latex_fallback(pkg)
    assert decompiled is not None
    assert r"\frac" in decompiled
    assert r"\sqrt" in decompiled
    assert r"\alpha" in decompiled


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_zero_phantom_digits_and_full_catalog_compilation(use_fallback_only):
    import re
    import unicodedata
    import lxml.etree as ET
    from wordtex.latex_catalog import build_catalog
    from wordtex.omml_engine import M_NS

    eng = OMMLEngine(use_fallback_only=use_fallback_only)

    # 1. Regression for `\int_{1}^{2} xdx`, `\int{1}{2}xdx`, `\sum_{i=1}^{n} x_i`, `\aligned`:
    #    ZERO `<m:phant>` nodes and exact digit conservation (never extra `'1'` digits!)
    strict_cases = [
        (r"\int_{1}^{2} xdx", ["1", "2"]),
        (r"\int{1}{2}xdx", ["1", "2"]),
        (r"\int xdx", []),
        (r"\int_a^b", []),
        (r"\sum_{i=1}^{n} x_i", ["1"]),
        (r"\prod_{k=1}^{m} a_k", ["1"]),
        (r"\bigoplus_{k=1}^{r} V_k", ["1"]),
        (r"\begin{aligned} a &= b + 1 \\ c &= d + 2 \end{aligned}", ["1", "2"]),
        (r"A \xrightarrow{f} B \xleftarrow{g} C", []),
        (r"x \not= y, a \not\in S, p \not\equiv q", []),
        (r"\left( \frac{1}{2} \right) + \left[ \frac{3}{4} \right]", ["1", "2", "3", "4"]),
    ]
    for tex, expected_digits in strict_cases:
        for is_disp in (False, True):
            xml = eng.build_word_openxml(tex, macros=DEFAULT_MACROS, display=is_disp)
            root = ET.fromstring(xml.encode("utf-8"))
            assert len(list(root.iter(f"{{{M_NS}}}phant"))) == 0, f"Phantom leaked in {tex}"
            emitted_digits = []
            for mt in root.iter(f"{{{M_NS}}}t"):
                emitted_digits.extend(re.findall(r"[0-9]", mt.text or ""))
            assert emitted_digits == expected_digits, f"Digit mismatch for {tex}: {emitted_digits} != {expected_digits}"

    # 2. Exhaustive compile check across ALL 540+ catalog items (zero exceptions, zero phantoms, zero raw leaks,
    #    and every letter/digit the user filled into a template shows up in the output)
    catalog = build_catalog(DEFAULT_MACROS)
    assert len(catalog) >= 525
    for item in catalog:
        s = item.snippet.replace("$0", "")
        s = re.sub(r"\$\{(\d+):([^{}]*)\}", lambda m: m.group(2) or "a", s)
        # Not content: array column specs, and environment names typed by the user
        structural = {m.group(1) for m in re.finditer(r"\\(?:begin|end)\{\$(\d+)\}", s)}
        filled = [
            "abcdefgh"[(int(m.group(1)) - 1) % 8]
            for m in re.finditer(r"\$(\d+)", s)
            if m.group(1) not in structural
        ]
        s = re.sub(r"\$(\d+)", lambda m: "abcdefgh"[(int(m.group(1)) - 1) % 8], s)
        xml = eng.build_word_openxml(s, macros=DEFAULT_MACROS, display=False)
        root = ET.fromstring(xml.encode("utf-8"))
        assert len(list(root.iter(f"{{{M_NS}}}phant"))) == 0, f"Phantom in catalog {item.trigger}"
        joined = unicodedata.normalize("NFKD", "".join(mt.text or "" for mt in root.iter(f"{{{M_NS}}}t")))
        for ch in set(filled):
            assert joined.count(ch) >= filled.count(ch), f"{ch!r} lost for {item.trigger}: {s} -> {joined!r}"
        for mt in root.iter(f"{{{M_NS}}}t"):
            txt = mt.text or ""
            assert "WTXUPR" not in txt
            if item.trigger not in (r"\backslash", r"\setminus"):
                assert "\\" not in txt, f"Raw backslash leaked for {item.trigger}: {txt!r}"


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_stem_domain_sugar_si_units_and_chemistry(use_fallback_only):
    import lxml.etree as ET
    from wordtex.omml_engine import M_NS

    eng = OMMLEngine(use_fallback_only=use_fallback_only)

    cases = [
        (r"g = \SI{9.8}{m/s^2}", ["9", "8", "m", "s", "2"]),
        (r"\eta = \SI{1.5e-3}{Pa.s}", ["1", "5", "10", "3", "Pa", "s"]),
        (r"\sigma = 120\,\unit{kN\cdot m^{-2}}", ["120", "kN", "m", "2"]),
        (r"T = \SI{25}{\celsius}", ["25", "C"]),
        (r"\ce{H2O + SO3 -> H2SO4}", ["H", "2", "O", "SO", "3", "4"]),
        (r"\ce{Fe^{3+} + 3OH- -> Fe(OH)3 v}", ["Fe", "3", "+", "OH", "↓"]),
        (r"\ce{N2 + 3H2 <=>[高温][催化剂] 2NH3}", ["N", "2", "3", "H", "高温", "催化剂", "⇌"]),
        (r"\ce{CuSO4.5H2O}", ["CuSO", "4", "5", "H", "2", "O"]),
        (r"\ce{^{14}_6C -> ^{14}_7N + e-}", ["14", "6", "C", "7", "N", "e"]),
    ]
    for tex, must_contain in cases:
        xml = eng.build_word_openxml(tex, math_font="Latin Modern Math", macros=DEFAULT_MACROS)
        root = ET.fromstring(xml.encode("utf-8"))
        assert len(list(root.iter(f"{{{M_NS}}}phant"))) == 0, f"Phantom leaked in {tex}"
        joined = "".join((mt.text or "") for mt in root.iter(f"{{{M_NS}}}t"))
        assert "\\" not in joined, f"Unexpanded command leaked in {tex}: {joined!r}"
        for tok in must_contain:
            assert tok in joined, f"Expected {tok!r} in compiled OMML text {joined!r} for {tex}"


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_native_alt_eq_integral_typography_and_nested_nary_decompile(use_fallback_only):
    import lxml.etree as ET
    from wordtex.omml_engine import M_NS, W_NS

    eng = OMMLEngine(use_fallback_only=use_fallback_only)
    # 1. Display `<m:oMathPara>` (`Ctrl+Enter`): native `DisplayOperatorMinHeight` activates `integral.v1`
    xml_disp = eng.build_word_openxml(r"\int_{1}^{2} \hat{x} dx", math_font="Latin Modern Math", display=True)
    root_disp = ET.fromstring(xml_disp.encode("utf-8"))
    npr_disp = root_disp.find(f".//{{{M_NS}}}naryPr")
    assert npr_disp is not None
    assert npr_disp.find(f"{{{M_NS}}}grow") is None
    assert npr_disp.find(f"{{{M_NS}}}limLoc") is None
    assert npr_disp.find(f".//{{{W_NS}}}i") is not None
    decomp_disp = eng.omml_to_latex_fallback(xml_disp)
    assert decomp_disp is not None and decomp_disp.startswith(r"\int_{1}^{2}") and r"\hat" in decomp_disp

    # 2. Inline promoted (`Enter`, `display=False, display_math_style=True`):
    #    retains `<m:grow m:val="1"/>` + zero-phantom `U+2061` `<m:eqArr>` height strut so Word's inline
    #    math layout selects the exact genuine `integral.v1` glyph at 1.0x stroke weight (`w:sz="24"`),
    #    with `limLoc` omitted and `<w:i/>` enabled for native OpenType italic-correction limit kerning!
    xml_inl = eng.build_word_openxml(
        r"\int_{1}^{2} \hat{x} dx",
        math_font="Latin Modern Math",
        display=False,
        font_size_pt=12.0,
        display_math_style=True,
    )
    root_inl = ET.fromstring(xml_inl.encode("utf-8"))
    assert len(list(root_inl.iter(f"{{{M_NS}}}phant"))) == 0
    npr_inl = root_inl.find(f".//{{{M_NS}}}naryPr")
    assert npr_inl is not None
    grow_inl = npr_inl.find(f"{{{M_NS}}}grow")
    assert grow_inl is not None and grow_inl.get(f"{{{M_NS}}}val") == "1"
    # Verify ECMA-376 XSD order: `<m:grow>` must precede `<m:ctrlPr>`
    npr_tags = [ET.QName(c).localname for c in npr_inl]
    assert npr_tags.index("grow") < npr_tags.index("ctrlPr")
    assert npr_inl.find(f"{{{M_NS}}}limLoc") is None
    assert npr_inl.find(f".//{{{W_NS}}}i") is not None
    ctrl_sz = npr_inl.find(f".//{{{W_NS}}}sz")
    assert ctrl_sz is not None and ctrl_sz.get(f"{{{W_NS}}}val") == "24"
    decomp_inl = eng.omml_to_latex_fallback(xml_inl)
    assert decomp_inl is not None and decomp_inl.startswith(r"\int_{1}^{2}") and r"\hat" in decomp_inl

    # 3. Nested script integral (`e^{\int_0^t f(s)ds}`) stays compact (no `<m:grow>` on inner integral)
    xml_nest = eng.build_word_openxml(r"e^{\int_{0}^{t} s ds}", math_font="Latin Modern Math", display=False)
    root_nest = ET.fromstring(xml_nest.encode("utf-8"))
    npr_nest = root_nest.find(f".//{{{M_NS}}}naryPr")
    assert npr_nest is not None and npr_nest.find(f"{{{M_NS}}}grow") is None

    # 4. Standard academic LaTeX inline default (`display_math_style=False`):
    #    - `\frac{1}{2}` uses compact `\textstyle` (`w:sz="24"`), while explicit `\dfrac{a}{b}` scales to `w:sz="34"`
    #    - explicit `\displaystyle \int_0^1 xdx` promotes to `integral.v1` (`<m:grow m:val="1"/>`)
    #    - `\sumi` and `\limn` shorthands expand directly without literal `\sumi` text leak!
    xml_std = eng.build_word_openxml(r"\frac{1}{2} + \dfrac{a}{b}", font_size_pt=12.0)
    root_std = ET.fromstring(xml_std.encode("utf-8"))
    fracs = list(root_std.findall(f".//{{{M_NS}}}f"))
    assert len(fracs) == 2
    sz_f1 = fracs[0].find(f".//{{{M_NS}}}num//{{{W_NS}}}sz")
    sz_f2 = fracs[1].find(f".//{{{M_NS}}}num//{{{W_NS}}}sz")
    assert sz_f1 is not None and sz_f1.get(f"{{{W_NS}}}val") == "24"
    assert sz_f2 is not None and sz_f2.get(f"{{{W_NS}}}val") == "34"
    assert "\u2064" not in "".join(root_std.itertext())

    xml_dstyle = eng.build_word_openxml(r"\displaystyle \int_{0}^{1} x dx", font_size_pt=12.0)
    root_dstyle = ET.fromstring(xml_dstyle.encode("utf-8"))
    assert root_dstyle.find(f".//{{{M_NS}}}naryPr/{{{M_NS}}}grow") is not None

    xml_sumi = eng.build_word_openxml(r"\sumi x_i + \limn a_n", display=True)
    root_sumi = ET.fromstring(xml_sumi.encode("utf-8"))
    sumi_runs = [(mt.text or "") for mt in root_sumi.iter(f"{{{M_NS}}}t")]
    assert not any("sumi" in r or "limn" in r for r in sumi_runs)
    assert 'm:val="∑"' in xml_sumi and "i=1" in "".join(sumi_runs) and "lim" in sumi_runs and "∞" in "".join(sumi_runs)


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_mynvim_config_shorthands_compile_zero_collision(use_fallback_only):
    import lxml.etree as ET
    from wordtex.omml_engine import M_NS

    eng = OMMLEngine(use_fallback_only=use_fallback_only)
    # Ensure standard \gg (≫) and \ll (≪) are NOT corrupted by Greek macros
    xml_rel = eng.build_word_openxml(r"x \gg y \ll z", macros=DEFAULT_MACROS)
    txt_rel = "".join((mt.text or "") for mt in ET.fromstring(xml_rel.encode("utf-8")).iter(f"{{{M_NS}}}t"))
    assert "≫" in txt_rel and "≪" in txt_rel and "γ" not in txt_rel and "λ" not in txt_rel

    shorthands = [
        (r"\aa\sr + \bb\cb + x\invs + A\T", ["α", "β", "2", "3", "1", "T"]),
        (r"\RR \ni x \inn \LL, \kbt, \hel4, \msun", ["ℝ", "∈", "ℒ", "k", "T", "He", "M"]),
        (r"\hba \xx \ooo \prop \Sq", ["ℏ", "×", "∞", "∝"]),
    ]
    for tex, must_have in shorthands:
        xml = eng.build_word_openxml(tex, macros=DEFAULT_MACROS)
        root = ET.fromstring(xml.encode("utf-8"))
        assert len(list(root.iter(f"{{{M_NS}}}phant"))) == 0, f"Phantom leaked in {tex}"
        joined = "".join((mt.text or "") for mt in root.iter(f"{{{M_NS}}}t"))
        assert "\\" not in joined, f"Raw command leaked in {tex}: {joined!r}"
        for tok in must_have:
            assert tok in joined, f"Expected {tok!r} in {joined!r} for {tex}"

    # Verify `\nabl`, `\EE`, `\2int`, `\3int` (`∬` & `∭` live in `<m:naryPr><m:chr m:val="..."/></m:naryPr>`)
    xml_nary = eng.build_word_openxml(r"\nabl \cdot \EE + \2int f + \3int g", macros=DEFAULT_MACROS)
    assert 'm:val="∬"' in xml_nary and 'm:val="∭"' in xml_nary and "∇" in xml_nary and "𝐄" in xml_nary


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_wps_strip_nary_height_strut_preserves_word_default(use_fallback_only):
    import lxml.etree as ET
    from wordtex.omml_engine import M_NS

    eng = OMMLEngine(use_fallback_only=use_fallback_only)
    tex = r"\mathcal{L}(\theta) = \frac{1}{n}\sum_{i=1}^{n}(y_i - \hat{y}_i)^2 + \int_{0}^{1} x\,\mathrm{d}x"

    # Default (Microsoft Word) keeps the 3-row invisible `<m:eqArr>` height strut
    xml_word = eng.build_word_openxml(tex, display=False, display_math_style=True)
    root_word = ET.fromstring(xml_word.encode("utf-8"))
    word_struts = [
        el for el in root_word.iter(f"{{{M_NS}}}eqArr")
        if OMMLEngine._is_invisible_height_strut_eqarr(el)
    ]
    assert len(word_struts) == 2

    # WPS Writer mode strips `<m:eqArr>` struts while keeping `<m:limLow>` / `<m:limUpp>` stacked limits
    xml_wps = eng.build_word_openxml(
        tex, display=False, display_math_style=True, strip_nary_height_strut=True
    )
    root_wps = ET.fromstring(xml_wps.encode("utf-8"))
    wps_struts = [
        el for el in root_wps.iter(f"{{{M_NS}}}eqArr")
        if OMMLEngine._is_invisible_height_strut_eqarr(el)
    ]
    assert wps_struts == []
    assert len(list(root_wps.iter(f"{{{M_NS}}}limLow"))) >= 1
    assert len(list(root_wps.iter(f"{{{M_NS}}}limUpp"))) >= 1
    assert len(list(root_wps.iter(f"{{{M_NS}}}nary"))) >= 2


def test_builtin_python_mml2omml_fallback_works_without_office():
    import lxml.etree as ET
    from wordtex.omml_engine import M_NS

    eng = OMMLEngine(use_fallback_only=True)
    assert eng.engine_mode == "builtin_python" and eng.xsl_path is None

    # Stretchy `\begin{cases}` left brace with no closing fence + left-aligned columns
    xml_cases = eng.build_word_openxml(
        r"f(x) = \begin{cases} \sqrt[3]{x^2+1}, & x \ge 0 \\ \binom{n}{k}, & x < 0 \end{cases}",
        macros=DEFAULT_MACROS,
        display=True,
    )
    root_cases = ET.fromstring(xml_cases.encode("utf-8"))
    delims = list(root_cases.iter(f"{{{M_NS}}}d"))
    assert any(
        (d.find(f"{{{M_NS}}}dPr/{{{M_NS}}}begChr") is not None
         and d.find(f"{{{M_NS}}}dPr/{{{M_NS}}}begChr").get(f"{{{M_NS}}}val") == "{"
         and d.find(f"{{{M_NS}}}dPr/{{{M_NS}}}endChr").get(f"{{{M_NS}}}val") == "")
        for d in delims
    )
    mc_jc = [el.get(f"{{{M_NS}}}val") for el in root_cases.iter(f"{{{M_NS}}}mcJc")]
    assert mc_jc and mc_jc[0] == "left"

    # Stretchy matrix, fractions, n-ary operators, accents, and STEM macros without Office XSL
    for tex in (
        r"\mathbf{A} = \begin{bmatrix} \alpha & \beta \\ 0 & 1 \end{bmatrix}",
        r"\mathcal{L}(\theta) = \frac{1}{n}\sum_{i=1}^{n}(y_i - \hat{y}_i)^2 + \int_{0}^{1} x\,\mathrm{d}x",
        r"\SI{9.8}{m/s^2}, \; \ce{H2O + SO3 -> H2SO4}",
    ):
        xml = eng.build_word_openxml(tex, macros=DEFAULT_MACROS, strip_nary_height_strut=True)
        root = ET.fromstring(xml.encode("utf-8"))
        assert len(list(root.iter(f"{{{M_NS}}}phant"))) == 0
        joined = "".join((mt.text or "") for mt in root.iter(f"{{{M_NS}}}t"))
        assert "\\" not in joined


def _omml(use_fallback_only, tex, **kwargs):
    return OMMLEngine(use_fallback_only=use_fallback_only).latex_to_omml_element(tex, **kwargs)


def _math_text(root):
    from wordtex.omml_engine import M_NS

    text = "".join(mt.text or "" for mt in root.iter(f"{{{M_NS}}}t"))
    return "".join(ch for ch in text if ch not in "\u2061\u2009")


def _count(root, tag):
    from wordtex.omml_engine import M_NS

    return len(list(root.iter(f"{{{M_NS}}}{tag}")))


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_math_class_commands_keep_their_content(use_fallback_only):
    for tex, expected in (
        (r"a\mathrel{=}b", "a=b"),
        (r"a\mathbin{+}b", "a+b"),
        (r"\mathop{x}", "x"),
        (r"\mathord{x}\mathpunct{;}y", "x;y"),
        (r"a\mathrel{\mathop{:}}=b", "a:=b"),
        (r"a\mathbin{\frac{1}{2}}b", "a12b"),
        (r"\mathop{\arg\max}_x f", "argmaxxf"),
    ):
        for display in (False, True):
            assert _math_text(_omml(use_fallback_only, tex, display=display)) == expected, tex

    # The stylesheet turns the two brackets into a native delimiter object
    fenced = _omml(use_fallback_only, r"\mathopen{(}x\mathclose{)}")
    assert _math_text(fenced) == "(x)" or (_count(fenced, "d") == 1 and _math_text(fenced) == "x")

    # Only \mathop takes its limits below, and only in display style
    assert _count(_omml(use_fallback_only, r"\mathop{\arg\max}_x f", display=True), "limLow") == 1
    assert _count(_omml(use_fallback_only, r"\mathop{\arg\max}_x f"), "sSub") == 1
    assert _count(_omml(use_fallback_only, r"a \mathrel{R}_x b", display=True), "sSub") == 1


def test_chemistry_and_number_shorthand_parsing():
    ce = OMMLEngine._format_ce_chemistry
    h2o = r"\mathrm{H}_{2}\mathrm{O}"
    for tex, expected in {
        "CuSO4.5H2O": rf"\mathrm{{CuSO}}_{{4}} \cdot 5{h2o}",
        "KCr(SO4)2*12H2O": rf"\mathrm{{KCr}}(\mathrm{{SO}}_{{4}})_{{2}} \cdot 12{h2o}",
        "CaSO4.0.5H2O": rf"\mathrm{{CaSO}}_{{4}} \cdot 0.5{h2o}",
        "0.5O2": r"0.5\mathrm{O}_{2}",
        "^14C": r"{}^{14}\mathrm{C}",
        "^227_90Th+": r"{}^{227}_{90}\mathrm{Th}^{+}",
        "A->B": r"\mathrm{A} \longrightarrow \mathrm{B}",
        "2H2+O2->2H2O": rf"2\mathrm{{H}}_{{2}}+\mathrm{{O}}_{{2}} \longrightarrow 2{h2o}",
        "A<=>B": r"\mathrm{A} \rightleftharpoons \mathrm{B}",
        "A->[x][y]B": r"\mathrm{A} \underset{\mathrm{y}}{\overset{\mathrm{x}}{\longrightarrow}} \mathrm{B}",
        "A --> B": r"\mathrm{A} \longrightarrow \mathrm{B}",
        "O^2-->X": r"\mathrm{O}^{2-} \longrightarrow \mathrm{X}",
        "CH3-CH3": r"\mathrm{CH}_{3}\text{-}\mathrm{CH}_{3}",
    }.items():
        assert ce(tex) == expected, tex

    number = OMMLEngine._format_si_number
    assert number(".5e3") == r".5 \times 10^{3}"
    assert number("-.5e-3") == r"-.5 \times 10^{-3}"
    assert number("5.e3") == r"5. \times 10^{3}"
    assert number(".5") == ".5"


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_chemistry_and_number_shorthand_in_omml(use_fallback_only):
    for tex, expected in (
        (r"\ce{CuSO4.5H2O}", "CuSO4·5H2O"),
        (r"\ce{2H2+O2->2H2O}", "2H2+O2⟶2H2O"),
        (r"\num{.5e3}", ".5×103"),
    ):
        assert _math_text(_omml(use_fallback_only, tex)) == expected
    isotope = _omml(use_fallback_only, r"\ce{^14C}")
    assert [_math_text(el) for el in isotope.iter("{*}sup")] == ["14"]


def _decompile(body):
    from wordtex.omml_engine import M_NS, W_NS

    return OMMLEngine.omml_to_latex_fallback(
        f'<w:p xmlns:m="{M_NS}" xmlns:w="{W_NS}"><m:oMath>{body}</m:oMath></w:p>'
    )


def test_decompiler_skips_tracked_deletions():
    def run(text):
        return f"<m:r><m:t>{text}</m:t></m:r>"

    assert _decompile(f"<w:del>{run('OLD')}</w:del><w:ins>{run('NEW')}</w:ins>") == "NEW"
    assert _decompile(f"<w:moveFrom>{run('a')}</w:moveFrom>{run('b')}<w:moveTo>{run('a')}</w:moveTo>") == "ba"
    # Nested in a structure, and helpers that measure the visible text must not count it either
    nested = f'<m:acc><m:accPr/><m:e>{run("x")}<w:del>{run("yz")}</w:del></m:e></m:acc>'
    assert _decompile(nested) == r"\hat{x}"
    assert _decompile(f"<w:del>{run('OLD')}</w:del>") is None


def test_preview_keeps_inline_math_that_looks_like_a_snippet_stop(monkeypatch):
    from wordtex import preview_renderer

    for tex in (r"\text{$1<x$}", r"\text{if $0<x$ or $5$}", r"\text{$10$}"):
        assert preview_renderer.heal_incomplete_latex(tex, snippet_placeholders=False) == tex
    # Completion snippets keep their placeholders by default
    assert preview_renderer.heal_incomplete_latex(r"\frac{$1}{${2:x}}$0") == r"\frac{□}{x}"

    # The renderer hands the formula to the parser exactly as insertion does
    parsed = []

    def spy(latex, **_kwargs):
        parsed.append(latex)
        raise ValueError

    monkeypatch.setattr(OMMLEngine, "latex_to_mathml", spy)
    preview_renderer.render_latex_preview_image(r"\text{$1<x$}")
    assert parsed == [r"\text{$1<x$}"]


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_decompiler_keeps_fraction_kind_double_struck_and_phantom(use_fallback_only):
    eng = OMMLEngine(use_fallback_only=use_fallback_only)

    def back(tex):
        return eng.omml_to_latex_fallback(eng.build_word_openxml(tex, embed_metadata=False))

    for tex, expected in (
        ("a/b", "a/b"),
        (r"\frac{a}{b}", r"\frac{a}{b}"),
        (r"{a \atop b}", r"{a \atop b}"),
        (r"\left[{a \atop b}\right]", r"\left[ {a \atop b} \right]"),
        (r"\binom{n}{k}", r"\binom{n}{k}"),
        (r"\binom{n}{\binom{a}{b}}", r"\binom{n}{\binom{a}{b}}"),
        (r"\mathbb{1}", r"\mathbb{1}"),
        (r"\phantom{x}y", r"\phantom{x}y"),
    ):
        assert back(tex) == expected, tex
        assert back(expected) == expected, tex
    for font in ("mathbb", "mathfrak", "mathsf"):
        # The built-in converter writes one run per letter
        assert back(rf"\{font}{{RC}}") in (rf"\{font}{{RC}}", rf"\{font}{{R}}\{font}{{C}}")


def test_decompiler_reads_word_linear_fractions_and_phantoms():
    def run(text):
        return f"<m:r><m:t>{text}</m:t></m:r>"

    linear = (
        f'<m:f><m:fPr><m:type m:val="lin"/></m:fPr><m:num>{run("a+b")}</m:num><m:den>{run("c")}</m:den></m:f>'
    )
    assert _decompile(linear) == "{a+b}/c"

    def phantom(props):
        return _decompile(f'<m:phant><m:phantPr>{props}</m:phantPr><m:e>{run("x")}</m:e></m:phant>{run("y")}')

    hidden = '<m:show m:val="0"/>'
    assert phantom(hidden) == r"\phantom{x}y"
    assert phantom(hidden + '<m:zeroWid m:val="1"/>') == r"\vphantom{x}y"
    assert phantom(hidden + "<m:zeroAsc/><m:zeroDesc/>") == r"\hphantom{x}y"
    assert phantom("<m:zeroAsc/>") == "xy"  # a "smash" is visible


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_big_operators_and_starred_operatorname_place_limits(use_fallback_only):
    from wordtex.omml_engine import M_NS

    def nary(tex, **kwargs):
        root = _omml(use_fallback_only, tex, **kwargs)
        ops = list(root.iter(f"{{{M_NS}}}nary"))
        assert len(ops) == 1, tex
        props = {name: ops[0].find(f"{{{M_NS}}}naryPr/{{{M_NS}}}{name}") for name in ("chr", "limLoc")}
        return [el.get(f"{{{M_NS}}}val") if el is not None else None for el in props.values()], ops[0]

    for name, char in {
        "bigoplus": "⨁", "bigotimes": "⨂", "bigodot": "⨀", "biguplus": "⨄", "bigsqcup": "⨆", "bigvee": "⋁",
        "bigwedge": "⋀", "bigcap": "⋂", "bigcup": "⋃", "coprod": "∐", "sum": "∑", "prod": "∏",
    }.items():
        props, op = nary(rf"\{name}_a^b x", display=True)
        assert props == [char, "undOvr"], name
        assert [_math_text(op.find(f"{{{M_NS}}}{part}")) for part in ("sub", "sup")] == ["a", "b"]
        assert nary(rf"\{name}_a x", display=True)[0] == [char, "undOvr"], name
        assert nary(rf"\{name}_a^b x")[0] == [char, "subSup"], name
        assert nary(rf"\{name}^b x", display=True)[0] == [char, "undOvr"], name
        # Explicit placement wins over the mode
        assert nary(rf"\{name}\nolimits_a x", display=True)[0] == [char, "subSup"], name
        assert nary(rf"\{name}\limits_a x")[0] == [char, "undOvr"], name
        # Inline with display style: limits stacked around the operator
        stacked = _omml(use_fallback_only, rf"\{name}_a^b x", display_math_style=True)
        assert (_count(stacked, "limLow"), _count(stacked, "limUpp")) == (1, 1), name

    for tex in (r"x_\bigoplus^2", r"x_\sum^2"):  # the superscript is not the operand of the operator
        script = _omml(use_fallback_only, tex)
        assert _math_text(next(script.iter(f"{{{M_NS}}}sSubSup")).find(f"{{{M_NS}}}sup")) == "2", tex

    for tex in (r"\operatorname*{foo}_x y", r"\operatorname*{arg\,foo}_x y", r"\operatorname*{\mathbf{F}}_x y"):
        shown = _omml(use_fallback_only, tex, display=True)
        assert (_count(shown, "limLow"), _count(shown, "sSub")) == (1, 0), tex
        inline = _omml(use_fallback_only, tex)
        assert (_count(inline, "limLow"), _count(inline, "sSub")) == (0, 1), tex
    # The unstarred form keeps a side subscript everywhere
    assert _count(_omml(use_fallback_only, r"\operatorname{foo}_x y", display=True), "sSub") == 1


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_text_commands_keep_their_style(use_fallback_only):
    from wordtex.omml_engine import M_NS, W_NS

    def style(tex):
        runs = [
            r for r in _omml(use_fallback_only, tex).iter(f"{{{M_NS}}}r")
            if "a" in (r.findtext(f"{{{M_NS}}}t") or "")
        ]
        assert len(runs) == 1, tex
        assert runs[0].findtext(f"{{{M_NS}}}t") == "a", tex
        pr = runs[0].find(f"{{{M_NS}}}rPr")
        assert pr.find(f"{{{M_NS}}}nor") is not None, tex
        scr, sty = (
            el.get(f"{{{M_NS}}}val") if (el := pr.find(f"{{{M_NS}}}{name}")) is not None else None
            for name in ("scr", "sty")
        )
        order = [el.tag.split("}")[1] for el in runs[0].find(f"{{{W_NS}}}rPr")]
        return scr, sty, [name for name in order if name in ("rFonts", "b", "i")]

    assert style(r"\text{x}\text{ }\textbf{a}") == (None, "b", ["rFonts", "b"])
    assert style(r"\textit{a}\text{x}") == (None, "i", ["rFonts", "i"])
    assert style(r"\text{x \emph{a} y}") == (None, "i", ["rFonts", "i"])
    assert style(r"\texttt{a}") == ("monospace", "p", ["rFonts"])
    assert style(r"\textsf{a}") == ("sans-serif", "p", ["rFonts"])
    assert style(r"\text{a}") == (None, None, ["rFonts"])
    assert style(r"\textrm{a}")[:2] == (None, None)


@pytest.mark.parametrize("use_fallback_only", ENGINE_MODES)
def test_dfrac_enlarges_only_its_own_parts(use_fallback_only):
    from wordtex.omml_engine import M_NS, W_NS

    def sizes(tex):
        found = {}
        for r in _omml(use_fallback_only, tex, font_size_pt=12.0).iter(f"{{{M_NS}}}r"):
            half_pt = r.find(f"{{{W_NS}}}rPr/{{{W_NS}}}sz").get(f"{{{W_NS}}}val")
            found.update(dict.fromkeys(r.findtext(f"{{{M_NS}}}t"), half_pt))
        assert "\u2064" not in found
        return found

    assert sizes(r"\frac{\dfrac{a}{b}}{c}") == {"a": "34", "b": "34", "c": "24"}
    assert sizes(r"\frac{c}{\dfrac{a}{b}}") == {"a": "34", "b": "34", "c": "24"}
    assert sizes(r"\frac{x_{\dfrac{a}{b}}}{c}") == {"x": "24", "a": "34", "b": "34", "c": "24"}
    assert sizes(r"\dfrac{\dfrac{a}{b}}{c}") == {"a": "34", "b": "34", "c": "34"}
    # Word shrinks the inner fraction by itself, relative to the size of the enclosing \dfrac
    assert sizes(r"\dfrac{\frac{a}{b}}{c}") == {"a": "34", "b": "34", "c": "34"}


def test_preview_shows_math_class_content():
    from wordtex.omml_engine import MML_NS

    for tex, expected in ((r"a\mathrel{=}b", "a=b"), (r"\mathop{\arg\max}_x f", "argmaxxf")):
        root = OMMLEngine.latex_to_mathml(tex)
        # The preview draws only the direct text of token elements
        assert not [el for el in root.iter(f"{{{MML_NS}}}mo", f"{{{MML_NS}}}mi") if len(el)]
        assert "".join(root.itertext()).replace("\u2009", "") == expected
