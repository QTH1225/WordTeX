"""Light palette and style sheet of the settings window."""

from __future__ import annotations

from wordtex.ui.win11_dwm import CODE_FONT_CSS, UI_FONT_CSS, ThemePalette

# Soft, modern Windows 11 Light palette exclusively for SettingsDialog (no thick black borders;
# `SKIN_PRESETS["mono_light"]` remains untouched for the in-Word formula popup).
SETTINGS_LIGHT_PALETTE = ThemePalette(
    skin_id="settings_light",
    name="明色模式",
    short_name="明色",
    dark=False,
    popup_border_width=1.0,
    bg_window="#F5F6F8",
    bg_card="#FFFFFF",
    bg_input="#FFFFFF",
    bg_subtle="#EFF1F5",
    bg_hover="#E6E9EF",
    bg_selected="#1F2328",
    fg_selected="#FFFFFF",
    fg_selected_muted="#9CA3AF",
    border="#E2E5EA",
    border_control="#D0D5DD",
    border_focus="#6B7280",
    divider="#EEF0F4",
    text_primary="#1F2328",
    text_secondary="#4B5563",
    text_muted="#6E7781",
    accent="#1F2328",
    accent_hover="#323842",
    accent_fg="#FFFFFF",
    accent_soft="#F0F2F5",
    preview_ink="#1F2328",
    success="#1F2328",
    danger_hover="#FEE2E2",
    danger_text="#B91C1C",
)


def build_qss(pal: ThemePalette, dark: bool) -> str:
    """Return the complete style sheet of `SettingsDialog`."""
    card_border_px = "1px"
    ctrl_border_px = "1px"
    rail_border_col = pal.divider if dark else pal.border
    focus_border_col = "#6E6E6E" if dark else "#8B93A1"
    sel_bg = "#363636" if dark else "#1F2328"
    sel_fg = "#FFFFFF"
    kbd_bg = "#242424" if dark else "#F4F5F7"

    return f"""
            QDialog, QMessageBox {{
                background-color: {pal.bg_window};
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
            }}
            QFrame#Sidebar {{
                background-color: {pal.bg_subtle};
                border-right: {card_border_px} solid {rail_border_col};
            }}
            QWidget#PageCanvas, QScrollArea {{
                background-color: {pal.bg_window};
                border: none;
            }}
            QFrame#FooterBar {{
                background-color: {pal.bg_window};
                border-top: {card_border_px} solid {rail_border_col};
            }}
            QFrame[card="true"] {{
                background-color: {pal.bg_card};
                border: {card_border_px} solid {pal.border};
                border-radius: 6px;
            }}
            QFrame#FontPreviewStrip {{
                background-color: {pal.bg_subtle};
                border-top: 1px solid {pal.divider};
                border-bottom: none;
            }}
            QLabel#FontGlyphSample {{
                color: {pal.text_primary};
                background: transparent;
                padding: 1px 4px;
            }}
            QFrame[divider="true"] {{
                background-color: {pal.divider};
                border: none;
            }}
            QLabel {{
                background: transparent;
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
                font-weight: normal;
            }}
            QLabel[role="pageTitle"] {{
                color: {pal.text_primary};
                font-weight: 600;
            }}
            QLabel[role="rowTitle"] {{
                color: {pal.text_primary};
                font-weight: normal;
            }}
            QLabel[role="pageSub"], QLabel[role="rowSub"], QLabel[role="kbdScope"], QLabel[role="kbdSep"] {{
                color: {pal.text_muted};
                font-weight: normal;
            }}
            QLabel[versionPill="true"] {{
                background-color: {kbd_bg};
                color: {pal.text_secondary};
                font-family: {CODE_FONT_CSS};
                border: 1px solid {pal.border_control};
                border-radius: 4px;
                padding: 1px 7px;
            }}
            QProgressBar#UpdateProgress {{
                background-color: {pal.bg_subtle};
                border: none;
                border-radius: 3px;
            }}
            QProgressBar#UpdateProgress::chunk {{
                background-color: {pal.accent};
                border-radius: 3px;
            }}
            QPlainTextEdit#UpdateNotes {{
                background-color: {pal.bg_subtle};
                color: {pal.text_secondary};
                border: 1px solid {pal.divider};
                border-radius: 5px;
                padding: 7px 9px;
                font-family: {UI_FONT_CSS};
            }}
            QLabel[kbdBadge="true"] {{
                background-color: {kbd_bg};
                color: {pal.text_primary};
                font-family: {CODE_FONT_CSS};
                font-weight: normal;
                border: 1px solid {pal.border_control};
                border-radius: 4px;
                padding: 2px 8px;
                min-width: 14px;
            }}
            QPushButton {{
                font-family: {UI_FONT_CSS};
                font-weight: normal;
            }}
            QPushButton[navBtn="true"] {{
                text-align: left;
                padding-left: 14px;
                border: none;
                border-radius: 5px;
                background: transparent;
                color: {pal.text_secondary};
                font-weight: normal;
            }}
            QPushButton[navBtn="true"]:hover {{
                background-color: {pal.bg_hover};
                color: {pal.text_primary};
            }}
            QPushButton[navBtn="true"]:checked {{
                background-color: {pal.bg_selected};
                color: {pal.fg_selected};
            }}
            QPushButton[catChip="true"] {{
                background-color: {pal.bg_card};
                color: {pal.text_secondary};
                border: 1px solid {pal.border};
                border-radius: 5px;
                padding: 2px 6px;
                font-family: {UI_FONT_CSS};
                font-weight: normal;
            }}
            QPushButton[catChip="true"]:hover {{
                background-color: {pal.bg_hover};
                color: {pal.text_primary};
                border-color: {pal.border_control};
            }}
            QPushButton[catChip="true"]:checked {{
                background-color: {pal.bg_selected};
                color: {pal.fg_selected};
                border-color: {pal.bg_selected};
            }}
            QPushButton[primaryBtn="true"], QMessageBox QPushButton {{
                background-color: {pal.accent};
                color: {pal.accent_fg};
                border: {ctrl_border_px} solid {pal.accent};
                border-radius: 5px;
                padding: 5px 14px;
            }}
            QPushButton[primaryBtn="true"]:hover, QMessageBox QPushButton:hover {{
                background-color: {pal.accent_hover};
                border-color: {pal.accent_hover};
            }}
            QPushButton[secondaryBtn="true"] {{
                background-color: {pal.bg_card};
                color: {pal.text_primary};
                border: {ctrl_border_px} solid {pal.border_control};
                border-radius: 5px;
                padding: 5px 12px;
            }}
            QPushButton[secondaryBtn="true"]:hover {{
                background-color: {pal.bg_hover};
            }}
            QPushButton[primaryBtn="true"]:disabled, QPushButton[secondaryBtn="true"]:disabled {{
                color: {pal.text_muted};
                background-color: {pal.bg_subtle};
                border-color: {pal.divider};
            }}
            QComboBox, QLineEdit {{
                background-color: {pal.bg_input};
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
                font-weight: normal;
                border: {ctrl_border_px} solid {pal.border_control};
                border-radius: 5px;
                padding: 5px 28px 5px 10px;
                min-height: 20px;
                selection-background-color: {sel_bg};
                selection-color: {sel_fg};
            }}
            QLineEdit {{
                padding: 5px 10px;
            }}
            QComboBox QLineEdit {{
                background: transparent;
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
                border: none;
                padding: 0px;
                margin: 0px;
                selection-background-color: {sel_bg};
                selection-color: {sel_fg};
            }}
            QComboBox::down-arrow {{
                image: none;
                width: 0px;
                height: 0px;
            }}
            QComboBox:focus, QLineEdit:focus {{
                border: 1px solid {focus_border_col};
            }}
            QComboBox::drop-down {{
                border: none;
                width: 24px;
            }}
            QTableWidget {{
                background-color: {pal.bg_card};
                alternate-background-color: {pal.bg_subtle};
                color: {pal.text_primary};
                font-family: {CODE_FONT_CSS};
                font-weight: normal;
                border: {card_border_px} solid {pal.border};
                border-radius: 6px;
                gridline-color: transparent;
                outline: none;
                selection-background-color: {sel_bg};
                selection-color: {sel_fg};
            }}
            QTableWidget::item {{
                padding: 2px 8px;
                color: {pal.text_primary};
            }}
            QTableWidget::item:hover {{
                background-color: {pal.bg_hover};
                color: {pal.text_primary};
            }}
            QTableWidget::item:selected {{
                background-color: {sel_bg};
                color: {sel_fg};
            }}
            QTableWidget QLineEdit {{
                background-color: {pal.bg_input};
                color: {pal.text_primary};
                font-family: {CODE_FONT_CSS};
                border: 1px solid {pal.border_focus};
                border-radius: 3px;
                padding: 1px 6px;
                selection-background-color: {sel_bg};
                selection-color: {sel_fg};
            }}
            QHeaderView, QTableCornerButton::section {{
                background-color: {pal.bg_subtle};
                font-family: {UI_FONT_CSS};
                border: none;
            }}
            QHeaderView::section {{
                background-color: {pal.bg_subtle};
                color: {pal.text_secondary};
                font-family: {UI_FONT_CSS};
                font-weight: normal;
                border: none;
                border-bottom: {card_border_px} solid {pal.border};
                padding: 7px 10px;
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 6px;
                margin: 2px;
                border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {"#404040" if dark else "#CCCCCC"};
                border-radius: 3px;
                min-height: 24px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {pal.text_muted};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
                background: transparent;
                border: none;
            }}
            QScrollBar:horizontal {{
                background: transparent;
                height: 6px;
                margin: 2px;
                border: none;
            }}
            QScrollBar::handle:horizontal {{
                background: {"#404040" if dark else "#CCCCCC"};
                border-radius: 3px;
                min-width: 24px;
            }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
                width: 0px;
                background: transparent;
                border: none;
            }}
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical,
            QScrollBar::add-page:horizontal,
            QScrollBar::sub-page:horizontal,
            QAbstractScrollArea::corner {{
                background: transparent;
                border: none;
            }}
            """
