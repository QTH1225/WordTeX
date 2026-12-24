"""Phase 2 UX polish tests for `wordtex/word_bridge.py` using fake COM objects."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from test_word_bridge_fake_com import Ch, Doc, Field, ENGINE
from wordtex.word_bridge import WordBridge, prune_orphan_wtx_variables


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setattr(WordBridge, "focus_word_window", staticmethod(lambda: None))
    return WordBridge(ENGINE)


# --- 1. Static chapter-prefix fallback feedback ----------------------------------------------------


def test_static_chapter_prefix_fallback_is_reported_clearly(bridge):
    doc = Doc("第2章 方法\r\r")
    doc.stories[0].chars[6].para.update(outline=1, style="标题 1")
    doc.cursor(0, len(doc.text()) - 1)

    ok, msg = bridge.insert_equation("x", mode="numbered", numbering_style="chapter_hyphen", target_doc=doc)
    assert ok
    assert msg.startswith("OK")
    assert "2-" in msg and "静态" in msg
    assert doc.text().endswith("\tx\t(2-1)\r")


def test_live_styleref_and_plain_numbering_keep_ok_message(bridge):
    doc = Doc("\r\r")
    real_add = doc._add_field

    def _live_styleref(rng, kind, code, keep):
        if code.startswith("STYLEREF"):
            fid = len(doc.field_codes) + 1
            doc.field_codes[fid] = f" {code} "
            rng._s.splice(rng.Start, rng.End, [Ch("3", field=fid)])
            return Field(rng._s, fid)
        return real_add(rng, kind, code, keep)

    doc.Fields.Add = _live_styleref
    doc.cursor(0, 0)
    ok, msg = bridge.insert_equation("x", mode="numbered", numbering_style="chapter_hyphen", target_doc=doc)
    assert (ok, msg) == (True, "OK")

    doc.cursor(0, len(doc.text()) - 1)
    ok_p, msg_p = bridge.insert_equation("y", mode="numbered", numbering_style="paren", target_doc=doc)
    assert (ok_p, msg_p) == (True, "OK")


# --- 2. has_unread_content=True surfaced cleanly on re-edit ----------------------------------------


def test_reedit_blocks_unread_content_with_clear_warning(bridge, monkeypatch):
    doc = Doc("甲#乙\r")
    pos = doc.put(0, "#", "x+z")
    doc.marks["_WTX_KEEP"] = (0, pos, pos + 1)
    doc.Variables.Add("_WTX_KEEP", "x")
    doc.cursor(0, pos)
    monkeypatch.setattr(ENGINE, "omml_to_latex_fallback", lambda _xml: None)

    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    assert ctx is not None and ctx.has_unread_content is True
    ok, msg = bridge.insert_equation("y", edit_ctx=ctx, target_doc=doc)
    assert not ok
    assert "无法读取" in msg and "未作替换" in msg
    assert doc.text() == "甲x+z乙\r"


# --- 3. prune_orphan_wtx_variables helper ----------------------------------------------------------


class _EnumerableVariables:
    """Fake Word COM `doc.Variables` supporting 1-indexed `Count` / `Item(i)`."""

    def __init__(self, initial, fail_delete=()):
        self._data = dict(initial)
        self._fail_delete = set(fail_delete)
        self.deleted = []

    @property
    def Count(self):
        return len(self._data)

    def Item(self, idx):
        name = list(self._data.keys())[idx - 1]
        return SimpleNamespace(Name=name, Value=self._data[name])

    def __call__(self, name):
        def _del():
            if name in self._fail_delete:
                raise RuntimeError("locked variable")
            self._data.pop(name)
            self.deleted.append(name)

        return SimpleNamespace(Name=name, Value=self._data[name], Delete=_del)


def test_prune_orphan_wtx_variables_only_removes_orphaned_wtx_entries():
    doc = Doc("\r")
    doc.marks["_WTX_LIVE"] = (0, 0, 1)
    doc.marks["_WTXREF_123"] = (0, 0, 1)
    doc.Variables = _EnumerableVariables(
        {
            "_WTX_LIVE": "x",
            "_WTX_LIVE_FP": "v1:abc",
            "_WTX_DEAD": "y",
            "_WTX_DEAD_FP": "v1:def",
            "_WTX_LOCKED": "z",
            "_WTXREF_123": "keep-me",
            "USER_VAR": "keep-me-too",
        },
        fail_delete={"_WTX_LOCKED"},
    )
    doc.Bookmarks.ShowHidden = False

    removed = prune_orphan_wtx_variables(doc)
    assert removed == 2
    assert set(doc.Variables.deleted) == {"_WTX_DEAD", "_WTX_DEAD_FP"}
    assert set(doc.Variables._data) == {
        "_WTX_LIVE",
        "_WTX_LIVE_FP",
        "_WTX_LOCKED",
        "_WTXREF_123",
        "USER_VAR",
    }
    assert doc.Bookmarks.ShowHidden is False


def test_prune_orphan_wtx_variables_handles_missing_collection_and_exists_error():
    class _PartialBookmarks:
        ShowHidden = False

        def Exists(self, name):
            if name == "_WTX_ERR":
                raise RuntimeError("com error")
            return False

    doc = SimpleNamespace(
        Bookmarks=_PartialBookmarks(),
        Variables=_EnumerableVariables({"_WTX_ERR": "x", "_WTX_GONE": "y"}),
    )
    assert prune_orphan_wtx_variables(doc) == 1
    assert set(doc.Variables._data) == {"_WTX_ERR"}
    assert prune_orphan_wtx_variables(SimpleNamespace()) == 0
