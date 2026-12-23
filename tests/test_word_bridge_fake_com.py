"""Unit tests for `WordBridge` against an in-memory stand-in for Word's object model.

No Word / WPS process is contacted. The stand-in models what the bridge relies on: separate stories
whose offsets each start at 0, bookmarks, fields, document variables outside the undo stack, and an
undo stack on which one custom record is one step."""

from __future__ import annotations

import copy
import re
import subprocess
import sys
from types import SimpleNamespace

import lxml.etree as ET
import pytest

from wordtex import host_health, omml_engine, word_bridge
from wordtex.word_bridge import WordBridge, extract_latex_math_spans, omml_fingerprint

M = omml_engine.M_NS
W = omml_engine.W_NS


class Ch:
    """One character; paragraph marks carry the paragraph's properties."""

    def __init__(self, ch, om=None, field=None, para=None):
        self.ch, self.om, self.field = ch, om, field
        self.para = para or ({"outline": 10, "style": "正文", "tabs": [], "indent": 21} if ch == "\r" else None)


class Coll:
    def __init__(self, items):
        self._items = list(items)

    @property
    def Count(self):
        return len(self._items)

    def Item(self, i):
        if not 1 <= i <= len(self._items):
            raise RuntimeError("requested member of the collection does not exist")
        return self._items[i - 1]


class Fmt:
    """Paragraph format stored on the paragraph mark."""

    def __init__(self, props):
        object.__setattr__(self, "_p", props)

    def __getattr__(self, name):
        if name == "TabStops":
            props = self._p
            return SimpleNamespace(
                ClearAll=lambda: props.__setitem__("tabs", []),
                Add=lambda pos, align, leader: props.__setitem__("tabs", props["tabs"] + [pos]),
            )
        return self._p.get(name, 0)

    def __setattr__(self, name, value):
        self._p[name] = value


class Para:
    def __init__(self, story, mark):
        self._s, self._mark = story, mark

    @property
    def Range(self):
        chars = self._s.chars
        end = next(i for i, c in enumerate(chars) if c is self._mark) + 1
        start = end - 1
        while start > 0 and chars[start - 1].ch != "\r":
            start -= 1
        return Rng(self._s, start, end)

    @property
    def Format(self):
        self._s.doc.touch()
        return Fmt(self._mark.para)

    @property
    def OutlineLevel(self):
        self._s.doc.para_reads += 1
        return self._mark.para["outline"]

    @property
    def Style(self):
        return SimpleNamespace(NameLocal=self._mark.para["style"])


class Om:
    def __init__(self, story, om_id):
        self._s, self._id = story, om_id

    @property
    def Range(self):
        idx = [i for i, c in enumerate(self._s.chars) if c.om == self._id]
        return Rng(self._s, idx[0], idx[-1] + 1)

    @property
    def Type(self):
        return self._s.doc.om_types[self._id]

    @Type.setter
    def Type(self, value):
        self._s.doc.om_types[self._id] = value


class Field:
    def __init__(self, story, field_id):
        self._s, self._id = story, field_id

    @property
    def Code(self):
        return SimpleNamespace(Text=self._s.doc.field_codes[self._id])

    @property
    def Result(self):
        idx = [i for i, c in enumerate(self._s.chars) if c.field == self._id]
        return Rng(self._s, idx[0], idx[-1] + 1)

    def Delete(self):
        self.Result.Delete()


class Finder:
    def __init__(self, rng):
        self._r = rng
        self.Replacement = SimpleNamespace(Text="")
        self.ParagraphFormat = SimpleNamespace(OutlineLevel=None)
        self.Style = None
        self.Text = ""

    def ClearFormatting(self):
        pass

    def Execute(self):
        rng, doc = self._r, self._r._s.doc
        if self.Style is not None or self.ParagraphFormat.OutlineLevel is not None:
            doc.formatted_finds += 1
            for para in reversed(rng.Paragraphs._items):
                props = para._mark.para
                hit = props["style"] == self.Style if self.Style is not None else (
                    props["outline"] == self.ParagraphFormat.OutlineLevel
                )
                if hit:
                    rng.SetRange(para.Range.Start, para.Range.End)
                    return True
            return False
        needle = re.sub(r"\^(.)", lambda m: {"^": "^", "p": "\r", "l": "\x0b", "t": "\t"}[m.group(1)], self.Text)
        if len(self.Text) > 255:
            raise RuntimeError("Find text too long")
        pos = (rng.Text or "").find(needle)
        if pos < 0 or doc.find_disabled:
            return False
        rng.SetRange(rng.Start + pos, rng.Start + pos + len(needle))
        return True


class Rng:
    def __init__(self, story, start, end):
        self._s = story
        self.SetRange(start, end)
        self.Font = SimpleNamespace(Name="", Italic=0)
        self.Cells = Coll([])
        self.ContentControls = Coll([])
        self.ParentContentControl = None
        self._find = None

    def SetRange(self, start, end):
        limit = len(self._s.chars)
        self.Start = max(0, min(int(start), limit))
        self.End = max(self.Start, min(int(end), limit))

    @property
    def StoryType(self):
        return self._s.type

    @property
    def Duplicate(self):
        return Rng(self._s, self.Start, self.End)

    @property
    def Text(self):
        return "".join(c.ch for c in self._s.chars[self.Start:self.End]) or None

    @property
    def Find(self):
        self._find = self._find or Finder(self)
        return self._find

    def WholeStory(self):
        self.SetRange(0, len(self._s.chars))

    def Select(self):
        self._s.doc.sel._set(self._s, self.Start, self.End)

    @property
    def Paragraphs(self):
        out, start = [], 0
        for i, c in enumerate(self._s.chars):
            if c.ch != "\r":
                continue
            if start < max(self.End, self.Start + 1) and i + 1 > self.Start:
                out.append(Para(self._s, c))
            start = i + 1
        return Coll(out)

    def _touching(self, attr):
        chars = self._s.chars[self.Start:max(self.End, self.Start + 1)]
        return list(dict.fromkeys(getattr(c, attr) for c in chars if getattr(c, attr) is not None))

    @property
    def OMaths(self):
        return Coll(Om(self._s, i) for i in self._touching("om"))

    @property
    def Fields(self):
        coll = Coll(Field(self._s, i) for i in self._touching("field"))
        coll.Update = lambda: self._s.doc.updated_stories.append(self._s)
        return coll

    @property
    def Bookmarks(self):
        doc = self._s.doc
        hits = [
            name for name, (story, s, e) in doc.marks.items()
            if story == self._s.key and s <= max(self.End - 1, self.Start) and e > self.Start
            and (doc.Bookmarks.ShowHidden or not name.startswith("_"))
        ]
        return Coll(doc.Bookmarks(name) for name in hits)

    @property
    def WordOpenXML(self):
        doc = self._s.doc
        if doc.no_xml_export:
            raise RuntimeError("WordOpenXML not supported")
        oms = self._touching("om")
        if len(oms) == 1 and all(c.om == oms[0] for c in self._s.chars[self.Start:self.End]):
            return f'<w:document xmlns:w="{W}"><w:body><w:p>{doc.om_xml[oms[0]]}</w:p></w:body></w:document>'
        doc.clips.append(copy.copy(self._s.chars[self.Start:self.End]))
        return f"clip:{len(doc.clips) - 1}"

    def InsertXML(self, xml):
        doc = self._s.doc
        doc.insert_calls += 1
        if xml.startswith("clip:"):
            self._s.splice(self.Start, self.End, doc.clips[int(xml[5:])])
            return
        if doc.fail_insert_at == doc.insert_calls:
            raise RuntimeError("InsertXML failed")
        omath = ET.fromstring(xml.encode("utf-8")).find(f".//{{{M}}}oMath")
        text = "".join(t.text or "" for t in omath.iter(f"{{{M}}}t")) or "?"
        chars = [Ch("\u2060")] if "\u2060</w:t></w:r><m:oMath" in xml else []
        if doc.drop_omath:
            chars += [Ch(c) for c in text]
        else:
            chars += doc.new_om(ET.tostring(omath, encoding="unicode"), text)
        if doc.extra_paragraph:
            chars.append(Ch("\r"))
        self._s.splice(self.Start, self.End, chars)

    def InsertAfter(self, text):
        self._s.splice(self.End, self.End, [Ch(c) for c in text])

    def Delete(self):
        if not self._s.doc.protected:
            self._s.splice(self.Start, self.End, [])
            self.End = self.Start


class Story:
    def __init__(self, doc, key, story_type, text):
        self.doc, self.key, self.type = doc, key, story_type
        self.chars = [Ch(c) for c in text]
        self.next = None

    def splice(self, start, end, new):
        self.doc.touch()
        self.chars[start:end] = new
        delta = len(new) - (end - start)

        def _move(pos, is_end):
            if pos >= end and (pos > start or not is_end):
                return pos + delta
            return min(pos, start)

        for name, (key, s, e) in list(self.doc.marks.items()):
            if key != self.key:
                continue
            if s >= start and e <= end and end > start:
                del self.doc.marks[name]
            else:
                self.doc.marks[name] = (key, _move(s, False), _move(e, True))
        sel = self.doc.sel
        if sel.story is self:
            sel.Start, sel.End = _move(sel.Start, True), _move(sel.End, True)


class StoryRange(Rng):
    @property
    def NextStoryRange(self):
        nxt = self._s.next
        return StoryRange(nxt, 0, len(nxt.chars)) if nxt is not None else None


class Selection:
    def __init__(self, story):
        self._set(story, 0, 0)
        self.Font = SimpleNamespace(Italic=0)

    def _set(self, story, start, end):
        self.story, self.Start, self.End = story, start, end

    @property
    def StoryType(self):
        return self.story.type

    @property
    def Range(self):
        return Rng(self.story, self.Start, self.End)

    @property
    def Paragraphs(self):
        return self.Range.Paragraphs

    @property
    def OMaths(self):
        return self.Range.OMaths

    def SetRange(self, start, end):
        if self.story.doc.selection_leaves_story and self.story.type != 1:
            self.story = self.story.doc.stories[0]
        self.Start, self.End = int(start), int(end)

    def TypeText(self, text):
        pos = self.Start
        self.story.splice(pos, self.End, [Ch(c) for c in text])
        self.Start = self.End = pos + len(text)

    def TypeParagraph(self):
        pos = self.Start
        props = dict(self.Paragraphs.Item(1)._mark.para)
        self.story.splice(pos, self.End, [Ch("\r", para=props)])
        self.Start = self.End = pos + 1

    def MoveRight(self, _unit, count):
        self.Start = self.End = self.End + count

    def EndKey(self, _unit):
        pass


class Bookmarks:
    def __init__(self, doc):
        self._d = doc
        self.ShowHidden = False

    def Exists(self, name):
        return name in self._d.marks

    def Add(self, name, rng):
        self._d.touch()
        self._d.marks[name] = (rng._s.key, rng.Start, rng.End)

    def __call__(self, name):
        doc = self._d
        key, start, end = doc.marks[name]
        story = next(s for s in doc.stories if s.key == key)
        return SimpleNamespace(Name=name, Range=Rng(story, start, end), Delete=lambda: doc.marks.pop(name))


class Variables:
    def __init__(self):
        self.data = {}

    def Add(self, name, value):
        self.data[name] = SimpleNamespace(Value=value, Delete=lambda: self.data.pop(name))

    def __call__(self, name):
        return self.data[name]


class StoryRanges:
    """Like Word: indexed by story type, not by position."""

    def __init__(self, doc):
        heads = [s for s in doc.stories if not any(o.next is s for o in doc.stories)]
        self._r = [StoryRange(s, 0, len(s.chars)) for s in heads]
        self.Count = len(self._r)

    def Item(self, story_type):
        for rng in self._r:
            if rng.StoryType == story_type:
                return rng
        raise RuntimeError("requested member of the collection does not exist")

    def __iter__(self):
        return iter(self._r)


class Doc:
    def __init__(self, text="\r", name="论文.docx"):
        self.Name = name
        self.FullName = f"C:\\docs\\{name}"
        self.marks, self.om_xml, self.om_types, self.field_codes = {}, {}, {}, {}
        self.clips, self.updated_stories, self.undo_stack = [], [], []
        self.insert_calls = self.fail_insert_at = self.para_reads = self.formatted_finds = 0
        self.protected = self.drop_omath = self.extra_paragraph = False
        self.no_xml_export = self.find_disabled = self.selection_leaves_story = False
        self.TrackRevisions = False
        self.OMathFontName = "Cambria Math"
        self.stories = []
        self.sel = Selection(self.add_story(1, text))
        self.Variables, self.Bookmarks = Variables(), Bookmarks(self)
        self.Shapes = Coll([])
        self.Fields = SimpleNamespace(Add=self._add_field)
        self.Application = App(self)

    def add_story(self, story_type, text, after=None):
        story = Story(self, len(self.stories), story_type, text)
        self.stories.append(story)
        if after is not None:
            after.next = story
        return story

    def new_om(self, xml, text, om_type=1):
        om_id = len(self.om_xml) + 1
        self.om_xml[om_id], self.om_types[om_id] = xml, om_type
        return [Ch(c, om=om_id) for c in text]

    def _add_field(self, rng, _kind, code, _keep):
        field_id = len(self.field_codes) + 1
        self.field_codes[field_id] = f" {code} "
        name = code.split()[1]
        if code.startswith("REF"):
            result = self.Bookmarks(name).Range.Text
        else:
            result = "错误！没有样式。" if code.startswith("STYLEREF") else "1"
        rng._s.splice(rng.Start, rng.End, [Ch(c, field=field_id) for c in result])
        return Field(rng._s, field_id)

    # Undo -----------------------------------------------------------------------------------------
    def _snapshot(self):
        return (
            [[Ch(c.ch, c.om, c.field, dict(c.para) if c.para else None) for c in s.chars] for s in self.stories],
            dict(self.marks),
        )

    def touch(self):
        rec = self.Application.record if hasattr(self, "Application") else None
        if rec is not None and rec.open:
            if rec.has_changes:
                return
            rec.has_changes = True
        self.undo_stack.append(self._snapshot())

    def Undo(self, count):
        for _ in range(count):
            chars, self.marks = self.undo_stack.pop()
            for story, saved in zip(self.stories, chars):
                story.chars = saved

    # Document surface -----------------------------------------------------------------------------
    @property
    def Content(self):
        return Rng(self.stories[0], 0, len(self.stories[0].chars))

    @property
    def OMaths(self):
        return self.Content.OMaths

    @property
    def StoryRanges(self):
        return StoryRanges(self)

    def Range(self, start, end):
        return Rng(self.stories[0], start, end)

    def Styles(self, index):
        return {-2: "标题 1"}[index]

    # Test helpers ---------------------------------------------------------------------------------
    def text(self, story=0):
        return "".join(c.ch for c in self.stories[story].chars)

    def put(self, story, needle, latex, om_type=1):
        """Replace `needle` with an equation compiled from `latex`; return its start."""
        xml = ENGINE.build_word_openxml(latex)
        omath = ET.fromstring(xml.encode("utf-8")).find(f".//{{{M}}}oMath")
        chars = self.new_om(
            ET.tostring(omath, encoding="unicode"), "".join(t.text or "" for t in omath.iter(f"{{{M}}}t")), om_type
        )
        pos = self.text(story).index(needle)
        self.stories[story].chars[pos:pos + len(needle)] = chars
        return pos

    def cursor(self, story, start, end=None):
        self.sel._set(self.stories[story], start, start if end is None else end)


class Record:
    def __init__(self):
        self.open = self.has_changes = False

    @property
    def IsRecordingCustomRecord(self):
        return self.open

    def StartCustomRecord(self, _title):
        self.open, self.has_changes = True, False

    def EndCustomRecord(self):
        self.open = False


class App:
    def __init__(self, doc, with_undo=True):
        self.record = Record()
        self.ActiveDocument = doc
        self.Documents = SimpleNamespace(Count=1)
        self.Path = r"C:\Program Files\Microsoft Office\root\Office16"
        self.ScreenUpdating = True
        self.with_undo = with_undo

    @property
    def Selection(self):
        return self.ActiveDocument.sel

    @property
    def UndoRecord(self):
        if not self.with_undo:
            raise AttributeError("UndoRecord")
        return self.record


ENGINE = omml_engine.OMMLEngine(use_fallback_only=True)


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setattr(WordBridge, "focus_word_window", staticmethod(lambda: None))
    return WordBridge(ENGINE)


def _user_edit(doc):
    """Something the user did just before; a rollback must never undo it."""
    doc.stories[0].splice(0, 0, [Ch("用"), Ch("户")])


# --- Text scanning -----------------------------------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("$$\rE=mc^2\r$$\r正文\r$$x=1$$", ["E=mc^2", "x=1"]),
    ("\\[\ra+b\r\\]", ["a+b"]),
    ("孤立 $$ 正文一\r正文二\r$$x=1$$", ["x=1"]),
    ("$$a\r\rb$$ 与 $$c$$", ["c"]),
    ("$$ 价格\x07单元格 $$", []),
    ("$$f=\\begin{cases}1 & \\text{若}\\\\\r0 & \\text{否则}\\end{cases}$$", [
        "f=\\begin{cases}1 & \\text{若}\\\\\r0 & \\text{否则}\\end{cases}"
    ]),
])
def test_display_spans_across_paragraphs(text, expected):
    assert [inner for _full, inner, mode in extract_latex_math_spans(text) if mode == "display"] == expected


# --- 1. Stories --------------------------------------------------------------------------------------


@pytest.mark.parametrize("story_type", [2, 3, 5, 7, 9])
def test_insert_outside_main_text_leaves_the_body_alone(bridge, story_type):
    doc = Doc("正文内容不能变\r")
    doc.add_story(story_type, "注释\r")
    doc.cursor(1, 2)
    ok, msg = bridge.insert_equation("x^2", target_doc=doc)
    assert ok, msg
    assert doc.text(0) == "正文内容不能变\r"
    assert doc.text(1).startswith("注释x") and doc.stories[1].chars[2].om


def test_reedit_and_batch_in_a_footnote_leave_the_body_alone(bridge):
    doc = Doc("正文 $a$ 内容不能变\r")
    doc.add_story(2, "脚注#与 $b+c$ 完\r")
    start = doc.put(1, "#", "x")
    doc.cursor(1, start)
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    assert ctx.story_type == 2 and ctx.original_latex == "x"
    ok, msg = bridge.insert_equation("y", edit_ctx=ctx, target_doc=doc)
    assert ok, msg
    assert doc.text(1) == "脚注y与 $b+c$ 完\r"

    doc.cursor(1, 0, len(doc.text(1)) - 1)
    ok, msg, count = bridge.convert_latex_in_selection_or_doc(target_doc=doc)
    assert (ok, count) == (True, 1), msg
    assert doc.text(1) == "脚注y与 b+c 完\r"
    assert doc.text(0) == "正文 $a$ 内容不能变\r"


def test_unsupported_places_are_refused_before_any_change(bridge):
    doc = Doc("正文\r")
    doc.add_story(4, "批注\r")
    doc.add_story(7, "页眉\r")
    doc.cursor(1, 1)
    assert bridge.insert_equation("x", target_doc=doc)[0] is False
    doc.cursor(2, 1)
    assert bridge.insert_equation("x", mode="numbered", target_doc=doc)[0] is False
    doc.selection_leaves_story = True
    ok, msg = bridge.insert_equation("x", target_doc=doc)
    assert not ok and "未作改动" in msg
    assert [doc.text(i) for i in range(3)] == ["正文\r", "批注\r", "页眉\r"]
    assert doc.undo_stack == [] and doc.sel.StoryType == 7


def test_reedit_refuses_when_story_document_or_content_changed(bridge):
    doc = Doc("设 # 为\r")
    doc.add_story(2, "脚注脚注脚注\r")
    doc.cursor(0, doc.put(0, "#", "x"))
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)

    doc.cursor(1, 2)
    assert bridge.insert_equation("y", edit_ctx=ctx, target_doc=doc)[0] is False
    assert doc.text(1) == "脚注脚注脚注\r"

    doc.cursor(0, 0)
    doc.Name = "其他.docx"
    assert bridge.insert_equation("y", edit_ctx=ctx, target_doc=doc)[0] is False
    doc.Name = "论文.docx"

    _user_edit(doc)
    before = doc.text()
    assert bridge.insert_equation("y", edit_ctx=ctx, target_doc=doc)[0] is False
    assert doc.text() == before


# --- 2. Numbered lines -------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["display", "inline", "numbered"])
def test_prose_ending_in_brackets_is_not_a_numbered_line(bridge, mode):
    doc = Doc("\t其中 # 为系统总能量，单位为\t(J)\r")
    doc.cursor(0, doc.put(0, "#", "E"))
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    assert ctx.was_numbered is False
    ok, msg = bridge.insert_equation("F", mode=mode, edit_ctx=ctx, target_doc=doc)
    assert ok, msg
    for kept in ("其中", "为系统总能量，单位为", "(J)", "F"):
        assert kept in doc.text()


def test_managed_number_survives_reedit_and_is_removed_on_mode_change(bridge):
    doc = Doc("前文\r\r后文\r")
    doc.cursor(0, 3)
    ok, msg = bridge.insert_equation("E", mode="numbered", target_doc=doc)
    assert ok, msg
    assert doc.text() == "前文\r\tE\t(1)\r后文\r"
    label_mark = next(n for n in doc.marks if n.startswith("_WTXREF_"))

    doc.cursor(0, 4)
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    assert ctx.was_numbered and ctx.number_label == "(1)"
    ok, msg = bridge.insert_equation("F", mode="numbered", edit_ctx=ctx, target_doc=doc)
    assert ok, msg
    assert doc.text() == "前文\r\tF\t(1)\r后文\r"
    assert doc.Bookmarks(label_mark).Range.Text == "(1)"

    doc.cursor(0, 4)
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    ok, msg = bridge.insert_equation("G", mode="display", edit_ctx=ctx, target_doc=doc)
    assert ok, msg
    assert doc.text() == "前文\rG\r后文\r"


@pytest.mark.parametrize("mode", ["display", "inline", "numbered"])
def test_typed_number_is_user_text_and_always_kept(bridge, mode):
    doc = Doc("\t#\t(2-3)\r")
    doc.cursor(0, doc.put(0, "#", "E"))
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    assert ctx.was_numbered is False and ctx.number_label == "(2-3)"
    props = dict(doc.stories[0].chars[-1].para)
    ok, msg = bridge.insert_equation("F", mode=mode, edit_ctx=ctx, target_doc=doc)
    assert ok, msg
    assert doc.text() == "\tF\t(2-3)\r"
    assert doc.stories[0].chars[-1].para["indent"] == props["indent"]


# --- 3. Batch conversion -----------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["$$\rE=mc^2\r$$", "\\[\rE=mc^2\r\\]", "$$E=\rmc^2$$"])
def test_multi_paragraph_display_is_replaced_completely(bridge, source):
    doc = Doc(f"前文\r{source}\r后文\r")
    ok, msg, count = bridge.convert_latex_in_selection_or_doc(target_doc=doc)
    assert (ok, count) == (True, 1), msg
    assert doc.text() == "前文\rE=mc2\r后文\r"
    assert doc.OMaths.Item(1).Type == 0
    assert len(doc.undo_stack) == 1


def test_batch_counts_unconvertible_and_unfound_spans_as_skipped(bridge, monkeypatch):
    real = ENGINE.build_word_openxml

    def _build(latex, **kwargs):
        if "bad" in latex:
            raise omml_engine.LatexSyntaxError("无法识别的命令")
        return real(latex, **kwargs)

    monkeypatch.setattr(ENGINE, "build_word_openxml", _build)
    doc = Doc("甲 $\\bad$ 乙 $x$ 丙\r")
    ok, msg, count = bridge.convert_latex_in_selection_or_doc(target_doc=doc)
    assert (ok, count) == (True, 1)
    assert "1 处未能转换" in msg and doc.text() == "甲 $\\bad$ 乙 x 丙\r"

    doc = Doc("甲 $x$\r")
    doc.find_disabled = True
    ok, msg, count = bridge.convert_latex_in_selection_or_doc(target_doc=doc)
    assert count == 0 and "1 处未能转换" in msg and doc.text() == "甲 $x$\r"


def test_long_formula_is_found_by_its_ends(bridge):
    body = "+".join(f"a_{{{i}}}" for i in range(60))
    doc = Doc(f"甲 ${body}$ 乙\r")
    ok, msg, count = bridge.convert_latex_in_selection_or_doc(target_doc=doc)
    assert (ok, count) == (True, 1), msg
    assert "$" not in doc.text() and doc.text().endswith(" 乙\r")


# --- 5. Manual edits in Word -------------------------------------------------------------------------


def _omath(inner):
    return f'<m:oMath xmlns:m="{M}" xmlns:w="{W}">{inner}</m:oMath>'


def _run(text, font="Latin Modern Math", size=24):
    return (
        f'<m:r><w:rPr><w:rFonts w:ascii="{font}"/><w:sz w:val="{size}"/></w:rPr><m:t>{text}</m:t></m:r>'
    )


def test_fingerprint_ignores_formatting_but_sees_edits():
    def _omath(inner):
        return f'<w:body xmlns:w="{W}"><w:p><m:oMath xmlns:m="{M}">{inner}</m:oMath></w:p></w:body>'

    frac = "<m:f>{pr}<m:num>{n}</m:num><m:den>{d}</m:den></m:f>"
    base = omml_fingerprint(_omath(frac.format(pr="", n=_run("ab"), d=_run("c"))))
    explicit_default = '<m:fPr><m:type m:val="bar"/></m:fPr>'
    assert base and base == omml_fingerprint(
        _omath(frac.format(pr=explicit_default, n=_run("a", "Cambria Math", 30) + _run("b"), d=_run(" c ")))
    )
    assert base != omml_fingerprint(_omath(frac.format(pr="", n=_run("ab"), d=_run("d"))))
    assert base != omml_fingerprint(_omath(frac.format(pr="", n=_run("a"), d=_run("bc"))))
    assert base != omml_fingerprint(
        _omath(frac.format(pr='<m:fPr><m:type m:val="noBar"/></m:fPr>', n=_run("ab"), d=_run("c")))
    )
    assert omml_fingerprint("not xml") is None


def test_manual_edit_wins_over_stored_source(bridge):
    doc = Doc("\r")
    assert bridge.insert_equation(r"\mathrm{x}", target_doc=doc)[0]
    om = doc.OMaths.Item(1)
    doc.cursor(0, om.Range.Start)
    assert bridge.inspect_equation_for_reedit(target_doc=doc).original_latex == r"\mathrm{x}"

    # Font change only: the source stays valid
    doc.om_xml[om._id] = doc.om_xml[om._id].replace("Latin Modern Math", "Cambria Math")
    assert bridge.inspect_equation_for_reedit(target_doc=doc).original_latex == r"\mathrm{x}"

    doc.om_xml[om._id] = _omath(_run("y"))
    assert bridge.inspect_equation_for_reedit(target_doc=doc).original_latex == "y"
    assert "y" in bridge.export_selection_to_latex_markdown(target_doc=doc, copy_to_clipboard=False)[2]

    # Documents from earlier versions have no fingerprint
    name = next(n for n in doc.marks if n.startswith("_WTX_"))
    doc.Variables(name + "_FP").Delete()
    assert bridge.inspect_equation_for_reedit(target_doc=doc).original_latex == r"\mathrm{x}"


def test_reedit_refreshes_the_fingerprint(bridge):
    doc = Doc("\r")
    assert bridge.insert_equation("x", target_doc=doc)[0]
    for latex in ("y", "z"):
        doc.cursor(0, doc.OMaths.Item(1).Range.Start)
        ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
        assert bridge.insert_equation(latex, edit_ctx=ctx, target_doc=doc)[0]
        doc.cursor(0, doc.OMaths.Item(1).Range.Start)
        assert bridge.inspect_equation_for_reedit(target_doc=doc).original_latex == latex
    assert len(doc.Variables.data) == 2 and doc.OMaths.Count == 1


# --- 6. Failure and rollback -------------------------------------------------------------------------


def _doc_with_equation(bridge):
    doc = Doc("设 # 为能量\r")
    doc.cursor(0, doc.put(0, "#", "E"))
    _user_edit(doc)
    return doc, bridge.inspect_equation_for_reedit(target_doc=doc)


@pytest.mark.parametrize("fault", ["insert_error", "no_equation"])
@pytest.mark.parametrize("with_undo", [True, False])
def test_failed_replacement_restores_only_our_own_change(bridge, fault, with_undo):
    doc, ctx = _doc_with_equation(bridge)
    doc.Application.with_undo = with_undo
    steps = len(doc.undo_stack)
    if fault == "insert_error":
        doc.fail_insert_at = 1
    else:
        doc.drop_omath = True
    ok, msg = bridge.insert_equation("F", edit_ctx=ctx, target_doc=doc)
    assert not ok and "已恢复原状" in msg
    assert doc.text() == "用户设 E 为能量\r" and doc.OMaths.Count == 1
    assert doc.Application.ScreenUpdating is True and not doc.Application.record.open
    if with_undo:
        assert len(doc.undo_stack) == steps


@pytest.mark.parametrize("tracking", [False, True])
def test_nothing_is_undone_when_nothing_changed(bridge, tracking):
    doc, ctx = _doc_with_equation(bridge)
    doc.protected, doc.TrackRevisions = True, tracking
    steps = len(doc.undo_stack)
    ok, msg = bridge.insert_equation("F", edit_ctx=ctx, target_doc=doc)
    assert not ok and "受保护" in msg
    assert doc.text() == "用户设 E 为能量\r" and len(doc.undo_stack) == steps


def test_a_record_opened_by_someone_else_is_not_undone(bridge):
    doc, ctx = _doc_with_equation(bridge)
    doc.Application.record.StartCustomRecord("another add-in")
    _user_edit(doc)
    ctx = bridge.inspect_equation_for_reedit(target_doc=doc)
    doc.fail_insert_at = 1
    before = doc.text()
    assert bridge.insert_equation("F", edit_ctx=ctx, target_doc=doc)[0] is False
    assert doc.text() == before


def test_syntax_error_is_reported_before_the_document_is_touched(bridge, monkeypatch):
    doc, ctx = _doc_with_equation(bridge)
    steps = len(doc.undo_stack)

    def _fail(*_args, **_kwargs):
        raise omml_engine.LatexSyntaxError("无法识别的命令 \\foo")

    monkeypatch.setattr(ENGINE, "build_word_openxml", _fail)
    assert bridge.insert_equation("\\foo", edit_ctx=ctx, target_doc=doc) == (False, "无法识别的命令 \\foo")
    assert doc.text() == "用户设 E 为能量\r" and len(doc.undo_stack) == steps


@pytest.mark.parametrize("with_undo, kept, text", [
    (True, 0, "甲 $x$ 乙 $y$ 丙\r"),
    (False, 1, "甲 x 乙 $y$ 丙\r"),
])
def test_batch_failure_reports_what_was_kept(bridge, with_undo, kept, text):
    doc = Doc("甲 $x$ 乙 $y$ 丙\r")
    doc.Application.with_undo = with_undo
    doc.fail_insert_at = 2
    ok, _msg, count = bridge.convert_latex_in_selection_or_doc(target_doc=doc)
    assert (ok, count, doc.text()) == (False, kept, text)


def test_page_break_and_following_paragraph_survive_display_insertion(bridge):
    doc = Doc("\x0c\r后文\r")
    doc.extra_paragraph = True
    doc.cursor(0, 1)
    ok, msg = bridge.insert_equation("x", mode="display", target_doc=doc)
    assert ok, msg
    assert doc.text() == "\x0c\rx\r后文\r"


# --- 7. Cross-references -----------------------------------------------------------------------------


def test_listing_is_read_only_and_reference_creates_the_bookmark(bridge):
    doc = Doc("\t#\t(1)\r\t@\t(2)\r见\r")
    doc.put(0, "#", "a")
    doc.put(0, "@", "b")
    entries = bridge.list_numbered_equations(target_doc=doc)
    assert [(label, tex) for label, _ref, tex in entries] == [("(1)", "a"), ("(2)", "b")]
    assert doc.marks == {} and doc.undo_stack == [] and doc.Bookmarks.ShowHidden is False

    end = len(doc.text()) - 1
    doc.cursor(0, end)
    ok, msg = bridge.insert_equation_cross_reference(entries[1][1], target_doc=doc)
    assert ok, msg
    (name,) = doc.marks
    assert name.startswith("_WTXREF_") and doc.Bookmarks(name).Range.Text == "(2)"
    assert doc.text().endswith("见(2)\r") and len(doc.undo_stack) == 1
    assert bridge.list_numbered_equations(target_doc=doc)[1][1] == name


def test_stale_reference_never_hits_another_equation(bridge):
    doc = Doc("\t#\t(1)\r\t@\t(1)\r见\r")
    doc.put(0, "#", "a")
    doc.put(0, "@", "a")
    ref = bridge.list_numbered_equations(target_doc=doc)[1][1]
    del doc.stories[0].chars[:6]  # the second line moves to where the first one was
    doc.cursor(0, len(doc.text()) - 1)
    before = doc.text()
    for bad in (ref, "pending:0:0", "pending:x", "_WTXREF_GONE", 42, object()):
        ok, msg = bridge.insert_equation_cross_reference(bad, target_doc=doc)
        assert not ok and "未插入引用" in msg
    assert bridge.insert_equation_cross_reference(None, target_doc=doc)[0] is False
    assert doc.text() == before and doc.marks == {} and doc.undo_stack == []


def test_failed_reference_leaves_no_bookmark(bridge):
    doc = Doc("\t#\t(1)\r见\r")
    doc.put(0, "#", "a")
    ref = bridge.list_numbered_equations(target_doc=doc)[0][1]
    doc.cursor(0, len(doc.text()) - 1)

    def _fail(*_args):
        raise RuntimeError("Fields.Add failed")

    doc.Fields.Add = _fail
    before = doc.text()
    assert bridge.insert_equation_cross_reference(ref, target_doc=doc)[0] is False
    assert doc.text() == before and doc.marks == {}


# --- 8. All document areas ---------------------------------------------------------------------------


def test_font_and_field_refresh_cover_every_header(bridge):
    doc = Doc("#\r")
    first = doc.add_story(7, "#\r")
    second = doc.add_story(7, "#\r", after=first)  # same offsets as the first header
    for i in range(3):
        doc.put(i, "#", "x")
        doc._add_field(Rng(doc.stories[i], 1, 1), -1, "SEQ Equation", True)
    ok, msg, count = bridge.unify_document_math_font("Cambria Math", target_doc=doc)
    assert (ok, count) == (True, 3), msg
    ok, _msg, count = bridge.update_all_fields(target_doc=doc)
    assert (ok, count) == (True, 3) and doc.updated_stories == [doc.stories[0], first, second]


def test_partial_failure_is_reported(bridge, monkeypatch):
    doc = Doc("#\r")
    doc.put(0, "#", "x")
    header = doc.add_story(7, "页眉\r")
    real = Rng.OMaths.fget

    def _omaths(self):
        if self._s is header:
            raise RuntimeError("locked")
        return real(self)

    monkeypatch.setattr(StoryRange, "OMaths", property(_omaths), raising=False)
    ok, msg, count = bridge.unify_document_math_font("Cambria Math", target_doc=doc)
    assert (ok, count) == (True, 1) and "1 处未能处理" in msg and "全部" not in msg


# --- 9. Choosing the host ----------------------------------------------------------------------------


class _FakeWindows:
    """Host windows, listed topmost first; `focus` is the foreground window."""

    def __init__(self, monkeypatch, order, focus=0, minimized=()):
        self.order, self.focus, self.minimized = list(order), focus, set(minimized)
        monkeypatch.setattr(word_bridge, "user32", SimpleNamespace(
            IsWindow=lambda h: h in self.order or h - 1 in self.order,
            IsWindowVisible=lambda h: True,
            IsIconic=lambda h: h in self.minimized,
            GetForegroundWindow=lambda: self.focus,
        ))
        monkeypatch.setattr(word_bridge, "win32gui", SimpleNamespace(
            GetClassName=self.cls,
            EnumWindows=lambda cb, extra: [cb(h, extra) for h in self.order],
            EnumChildWindows=lambda op, cb, extra: cb(op + 1, extra),
        ))
        monkeypatch.setattr(word_bridge, "get_hwnd_class_name", self.cls)

    def cls(self, hwnd):
        return "OpusApp" if hwnd in self.order else "_WwG"


def test_front_window_wins_over_the_last_trigger(monkeypatch):
    word, wps = 100, 200
    monkeypatch.setattr(word_bridge._ft, "LAST_OPUS_HWND", word)
    monkeypatch.setattr(word_bridge._ft, "LAST_WWG_HWND", word + 1)
    _FakeWindows(monkeypatch, [wps, word])
    assert word_bridge._find_visible_wwg_hwnd() == wps + 1
    assert word_bridge._find_visible_wwg_hwnd(preferred_opus=word) == word + 1
    _FakeWindows(monkeypatch, [wps, word], minimized=[wps])
    assert word_bridge._find_visible_wwg_hwnd() == word + 1


@pytest.fixture
def two_hosts(monkeypatch):
    """WPS (window 200) in front of Word (window 100), each with its own document."""
    docs = {100: Doc("甲 $x$\r", "甲.docx"), 200: Doc("乙 $y$\r", "乙.docx")}
    windows = _FakeWindows(monkeypatch, [200, 100])
    monkeypatch.setattr(word_bridge._ft, "LAST_OPUS_HWND", 0)
    monkeypatch.setattr(word_bridge._ft, "LAST_WWG_HWND", 0)
    monkeypatch.setattr(word_bridge, "_word_window_from_wwg", lambda h: SimpleNamespace(
        Application=docs[h - 1].Application
    ))
    monkeypatch.setattr(word_bridge.pythoncom, "CoInitialize", lambda: None)
    return docs, windows


def test_batch_converts_the_confirmed_document_once(bridge, two_hosts):
    docs, _windows = two_hosts
    assert bridge.describe_batch_target() == ("乙.docx", False)
    ok, msg, count = bridge.convert_latex_in_selection_or_doc()
    assert (ok, count) == (True, 1), msg
    assert docs[200].text() == "乙 y\r" and docs[100].text() == "甲 $x$\r"

    # The confirmation is used up: another whole-document run needs a new one
    ok, msg, count = bridge.convert_latex_in_selection_or_doc()
    assert (ok, count) == (False, 0) and "需要先确认" in msg


@pytest.mark.parametrize("change", ["window", "foreground", "document", "same_name", "selection", "expired"])
def test_batch_refuses_when_the_confirmed_target_changed(bridge, two_hosts, monkeypatch, change):
    docs, windows = two_hosts
    assert bridge.describe_batch_target() == ("乙.docx", False)
    other = Doc("丙 $z$\r", "丙.docx")
    if change == "window":
        windows.order = [100, 200]
    elif change == "foreground":
        windows.focus = 100
    elif change == "document":
        docs[200].Application.ActiveDocument = other
    elif change == "same_name":
        other.Name, other.FullName = "乙.docx", "D:\\copy\\乙.docx"
        docs[200].Application.ActiveDocument = other
    elif change == "selection":
        docs[200].cursor(0, 0, 4)
    else:
        real = word_bridge.time.monotonic()
        monkeypatch.setattr(word_bridge, "time", SimpleNamespace(
            monotonic=lambda: real + word_bridge.BATCH_CONFIRM_TTL_S + 1
        ))
    ok, msg, count = bridge.convert_latex_in_selection_or_doc()
    assert (ok, count) == (False, 0) and "未执行转换" in msg
    assert [docs[100].text(), docs[200].text(), other.text()] == ["甲 $x$\r", "乙 $y$\r", "丙 $z$\r"]
    assert bridge._announced_target is None


def test_describe_returns_none_and_forgets_the_target_when_word_is_unreadable(bridge, two_hosts, monkeypatch):
    docs, _windows = two_hosts
    assert bridge.describe_batch_target() is not None

    def _broken():
        raise RuntimeError("RPC server unavailable")

    monkeypatch.setattr(WordBridge, "_get_active_word_and_window", staticmethod(_broken))
    assert bridge.describe_batch_target() is None
    monkeypatch.setattr(WordBridge, "_get_active_word_and_window", staticmethod(lambda: (None, None)))
    assert bridge.describe_batch_target() is None
    assert bridge.convert_latex_in_selection_or_doc()[0] is False
    assert docs[200].text() == "乙 $y$\r"


# --- 10. Chapter numbers -----------------------------------------------------------------------------


def test_chapter_lookup_searches_instead_of_reading_every_paragraph(bridge):
    doc = Doc("第三章 方法\r" + "正文\r" * 300 + "\r")
    doc.stories[0].chars[6].para.update(outline=1, style="标题 1")
    doc.cursor(0, len(doc.text()) - 1)
    ok, msg = bridge.insert_equation("x", mode="numbered", numbering_style="chapter_hyphen", target_doc=doc)
    assert ok, msg
    assert doc.text().endswith("\tx\t(3-1)\r")
    assert doc.formatted_finds == 2 and doc.para_reads < 5


# --- Old `.doc` format -------------------------------------------------------------------------------


@pytest.mark.parametrize("save_format, warns", [(0, True), (1, True), (12, False), (16, False), (None, False)])
def test_old_doc_format_is_reported_once_per_document(bridge, save_format, warns):
    doc = Doc("正文\r", "论文")
    if save_format is not None:  # None: the host does not offer the property
        doc.SaveFormat = save_format
    ok, msg = bridge.insert_equation("x", target_doc=doc)
    assert ok, msg
    warning = bridge.take_format_warning()
    assert bool(warning) is warns and (not warns or ".docx" in warning)
    assert bridge.take_format_warning() is None

    assert bridge.insert_equation("y", target_doc=doc)[0]
    assert bridge.take_format_warning() is None
    other = Doc("正文 $z$\r", "另一篇")
    other.SaveFormat = 0
    other.cursor(0, 0, len(other.text()) - 1)
    assert bridge.convert_latex_in_selection_or_doc(target_doc=other)[2] == 1
    assert bridge.take_format_warning()


def test_no_format_warning_when_nothing_was_inserted(bridge):
    doc = Doc("没有公式\r")
    doc.SaveFormat = 0
    assert not bridge.insert_equation(r"\undefinedcmd", target_doc=doc)[0]
    bridge.convert_latex_in_selection_or_doc(target_doc=doc)
    assert bridge.take_format_warning() is None


# --- Clipboard, diagnostics, logging -----------------------------------------------------------------


def test_clipboard_failure_is_reported(bridge, monkeypatch):
    doc = Doc("文字\r")
    monkeypatch.setattr(WordBridge, "_copy_text_to_clipboard", staticmethod(lambda _text: False))
    ok, msg, text, _count = bridge.export_selection_to_latex_markdown(target_doc=doc)
    assert not ok and "剪贴板" in msg and text == "文字"


def test_health_module_stays_light_and_matches_the_engine():
    code = (
        "import sys, wordtex.host_health as h\n"
        "heavy = ('lxml', 'latex2mathml', 'win32com', 'win32gui', 'wordtex.omml_engine', 'wordtex.word_bridge')\n"
        "h.check_word_uipi_and_health()\n"
        "print([m for m in heavy if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert out.stdout.strip() == "[]"
    assert host_health.find_mml2omml_xsl_path() == omml_engine.find_mml2omml_xsl()
    assert word_bridge.check_word_uipi_and_health is host_health.check_word_uipi_and_health


def test_uncaught_errors_in_threads_and_callbacks_are_logged(tmp_path):
    code = (
        "import sys, threading\n"
        "from pathlib import Path\n"
        "from wordtex.logger import configure_logging, install_exception_hook\n"
        "configure_logging(Path(sys.argv[1])); install_exception_hook()\n"
        "def boom(): raise ValueError('from thread')\n"
        "t = threading.Thread(target=boom); t.start(); t.join()\n"
        "class D:\n"
        "    def __del__(self): raise ValueError('from del')\n"
        "D()\n"
    )
    log = tmp_path / "x.log"
    subprocess.run([sys.executable, "-B", "-c", code, str(log)], capture_output=True, timeout=60, check=True)
    text = log.read_text(encoding="utf-8")
    assert "from thread" in text and "from del" in text
