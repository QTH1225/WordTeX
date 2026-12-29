"""Regression tests for confirmed Word/WPS bridge and host_health P2 fixes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from test_word_bridge_fake_com import Ch, Coll, Doc, Field, Rng, ENGINE
from wordtex import host_health, omml_engine, word_bridge
from wordtex.word_bridge import WordBridge, _is_field_error_text, omml_fingerprint

M = omml_engine.M_NS
W = omml_engine.W_NS


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setattr(WordBridge, "focus_word_window", staticmethod(lambda: None))
    return WordBridge(ENGINE)


# --- 1. omml_fingerprint detects style edits and math alphanumerics --------------------------------


def _wrap_omath(inner: str) -> str:
    return f'<w:body xmlns:w="{W}"><w:p><m:oMath xmlns:m="{M}">{inner}</m:oMath></w:p></w:body>'


def test_fingerprint_detects_run_style_and_math_alphanumeric_edits():
    plain = _wrap_omath('<m:r><m:t>R</m:t></m:r>')
    bb_unicode = _wrap_omath('<m:r><m:t>\u211d</m:t></m:r>')
    bb_scr = _wrap_omath('<m:r><m:rPr><m:scr m:val="double-struck"/></m:rPr><m:t>R</m:t></m:r>')
    bold_sty = _wrap_omath('<m:r><m:rPr><m:sty m:val="b"/></m:rPr><m:t>a</m:t></m:r>')
    bold_unicode = _wrap_omath('<m:r><m:t>\U0001d41a</m:t></m:r>')
    plain_a = _wrap_omath('<m:r><m:t>a</m:t></m:r>')
    upright_x = _wrap_omath('<m:r><m:rPr><m:sty m:val="p"/></m:rPr><m:t>x</m:t></m:r>')
    italic_x = _wrap_omath('<m:r><m:t>x</m:t></m:r>')
    explicit_italic_x = _wrap_omath('<m:r><m:rPr><m:sty m:val="i"/></m:rPr><m:t>x</m:t></m:r>')
    bold_word = _wrap_omath('<m:r><w:rPr><w:b/></w:rPr><m:t>a</m:t></m:r>')
    bold_off = _wrap_omath('<m:r><w:rPr><w:b w:val="0"/></w:rPr><m:t>a</m:t></m:r>')
    nor_sin = _wrap_omath('<m:r><m:rPr><m:nor/></m:rPr><m:t>sin</m:t></m:r>')
    plain_sin = _wrap_omath('<m:r><m:t>sin</m:t></m:r>')

    fp_plain = omml_fingerprint(plain)
    assert fp_plain and fp_plain.startswith("v1:")
    assert omml_fingerprint(bb_unicode) != fp_plain
    assert omml_fingerprint(bb_scr) != fp_plain
    assert omml_fingerprint(bold_sty) != omml_fingerprint(plain_a)
    assert omml_fingerprint(bold_unicode) != omml_fingerprint(plain_a)
    assert omml_fingerprint(bold_word) != omml_fingerprint(plain_a)
    assert omml_fingerprint(bold_off) == omml_fingerprint(plain_a)
    assert omml_fingerprint(upright_x) != omml_fingerprint(italic_x)
    assert omml_fingerprint(explicit_italic_x) == omml_fingerprint(italic_x)
    assert omml_fingerprint(nor_sin) != omml_fingerprint(plain_sin)

    # Font, size, and U+2061 invisibles remain invariant
    f1 = _wrap_omath('<m:r><w:rPr><w:rFonts w:ascii="Latin Modern Math"/><w:sz w:val="24"/></w:rPr><m:t>x\u2061</m:t></m:r>')
    f2 = _wrap_omath('<m:r><w:rPr><w:rFonts w:ascii="Cambria Math"/><w:sz w:val="32"/></w:rPr><m:t>x</m:t></m:r>')
    assert omml_fingerprint(f1) == omml_fingerprint(f2)


# --- 2. list_numbered_equations scans _NUMBERING_STORIES -------------------------------------------


def test_list_and_xref_numbered_equations_across_numbering_stories(bridge):
    doc = Doc("\t#\t(1)\r见\r")
    doc.put(0, "#", "a")
    fn = doc.add_story(2, "\t@\t(2)\r")
    doc.put(1, "@", "b")
    tf = doc.add_story(5, "\t!\t(3)\r")
    doc.put(2, "!", "c")
    hdr = doc.add_story(7, "\t?\t(99)\r")
    doc.put(3, "?", "h")

    # Header (story 7) must be excluded; body (1), footnote (2), text frame (5) included
    entries = bridge.list_numbered_equations(target_doc=doc)
    assert [(label, tex) for label, _ref, tex in entries] == [
        ("(1)", "a"),
        ("(2)", "b"),
        ("(3)", "c"),
    ]
    assert hdr is not None and fn is not None and tf is not None

    # Cross-referencing the footnote equation creates its bookmark in the footnote story
    doc.cursor(0, len(doc.text()) - 1)
    ok, msg = bridge.insert_equation_cross_reference(entries[1][1], target_doc=doc)
    assert ok, msg
    (bm_name,) = doc.marks
    story_key, _s, _e = doc.marks[bm_name]
    assert story_key == fn.key
    assert doc.Bookmarks(bm_name).Range.Text == "(2)"
    assert doc.text().endswith("见(2)\r")

    # Cross-referencing the text-frame equation creates its bookmark in the text-frame story
    ok, msg = bridge.insert_equation_cross_reference(entries[2][1], target_doc=doc)
    assert ok, msg
    assert len(doc.marks) == 2
    assert any(k == tf.key for k, _s, _e in doc.marks.values())


# --- 3. _compute_active_column_width unequal TextColumns & wdUndefined cell ------------------------


def test_compute_active_column_width_unequal_columns_and_undefined_cell():
    cols = [
        SimpleNamespace(Width=150.0, SpaceAfter=20.0),
        SimpleNamespace(Width=330.0, SpaceAfter=0.0),
    ]
    text_cols = SimpleNamespace(Count=2, Width=9999999.0, Spacing=18.0, Item=lambda i: cols[i - 1])
    ps = SimpleNamespace(PageWidth=600.0, LeftMargin=50.0, RightMargin=50.0, TextColumns=text_cols)
    sec = SimpleNamespace(PageSetup=ps)

    def _para_at(x_pos, cells=(), tables=()):
        rng = SimpleNamespace(
            Cells=Coll(cells),
            Tables=Coll(tables),
            Sections=Coll([sec]),
            Information=lambda _k: x_pos,
        )
        return SimpleNamespace(Range=rng)

    # Col 1 (rel_x = 10 < 160) vs Col 2 (rel_x = 180 >= 160)
    assert WordBridge._compute_active_column_width(_para_at(60.0)) == 150.0
    assert WordBridge._compute_active_column_width(_para_at(230.0)) == 330.0

    # Merged/autofit cell reporting wdUndefined (9999999) estimates column share instead of 500pt
    cell = SimpleNamespace(Width=9999999.0, LeftPadding=5.0, RightPadding=5.0)
    tbl = SimpleNamespace(Columns=Coll([object(), object(), object()]))
    cw = WordBridge._compute_active_column_width(_para_at(60.0, cells=[cell], tables=[tbl]))
    assert cw == pytest.approx(500.0 / 3.0 - 10.0)


# --- 4. update_all_fields avoids TOC modal & runs cross-story REF second pass ----------------------


def test_update_all_fields_updates_toc_silently_and_refreshes_cross_story_refs(bridge):
    doc = Doc("TOC REF SEQ\r")
    fn = doc.add_story(2, "FN\r")
    events = []

    def _make_field(story, code):
        fid = len(doc.field_codes) + 1
        doc.field_codes[fid] = f" {code} "

        class _F(Field):
            def Update(self):
                events.append((story.key, code.strip()))

        return _F(story, fid)

    toc_f = _make_field(doc.stories[0], "TOC \\o '1-3'")
    ref_f = _make_field(doc.stories[0], "REF _WTXREF_1 \\h")
    seq_f = _make_field(fn, "SEQ Equation \\* ARABIC")
    doc.TablesOfContents = Coll([SimpleNamespace(Update=lambda: events.append(("toc_obj", "Update")))])

    orig_fields = Rng.Fields.fget

    def _fields(self):
        if self._s is doc.stories[0]:
            coll = Coll([toc_f, ref_f])
            coll.Update = lambda: events.append(("body_all", "Update"))
            return coll
        if self._s is fn:
            coll = Coll([seq_f])
            coll.Update = lambda: events.append(("fn_all", "Update"))
            return coll
        return orig_fields(self)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Rng, "Fields", property(_fields))
        ok, msg, count = bridge.update_all_fields(target_doc=doc)

    assert ok and count == 3, msg
    # TOC updated via TablesOfContents.Update(), never via story.Fields.Update()
    assert ("toc_obj", "Update") in events
    assert ("body_all", "Update") not in events
    # REF updated in pass 2 strictly AFTER later-story SEQ updated
    seq_pos = events.index(("fn_all", "Update"))
    ref_positions = [i for i, ev in enumerate(events) if ev == (0, "REF _WTXREF_1 \\h")]
    assert len(ref_positions) == 2 and ref_positions[-1] > seq_pos


# --- 5. Localized STYLEREF / REF error detection ---------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("错误！没有样式。", True),
        ("Error! No text of specified style in document.", True),
        ("Fehler! Keine Formatvorlage.", True),
        ("Erreur ! Aucun texte.", True),
        ("エラー! 指定されたスタイル。", True),
        ("오류! 스타일 없음.", True),
        ("Ошибка! Стиль не найден.", True),
        ("Virhe! Tuntematon tyyli.", True),
        ("1", False),
        ("12", False),
        ("II", False),
        ("", False),
    ],
)
def test_field_error_text_covers_localized_word_errors(text, expected):
    assert _is_field_error_text(text) is expected


def test_numbered_equation_falls_back_on_german_styleref_error(bridge):
    doc = Doc("第2章 方法\r\r")
    doc.stories[0].chars[6].para.update(outline=1, style="标题 1")
    real_add = doc._add_field

    def _german_add(rng, kind, code, keep):
        if code.startswith("STYLEREF"):
            fid = len(doc.field_codes) + 1
            doc.field_codes[fid] = f" {code} "
            txt = "Fehler! Keine Überschrift."
            rng._s.splice(rng.Start, rng.End, [Ch(c, field=fid) for c in txt])
            return Field(rng._s, fid)
        return real_add(rng, kind, code, keep)

    doc.Fields.Add = _german_add
    doc.cursor(0, len(doc.text()) - 1)
    ok, msg = bridge.insert_equation("x", mode="numbered", numbering_style="chapter_hyphen", target_doc=doc)
    assert ok, msg
    assert doc.text().endswith("\tx\t(2-1)\r")


# --- 6. Export placeholder, skipped count & single-equation unread warning -------------------------


def test_export_marks_unreadable_equations_with_placeholder_and_warns(bridge, monkeypatch):
    doc = Doc("前 # 中 @ 后\r")
    doc.put(0, "#", "x")
    doc.put(0, "@", "y")
    real_extract = bridge._extract_omath_latex

    def _partial_extract(d, om):
        if om.Range.Text == "y":
            return "", False
        return real_extract(d, om)

    monkeypatch.setattr(bridge, "_extract_omath_latex", _partial_extract)
    doc.cursor(0, 0, len(doc.text()) - 1)
    ok, msg, exported, count = bridge.export_selection_to_latex_markdown(target_doc=doc, copy_to_clipboard=False)
    assert (ok, count) == (True, 1), msg
    assert "[公式导出失败]" in exported and "$x$" in exported
    assert "1 个公式未能导出" in msg


def test_single_equation_export_warns_on_unread_content(bridge, monkeypatch):
    doc = Doc("甲#乙\r")
    pos = doc.put(0, "#", "x+z")
    doc.marks["_WTX_A"] = (0, pos, pos + 1)
    doc.Variables.Add("_WTX_A", "x")
    doc.cursor(0, pos)
    monkeypatch.setattr(ENGINE, "omml_to_latex_fallback", lambda _xml: None)

    ok, msg, exported, count = bridge.export_selection_to_latex_markdown(target_doc=doc, copy_to_clipboard=False)
    assert (ok, count) == (True, 1)
    assert exported == "$x$"
    assert "警告" in msg and "无法读取" in msg


# --- 7. unify_document_math_font error copy includes partial count ---------------------------------


def test_unify_document_math_font_reports_font_copy_and_partial_count(bridge, monkeypatch):
    doc = Doc("#\r")
    doc.put(0, "#", "x")

    def _iter_boom(d):
        yield d.Content
        raise RuntimeError("story crash")

    monkeypatch.setattr(WordBridge, "_iter_story_ranges", staticmethod(_iter_boom))
    ok, msg, count = bridge.unify_document_math_font("Cambria Math", target_doc=doc)
    assert (ok, count) == (False, 1)
    assert "批量切换字体失败" in msg and "批量转换失败" not in msg
    assert "1 个公式" in msg


# --- 8. Deferred fingerprint survives invalidated snapshot range in same paragraph -----------------


def test_deferred_fingerprint_falls_back_to_bookmark_when_snapshot_invalidated(bridge, monkeypatch):
    doc = Doc("甲 $x$ 乙 $y$ 丙\r")
    doc.Application.with_undo = False
    doc.fail_insert_at = 2

    real_xml = Rng.WordOpenXML.fget
    calls = {"snap": 0}

    def _flaky_xml(self):
        # Simulate snapshot range invalidation on the deferred call (no ShowHidden yet)
        if not doc.Bookmarks.ShowHidden and calls["snap"] == 0 and any(c.om for c in self._s.chars[self.Start:self.End]):
            if self.Start == 2 and self.End == 3:
                calls["snap"] += 1
                raise RuntimeError("range invalidated")
        return real_xml(self)

    monkeypatch.setattr(Rng, "WordOpenXML", property(_flaky_xml))
    ok, _msg, count = bridge.convert_latex_in_selection_or_doc(target_doc=doc)
    assert (ok, count) == (False, 1)
    prints = [v.Value for name, v in doc.Variables.data.items() if name.endswith("_FP")]
    assert len(prints) == 1 and prints[0].startswith("v1:")


# --- 9. host_health unknown elevation and hidden FindWindowW fallback ------------------------------


def test_host_health_reports_unknown_elevation_and_skips_hidden_opus(monkeypatch):
    monkeypatch.setattr(host_health._ft, "LAST_OPUS_HWND", 0)
    monkeypatch.setattr(host_health, "_enum_visible_opus_windows", lambda: [])
    monkeypatch.setattr(host_health, "find_mml2omml_xsl_path", lambda: None)
    monkeypatch.setattr(host_health, "detect_host_app_name", lambda _h: "Microsoft Word")

    fake_user32 = SimpleNamespace(
        FindWindowW=lambda _cls, _title: 1234,
        IsWindowVisible=lambda _h: False,
        IsWindow=lambda _h: True,
        GetWindowThreadProcessId=lambda _h, pid: setattr(pid._obj, "value", 4242),
    )
    monkeypatch.setattr(host_health, "user32", fake_user32)
    monkeypatch.setattr(host_health, "_is_pid_elevated", lambda _pid: None)

    import wordtex.config as cfg

    monkeypatch.setattr(cfg, "detect_installed_math_fonts", lambda: {"Latin Modern Math"})
    monkeypatch.setattr(cfg, "bundled_font_path", lambda _name: None)

    # Hidden OpusApp window must NOT report word_running=True
    res_hidden = host_health.check_word_uipi_and_health()
    assert res_hidden["word_running"] is False

    # Visible window with word_elev=None must NOT show green "权限一致"
    fake_user32.IsWindowVisible = lambda _h: True
    res_unknown = host_health.check_word_uipi_and_health()
    assert res_unknown["word_running"] is True
    assert res_unknown["uipi_mismatch"] is False
    assert res_unknown["uipi_ok"] is False
    uipi_row = next(r for r in res_unknown["rows"] if "UIPI" in r[0])
    assert uipi_row[2] is False and "权限一致" not in uipi_row[1] and "未知" in uipi_row[1]
