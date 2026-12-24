"""Zero-dependency pure-Python MathML -> Word/WPS OMML converter.

Used automatically whenever Microsoft Office's proprietary ``MML2OMML.XSL``
is unavailable (for example, on pure WPS Writer installations with no Office),
so a single WordTeX Windows installer works across Microsoft Word, WPS Writer,
and dual-installed machines without redistributing any Microsoft files.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Set

import lxml.etree as ET

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MML_NS = "http://www.w3.org/1998/Math/MathML"

_INTEGRAL_CHARS: Set[str] = {"∫", "∬", "∭", "⨌", "∮", "∯", "∰"}
_NARY_CHARS: Set[str] = _INTEGRAL_CHARS | {
    "∑", "∏", "∐", "⋂", "⋃", "⊔", "⨆", "⋁", "⋀", "⨀", "⨂", "⨁", "⨄",
}

_TOP_BAR_CHARS: Set[str] = {"\u00af", "\u0304", "\u0305", "\u2015"}
_BOT_BAR_CHARS: Set[str] = {"_", "\u0332", "\u00af", "\u0305", "\u2015"}

_ACCENT_CHARS: Dict[str, str] = {
    "^": "^", "\u02c6": "^", "\u0302": "^",
    "~": "~", "\u02dc": "~", "\u0303": "~",
    "\u2192": "\u2192", "\u27f6": "\u2192", "\u20d7": "\u2192",
    "\u2190": "\u2190", "\u20d6": "\u2190",
    ".": "\u02d9", "\u02d9": "\u02d9", "\u0307": "\u02d9",
    "\u00a8": "\u00a8", "\u0308": "\u00a8",
    "\u02d8": "\u02d8", "\u0306": "\u02d8",
    "\u02c7": "\u02c7", "\u030c": "\u02c7",
    "`": "`", "\u0300": "`",
    "\u00b4": "\u00b4", "\u0301": "\u00b4",
    "\u02dd": "\u02dd", "\u030b": "\u02dd",
    "\u02da": "\u02da", "\u030a": "\u02da",
    "\u20db": "\u20db", "\u20dc": "\u20dc",
}

_GROUP_CHR_TOP: Set[str] = {"\u23de", "\u23b4", "\u23dc"}
_GROUP_CHR_BOT: Set[str] = {"\u23df", "\u23b5", "\u23dd"}

_MATCHING_FENCES: Dict[str, Set[str]] = {
    "(": {")", ""},
    "[": {"]", ""},
    "{": {"}", ""},
    "|": {"|", ""},
    "‖": {"‖", ""},
    "⟨": {"⟩", ""},
    "⌊": {"⌋", ""},
    "⌈": {"⌉", ""},
    "⎧": {"⎫", ""},
    "⎨": {"⎬", ""},
}

_OPEN_FENCES: Set[str] = {"(", "[", "{", "⟨", "\u27e8", "⌊", "⌈", "⎧", "⎨"}
_SYMMETRIC_FENCES: Set[str] = {"|", "‖", "\u2016"}

_SCRIPT_STYLE_MAP: Dict[str, tuple[Optional[str], Optional[str]]] = {
    "normal": (None, "p"),
    "italic": (None, "i"),
    "bold": (None, "b"),
    "bold-italic": (None, "bi"),
    "double-struck": ("double-struck", None),
    "script": ("script", None),
    "bold-script": ("script", "b"),
    "fraktur": ("fraktur", None),
    "bold-fraktur": ("fraktur", "b"),
    "sans-serif": ("sans-serif", None),
    "bold-sans-serif": ("sans-serif", "b"),
    "sans-serif-italic": ("sans-serif", "i"),
    "sans-serif-bold-italic": ("sans-serif", "bi"),
    "monospace": ("monospace", None),
}

_COL_ALIGN_MAP: Dict[str, str] = {
    "left": "left",
    "right": "right",
    "center": "center",
}


def _q(tag: str) -> str:
    return f"{{{M_NS}}}{tag}"


def _local(el: ET._Element) -> str:
    return ET.QName(el.tag).localname if isinstance(el.tag, str) else ""


def _make_run(
    text: str,
    *,
    mathvariant: Optional[str] = None,
    normal_text: bool = False,
) -> ET._Element:
    r = ET.Element(_q("r"))
    scr, sty = _SCRIPT_STYLE_MAP.get(mathvariant or "", (None, None))
    if normal_text or scr is not None or sty is not None:
        rpr = ET.SubElement(r, _q("rPr"))
        if normal_text:
            ET.SubElement(rpr, _q("nor"))
            # Same output as MML2OMML.XSL: styled text (`\textbf`, `\texttt`) keeps its style next to <m:nor>
            if scr is not None:
                sty = sty or "p"
            elif sty == "p":
                sty = None
        if scr is not None:
            scr_el = ET.SubElement(rpr, _q("scr"))
            scr_el.set(_q("val"), scr)
        if sty is not None:
            sty_el = ET.SubElement(rpr, _q("sty"))
            sty_el.set(_q("val"), sty)
    t = ET.SubElement(r, _q("t"))
    t.text = text
    return r


def _space_text_for_width(width_attr: str) -> str:
    w = (width_attr or "").strip().lower()
    if not w or w in ("0", "0em", "0px", "0pt"):
        return ""
    m = re.match(r"(-?[0-9.]+)\s*em", w)
    if m:
        val = float(m.group(1))
        if val <= 0:
            return ""
        if val <= 0.14:
            return "\u200a"
        if val <= 0.25:
            return "\u2009"
        if val <= 0.35:
            return "\u2005"
        if val <= 0.6:
            return "\u2004"
        if val <= 1.2:
            return "\u2003"
        return "\u2003\u2003"
    return " "


def _is_nary_operator_node(node: ET._Element) -> Optional[str]:
    if _local(node) == "mo":
        txt = (node.text or "").strip()
        if txt in _NARY_CHARS:
            return txt
    if _local(node) == "mrow" and len(node) == 1:
        return _is_nary_operator_node(node[0])
    return None


def _is_empty_mml_node(node: Optional[ET._Element]) -> bool:
    if node is None:
        return True
    ln = _local(node)
    if ln == "none":
        return True
    if ln in ("mrow", "mpadded", "mstyle") and len(node) == 0 and not (node.text or "").strip():
        return True
    return False


def _make_delim_node(
    beg_chr: str,
    end_chr: str,
    body_nodes: List[ET._Element],
    sep_chr: str = "",
) -> ET._Element:
    d = ET.Element(_q("d"))
    dpr = ET.SubElement(d, _q("dPr"))
    beg = ET.SubElement(dpr, _q("begChr"))
    beg.set(_q("val"), beg_chr)
    if sep_chr:
        sep = ET.SubElement(dpr, _q("sepChr"))
        sep.set(_q("val"), sep_chr)
    end = ET.SubElement(dpr, _q("endChr"))
    end.set(_q("val"), end_chr)
    e = ET.SubElement(d, _q("e"))
    for bn in body_nodes:
        e.append(bn)
    return d


def _make_nary_node(
    chr_val: str,
    sub_mml: Optional[ET._Element],
    sup_mml: Optional[ET._Element],
    lim_loc: str,
    e_nodes: Optional[List[ET._Element]] = None,
) -> ET._Element:
    nary = ET.Element(_q("nary"))
    npr = ET.SubElement(nary, _q("naryPr"))
    ch = ET.SubElement(npr, _q("chr"))
    ch.set(_q("val"), chr_val)
    ll = ET.SubElement(npr, _q("limLoc"))
    ll.set(_q("val"), lim_loc)
    has_sub = not _is_empty_mml_node(sub_mml)
    has_sup = not _is_empty_mml_node(sup_mml)
    if not has_sub:
        sh = ET.SubElement(npr, _q("subHide"))
        sh.set(_q("val"), "1")
    if not has_sup:
        ph = ET.SubElement(npr, _q("supHide"))
        ph.set(_q("val"), "1")

    sub_el = ET.SubElement(nary, _q("sub"))
    if has_sub and sub_mml is not None:
        for ch_n in _convert_node(sub_mml):
            sub_el.append(ch_n)
    sup_el = ET.SubElement(nary, _q("sup"))
    if has_sup and sup_mml is not None:
        for ch_n in _convert_node(sup_mml):
            sup_el.append(ch_n)
    e_el = ET.SubElement(nary, _q("e"))
    if e_nodes:
        for en in e_nodes:
            e_el.append(en)
    return nary


def _append_converted_arg(parent: ET._Element, tag: str, mml_child: Optional[ET._Element]) -> ET._Element:
    el = ET.SubElement(parent, _q(tag))
    if mml_child is not None and not _is_empty_mml_node(mml_child):
        for n in _convert_node(mml_child):
            el.append(n)
    return el


def _convert_children(children: List[ET._Element]) -> List[ET._Element]:
    """Convert a sequence of sibling MathML nodes, pairing explicit `fence="true"` delimiters
    into native stretchy `<m:d>` groups and grouping simple `<m:nary>` operands cleanly."""
    out: List[ET._Element] = []
    i = 0
    n = len(children)

    while i < n:
        ch = children[i]
        ln = _local(ch)

        # Pair explicit `<mo fence="true">open</mo> ... <mo fence="true">close</mo>`
        if ln == "mo" and ch.get("fence") == "true":
            open_txt = (ch.text or "").strip()
            if open_txt in _MATCHING_FENCES or open_txt == "":
                depth = 1
                j = i + 1
                close_txt = ""
                matched_idx = -1
                while j < n:
                    cand = children[j]
                    if _local(cand) == "mo" and cand.get("fence") == "true":
                        ct = (cand.text or "").strip()
                        is_close = (
                            (open_txt in _SYMMETRIC_FENCES and ct == open_txt)
                            or ct in _MATCHING_FENCES.get(open_txt, set())
                            or (open_txt == "" and ct not in _OPEN_FENCES)
                        )
                        if is_close:
                            depth -= 1
                            if depth == 0:
                                close_txt = ct
                                matched_idx = j
                                break
                        elif ct in _OPEN_FENCES:
                            depth += 1
                    j += 1
                if matched_idx > i:
                    inner = _convert_children(children[i + 1 : matched_idx])
                    out.append(_make_delim_node(open_txt, close_txt, inner))
                    i = matched_idx + 1
                    continue
                if open_txt in _OPEN_FENCES and ch.get("form") == "prefix" and i + 1 < n:
                    # Handle unclosed prefix fences such as `latex2mathml`'s `\begin{cases}`:
                    # `<mrow><mo stretchy="true" fence="true" form="prefix">{</mo><mtable>...</mtable></mrow>`
                    if _local(children[i + 1]) == "mtable":
                        out.append(_make_delim_node(open_txt, "", _convert_node(children[i + 1])))
                        i += 2
                        continue
                    inner = _convert_children(children[i + 1 :])
                    out.append(_make_delim_node(open_txt, "", inner))
                    break

        converted = _convert_node(ch)
        out.extend(converted)
        i += 1

    return out


def _convert_mtable(node: ET._Element) -> ET._Element:
    m_el = ET.Element(_q("m"))
    mpr = ET.SubElement(m_el, _q("mPr"))
    rows = [c for c in list(node) if _local(c) == "mtr" or _local(c) == "mlabeledtr"]
    max_cols = 1
    for r in rows:
        cells = [c for c in list(r) if _local(c) == "mtd"]
        if len(cells) > max_cols:
            max_cols = len(cells)

    col_aligns = (node.get("columnalign") or "").split()
    if not col_aligns and rows:
        first_cells = [c for c in list(rows[0]) if _local(c) == "mtd"]
        if any(c.get("columnalign") for c in first_cells):
            col_aligns = [(c.get("columnalign") or "center") for c in first_cells]
    mcs = ET.SubElement(mpr, _q("mcs"))
    for c_idx in range(max_cols):
        mc = ET.SubElement(mcs, _q("mc"))
        mcpr = ET.SubElement(mc, _q("mcPr"))
        cnt_el = ET.SubElement(mcpr, _q("count"))
        cnt_el.set(_q("val"), "1")
        jc_raw = col_aligns[c_idx] if c_idx < len(col_aligns) else (col_aligns[-1] if col_aligns else "center")
        jc_val = _COL_ALIGN_MAP.get(jc_raw.lower(), "center")
        jc_el = ET.SubElement(mcpr, _q("mcJc"))
        jc_el.set(_q("val"), jc_val)

    for r in rows:
        mr = ET.SubElement(m_el, _q("mr"))
        cells = [c for c in list(r) if _local(c) == "mtd"]
        for cell in cells:
            _append_converted_arg(mr, "e", cell)
        for _ in range(max_cols - len(cells)):
            ET.SubElement(mr, _q("e"))
    return m_el


def _convert_mmultiscripts(node: ET._Element) -> ET._Element:
    children = list(node)
    if not children:
        return _make_run("")
    base = children[0]
    post: List[ET._Element] = []
    pre: List[ET._Element] = []
    in_pre = False
    for ch in children[1:]:
        if _local(ch) == "mprescripts":
            in_pre = True
            continue
        if in_pre:
            pre.append(ch)
        else:
            post.append(ch)

    cur_nodes = _convert_node(base)
    if pre:
        spre = ET.Element(_q("sPre"))
        pre_sub = pre[0] if len(pre) >= 1 else None
        pre_sup = pre[1] if len(pre) >= 2 else None
        _append_converted_arg(spre, "sub", pre_sub)
        _append_converted_arg(spre, "sup", pre_sup)
        e_el = ET.SubElement(spre, _q("e"))
        for cn in cur_nodes:
            e_el.append(cn)
        cur_nodes = [spre]

    if post:
        post_sub = post[0] if len(post) >= 1 else None
        post_sup = post[1] if len(post) >= 2 else None
        has_sub = not _is_empty_mml_node(post_sub)
        has_sup = not _is_empty_mml_node(post_sup)
        if has_sub and has_sup:
            node_out = ET.Element(_q("sSubSup"))
            e_el = ET.SubElement(node_out, _q("e"))
            for cn in cur_nodes:
                e_el.append(cn)
            _append_converted_arg(node_out, "sub", post_sub)
            _append_converted_arg(node_out, "sup", post_sup)
            return node_out
        if has_sub:
            node_out = ET.Element(_q("sSub"))
            e_el = ET.SubElement(node_out, _q("e"))
            for cn in cur_nodes:
                e_el.append(cn)
            _append_converted_arg(node_out, "sub", post_sub)
            return node_out
        if has_sup:
            node_out = ET.Element(_q("sSup"))
            e_el = ET.SubElement(node_out, _q("e"))
            for cn in cur_nodes:
                e_el.append(cn)
            _append_converted_arg(node_out, "sup", post_sup)
            return node_out

    return cur_nodes[0] if cur_nodes else _make_run("")


def _convert_node(node: ET._Element) -> List[ET._Element]:
    ln = _local(node)
    if ln in ("none", "annotation", "annotation-xml"):
        return []

    if ln in ("mrow", "mstyle", "mpadded", "mtd", "maction", "math"):
        return _convert_children(list(node))

    if ln == "semantics":
        kids = list(node)
        return _convert_node(kids[0]) if kids else []

    if ln == "mphantom":
        ph = ET.Element(_q("phant"))
        ppr = ET.SubElement(ph, _q("phantPr"))
        sh = ET.SubElement(ppr, _q("show"))
        sh.set(_q("val"), "0")
        e = ET.SubElement(ph, _q("e"))
        for cn in _convert_children(list(node)):
            e.append(cn)
        return [ph]

    if ln == "mi":
        txt = node.text or ""
        if not txt:
            return []
        mv = node.get("mathvariant")
        if mv is None:
            stripped = txt.strip()
            is_upper_greek = (
                len(stripped) == 1
                and ((0x0391 <= ord(stripped) <= 0x03A9 and ord(stripped) != 0x03A2) or stripped in ("\u03d2", "\u03f4"))
            )
            mv = "normal" if (len(stripped) > 1 or is_upper_greek) else "italic"
        return [_make_run(txt, mathvariant=mv)]

    if ln == "mn":
        txt = node.text or ""
        if not txt:
            return []
        mv = node.get("mathvariant") or "normal"
        return [_make_run(txt, mathvariant=mv)]

    if ln == "mo":
        txt = node.text or ""
        if not txt:
            return []
        mv = node.get("mathvariant")
        return [_make_run(txt, mathvariant=mv or "normal")]

    if ln == "mtext":
        txt = node.text or ""
        if not txt:
            return []
        return [_make_run(txt, mathvariant=node.get("mathvariant"), normal_text=True)]

    if ln == "mspace":
        sp = _space_text_for_width(node.get("width") or "")
        return [_make_run(sp, normal_text=True)] if sp else []

    if ln == "mfrac":
        kids = list(node)
        if len(kids) < 2:
            return _convert_children(kids)
        f = ET.Element(_q("f"))
        lt = (node.get("linethickness") or "").strip().lower()
        bevel = (node.get("bevelled") or "").strip().lower() == "true"
        if lt in ("0", "0px", "0pt", "0em"):
            fpr = ET.SubElement(f, _q("fPr"))
            tp = ET.SubElement(fpr, _q("type"))
            tp.set(_q("val"), "noBar")
        elif bevel:
            fpr = ET.SubElement(f, _q("fPr"))
            tp = ET.SubElement(fpr, _q("type"))
            tp.set(_q("val"), "skw")
        _append_converted_arg(f, "num", kids[0])
        _append_converted_arg(f, "den", kids[1])
        return [f]

    if ln == "msqrt":
        rad = ET.Element(_q("rad"))
        rpr = ET.SubElement(rad, _q("radPr"))
        dh = ET.SubElement(rpr, _q("degHide"))
        dh.set(_q("val"), "1")
        ET.SubElement(rad, _q("deg"))
        e = ET.SubElement(rad, _q("e"))
        for cn in _convert_children(list(node)):
            e.append(cn)
        return [rad]

    if ln == "mroot":
        kids = list(node)
        if len(kids) < 2:
            return _convert_children(kids)
        rad = ET.Element(_q("rad"))
        _append_converted_arg(rad, "deg", kids[1])
        _append_converted_arg(rad, "e", kids[0])
        return [rad]

    if ln in ("msub", "sup", "msup", "msubsup"):
        kids = list(node)
        if not kids:
            return []
        base = kids[0]
        nary_chr = _is_nary_operator_node(base)
        if nary_chr is not None:
            sub_n = kids[1] if ln in ("msub", "msubsup") and len(kids) >= 2 else None
            sup_n = (
                kids[1]
                if ln in ("msup", "sup") and len(kids) >= 2
                else (kids[2] if ln == "msubsup" and len(kids) >= 3 else None)
            )
            # Limits below/above arrive as <munder>/<munderover>; scripts are the inline side limits
            return [_make_nary_node(nary_chr, sub_n, sup_n, lim_loc="subSup")]

        if ln == "msub" and len(kids) >= 2:
            el = ET.Element(_q("sSub"))
            _append_converted_arg(el, "e", base)
            _append_converted_arg(el, "sub", kids[1])
            return [el]
        if ln in ("msup", "sup") and len(kids) >= 2:
            el = ET.Element(_q("sSup"))
            _append_converted_arg(el, "e", base)
            _append_converted_arg(el, "sup", kids[1])
            return [el]
        if ln == "msubsup" and len(kids) >= 3:
            if _is_empty_mml_node(kids[1]) and not _is_empty_mml_node(kids[2]):
                el = ET.Element(_q("sSup"))
                _append_converted_arg(el, "e", base)
                _append_converted_arg(el, "sup", kids[2])
                return [el]
            if _is_empty_mml_node(kids[2]) and not _is_empty_mml_node(kids[1]):
                el = ET.Element(_q("sSub"))
                _append_converted_arg(el, "e", base)
                _append_converted_arg(el, "sub", kids[1])
                return [el]
            el = ET.Element(_q("sSubSup"))
            _append_converted_arg(el, "e", base)
            _append_converted_arg(el, "sub", kids[1])
            _append_converted_arg(el, "sup", kids[2])
            return [el]
        return _convert_children(kids)

    if ln in ("munder", "mover", "munderover"):
        kids = list(node)
        if not kids:
            return []
        base = kids[0]
        nary_chr = _is_nary_operator_node(base)
        if nary_chr is not None:
            sub_n = kids[1] if ln in ("munder", "munderover") and len(kids) >= 2 else None
            sup_n = (
                kids[1]
                if ln == "mover" and len(kids) >= 2
                else (kids[2] if ln == "munderover" and len(kids) >= 3 else None)
            )
            return [_make_nary_node(nary_chr, sub_n, sup_n, lim_loc="undOvr")]

        if ln == "mover" and len(kids) >= 2:
            if _local(kids[1]) == "mo":
                op_txt = (kids[1].text or "").strip()
                if op_txt in _TOP_BAR_CHARS:
                    bar = ET.Element(_q("bar"))
                    bpr = ET.SubElement(bar, _q("barPr"))
                    pos = ET.SubElement(bpr, _q("pos"))
                    pos.set(_q("val"), "top")
                    _append_converted_arg(bar, "e", base)
                    return [bar]
                if op_txt in _GROUP_CHR_TOP:
                    gc = ET.Element(_q("groupChr"))
                    gpr = ET.SubElement(gc, _q("groupChrPr"))
                    ch = ET.SubElement(gpr, _q("chr"))
                    ch.set(_q("val"), op_txt)
                    pos = ET.SubElement(gpr, _q("pos"))
                    pos.set(_q("val"), "top")
                    _append_converted_arg(gc, "e", base)
                    return [gc]
                if op_txt in _ACCENT_CHARS:
                    acc = ET.Element(_q("acc"))
                    apr = ET.SubElement(acc, _q("accPr"))
                    ch = ET.SubElement(apr, _q("chr"))
                    ch.set(_q("val"), _ACCENT_CHARS[op_txt])
                    _append_converted_arg(acc, "e", base)
                    return [acc]
            lu = ET.Element(_q("limUpp"))
            _append_converted_arg(lu, "e", base)
            _append_converted_arg(lu, "lim", kids[1])
            return [lu]

        if ln == "munder" and len(kids) >= 2:
            if _local(kids[1]) == "mo":
                op_txt = (kids[1].text or "").strip()
                if op_txt in _BOT_BAR_CHARS:
                    bar = ET.Element(_q("bar"))
                    bpr = ET.SubElement(bar, _q("barPr"))
                    pos = ET.SubElement(bpr, _q("pos"))
                    pos.set(_q("val"), "bot")
                    _append_converted_arg(bar, "e", base)
                    return [bar]
                if op_txt in _GROUP_CHR_BOT:
                    gc = ET.Element(_q("groupChr"))
                    gpr = ET.SubElement(gc, _q("groupChrPr"))
                    ch = ET.SubElement(gpr, _q("chr"))
                    ch.set(_q("val"), op_txt)
                    pos = ET.SubElement(gpr, _q("pos"))
                    pos.set(_q("val"), "bot")
                    _append_converted_arg(gc, "e", base)
                    return [gc]
            ll = ET.Element(_q("limLow"))
            _append_converted_arg(ll, "e", base)
            _append_converted_arg(ll, "lim", kids[1])
            return [ll]

        if ln == "munderover" and len(kids) >= 3:
            ll = ET.Element(_q("limLow"))
            _append_converted_arg(ll, "e", base)
            _append_converted_arg(ll, "lim", kids[1])
            lu = ET.Element(_q("limUpp"))
            e_el = ET.SubElement(lu, _q("e"))
            e_el.append(ll)
            _append_converted_arg(lu, "lim", kids[2])
            return [lu]
        return _convert_children(kids)

    if ln == "mfenced":
        open_ch = node.get("open", "(")
        close_ch = node.get("close", ")")
        sep_ch = node.get("separators", ",")
        kids = list(node)
        d = _make_delim_node(
            open_ch,
            close_ch,
            _convert_node(kids[0]) if kids else [],
            sep_chr=sep_ch[:1] if len(kids) > 1 else "",
        )
        for kid in kids[1:]:
            _append_converted_arg(d, "e", kid)
        return [d]

    if ln == "mtable":
        return [_convert_mtable(node)]

    if ln == "menclose":
        notation = (node.get("notation") or "longdiv").lower().split()
        is_box = any(tok in notation for tok in ("box", "roundedbox"))
        strikes = [
            tag
            for name, tag in (
                ("horizontalstrike", "strikeH"),
                ("updiagonalstrike", "strikeBLTR"),
                ("downdiagonalstrike", "strikeTLBR"),
            )
            if name in notation
        ]
        if is_box or strikes:
            bb = ET.Element(_q("borderBox"))
            if strikes:
                bpr = ET.SubElement(bb, _q("borderBoxPr"))
                hidden = [] if is_box else ["hideTop", "hideBot", "hideLeft", "hideRight"]
                for tag in (*hidden, *strikes):
                    ET.SubElement(bpr, _q(tag)).set(_q("val"), "1")
            e = ET.SubElement(bb, _q("e"))
            for cn in _convert_children(list(node)):
                e.append(cn)
            return [bb]
        return _convert_children(list(node))

    if ln == "mmultiscripts":
        return [_convert_mmultiscripts(node)]

    if ln == "mglyph":
        alt = node.get("alt") or ""
        return [_make_run(alt, normal_text=True)] if alt else []

    # Fallback: recurse into children or emit raw text
    kids = list(node)
    if kids:
        return _convert_children(kids)
    txt = (node.text or "").strip()
    return [_make_run(txt, normal_text=True)] if txt else []


def mathml_to_omml_fallback(mml_root: ET._Element) -> ET._Element:
    """Convert a MathML `<math>` element directly into an `<m:oMath>` (or `<m:oMathPara>`)
    element without requiring Microsoft Office's ``MML2OMML.XSL``."""
    omath = ET.Element(_q("oMath"), nsmap={"m": M_NS})
    for child in _convert_node(mml_root):
        omath.append(child)
    if (mml_root.get("display") or "").lower() == "block":
        para = ET.Element(_q("oMathPara"), nsmap={"m": M_NS})
        para.append(omath)
        return para
    return omath
