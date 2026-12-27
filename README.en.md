<h1 align="center">
  <img src="docs/assets/wordtex-logo.png" width="96" height="96" alt=""><br>
  WordTeX: TeX your Word
</h1>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>English</strong>
</p>

<p align="center">
  <a href="https://github.com/QTH1225/WordTeX/releases"><img src="https://img.shields.io/github/v/release/QTH1225/WordTeX?style=flat&amp;color=111111&amp;label=version" alt="Version"></a>
  <a href="https://github.com/QTH1225/WordTeX/actions/workflows/ci.yml"><img src="https://github.com/QTH1225/WordTeX/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/QTH1225/WordTeX/actions/workflows/codeql.yml"><img src="https://github.com/QTH1225/WordTeX/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="https://github.com/QTH1225/WordTeX/stargazers"><img src="https://img.shields.io/github/stars/QTH1225/WordTeX?style=flat&amp;color=111111&amp;label=Stars" alt="GitHub Stars"></a>
  <a href="https://github.com/QTH1225/WordTeX/releases"><img src="https://img.shields.io/github/downloads/QTH1225/WordTeX/total?style=flat&amp;color=0078D4&amp;label=Downloads" alt="GitHub Downloads"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-blue?style=flat" alt="GPL-3.0 License"></a>
  <a href="#installation-and-standalone-font-pack"><img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-0078D4?style=flat" alt="Windows / Linux"></a>
  <a href="#configuration-and-development"><img src="https://img.shields.io/badge/Idle%20RAM-~25%20MB-2ea44f?style=flat" alt="Idle RAM"></a>
</p>

<p align="center">
  <a href="https://qth1225.github.io/WordTeX/?lang=en">Online Demo</a> ·
  <a href="#live-demo">Video Demo</a> ·
  <a href="#comparison-with-other-equation-editors">Comparison</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#installation-and-standalone-font-pack">Install &amp; Fonts</a> ·
  <a href="#shortcuts-and-quick-reference">Shortcuts</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="#configuration-and-development">Development</a> ·
  <a href="#license">License</a> ·
  <a href="#support">Support</a> ·
  <a href="#linux">Linux</a> ·
  <a href="#star-history">Star&nbsp;History</a>
</p>

**[Linux setup](#linux)** for LibreOffice Writer, ONLYOFFICE and WPS Writer.

On Windows, press `\` directly in the body of Microsoft Word or WPS Writer (desktop) to open a minimal floating formula box right beside your caret. Write LaTeX with **600+ completions**, `Tab` placeholder jumps, and live OpenType preview, then press Enter to insert a native Word equation (OMML) bound to an OpenType math font. When Microsoft Office is not installed, WordTeX automatically falls back to its built-in pure-Python MathML-to-OMML engine.

- **Native TeX publication typography**: Inline equations (`Enter`) default to compact `\textstyle`, while display and numbered equations (`Ctrl + Enter` / `Ctrl + Shift + Enter`) use `\displaystyle`. Bundles the open-source `Latin Modern Math` font and lets you switch to `STIX Two Math` and other OpenType math fonts (with crisp vector specimen previews for uninstalled fonts).
- **Fast keyboard-first workflow & domain shorthands**: Vertical IME-style popup following the caret with automatic switch to English input mode; **104 categorized shorthand macros** (conflict-free macros expand as you type, matrix-interior expansion without `Tab`, and live symbol preview), dynamic matrices like `\bmat34` / `\biden3` / `\smat22`, `\SI` units, and `\ce` chemical formulas.
- **Numbering, cross-references & lossless round-trip**: Right-aligned numbering (`(1)`, `(1-1)`, etc.) that adapts to single-column, two-column, and table widths; native Word `REF` cross-reference fields via `\ref`; bookmark-preserving re-editing (`Ctrl + \`). Batch-convert selected `$...$` / `$$...$$` text into native equations (or the entire document after confirming the document name), and export Word equations back to standard LaTeX in one click.
- **Lightweight, bilingual & real-time settings**: Zero `matplotlib`, `numpy`, or `Pillow` dependencies — roughly **25 MB** idle and **40 MB** after Word warms up (private memory, measured in development). Includes 8 popup skins, light and dark Settings themes, **Chinese / English UI switching**, live-apply changes, and SHA-256-verified in-app upgrades.

> [!TIP]
> **No Python installation required on Windows.** Go to the [latest release page](https://github.com/QTH1225/WordTeX/releases/latest), download **`WordTeX-<version>-Setup.exe`**, and double-click to install. Do **not** download `Source code (zip)` — that is for developers.
>
> Want to try it before installing? Open the [interactive online comparison demo](https://qth1225.github.io/WordTeX/?lang=en).

> [!NOTE]
> Every inserted equation is a standard `.docx` native `OMath` object. Collaborators, advisors, and reviewers without WordTeX can open and double-click to edit them normally. Legacy `.doc` files do not support native equations — please save as `.docx`.

## Live Demo

<p align="center">
  <a href="docs/assets/wordtex-demo.mp4">
    <img src="docs/assets/wordtex-demo.gif" alt="WordTeX live demo (click to watch HD MP4)" width="100%">
  </a>
</p>

## Comparison with Other Equation Editors

| Dimension | **WordTeX** | Word Built-in (`Alt + =`) | MathType | AxMath |
| --- | --- | --- | --- | --- |
| **Activation & input flow** | **Press `\` right in body text** beside the caret, auto-switches to English mode | `Alt + =` inline box, no autocomplete | Separate popup dialog | Separate window/panel |
| **Completion & shorthands** | **600+ fuzzy completions + `Tab` jumps + categorized macros** | No completions or placeholder jumping | Mostly point-and-click symbol palettes | Partial LaTeX syntax, no dynamic matrix shorthands |
| **Format & collaboration** | **100% native OMML**, editable on any machine without plugins | 100% native OMML | OLE objects (often read-only images without the plugin) | Proprietary objects/images (requires plugin to edit) |
| **Fonts & typography** | **Bundled `Latin Modern Math`**, inline `\textstyle` / display `\displaystyle` | Defaults to `Cambria Math` | Requires license and font setup | TeX-like fonts limited to proprietary objects |
| **Numbering & references** | **Adaptive single/two-column right numbering + native `REF` fields**, preserves bookmarks on re-edit | Manual borderless-table layout | Mature (relies on proprietary fields) | Mature (relies on proprietary manager) |
| **Domain syntax & conversion** | Native `\SI` / `\ce`; **Word ⇄ LaTeX round-trip** | Manual formatting | Manual style switching | Single-equation conversion and templates |
| **Footprint & license** | **Free & open-source (GPL-3.0)**, ~25 MB idle | Included with Office | Commercial subscription | Commercial paid license |

> <sub>MathType and AxMath have mature point-and-click palettes and traditional journal templates; WordTeX focuses on **keyboard-driven LaTeX writing, native OMML collaboration, and classic TeX math typography**.</sub>

## Screenshots

<table>
  <tr>
    <td width="136" valign="middle"><strong>Live Preview &amp; Completion</strong><br>Minimal unified box with native OpenType math preview and <code>Tab</code> placeholder jumps.</td>
    <td width="250" align="center"><a href="docs/assets/popup-preview.png"><img src="docs/assets/popup-preview.png" alt="Live preview and completion" width="250"></a></td>
    <td width="136" valign="middle"><strong>Cross-References</strong><br>Type <code>\ref</code> to list numbered equations and insert a linked Word <code>REF</code> field.</td>
    <td width="250" align="center"><a href="docs/assets/popup-xref.png"><img src="docs/assets/popup-xref.png" alt="Cross-references" width="250"></a></td>
  </tr>
  <tr>
    <td width="136" valign="middle"><strong>General &amp; Skins</strong><br>8 popup skins, macro expansion timing, language toggle, light/dark themes, and autostart.</td>
    <td width="250" align="center"><a href="docs/assets/settings-general.png"><img src="docs/assets/settings-general.png" alt="General and skins settings" width="250"></a></td>
    <td width="136" valign="middle"><strong>Typography &amp; Batch Convert</strong><br>Live glyph previews, one-click font installs, and batch <code>$...$</code> conversion.</td>
    <td width="250" align="center"><a href="docs/assets/settings-typography.png"><img src="docs/assets/settings-typography.png" alt="Typography settings" width="250"></a></td>
  </tr>
  <tr>
    <td width="136" valign="middle"><strong>Custom Macros</strong><br>8-category filtering, live rendered symbol preview column, and JSON import/export.</td>
    <td width="250" align="center"><a href="docs/assets/settings-macros.png"><img src="docs/assets/settings-macros.png" alt="Custom macro manager" width="250"></a></td>
    <td width="136" valign="middle"><strong>Diagnostics &amp; Migration</strong><br>Shortcut reference, UIPI elevation check, and one-click config directory migration.</td>
    <td width="250" align="center"><a href="docs/assets/settings-shortcuts.png"><img src="docs/assets/settings-shortcuts.png" alt="Shortcuts and diagnostics" width="250"></a></td>
  </tr>
  <tr>
    <td width="136" valign="middle"><strong>About &amp; In-App Updates</strong><br>GitHub Releases checks, SHA-256 verification (fails closed if checksums are missing), and in-place upgrades.</td>
    <td width="250" align="center"><a href="docs/assets/settings-about.png"><img src="docs/assets/settings-about.png" alt="About and updates" width="250"></a></td>
    <td colspan="2" valign="middle"><strong>Minimalist Light &amp; Dark UI</strong><br>Screenshots show the Simplified Chinese light theme. Settings also supports English (<code>en_US</code>) and dark mode; upgrades preserve all personal settings and custom macros.</td>
  </tr>
</table>

## Linux

WordTeX supports LibreOffice Writer, ONLYOFFICE Desktop Editors and WPS Writer for Linux. Run these commands in the project root. Python 3.12 is recommended.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/WordTeX
```

**Automatic insertion on X11**
Leave WordTeX running. You can minimize the main window. Place the caret in your document and press `Ctrl + \` for a new equation or `\` to start a command. The popup opens near the pointer with completion, macros, preview, favorites and history. Press `Enter` for inline math or `Ctrl + Enter` for display style. Paragraph alignment and line breaks depend on the editor. Shortcuts apply to the document window, including controls such as its search bar. You can choose shortcut-only mode in Settings or pause shortcuts in the main window.

| Desktop editor | Clipboard format | Editable result |
| --- | --- | --- |
| LibreOffice Writer | ODT fragment with embedded MathML | LibreOffice Math object |
| ONLYOFFICE Document Editor | HTML containing MathML | Native equation on releases with MathML paste support |
| WPS Writer | DOCX fragment in the native WPS clipboard format | OMML equation |

**Wayland and manual paste**
Select your target editor in the main window and click New equation. Press Enter to copy, then switch to the document and press `Ctrl + V`. You can also bind the absolute path to `.venv/bin/WordTeX` with the `--popup` argument to a desktop shortcut. Automatic insertion requires X11 active window information and XTEST. Paste manually if focus does not return to the original document. Both workflows replace your clipboard contents. Keep WordTeX running until paste completes.

**Compatibility**
Use a saved `.docx` or `.odt` document for reliable detection. Older editors, sandboxes and Wayland/XWayland clipboard bridges may drop native formats. Press `Ctrl + Shift + Enter` to save an editable equation in a standalone DOCX or `Ctrl + Shift + C` to copy LaTeX. Linux does not currently support Word COM features such as re-editing at the caret, numbering, reference fields or document-wide batch actions. Settings default to `$XDG_CONFIG_HOME/WordTeX` (usually `~/.config/WordTeX`). The installer and Word-specific shortcut instructions below apply to Windows.

## Installation and Standalone Font Pack

Download release assets from [GitHub Releases](https://github.com/QTH1225/WordTeX/releases) (or your local `dist/` directory):

| Asset | Description | How to Use |
| --- | --- | --- |
| **`WordTeX-<version>-Setup.exe`** | Zero-Python graphical Windows installer (recommended) | Bundles a trimmed Python 3.12 runtime and all dependencies. Works offline, supports custom install paths, migrates existing configs, and deploys the math font automatically |
| **`WordTeX-<version>-windows.zip`** | Zero-Python portable archive | Unzip to a permanent folder and run `WordTeX.exe`. Run `Install.cmd` to create shortcuts and autostart pointing to that folder (re-run after moving the folder); run `Uninstall.cmd` to remove program files while optionally keeping config |
| **`WordTeX-Fonts-LatinModernMath.zip`** | **Standalone math font pack** (~`475 KB`, no main app needed) | Unzip and double-click **`Install-Font.cmd`** to install without admin rights (handy for collaborators or font-only installs). You can also right-click [`latinmodern-math.otf`](wordtex/assets/fonts/latinmodern-math.otf) directly ([GFL license](wordtex/assets/fonts/FONT-LICENSE.txt)) |

- **Requirements**: Windows 10 / 11 x64 (writes only to `HKCU` and user folders, no admin needed) · Desktop Microsoft Word 2016–365 or WPS Writer (automatically falls back to the built-in pure-Python MathML→OMML engine when Office is absent) · **No Python or internet setup required**.
- **Config & migration**: Settings live in **`<install-dir>\config\`** by default. During installer path changes, existing config is migrated automatically (the old folder is left intact unless you choose to remove its program files). You can also migrate to OneDrive or back anytime under **Settings → Shortcuts & Diagnostics**.
- **Pause & uninstall**: Right-click the `∑` tray icon to **pause listening** anytime. Uninstall via **Windows Settings → Apps** or `<install-dir>\Uninstall.exe`, with options to back up or delete config. Uninstall only removes WordTeX's own files; unrelated files in the folder and installed math fonts remain untouched.
- **Upgrade rollback**: New builds are staged and self-checked inside the install directory first, rolling back automatically on failure. Installer logs are written to `%LOCALAPPDATA%\WordTeX\setup.log`.

## Shortcuts and Quick Reference

| Context | Key | Action |
| --- | --- | --- |
| Word body text | `\` | Summon formula box at the caret and switch to English input mode (configurable to `$` or hotkey-only) |
| Empty popup | `\` | Dismiss the popup and insert a literal `\` (or Chinese ideographic comma `、` in Chinese IME) |
| Word body text | `Ctrl + \` | Losslessly re-edit the equation under the caret, or start a new equation |
| Completion / box | `Tab` / `Shift + Tab` | Accept completion, or jump forward/backward across `{}` placeholders and matrix `&` cells |
| Selected text in box | `/`、`{`、`(`、`[` | Wrap selection in `\frac{selection}{}` or matching delimiters |
| Paste in box | `Ctrl + V` | Automatically convert 2D Excel / MATLAB tabular data into a `bmatrix` |
| Dynamic shorthands & macros | `\bmat34`、`\biden3`、`\smat22`、`\aa`、`\sr` | Generate arbitrary-size matrices/identities/small matrices; expand shorthand macros into standard LaTeX |
| Domain syntax | `\SI{9.8}{m/s^2}`、`\ce{H2O}` | Upright SI units and chemical equations |
| Favorites / draft / history | `Ctrl + D` / `\fav`, `Ctrl + Z`, `Alt + ↑/↓` | Pin favorite formulas, recover discarded drafts, browse the last 30 formulas |
| Copy / cancel | `Ctrl + Shift + C` / `Esc` | Copy as standard `$...$` / `$$...$$` LaTeX, or dismiss popup and restore focus |
| **Insert** | **`Enter`** / **`Ctrl + Enter`** / **`Ctrl + Shift + Enter`** | Insert **inline** (`\textstyle`), **centered display** (`\displaystyle`), or **numbered equation** (`(1)`, `(1-1)`, etc.) |

> <sub>The `∑` tray menu also provides **Open Settings**, **Convert Selected LaTeX** (`$...$` → native equations), **Copy Selection as LaTeX**, **Unify Document Math Font**, and **Pause / Resume Listening**.</sub>

## FAQ

| Issue | Solution |
| --- | --- |
| Word warns that equations will be converted to images on save | The document is being saved in the legacy `.doc` format, which does not support native equations. Click **Cancel**, then use **File → Save As** and choose **Word Document (\*.docx)**. |
| Error saying Python was not found | You launched a source checkout. Regular users should download `Setup.exe` from the [releases page](https://github.com/QTH1225/WordTeX/releases/latest) instead. |
| Pressing `\` does not open the popup | Check that WordTeX is not paused in the tray; the hook only fires inside the document body canvas (`_WwG`). If Word runs as Administrator, WordTeX must run with the same elevation. |
| How do I type a Chinese `、` comma? | Press `\` twice while the popup is empty (`\\`) to pass `、` through unchanged, or change the trigger to `$` or hotkey-only. |
| Equations still render in Cambria Math | `Latin Modern Math` is bundled inside the installer. Click the one-click install button under **Settings → Typography** (or use the standalone font pack above), then restart Word. |
| Inline fractions look small / numbering did not update | Inline equations follow standard `\textstyle` sizing; use `\dfrac` or `\displaystyle` locally (or `Ctrl + Enter` for display mode). After adding or deleting numbered equations, press `Ctrl + A` then **`F9`** in Word to refresh all fields. |

## Configuration and Development

```powershell
# Running from source requires Python 3.10–3.13
pip install -r requirements.txt -r requirements-dev.txt                                               # Install 4 lightweight dependencies + test tools
python WordTeX.pyw                                                                                    # Launch tray app from source
pytest tests --ignore=tests/test_word_com_e2e.py                                                      # Unit & UI tests (omit --ignore to also drive local Microsoft Word)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1                         # Quick dev package (requires Python on target machine)

# Build the same zero-Python release bundle as CI: prepare locked runtime\ first, then package
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\prepare_runtime.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1 -Standalone -PlainName
```

The version number is maintained solely in `wordtex/__init__.py`. Release dependencies are pinned with SHA-256 hashes in `requirements-release.txt` and updated manually.

<details>
<summary>Project Directory Structure</summary>

```text
WordTeX/
├─ wordtex/
│  ├─ assets/fonts/         Bundled Latin Modern Math font and GFL license
│  ├─ assets/font_previews/ Pure-vector SVG specimens for uninstalled math fonts and notices
│  ├─ config.py             Portable config I/O, directory migration, 104 macros, and history
│  ├─ host_health.py        Word/WPS UIPI elevation and hook health diagnostics
│  ├─ i18n.py               Simplified Chinese / English localization strings
│  ├─ keyboard_hook.py      64-bit Win32 low-level keyboard hook (scoped to _WwG canvas)
│  ├─ latex_catalog.py      600+ LaTeX completions, dynamic matrix shorthands, and ranking
│  ├─ mml2omml_fallback.py  Zero-dependency pure-Python MathML → OMML engine (WPS / no Office)
│  ├─ omml_engine.py        LaTeX -> MathML -> Word OMML compiler and font injection
│  ├─ preview_renderer.py   Native QPainter OpenType math box-model preview renderer
│  ├─ updater.py            GitHub Releases checks, SHA-256 verification, and in-place upgrades
│  ├─ word_bridge.py        Word COM caret placement, numbering, \ref fields, and round-trip I/O
│  ├─ linux_office.py       Native Linux clipboard formats and DOCX export
│  ├─ linux_x11.py          X11 document detection, shortcuts and paste
│  └─ ui/                   Caret-following popup, completions, tray menu, and 5-page Settings
├─ installer/               .NET 4.8 native Setup.cs wizard, InstallFiles.cs rules, and Launcher.cs
├─ scripts/                 Install, runtime prep, packaging, smoke-test, and asset scripts
├─ docs/assets/             Icons, light-mode screenshots, demo video/GIF, and README media
├─ docs/demo/               Interactive browser-based comparison demo (published to GitHub Pages)
├─ tests/                   Unit, UI, OMML, installer, and isolated Word COM E2E tests
└─ WordTeX.pyw, README.md, README.en.md, LICENSE
```

</details>

## License

Copyright (C) 2026 QTH1225 · Licensed under **[GPL-3.0-or-later](LICENSE)**. Under GPL-3.0 Section 2, `.docx` documents and equations created with WordTeX are not subject to copyleft and remain solely owned by their authors.

| Component | License | Purpose |
| --- | --- | --- |
| `PyQt5` | GPL-3.0 | Tray, popup, Settings UI, and native vector rendering |
| `pywin32` | PSF | Word COM automation and Win32 interop |
| `python-xlib` | LGPL-2.0-or-later | Document shortcuts and automatic paste on Linux X11 |
| `lxml` | BSD-3-Clause | MathML / OpenXML tree processing |
| `latex2mathml` | MIT | LaTeX-to-MathML conversion |
| `latinmodern-math.otf` | [GUST Font License (GFL)](wordtex/assets/fonts/FONT-LICENSE.txt) | Bundled and standalone open-source math font |

## Support

WordTeX is completely free and open-source. If it saves you time writing papers or typesetting equations, consider giving it a Star or buying the author a coffee via WeChat below!

<p align="center">
  <img src="docs/assets/sponsor-qr.jpg" alt="Sponsor QR code" width="320">
</p>

## Star History

<a href="https://www.star-history.com/#QTH1225/WordTeX&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=QTH1225/WordTeX&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=QTH1225/WordTeX&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=QTH1225/WordTeX&type=Date" width="100%" />
 </picture>
</a>
