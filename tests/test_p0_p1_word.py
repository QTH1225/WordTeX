"""Regression tests for confirmed Word/WPS bridge P1 fixes using fake COM objects."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from test_word_bridge_fake_com import Ch, Coll, Doc, Field, Para, Rng, ENGINE
from wordtex import word_bridge
from wordtex.word_bridge import (
    EditSessionContext,
    WordBridge,
    _para_body_end,
    extract_latex_math_spans,
)


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setattr(WordBridge, "focus_word_window", staticmethod(lambda: None))
    return WordBridge(ENGINE)


# --- P1 #2: Caret placed strictly after REF field closing `\x15` ------------------------------------


class _WordFieldDoc(Doc):
    """Models Word's field character stream `\\x13 code \\x14 result \\x15`."""

    def __init__(self, text="\r", expose_field_codes=True, support_field_select=True):
        self._expose_field_codes = expose_field_codes
        self._support_field_select = support_field_select
        super().__init__(text=text)
        self.sel.Collapse = self._collapse_sel

    def _collapse_sel(self, direction):
        if direction == word_bridge.WD_COLLAPSE_END:
            self.sel.Start = self.sel.End
        else:
            self.sel.End = self.sel.Start

    def _add_field(self, rng, _kind, code, _keep):
        field_id = len(self.field_codes) + 1
        self.field_codes[field_id] = f" {code} "
        name = code.split()[1]
        if code.startswith("REF"):
            result = self.Bookmarks(name).Range.Text
        else:
            result = "错误！没有样式。" if code.startswith("STYLEREF") else "1"
        field_chars = (
            [Ch("\x13", field=field_id)]
            + [Ch(c, field=field_id) for c in f" {code} "]
            + [Ch("\x14", field=field_id)]
            + [Ch(c, field=field_id) for c in result]
            + [Ch("\x15", field=field_id)]
        )
        # Mark result range strictly between \x14 and \x15, matching Word COM `Field.Result`
        start = rng.Start
        rng._s.splice(start, rng.End, field_chars)
        res_start = start + 1 + len(f" {code} ") + 1
        res_end = res_start + len(result)
        field_end = res_end + 1
        doc = self

        class _WordField(Field):
            @property
            def Result(self):
                return Rng(rng._s, res_start, res_end)

            def Select(self):
                if not doc._support_field_select:
                    raise AttributeError("Select")
                doc.sel._set(rng._s, start, field_end)

        return _WordField(rng._s, field_id)


def _patch_field_char_text(monkeypatch, expose_field_codes: bool):
    real_text = Rng.Text.fget

    def _text(self):
        mode = getattr(self, "TextRetrievalMode", None)
        with_codes = mode is not None and mode.IncludeFieldCodes and expose_field_codes
        if with_codes:
            with_hidden = mode.IncludeHiddenText
            return "".join(c.ch for c in self._s.chars[self.Start:self.End] if with_hidden or not c.hidden) or None
        raw = real_text(self)
        if raw is None:
            return None
        return "".join(ch for ch in raw if ch not in "\x13\x14\x15") or None

    monkeypatch.setattr(Rng, "Text", property(_text))


@pytest.mark.parametrize(
    "expose_field_codes, support_field_select",
    [
        (True, False),   # detected via IncludeFieldCodes `\x15` check
        (False, True),   # fallback via fld.Select() + sel.Collapse(WD_COLLAPSE_END)
    ],
)
def test_ref_caret_lands_strictly_after_field_end_marker(bridge, monkeypatch, expose_field_codes, support_field_select):
    _patch_field_char_text(monkeypatch, expose_field_codes=expose_field_codes)
    doc = _WordFieldDoc("\t#\t(1)\r见\r", expose_field_codes=expose_field_codes, support_field_select=support_field_select)
    doc.put(0, "#", "a")
    ref = bridge.list_numbered_equations(target_doc=doc)[0][1]
    doc.cursor(0, len(doc.stories[0].chars) - 1)

    ok, msg = bridge.insert_equation_cross_reference(ref, target_doc=doc)
    assert ok, msg
    field_end = doc.text().index("\x15") + 1
    assert (doc.sel.Start, doc.sel.End) == (field_end, field_end)

    # Subsequent typing must land outside the REF field (no `field` tag on typed chars)
    doc.sel.TypeText("后续正文")
    typed_chars = doc.stories[0].chars[field_end:field_end + 4]
    assert "".join(c.ch for c in typed_chars) == "后续正文"
    assert all(c.field is None for c in typed_chars)


# --- P1 #3: Re-edit guard checks `_document_id(doc)` (`FullName`) ------------------------------------


def test_reedit_rejects_same_named_document_with_different_full_name(bridge):
    doc_a = Doc("设 # 为能量\r", name="论文.docx")
    doc_a.FullName = r"C:\project_a\论文.docx"
    doc_b = Doc("设 # 为能量\r", name="论文.docx")
    doc_b.FullName = r"D:\project_b\论文.docx"

    doc_a.cursor(0, doc_a.put(0, "#", "E"))
    doc_b.put(0, "#", "E")
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc_a)
    assert ctx is not None and ctx.doc_id == doc_a.FullName

    doc_b.cursor(0, 0)
    ok, msg = bridge.insert_equation("F", edit_ctx=ctx, target_doc=doc_b)
    assert not ok and "不是打开公式时的文档" in msg
    assert doc_b.text() == "设 E 为能量\r"

    # Original document still succeeds
    ok, msg = bridge.insert_equation("F", edit_ctx=ctx, target_doc=doc_a)
    assert ok, msg
    assert doc_a.text() == "设 F 为能量\r"


def test_reedit_context_without_doc_id_stays_backwards_compatible(bridge):
    doc = Doc("设 # 为能量\r", name="论文.docx")
    pos = doc.put(0, "#", "E")
    om_rng = doc.OMaths.Item(1).Range
    ctx = EditSessionContext(
        doc_name="论文.docx",
        range_start=om_rng.Start,
        range_end=om_rng.End,
        original_latex="E",
        source_text=om_rng.Text or "",
    )
    assert ctx.doc_id == ""
    doc.cursor(0, pos)
    ok, msg = bridge.insert_equation("F", edit_ctx=ctx, target_doc=doc)
    assert ok, msg
    assert doc.text() == "设 F 为能量\r"


# --- P1 #4: Table-cell `\r\x07` handled by `_para_body_end` ------------------------------------------


class _CellPara(Para):
    """Paragraph whose Range includes Word's 1-offset-unit trailing table-cell marker `\\r\\x07`."""

    @property
    def Range(self):
        chars = self._s.chars
        idx = next(i for i, c in enumerate(chars) if c is self._mark)
        end = idx + 1
        start = idx
        while start > 0 and chars[start - 1].ch not in ("\r", "\r\x07"):
            start -= 1
        rng = Rng(self._s, start, end)
        rng.Cells = Coll([SimpleNamespace(Width=300.0, LeftPadding=5.0, RightPadding=5.0)])
        return rng


class _TableCellDoc(Doc):
    """Fake doc modeling Word COM's 1-offset-unit `\\r\\x07` table-cell end marker."""

    def __init__(self, text="\r\x07"):
        super().__init__(text="")
        self.stories[0].chars = self._parse_chars(text)

    @staticmethod
    def _parse_chars(text: str):
        chars = []
        i = 0
        while i < len(text):
            if text.startswith("\r\x07", i):
                chars.append(Ch("\r\x07", para={"outline": 10, "style": "正文", "tabs": [], "indent": 21}))
                i += 2
            else:
                chars.append(Ch(text[i]))
                i += 1
        return chars


@pytest.fixture
def table_paras(monkeypatch):
    def _paragraphs(self):
        out, start = [], 0
        for i, c in enumerate(self._s.chars):
            if c.ch in ("\r", "\r\x07"):
                end = i + 1
                if start < max(self.End, self.Start + 1) and end > self.Start:
                    out.append(_CellPara(self._s, c))
                start = end
        return Coll(out)

    monkeypatch.setattr(Rng, "Paragraphs", property(_paragraphs))


def test_para_body_end_uses_word_com_single_unit_cell_marker():
    def _make(start, end, text=None, raises=False):
        class _R:
            Start = start
            End = end

            @property
            def Text(self):
                if raises:
                    raise RuntimeError("unreadable")
                return text

        return SimpleNamespace(Range=_R())

    assert _para_body_end(_make(0, 4, "abc\r")) == 3
    assert _para_body_end(_make(0, 1, "\r")) == 0
    # Word COM maps `\r\x07` to a single offset unit (`"abc\r\x07"` has Start=0, End=4)
    assert _para_body_end(_make(0, 4, "abc\r\x07")) == 3
    assert _para_body_end(_make(0, 1, "\r\x07")) == 0
    assert _para_body_end(_make(0, 5, raises=True)) == 4


def test_table_cell_numbered_line_and_xref_exclude_cr_bell(bridge, table_paras):
    doc = _TableCellDoc("\t#\t(1)\r\x07见\r")
    doc.put(0, "#", "a")
    para = doc.Range(0, 1).Paragraphs.Item(1)
    assert para.Range.Text.endswith("\r\x07")

    info = bridge._numbered_line(para)
    assert info is not None and info.label == "(1)"
    assert doc.Range(info.label_start, info.label_end).Text == "(1)"

    entries = bridge.list_numbered_equations(target_doc=doc)
    assert entries[0][0] == "(1)"
    doc.cursor(0, len(doc.stories[0].chars) - 1)
    ok, msg = bridge.insert_equation_cross_reference(entries[0][1], target_doc=doc)
    assert ok, msg
    (bm_name,) = doc.marks
    assert doc.Bookmarks(bm_name).Range.Text == "(1)"
    assert "\r" not in doc.Bookmarks(bm_name).Range.Text
    assert doc.text().startswith("\t") and "\r\x07见(1)\r" in doc.text()


def test_table_cell_insert_switch_batch_protect_and_export(bridge, table_paras):
    # 1. Insert numbered equation in empty table cell
    doc = _TableCellDoc("\r\x07")
    doc.cursor(0, 0)
    ok, msg = bridge.insert_equation("E", mode="numbered", target_doc=doc)
    assert ok, msg
    assert doc.text() == "\tE\t(1)\r\x07"
    bm = next(n for n in doc.marks if n.startswith("_WTXREF_"))
    assert doc.Bookmarks(bm).Range.Text == "(1)"
    assert doc.sel.Start == doc.text().index("\r\x07")

    # 2. Switch numbered -> display inside table cell without corrupting `\r\x07`
    doc.cursor(0, 1)
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    assert ctx is not None and ctx.was_numbered
    ok, msg = bridge.insert_equation("F", mode="display", edit_ctx=ctx, target_doc=doc)
    assert ok, msg
    assert doc.text() == "F\r\x07"
    assert doc.sel.Start == doc.text().index("\r\x07")

    # 3. Export table cell cleanly
    doc.cursor(0, 0, len(doc.stories[0].chars))
    ok, _msg, exported, eq_count = bridge.export_selection_to_latex_markdown(
        target_doc=doc, copy_to_clipboard=False
    )
    assert (ok, eq_count) == (True, 1)
    assert "\r" not in exported and "\x07" not in exported

    # 4. Non-undo protect() rollback preserves `\r\x07`
    doc.Application.with_undo = False
    doc.fail_insert_at = doc.insert_calls + 1
    doc.cursor(0, 0)
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    ok, msg = bridge.insert_equation("G", edit_ctx=ctx, target_doc=doc)
    assert not ok and "已恢复原状" in msg
    assert doc.text() == "F\r\x07"

    # 5. Batch display conversion in table cell keeps `\r\x07`
    batch_doc = _TableCellDoc("$$x=1$$\r\x07")
    ok, msg, count = bridge.convert_latex_in_selection_or_doc(target_doc=batch_doc)
    assert (ok, count) == (True, 1), msg
    assert batch_doc.text() == "x=1\r\x07"
    assert batch_doc.OMaths.Item(1).Type == 0


# --- P1 #5: Batch parser stray markers, empty `$$ $$`, and control breaks ---------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("孤立 \\[ 正文 \\[x=1\\]", [("x=1", "display")]),
        ("孤立 \\[\r正文\r\\[x=1\\]", [("x=1", "display")]),
        ("孤立 \\[ 正文 \\] \\[x=1\\]", [("x=1", "display")]),
        ("\\[ a \\\\[2pt] b \\]", [("a \\\\[2pt] b", "display")]),
        ("孤立 $$ 正文 $$x=1$$", [("x=1", "display")]),
        ("$$ $$x=1$$", [("x=1", "display")]),
        ("$$  $$ $$x=1$$", [("x=1", "display")]),
        ("\\[ \\] \\[x=1\\]", [("x=1", "display")]),
        ("$$ $$", []),
        ("\\[ \\]", []),
        ("\\(a\x0bb\\)", []),
        ("\\(a\x0cb\\)", []),
        ("\\(a\x0eb\\)", []),
        ("$a\x0bb$", []),
        ("$a\x0cb$", []),
        ("$a\x0eb$", []),
        ("$$a\x0cb$$", []),
        ("$$a\x0eb$$", []),
        ("$$a\x0cb$$x=1$$", [("x=1", "display")]),
        ("孤立 \\( a\x0bb \\(x=1\\)", [("x=1", "inline")]),
        ("$$a\x0bb$$", [("a\x0bb", "display")]),
        ("$$孤立\x0b正文$$", []),
        ("$$速度=路程/时间$$", [("速度=路程/时间", "display")]),
        (r"$$\text{结论}$$", [(r"\text{结论}", "display")]),
    ],
)
def test_batch_parser_handles_stray_markers_empty_pairs_and_control_breaks(text, expected):
    assert [(inner, mode) for _full, inner, mode in extract_latex_math_spans(text)] == expected


# --- P1 #9: `_DocEdit` must not clobber another add-in's custom undo record -------------------------


class _TrackingRecord:
    def __init__(self):
        self.open = False
        self.has_changes = False
        self.title = ""
        self.start_calls = 0
        self.end_calls = 0

    @property
    def IsRecordingCustomRecord(self):
        return self.open

    def StartCustomRecord(self, title):
        self.start_calls += 1
        self.title = title
        self.open = True
        self.has_changes = False

    def EndCustomRecord(self):
        self.end_calls += 1
        self.open = False


@pytest.mark.parametrize("fail_insert", [False, True])
def test_doc_edit_leaves_foreign_custom_undo_record_untouched(bridge, fail_insert):
    doc = Doc("设 # 为能量\r")
    rec = _TrackingRecord()
    doc.Application.record = rec
    rec.StartCustomRecord("foreign add-in")

    doc.cursor(0, doc.put(0, "#", "E"))
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    before = doc.text()
    if fail_insert:
        doc.fail_insert_at = 1

    ok, _msg = bridge.insert_equation("F", edit_ctx=ctx, target_doc=doc)
    assert ok is (not fail_insert)
    assert rec.start_calls == 1
    assert rec.end_calls == 0
    assert rec.open is True
    assert rec.title == "foreign add-in"
    if fail_insert:
        assert doc.text() == before


def test_doc_edit_opens_and_closes_its_own_undo_record(bridge):
    doc = Doc("甲\r")
    rec = _TrackingRecord()
    doc.Application.record = rec

    ok, msg = bridge.insert_equation("x", target_doc=doc)
    assert ok, msg
    assert rec.start_calls == 1
    assert rec.end_calls == 1
    assert rec.open is False
