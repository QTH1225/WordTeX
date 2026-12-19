"""Safe end-to-end integration test against Microsoft Word COM:
runs in an isolated hidden DispatchEx Word process (never touches user's open docs),
verifies zero-blank-line Display equations, `(1-1)` chapter_hyphen auto-numbering,
hidden-bookmark lossless re-editing, Page-4 array/amssymb constructs, batch font
unification, and native multi-line Backspace deletion."""

import pythoncom
import win32com.client

from wordtex.config import DEFAULT_MACROS
from wordtex.word_bridge import WordBridge


def test_word_com_hygiene_numbering_symbols_and_backspace():
    pythoncom.CoInitialize()
    app = win32com.client.DispatchEx("Word.Application")
    app.Visible = False

    temp_doc = None
    try:
        # Sub-test A: Display equation on empty doc has ZERO extra blank paragraphs or soft breaks
        temp_doc = app.Documents.Add()
        bridge = WordBridge()
        ok_d, msg_d = bridge.insert_equation(
            latex=r"\int_1^2 x \,\dd x",
            mode="display",
            math_font="Latin Modern Math",
            macros=DEFAULT_MACROS,
            target_doc=temp_doc,
        )
        assert ok_d, msg_d
        assert temp_doc.Paragraphs.Count == 1
        assert temp_doc.ContentControls.Count == 0
        assert "\x0b" not in temp_doc.Content.Text
        assert "\u200b" not in temp_doc.Content.Text
        temp_doc.Close(0)

        # Sub-test B: Inline, `(1-1)` chapter_hyphen numbered, Page-4 array, lossless metadata, & multi-line Backspace
        temp_doc = app.Documents.Add()
        raw_tex = r"\int_0^\infty \frac{\sin x}{x} \,\dd x = \frac{\pi}{2}"
        ok, msg = bridge.insert_equation(
            latex=raw_tex,
            mode="inline",
            math_font="Latin Modern Math",
            macros=DEFAULT_MACROS,
            target_doc=temp_doc,
        )
        assert ok, msg
        assert temp_doc.OMaths.Count == 1
        assert temp_doc.ContentControls.Count == 0
        # Inline equation on an empty line must NOT inject a visible ASCII space (`·` dot under ShowAll)
        assert temp_doc.OMaths.Item(1).Type == 1
        assert " " not in (temp_doc.Content.Text or "").replace(temp_doc.OMaths.Item(1).Range.Text or "", "")

        # Verify hidden _WTX_* bookmark + Document.Variables preserves lossless original LaTeX
        temp_doc.Bookmarks.ShowHidden = True
        wtx_bms = [
            temp_doc.Bookmarks.Item(i).Name
            for i in range(1, temp_doc.Bookmarks.Count + 1)
            if temp_doc.Bookmarks.Item(i).Name.startswith("_WTX_")
        ]
        temp_doc.Bookmarks.ShowHidden = False
        assert len(wtx_bms) == 1
        assert temp_doc.Variables(wtx_bms[0]).Value == raw_tex

        # Insert two `(1-1)` chapter_hyphen numbered paper equations (including Page-4 array + mbox!)
        eqs = (
            r"f(z) = \left\{ \begin{array}{rcl} \overline{z^2 + \cos z} & \mbox{for} & |z| < 3 \\ 0 & \mbox{for} & 3 \leqslant |z| \leqslant 5 \end{array} \right.",
            r"\aleph_0 < 2^{\aleph_0}, \quad A \varsubsetneq B \leadsto C",
        )
        for eq in eqs:
            ok_n, msg_n = bridge.insert_equation(
                latex=eq,
                mode="numbered",
                math_font="Latin Modern Math",
                numbering_style="chapter_hyphen",
                macros=DEFAULT_MACROS,
                target_doc=temp_doc,
            )
            assert ok_n, msg_n
            # Move to next line to insert subsequent equation
            app.Selection.TypeParagraph()

        assert temp_doc.OMaths.Count == 3
        temp_doc.Fields.Update()
        full_txt = temp_doc.Content.Text
        assert "错误" not in full_txt and "Error" not in full_txt
        assert "(1-1)" in full_txt and "(1-2)" in full_txt

        # Batch unify font across all 3 equations
        ok_c, _msg_c, count_c = bridge.unify_document_math_font("Cambria Math", target_doc=temp_doc)
        assert ok_c and count_c == 3
        assert temp_doc.OMathFontName == "Cambria Math"

        ok_u, _msg_u, count = bridge.unify_document_math_font("Latin Modern Math", target_doc=temp_doc)
        assert ok_u and count == 3
        assert temp_doc.OMathFontName == "Latin Modern Math"

        # Multi-line selection + Backspace MUST delete all equations cleanly!
        app.Selection.WholeStory()
        app.Selection.TypeBackspace()
        assert temp_doc.OMaths.Count == 0
        temp_doc.Close(0)

        # Sub-test C: Two-column adaptive numbered equations + `\ref` live REF field + batch `$...$` converter
        temp_doc = app.Documents.Add()
        temp_doc.PageSetup.TextColumns.SetCount(2)

        ok_2c, msg_2c = bridge.insert_equation(
            latex=r"E = mc^2",
            mode="numbered",
            math_font="Latin Modern Math",
            numbering_style="chapter_hyphen",
            macros=DEFAULT_MACROS,
            target_doc=temp_doc,
        )
        assert ok_2c, msg_2c
        eq_p = temp_doc.Paragraphs.Item(1)
        assert eq_p.Format.TabStops.Count == 2
        right_tab_pt = float(eq_p.Format.TabStops.Item(2).Position)
        # In a 2-column A4/Letter page, single column width is ~200-235 pt (must be < 300 pt, never 415+ pt!)
        assert 120.0 < right_tab_pt < 300.0

        temp_doc.Fields.Update()
        xrefs = bridge.list_numbered_equations(target_doc=temp_doc)
        assert len(xrefs) == 1
        num_lbl, xref_bm, tex_sum = xrefs[0]
        assert num_lbl == "(1-1)" and xref_bm.startswith("_WTXREF_") and tex_sum == "E = mc^2"

        app.Selection.TypeParagraph()
        app.Selection.TypeText("参见公式")
        ok_ref, msg_ref = bridge.insert_equation_cross_reference(xref_bm, target_doc=temp_doc)
        assert ok_ref, msg_ref
        temp_doc.Fields.Update()
        assert "参见公式(1-1)" in (temp_doc.Content.Text or "")

        # Paste mixed AI/Markdown prose + `$...$` + `$$...$$` + currency `$100 and $250` (must NOT convert currency!)
        app.Selection.TypeParagraph()
        prose_start = int(app.Selection.Range.Start)
        app.Selection.TypeText(
            "Server costs $100 per month and $250 per year. "
            r"设损失 $\mathcal{L}(\theta) = \frac{1}{2}x^2$ 且满足 \(\alpha + \beta = 1\)。"
        )
        app.Selection.TypeParagraph()
        app.Selection.TypeText(r"$$\int_0^1 x^2 \,\dd x = \frac{1}{3}$$")
        prose_end = int(app.Selection.Range.End)
        app.Selection.SetRange(prose_start, prose_end)

        ok_conv, msg_conv, conv_cnt = bridge.convert_latex_in_selection_or_doc(
            math_font="Latin Modern Math",
            macros=DEFAULT_MACROS,
            target_doc=temp_doc,
        )
        assert ok_conv and conv_cnt == 3, msg_conv
        assert temp_doc.OMaths.Count == 4  # 1 numbered + 3 batch-converted
        doc_text_after = temp_doc.Content.Text or ""
        assert "$100 per month and $250 per year." in doc_text_after

        # Sub-test D: Cross-Reference-Safe Re-Editing of Numbered Equation `(1-1)`
        # Place cursor inside the first numbered equation (`E = mc^2`), inspect for re-edit,
        # update it to `E = \sqrt{p^2c^2 + m_0^2c^4}` (with `\SI`), and verify `(1-1)` + `参见公式(1-1)` REF stay 100% intact!
        om_num = temp_doc.Paragraphs.Item(1).Range.OMaths.Item(1)
        mid_pos = (int(om_num.Range.Start) + int(om_num.Range.End)) // 2
        app.Selection.SetRange(mid_pos, mid_pos)
        ctx_num = bridge.inspect_equation_for_reedit(target_doc=temp_doc)
        assert ctx_num is not None
        assert ctx_num.was_numbered is True
        assert ctx_num.original_latex == r"E = mc^2"

        updated_num_tex = r"E = \sqrt{p^2c^2 + m_0^2c^4}, \quad g = \SI{9.8}{m/s^2}"
        ok_re, msg_re = bridge.insert_equation(
            latex=updated_num_tex,
            mode="numbered",
            math_font="Latin Modern Math",
            numbering_style="chapter_hyphen",
            macros=DEFAULT_MACROS,
            edit_ctx=ctx_num,
            target_doc=temp_doc,
        )
        assert ok_re, msg_re
        assert temp_doc.OMaths.Count == 4  # Exact in-place replacement, zero orphan equations!
        temp_doc.Fields.Update()
        full_after_reedit = temp_doc.Content.Text or ""
        assert "错误" not in full_after_reedit and "Error" not in full_after_reedit
        assert "参见公式(1-1)" in full_after_reedit

        # Sub-test E: Bidirectional `Word -> LaTeX / Markdown` Selection Export
        app.Selection.WholeStory()
        ok_exp, msg_exp, md_out, exp_cnt = bridge.export_selection_to_latex_markdown(
            target_doc=temp_doc,
            copy_to_clipboard=False,
        )
        assert ok_exp and exp_cnt == 4, msg_exp
        assert updated_num_tex in md_out
        assert r"\tag{1-1}" in md_out
        assert r"$\mathcal{L}(\theta) = \frac{1}{2}x^2$" in md_out
        assert r"$\alpha + \beta = 1$" in md_out
        assert "$$" in md_out and r"\int_0^1 x^2 \,\dd x = \frac{1}{3}" in md_out
    finally:
        if temp_doc is not None:
            temp_doc.Close(0)
        app.Quit()
