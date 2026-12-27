"""Document and clipboard formats for the Linux desktop editors."""

from __future__ import annotations

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as ET

from wordtex.config import WordTeXConfig, detect_installed_math_fonts
from wordtex.omml_engine import PKG_NS, W_NS, OMMLEngine


def equation_docx(
    latex: str, config: WordTeXConfig, display: bool = True, *, wps_selection: bool = False
) -> bytes:
    """Repackage the same Flat OPC document used for Word insertion as a .docx."""
    # WPS can render every glyph blank when the requested family is only
    # registered in WordTeX's Qt process. Let the host choose its own in that case.
    font = config.math_font if config.math_font in detect_installed_math_fonts() else ""
    package = OMMLEngine(use_fallback_only=True).build_word_openxml(
        latex,
        math_font=font,
        display=display,
        macros=config.custom_macros,
        font_size_pt=config.font_size_pt or None,
        display_math_style=config.display_math_style,
        strip_nary_height_strut=True,
    )
    types = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as doc:
        for part in ET.fromstring(package.encode()):
            name = part.get(f"{{{PKG_NS}}}name")
            content_type = part.get(f"{{{PKG_NS}}}contentType")
            ET.SubElement(types, "Override", PartName=name, ContentType=content_type)
            xml = part.find(f"{{{PKG_NS}}}xmlData")[0]
            if wps_selection and not display and name == "/word/document.xml":
                # WPS copies partial paragraphs with this clipboard-only marker.
                # Without it a paste splits the text after the caret onto a new line.
                paragraph = xml.find(f".//{{{W_NS}}}p")
                props = ET.Element(f"{{{W_NS}}}pPr")
                ET.SubElement(props, f"{{{W_NS}}}doNotImportParagraphEnd")
                paragraph.insert(0, props)
            doc.writestr(name.lstrip("/"), ET.tostring(xml, encoding="UTF-8", xml_declaration=True))
        doc.writestr("[Content_Types].xml", ET.tostring(types))
    return output.getvalue()


WPS_DOCUMENT = "Kingsoft WPS 9.0 Format"

# Writer identifies a native text selection by the descriptor AND the ODT payload.
WRITER_SOURCE = 'application/x-openoffice-embed-source-xml;windows_formatname="Star Embed Source (XML)"'
WRITER_DESCRIPTOR = (
    'application/x-openoffice-objectdescriptor-xml;windows_formatname="Star Object Descriptor (XML)"'
    ';classname="8BC6B165-B1B2-4EDD-aa47-dae2ee689dd6"'
)

_MANIFEST = """<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
 manifest:version="1.3">
 <manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>
 <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
 <manifest:file-entry manifest:full-path="Object 1/" manifest:media-type="application/vnd.oasis.opendocument.formula"/>
 <manifest:file-entry manifest:full-path="Object 1/content.xml" manifest:media-type="text/xml"/>
</manifest:manifest>"""

_CONTENT = """<office:document-content office:version="1.3"
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
 xmlns:xlink="http://www.w3.org/1999/xlink">
 <office:body><office:text><text:p><draw:frame text:anchor-type="as-char">
 <draw:object xlink:href="./Object 1" xlink:type="simple" xlink:show="embed" xlink:actuate="onLoad"/>
 </draw:frame></text:p></office:text></office:body>
</office:document-content>"""


def _writer_selection(mathml: bytes) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as doc:
        doc.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        doc.writestr("META-INF/manifest.xml", _MANIFEST)
        doc.writestr("content.xml", _CONTENT)
        doc.writestr("Object 1/content.xml", mathml)
    return output.getvalue()


def equation_mime(latex: str, config: WordTeXConfig, display: bool, host: str):
    from PyQt5.QtCore import QMimeData

    data = QMimeData()
    if host == "wps":
        # Linux WPS exposes its native selection as a DOCX zip under this X11 atom.
        data.setData(WPS_DOCUMENT, equation_docx(latex, config, display, wps_selection=True))
        return data

    # Validate with the insertion parser. The live preview alone heals incomplete input.
    formula = OMMLEngine.strip_delimiters(latex)
    style = display or config.display_math_style
    root = OMMLEngine.latex_to_mathml(formula, config.custom_macros, display=display, display_style=style)
    mathml = ET.tostring(root, encoding="UTF-8")
    if host == "libreoffice":
        data.setData(WRITER_SOURCE, _writer_selection(mathml))
        data.setData(WRITER_DESCRIPTOR, b"")
    elif host == "onlyoffice":
        wrapper = "p" if display else "span"
        data.setHtml(f"<html><body><{wrapper}>{mathml.decode()}</{wrapper}></body></html>")
    else:
        raise ValueError(f"Unknown editor: {host}")
    return data
