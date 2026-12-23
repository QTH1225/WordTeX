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
