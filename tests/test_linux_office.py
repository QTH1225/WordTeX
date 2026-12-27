"""Linux desktop integration. No installed Office suite or running X server required."""

import os
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from lxml import etree as ET

if sys.platform != "linux":
    pytest.skip("Linux desktop", allow_module_level=True)

from wordtex import config, linux_office
from wordtex.config import WordTeXConfig
from wordtex.linux_office import (
    WPS_DOCUMENT,
    WRITER_DESCRIPTOR,
    WRITER_SOURCE,
    equation_mime,
)
from wordtex.linux_x11 import OfficeShortcuts, Target, identify_editor
from wordtex.omml_engine import M_NS, MML_NS, W_NS, LatexSyntaxError, OMMLEngine

LATEX = r"\frac{\myvar}{\sqrt{2}}"
HOSTS = ["libreoffice", "onlyoffice", "wps"]


@pytest.fixture
def cfg():
    return WordTeXConfig(custom_macros={r"\myvar": "z"}, math_font="Latin Modern Math")


@pytest.mark.parametrize("host", HOSTS)
@pytest.mark.parametrize("display", [False, True])
def test_native_clipboard_formats(host, display, cfg, monkeypatch):
    monkeypatch.setattr(linux_office, "detect_installed_math_fonts", lambda: [cfg.math_font])
    data = equation_mime(LATEX, cfg, display, host)
    assert not data.hasImage()
    if host == "wps":
        with ZipFile(BytesIO(data.data(WPS_DOCUMENT))) as doc:
            assert doc.testzip() is None
            rels = ET.fromstring(doc.read("_rels/.rels"))
            assert rels[0].get("Target") == "word/document.xml"
            content = doc.read("word/document.xml")
            assert OMMLEngine.extract_latex_from_openxml(content.decode()) == LATEX
            root = ET.fromstring(content)
            assert (root.find(f".//{{{W_NS}}}doNotImportParagraphEnd") is None) == display
            assert len(root.findall(f".//{{{M_NS}}}oMath")) == 1
            assert (root.find(f".//{{{M_NS}}}oMathPara") is not None) == display
            assert root.find(f".//{{{M_NS}}}f") is not None
            assert root.find(f".//{{{M_NS}}}rad") is not None
            assert root.find(f".//{{{W_NS}}}rFonts").get(f"{{{W_NS}}}ascii") == cfg.math_font
            assert "z" in "".join(root.itertext())
        return
    if host == "libreoffice":
        assert data.hasFormat(WRITER_DESCRIPTOR)
        with ZipFile(BytesIO(data.data(WRITER_SOURCE))) as doc:
            assert doc.read("mimetype") == b"application/vnd.oasis.opendocument.text"
            assert b"application/vnd.oasis.opendocument.formula" in doc.read("META-INF/manifest.xml")
            assert b"./Object 1" in doc.read("content.xml")
            root = ET.fromstring(doc.read("Object 1/content.xml"))
    else:
        wrapper = "p" if display else "span"
        root = ET.fromstring(data.html().encode()).find(f"body/{wrapper}/{{{MML_NS}}}math")
    assert root.get("display") == ("block" if display else "inline")
    assert root.find(f".//{{{MML_NS}}}mfrac") is not None
    assert root.find(f".//{{{MML_NS}}}msqrt") is not None
    assert "z" in "".join(root.itertext())


@pytest.mark.parametrize("host", HOSTS)
def test_invalid_formula_is_not_pasted(host, cfg):
    with pytest.raises(LatexSyntaxError):
        equation_mime(r"\notARealCommand", cfg, False, host)


def test_wps_omits_unavailable_font(monkeypatch, cfg):
    monkeypatch.setattr(linux_office, "detect_installed_math_fonts", list)
    with ZipFile(BytesIO(linux_office.equation_docx("x", cfg, display=False))) as doc:
        assert b"doNotImportParagraphEnd" not in doc.read("word/document.xml")
        assert cfg.math_font.encode() not in doc.read("word/document.xml")


@pytest.mark.parametrize(
    ("wm_class", "title", "expected"),
    [
        (("libreoffice", "libreoffice-writer"), "Untitled 1 — LibreOffice Writer", "libreoffice"),
        (("DesktopEditors", "ONLYOFFICE"), "文档.docx — ONLYOFFICE", "onlyoffice"),
        (("wpsoffice", "wpsoffice"), "测试.docx - WPS Office", "wps"),
        (("wps", "wps"), "新建文档1 - WPS 文字", "wps"),
        (("libreoffice", "libreoffice-calc"), "sheet.ods", None),
        (("DesktopEditors", "ONLYOFFICE"), "book.xlsx — ONLYOFFICE", None),
        (("wpsoffice", "wpsoffice"), "Slides.pptx - WPS Office", None),
        (("wpsoffice", "wpsoffice"), "WPS Office", None),
        (("firefox", "Firefox"), "paper.docx — ONLYOFFICE", None),
    ],
)
def test_window_scope(wm_class, title, expected):
    assert identify_editor(wm_class, title) == expected


def test_no_paste_after_tab_switch(monkeypatch):
    hook = OfficeShortcuts.__new__(OfficeShortcuts)
    hook.has_xtest = True
    monkeypatch.setattr(hook, "current_target", lambda: Target(3, "wps", "other.docx"))
    assert not hook.paste(Target(3, "wps", "paper.docx"))


def test_paste_waits_for_modifiers_and_sends_one_chord(monkeypatch):
    from Xlib import X

    from wordtex.linux_x11 import xtest

    hook = OfficeShortcuts.__new__(OfficeShortcuts)
    hook.has_xtest = True
    target = Target(3, "wps", "paper.docx")
    monkeypatch.setattr(hook, "current_target", lambda: target)
    monkeypatch.setattr(hook, "_key", lambda key: (55, 0))
    pointer = SimpleNamespace(mask=X.ControlMask)
    hook.root = SimpleNamespace(query_pointer=lambda: pointer)
    hook.dpy = SimpleNamespace(
        get_input_focus=lambda: SimpleNamespace(focus=SimpleNamespace(id=target.xid)),
        keysym_to_keycode=lambda sym: 37,
        flush=lambda: None,
    )
    sent = []
    monkeypatch.setattr(
        xtest, "fake_input", lambda dpy, action, code, time: sent.append((action, code, time))
    )
    assert not hook.paste(target)
    assert sent == []
    pointer.mask = 0
    assert hook.paste(target)
    assert [(action, code) for action, code, delay in sent] == [
        (X.KeyPress, 37),
        (X.KeyPress, 55),
        (X.KeyRelease, 55),
        (X.KeyRelease, 37),
    ]
    assert all(delay > 0 for _, _, delay in sent)


def test_linux_config_dirs(tmp_path, monkeypatch):
    monkeypatch.delenv("WORDTEX_APP_ROOT")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert WordTeXConfig.data_dir() == tmp_path / "config/WordTeX"
    assert config._resolve_user_fonts_dir(None) == tmp_path / "data/fonts"
    assert config.bundled_font_path().is_file()


def test_linux_ui_and_second_launch(tmp_path):
    # Exercise the actual entry point in its own Qt process and private runtime dir.
    script = r"""
import subprocess, sys
from PyQt5.QtCore import QTimer
from wordtex import __main__
from wordtex.ui.linux_app import LinuxApp
from wordtex.linux_office import WPS_DOCUMENT

def check():
    app = __main__.QApplication.instance()
    win = next(w for w in app.topLevelWidgets() if isinstance(w, LinuxApp))
    assert win.shortcuts is None
    win.open_settings()
    assert win.settings.btn_update_action.isHidden()
    win.settings.close()
    win.editor.setCurrentIndex(win.editor.findData("wps"))
    subprocess.run([sys.executable, "-m", "wordtex", "--popup"], timeout=10, check=True)
    QTimer.singleShot(150, lambda: submit(win))

def submit(win):
    assert win.popup.isVisible()
    win.popup.editor.setText("x^2")
    win.popup._on_editor_submit("inline")
    QTimer.singleShot(150, verify)

def verify():
    app = __main__.QApplication.instance()
    assert app.clipboard().mimeData().hasFormat(WPS_DOCUMENT)
    print("OK", flush=True)
    app.quit()

original = __main__.run_linux
def launch(app, popup):
    QTimer.singleShot(100, check)
    return original(app, popup)

__main__.run_linux = launch
sys.exit(__main__.main())
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "XDG_RUNTIME_DIR": str(tmp_path)},
        timeout=20,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0 and "OK" in result.stdout, result.stderr
