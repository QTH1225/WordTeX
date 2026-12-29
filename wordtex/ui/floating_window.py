"""Unified, compact, vertical-IME-style LaTeX card for Microsoft Word.

Follows vertical input method ergonomics:
  - When placed BELOW the Word cursor: Input Row is at the TOP (adjacent to cursor),
    and Preview + Completion list expand DOWNWARD below it.
  - When placed ABOVE the Word cursor (near screen bottom): Layout mirrors vertically
    so Input Row is at the BOTTOM (still adjacent to cursor!) and Completion list sits
    ABOVE the Input Row."""

from __future__ import annotations

import re
import time
from typing import Callable, List, Optional, Sequence, Tuple

from PyQt5.QtCore import QEvent, QObject, QPoint, QRectF, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMoveEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wordtex.config import WordTeXConfig, WordTeXUsageStore
from wordtex.i18n import DEFAULT_LANGUAGE, localize_preview_error, normalize_language, tr
from wordtex.latex_catalog import (
    BUILTIN_ITEMS, CompletionItem, build_catalog, is_dynamic_completion_prefix, search_completions,
)
from wordtex.logger import get_logger
from wordtex.omml_engine import si_unit_command_spans
from wordtex.preview_renderer import LivePreviewController
from wordtex.ui.completion_popup import EmbeddedCompletionList
from wordtex.ui.snippet_editor import SnippetLineEdit, force_english_input_for_hwnd, parse_snippet_template
from wordtex.ui.win11_dwm import (
    CODE_FONT_CSS,
    UI_FONT_CSS,
    ThemePalette,
    apply_toolwindow_exstyle,
    apply_win11_window_frame,
    force_foreground_focus,
    get_skin_palette,
    make_code_font,
    make_ui_font,
)
from wordtex.word_bridge import EditSessionContext

_log = get_logger("floating_window")


class WordTeXPopup(QWidget):
    """Vertical-IME-style single-card LaTeX bar with mirrored above/below cursor layout."""

    formula_submitted = pyqtSignal(str, str, object)  # (latex, mode, EditSessionContext|None)
    xref_selected = pyqtSignal(object)                # opaque cross-reference id, handed back to `WordBridge` as is
    literal_backslash_triggered = pyqtSignal()
    literal_dollar_triggered = pyqtSignal()
    popup_cancelled = pyqtSignal()

    CARD_WIDTH = 460
    MAX_CARD_WIDTH = 620

    def __init__(
        self,
        config: WordTeXConfig,
        parent: QWidget | None = None,
        usage_store: Optional[WordTeXUsageStore] = None,
        xref_provider_cb: Optional[Callable[[], List[Tuple[str, str, str]]]] = None,
    ) -> None:
        super().__init__(
            parent,
            Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint,
        )
        self.config = config
        self._lang: str = normalize_language(getattr(config, "language", DEFAULT_LANGUAGE))
        self.usage_store: WordTeXUsageStore = usage_store if usage_store is not None else WordTeXUsageStore()
        self._persist_usage: bool = usage_store is not None
        self._xref_provider_cb = xref_provider_cb
        self._session_xref_items: Optional[List[CompletionItem]] = None
        # Plain mirror of the visibility for the keyboard hook thread, which must not touch the widget
        self.is_open: bool = False
        self._pal: ThemePalette = get_skin_palette(config.popup_skin)
        self.catalog = build_catalog(
            config.custom_macros,
            config.macro_categories,
            expand_macros_in_snippet=(config.macro_expand_mode in ("on_tab", "auto")),
        )
        self._edit_ctx: Optional[EditSessionContext] = None
        self._active_token_start: int = -1
        self._drag_offset: Optional[QPoint] = None
        self._summon_target_pt: Optional[QPoint] = None  # Logical (caret_x, caret_bottom_y)
        self._caret_top_y: int = 0                       # Logical caret_top_y
        self._flipped_above_caret: bool = False
        self._current_order_above: bool = False
        self._user_dragged: bool = False
        self._summon_guard_until: float = 0.0
        self._last_render_dpr: float = 1.5
        self._default_hint_key: str = "popup.hint_default"
        self._default_hint_text: str = self._tr(self._default_hint_key)
        self._xref_empty_hint_active: bool = False
        self._session_unsaved_draft: str = ""
        self._max_bottom_override: Optional[int] = None
        self._session_max_w: int = self.CARD_WIDTH
        self._last_pin_state: Optional[bool] = None
        self._hint_reset_token: int = 0
        self._instant_auto_macros: frozenset[str] = frozenset()
        self._allow_instant_macro_expand: bool = False
        self._in_instant_expand: bool = False

        self._preview_ctrl = LivePreviewController(self)
        self._preview_ctrl.preview_ready.connect(self._on_preview_ready)

        self._build_ui()
        self.editor.installEventFilter(self)
        self.apply_config(config)

    def _tr(self, key: str, **kwargs: object) -> str:
        return tr(key, self._lang, **kwargs)

    def _sync_inline_button_for_mode(self) -> None:
        ctx = self._edit_ctx
        if ctx is not None and getattr(ctx, "was_numbered", False):
            if self._lang == "en_US":
                self.btn_inline.setText("Enter #")
                self.btn_inline.setToolTip("Press Enter (or click): update and keep numbered display equation")
            else:
                self.btn_inline.setText("Enter 编号")
                self.btn_inline.setToolTip("按 Enter 键（或点击）：更新并保留右编号行间公式")
        elif ctx is not None and getattr(ctx, "was_display", False):
            if self._lang == "en_US":
                self.btn_inline.setText("Enter Display")
                self.btn_inline.setToolTip("Press Enter (or click): update and keep centered display equation")
            else:
                self.btn_inline.setText("Enter 行间")
                self.btn_inline.setToolTip("按 Enter 键（或点击）：更新并保留居中行间公式")
        else:
            self.btn_inline.setText(self._tr("popup.btn_inline"))
            self.btn_inline.setToolTip(self._tr("popup.btn_inline_tip"))

    def _xref_empty_hint_text(self) -> str:
        return "No numbered equations" if self._lang == "en_US" else "当前文档无编号公式"

    def _retranslate_ui(self) -> None:
        self.editor.setPlaceholderText(self._tr("popup.placeholder"))
        self.btn_pin.setToolTip(self._tr("popup.pin_tooltip"))
        self._sync_inline_button_for_mode()
        self.btn_display.setText(self._tr("popup.btn_display"))
        self.btn_display.setToolTip(self._tr("popup.btn_display_tip"))
        self.btn_numbered.setText(self._tr("popup.btn_numbered"))
        self.btn_numbered.setToolTip(self._tr("popup.btn_numbered_tip"))
        self._default_hint_text = self._tr(self._default_hint_key)
        self.hint_lbl.setText(self._xref_empty_hint_text() if self._xref_empty_hint_active else self._default_hint_text)
        if self._edit_ctx is not None:
            badge_key = "popup.badge_reedit_numbered" if getattr(self._edit_ctx, "was_numbered", False) else "popup.badge_reedit"
            self.mode_badge.setText(self._tr(badge_key))
        self.completion_list.set_lang(self._lang)

    def set_bottom_clearance_limit(self, logical_bottom_y: Optional[int]) -> None:
        """Optionally cap the popup's bottom edge in logical screen coordinates (e.g. above an HUD bar)."""
        self._max_bottom_override = logical_bottom_y

    def _build_ui(self) -> None:
        self.setFixedWidth(self.CARD_WIDTH)
        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(3, 3, 3, 3)
        self._root_layout.setSpacing(0)

        # --- Zone 1: Compact Input Row (always placed closest to the Word cursor!) ---
        self.input_zone = QFrame(self)
        self.input_zone.setObjectName("InputZone")
        self.input_zone.setProperty("atBottom", "false")
        input_h = QHBoxLayout(self.input_zone)
        input_h.setContentsMargins(10, 7, 10, 7)
        input_h.setSpacing(7)

        self.mode_badge = QLabel("∑")
        self.mode_badge.setObjectName("ModeBadge")
        self.mode_badge.setFont(make_ui_font(13, QFont.Bold))
        self.mode_badge.setAlignment(Qt.AlignCenter)
        input_h.addWidget(self.mode_badge)

        self.editor = SnippetLineEdit(self.input_zone, auto_pair_braces=self.config.auto_pair_braces)
        self.editor.setFont(make_code_font(14, bold=False))
        self.editor.setPlaceholderText(self._tr("popup.placeholder"))
        self.editor.setFrame(False)
        input_h.addWidget(self.editor, 1)

        self.tabstop_lbl = QLabel("")
        self.tabstop_lbl.setObjectName("TabstopChip")
        self.tabstop_lbl.setFont(make_ui_font(10, QFont.Normal))
        self.tabstop_lbl.hide()
        input_h.addWidget(self.tabstop_lbl)

        self.btn_pin = QPushButton("☆")
        self.btn_pin.setObjectName("PinBtn")
        self.btn_pin.setProperty("pinned", "false")
        self.btn_pin.setFont(make_ui_font(12, QFont.Normal))
        self.btn_pin.setCursor(Qt.PointingHandCursor)
        self.btn_pin.setFocusPolicy(Qt.NoFocus)
        self.btn_pin.setFixedSize(22, 22)
        self.btn_pin.setToolTip(self._tr("popup.pin_tooltip"))
        self.btn_pin.clicked.connect(self.toggle_pin_current_formula)
        self.btn_pin.hide()
        input_h.addWidget(self.btn_pin)

        # --- Zone 2: Auto-Collapsing Live Formula Preview ---
        self.div_preview = QFrame(self)
        self.div_preview.setFixedHeight(1)
        self.div_preview.hide()

        self.preview_zone = QFrame(self)
        self.preview_zone.setObjectName("PreviewZone")
        prev_v = QVBoxLayout(self.preview_zone)
        prev_v.setContentsMargins(10, 7, 10, 7)
        prev_v.setSpacing(0)

        self.preview_lbl = QLabel("")
        self.preview_lbl.setObjectName("PreviewLabel")
        self.preview_lbl.setFont(make_ui_font(11))
        self.preview_lbl.setAlignment(Qt.AlignCenter)
        self.preview_lbl.setWordWrap(True)
        prev_v.addWidget(self.preview_lbl)
        self.preview_zone.hide()

        # --- Zone 3: Integrated Vertical Candidate List ---
        self.div_completion = QFrame(self)
        self.div_completion.setFixedHeight(1)
        self.div_completion.hide()

        self.completion_list = EmbeddedCompletionList(self, palette=self._pal)
        self.completion_list.item_chosen.connect(self._accept_completion)

        # --- Zone 4: Whisper-Thin Micro-Footer ---
        self.div_footer = QFrame(self)
        self.div_footer.setFixedHeight(1)

        self.footer_zone = QFrame(self)
        self.footer_zone.setObjectName("FooterZone")
        self.footer_zone.setProperty("atTop", "false")
        foot_h = QHBoxLayout(self.footer_zone)
        foot_h.setContentsMargins(8, 2, 9, 2)
        foot_h.setSpacing(2)

        self.btn_inline = QPushButton(self._tr("popup.btn_inline"))
        self.btn_inline.setObjectName("MicroBtnPrimary")
        self.btn_inline.setFont(make_ui_font(10, QFont.Normal))
        self.btn_inline.setCursor(Qt.PointingHandCursor)
        self.btn_inline.setFocusPolicy(Qt.NoFocus)
        self.btn_inline.setToolTip(self._tr("popup.btn_inline_tip"))
        self.btn_inline.clicked.connect(lambda: self._on_editor_submit("inline"))
        foot_h.addWidget(self.btn_inline)

        self.btn_display = QPushButton(self._tr("popup.btn_display"))
        self.btn_display.setObjectName("MicroBtn")
        self.btn_display.setFont(make_ui_font(10))
        self.btn_display.setCursor(Qt.PointingHandCursor)
        self.btn_display.setFocusPolicy(Qt.NoFocus)
        self.btn_display.setToolTip(self._tr("popup.btn_display_tip"))
        self.btn_display.clicked.connect(lambda: self._on_editor_submit("display"))
        foot_h.addWidget(self.btn_display)

        self.btn_numbered = QPushButton(self._tr("popup.btn_numbered"))
        self.btn_numbered.setObjectName("MicroBtn")
        self.btn_numbered.setFont(make_ui_font(10))
        self.btn_numbered.setCursor(Qt.PointingHandCursor)
        self.btn_numbered.setFocusPolicy(Qt.NoFocus)
        self.btn_numbered.setToolTip(self._tr("popup.btn_numbered_tip"))
        self.btn_numbered.clicked.connect(lambda: self._on_editor_submit("numbered"))
        foot_h.addWidget(self.btn_numbered)

        foot_h.addStretch(1)

        self.hint_lbl = QLabel(self._default_hint_text)
        self.hint_lbl.setObjectName("FooterHint")
        self.hint_lbl.setFont(make_ui_font(10))
        foot_h.addWidget(self.hint_lbl)

        # Default initial order: Below cursor (Input at TOP -> Preview -> Candidates -> Footer)
        self._populate_layout_in_order(above_caret=False)

        # Wire editor signals
        self.editor.textChanged.connect(self._on_text_changed)
        self.editor.backslash_query_changed.connect(self._on_backslash_query)
        self.editor.tabstop_status_changed.connect(self._on_tabstop_status)
        self.editor.submit_requested.connect(self._on_editor_submit)
        self.editor.cancel_requested.connect(self.cancel_and_close)
        self.editor.literal_backslash_requested.connect(self._on_literal_backslash)
        self.editor.literal_dollar_requested.connect(self._on_literal_dollar)

    def _populate_layout_in_order(self, above_caret: bool) -> None:
        """Arrange internal widgets so `input_zone` is ALWAYS adjacent to the Word cursor:
          - `above_caret=False` (card below cursor): Input (top) -> Preview -> Candidates -> Footer (bottom)
          - `above_caret=True`  (card above cursor): Footer (top) -> Candidates -> Preview -> Input (bottom)"""
        while self._root_layout.count():
            self._root_layout.takeAt(0)

        if not above_caret:
            ordered = [
                self.input_zone,
                self.div_preview,
                self.preview_zone,
                self.div_completion,
                self.completion_list,
                self.div_footer,
                self.footer_zone,
            ]
        else:
            ordered = [
                self.footer_zone,
                self.div_footer,
                self.completion_list,
                self.div_completion,
                self.preview_zone,
                self.div_preview,
                self.input_zone,
            ]

        for w in ordered:
            self._root_layout.addWidget(w)

        self._current_order_above = above_caret
        self.input_zone.setProperty("atBottom", "true" if above_caret else "false")
        self.footer_zone.setProperty("atTop", "true" if above_caret else "false")
        for zone in (self.input_zone, self.footer_zone):
            zone.style().unpolish(zone)
            zone.style().polish(zone)

    def _ensure_layout_orientation(self, above_caret: bool) -> None:
        if above_caret != self._current_order_above:
            self._populate_layout_in_order(above_caret)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor(self._pal.bg_card))

        bw = self._pal.popup_border_width
        half = bw / 2.0
        border_rect = QRectF(half, half, self.width() - bw, self.height() - bw)
        pen = QPen(QColor(self._pal.border), bw)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(border_rect, 8.0 - half, 8.0 - half)
        p.end()

    def apply_config(self, config: WordTeXConfig) -> None:
        self.config = config
        self._lang = normalize_language(getattr(config, "language", DEFAULT_LANGUAGE))
        self.catalog = build_catalog(
            config.custom_macros,
            config.macro_categories,
            expand_macros_in_snippet=(config.macro_expand_mode in ("on_tab", "auto")),
        )
        self._instant_auto_macros = self._compute_instant_auto_macros(config.custom_macros)
        self.editor.auto_pair_braces = config.auto_pair_braces

        pal = get_skin_palette(config.popup_skin)
        self._pal = pal
        self.completion_list.apply_palette(pal)
        self.editor.set_brace_highlight_color(pal.accent)
        self._retranslate_ui()

        self.setStyleSheet(
            f"""
            WordTeXPopup {{
                background-color: {pal.bg_card};
                font-family: {UI_FONT_CSS};
            }}
            QFrame#InputZone {{
                background-color: {pal.bg_card};
                border-top-left-radius: 5px;
                border-top-right-radius: 5px;
                border-bottom-left-radius: 0px;
                border-bottom-right-radius: 0px;
            }}
            QFrame#InputZone[atBottom="true"] {{
                border-top-left-radius: 0px;
                border-top-right-radius: 0px;
                border-bottom-left-radius: 5px;
                border-bottom-right-radius: 5px;
            }}
            QFrame#PreviewZone {{
                background-color: {pal.bg_card};
            }}
            QFrame#FooterZone {{
                background-color: {pal.bg_subtle};
                border-top-left-radius: 0px;
                border-top-right-radius: 0px;
                border-bottom-left-radius: 5px;
                border-bottom-right-radius: 5px;
            }}
            QFrame#FooterZone[atTop="true"] {{
                border-top-left-radius: 5px;
                border-top-right-radius: 5px;
                border-bottom-left-radius: 0px;
                border-bottom-right-radius: 0px;
            }}
            QLabel {{
                font-family: {UI_FONT_CSS};
            }}
            QLabel#ModeBadge {{
                color: {pal.accent};
                background: transparent;
                padding: 0px 2px;
            }}
            QLabel#ModeBadge[reedit="true"] {{
                background-color: {pal.accent};
                color: {pal.accent_fg};
                padding: 1px 5px;
                border-radius: 3px;
            }}
            QLabel#TabstopChip {{
                background-color: {pal.accent_soft};
                color: {pal.text_primary};
                border: 1px solid {pal.border_control};
                padding: 0px 5px;
                border-radius: 3px;
            }}
            QPushButton#PinBtn {{
                background: transparent;
                color: {pal.text_muted};
                border: none;
                border-radius: 4px;
                padding: 0px;
            }}
            QPushButton#PinBtn:hover {{
                background-color: {pal.bg_hover};
                color: {pal.text_primary};
            }}
            QPushButton#PinBtn[pinned="true"] {{
                color: {pal.accent};
            }}
            QLineEdit {{
                background: transparent;
                color: {pal.text_primary};
                font-family: {CODE_FONT_CSS};
                selection-background-color: {pal.bg_selected};
                selection-color: {pal.fg_selected};
            }}
            QLabel#PreviewLabel {{
                color: {pal.text_muted};
                background: transparent;
            }}
            QPushButton#MicroBtnPrimary {{
                background: transparent;
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
                border: none;
                border-radius: 3px;
                padding: 2px 5px;
            }}
            QPushButton#MicroBtnPrimary:hover {{
                background-color: {pal.bg_hover};
            }}
            QPushButton#MicroBtn {{
                background: transparent;
                color: {pal.text_muted};
                font-family: {UI_FONT_CSS};
                border: none;
                border-radius: 3px;
                padding: 2px 5px;
            }}
            QPushButton#MicroBtn:hover {{
                background-color: {pal.bg_hover};
                color: {pal.text_primary};
            }}
            QLabel#FooterHint {{
                color: {pal.text_muted};
                background: transparent;
            }}
            """
        )
        div_css = f"background-color: {pal.divider}; border: none;"
        self.div_preview.setStyleSheet(div_css)
        self.div_completion.setStyleSheet(div_css)
        self.div_footer.setStyleSheet(div_css)

        hwnd = int(self.winId())
        apply_toolwindow_exstyle(hwnd)
        apply_win11_window_frame(self, dark=pal.dark, small_corners=False, border_hex=pal.border)
        if not self.config.show_live_preview:
            self.preview_zone.hide()
            self.div_preview.hide()
        elif self.editor.text().strip():
            self._trigger_preview(self.editor.text())
        self.update()

    def _current_screen_dpr(self) -> float:
        scr = self.screen() or QGuiApplication.primaryScreen()
        return scr.devicePixelRatio() if scr else 1.5

    def _set_preview_visible(self, vis: bool) -> None:
        want = bool(vis and self.config.show_live_preview)
        if not want:
            self.preview_lbl.setMinimumHeight(0)
            self.preview_zone.setMinimumHeight(0)
        self.div_preview.setVisible(want)
        self.preview_zone.setVisible(want)

    def _set_completion_visible(self, items: list[CompletionItem]) -> None:
        if items:
            self.completion_list.set_items(items)
            self.div_completion.show()
        else:
            self.completion_list.clear_and_hide()
            self.div_completion.hide()

    def _compute_adaptive_card_width(self, max_screen_w: int = 1200) -> int:
        """Keep the popup compact (`396px`) for short expressions, and smoothly widen
        up to `580px` when editing long multi-term / matrix formulas or wide previews."""
        txt = self.editor.text()
        desired = self.CARD_WIDTH
        if len(txt) > 34:
            fm = QFontMetrics(self.editor.font())
            desired = max(desired, fm.horizontalAdvance(txt) + 92)
        pix = self.preview_lbl.pixmap()
        if pix is not None and not pix.isNull() and self.preview_zone.isVisible():
            log_pw = int(pix.width() / max(1.0, pix.devicePixelRatio())) + 32
            desired = max(desired, log_pw)
        cap = min(self.MAX_CARD_WIDTH, max(self.CARD_WIDTH, max_screen_w - 24))
        return max(self.CARD_WIDTH, min(cap, desired))

    def _sync_card_height_and_position(self, initial: bool = False) -> None:
        target_pt = self._summon_target_pt
        screen = (
            QGuiApplication.screenAt(target_pt)
            if target_pt is not None
            else None
        ) or QGuiApplication.primaryScreen()
        avail_w = screen.availableGeometry().width() if screen is not None else 1200
        raw_target_w = self.CARD_WIDTH if initial and len(self.editor.text()) <= 34 else self._compute_adaptive_card_width(avail_w)
        # Keep card width monotonically non-decreasing during a single formula session to prevent horizontal jitter
        if initial:
            self._session_max_w = raw_target_w
        else:
            self._session_max_w = max(self._session_max_w, raw_target_w)
        target_w = min(self.MAX_CARD_WIDTH, self._session_max_w)
        if self.width() != target_w:
            self.setFixedWidth(target_w)

        self._root_layout.activate()
        hint_h = self._root_layout.sizeHint().height()
        if hint_h <= 0:
            hint_h = self.sizeHint().height()
        new_h = hint_h
        if self.height() != new_h:
            self.setFixedHeight(new_h)

        if target_pt is None:
            return

        if screen is None:
            if initial:
                self.move(target_pt)
            return

        avail = screen.availableGeometry()
        effective_bottom = avail.bottom() - 6
        if self._max_bottom_override is not None:
            effective_bottom = min(effective_bottom, self._max_bottom_override)
        w = self.width()

        if initial:
            # Align left edge cleanly to the Word caret column, like a vertical input method
            x = min(max(avail.left() + 6, target_pt.x()), avail.right() - w - 6)
            # Reserve full expanded card height (Input + Preview + 6-row Candidates + Footer ~352px)
            # so typing below the cursor never triggers a jarring mid-formula vertical flip!
            needed_below = max(new_h, 352)
            space_below = effective_bottom - (target_pt.y() + 4)
            space_above = (self._caret_top_y - 4) - (avail.top() + 6)

            if space_below < needed_below and space_above > space_below:
                self._flipped_above_caret = True
                self._ensure_layout_orientation(above_caret=True)
                self._root_layout.activate()
                new_h = max(self._root_layout.sizeHint().height(), 1)
                if self.height() != new_h:
                    self.setFixedHeight(new_h)
                y = max(avail.top() + 6, self._caret_top_y - 4 - new_h)
            else:
                self._flipped_above_caret = False
                self._ensure_layout_orientation(above_caret=False)
                self._root_layout.activate()
                new_h = max(self._root_layout.sizeHint().height(), 1)
                if self.height() != new_h:
                    self.setFixedHeight(new_h)
                y = min(target_pt.y() + 4, effective_bottom - new_h)
            self.move(x, y)
            return

        if not self.isVisible() or self._user_dragged:
            return

        cur_x = min(max(avail.left() + 6, self.x()), avail.right() - w - 6)
        if self._flipped_above_caret:
            # Keep bottom edge (where InputZone sits!) rock-solid pinned 4px above caret_top_y
            cur_y = max(avail.top() + 6, self._caret_top_y - 4 - new_h)
        else:
            if target_pt.y() + 4 + new_h > effective_bottom:
                space_above = (self._caret_top_y - 4) - (avail.top() + 6)
                space_below = effective_bottom - (target_pt.y() + 4)
                if space_above >= min(new_h, 120) and space_above > space_below:
                    # Flip above cursor ONCE and latch so InputZone never oscillates up and down
                    self._flipped_above_caret = True
                    self._ensure_layout_orientation(above_caret=True)
                    self._root_layout.activate()
                    new_h = max(self._root_layout.sizeHint().height(), 1)
                    if self.height() != new_h:
                        self.setFixedHeight(new_h)
                    cur_y = max(avail.top() + 6, self._caret_top_y - 4 - new_h)
                else:
                    cur_y = max(avail.top() + 6, effective_bottom - new_h)
            else:
                cur_y = target_pt.y() + 4

        if cur_x != self.x() or cur_y != self.y():
            self.move(cur_x, cur_y)

    def summon(
        self,
        phys_x: int,
        phys_y: int,
        initial_text: str = "",
        opened_via_backslash: bool = False,
        edit_ctx: Optional[EditSessionContext] = None,
        phys_line_h: int = 28,
        opened_via_dollar: bool = False,
    ) -> None:
        self._edit_ctx = edit_ctx
        self._session_xref_items = None
        if edit_ctx is not None:
            badge_key = "popup.badge_reedit_numbered" if getattr(edit_ctx, "was_numbered", False) else "popup.badge_reedit"
            self.mode_badge.setText(self._tr(badge_key))
            self.mode_badge.setFont(make_ui_font(10, QFont.Normal))
            self.mode_badge.setProperty("reedit", "true")
            initial_text = edit_ctx.original_latex
            opened_via_backslash = False
            opened_via_dollar = False
        else:
            self.mode_badge.setText("∑")
            self.mode_badge.setFont(make_ui_font(13, QFont.Bold))
            self.mode_badge.setProperty("reedit", "false")
        self.mode_badge.style().unpolish(self.mode_badge)
        self.mode_badge.style().polish(self.mode_badge)
        self._sync_inline_button_for_mode()
        self._xref_empty_hint_active = False

        recoverable = self.available_unsaved_draft() if edit_ctx is None and initial_text in ("", "\\") else ""
        if recoverable:
            self._default_hint_key = "popup.hint_draft"
        elif opened_via_backslash:
            self._default_hint_key = "popup.hint_backslash"
        elif opened_via_dollar:
            self._default_hint_key = "popup.hint_dollar"
        else:
            self._default_hint_key = "popup.hint_default"
        self._default_hint_text = self._tr(self._default_hint_key)
        self.hint_lbl.setText(self._default_hint_text)

        if self.usage_store is not None:
            hist_items = list(self.usage_store.formula_history)
            if recoverable and recoverable not in hist_items:
                hist_items.insert(0, recoverable)
            self.editor.set_history(hist_items)

        self.preview_lbl.setPixmap(QPixmap())
        self.preview_lbl.setText("")
        self._set_preview_visible(False)
        self._set_completion_visible([])

        bottom_pt = self._physical_to_logical_point(phys_x, phys_y)
        # Derive the caret top from the same screen: near an edge it may lie on a different monitor
        caret_screen = QGuiApplication.screenAt(bottom_pt) or QGuiApplication.primaryScreen()
        caret_dpr = (caret_screen.devicePixelRatio() if caret_screen is not None else 1.0) or 1.0
        self._summon_target_pt = bottom_pt
        self._caret_top_y = bottom_pt.y() - int(round(max(16, phys_line_h) / caret_dpr))
        self._flipped_above_caret = False
        self._user_dragged = False
        self._session_max_w = self.CARD_WIDTH
        self._last_pin_state = None

        self.editor.reset_for_session(
            initial_text=initial_text,
            opened_via_backslash=opened_via_backslash,
            select_all=(edit_ctx is not None),
            opened_via_dollar=opened_via_dollar,
        )
        self._sync_card_height_and_position(initial=True)

        self._summon_guard_until = time.monotonic() + 0.28
        hwnd = int(self.winId())
        apply_toolwindow_exstyle(hwnd)
        self.show()
        apply_win11_window_frame(self, dark=self._pal.dark, small_corners=False, border_hex=self._pal.border)

        self._acquire_focus_and_english_ime()
        QTimer.singleShot(18, self._acquire_focus_and_english_ime)
        QTimer.singleShot(55, self._acquire_focus_and_english_ime)
        QTimer.singleShot(110, self._acquire_focus_and_english_ime)

        self._trigger_preview(self.editor.text())

    def _acquire_focus_and_english_ime(self) -> None:
        if not self.isVisible():
            return
        hwnd = int(self.winId())
        if not self.isActiveWindow() or not self.editor.hasFocus():
            force_foreground_focus(hwnd)
            self.raise_()
            self.activateWindow()
            self.editor.setFocus(Qt.ActiveWindowFocusReason)
        try:
            force_english_input_for_hwnd(hwnd)
        except Exception:
            pass

    def _enforce_english_mode(self) -> None:
        if self.isVisible():
            try:
                force_english_input_for_hwnd(int(self.winId()))
            except Exception:
                pass

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange:
            if self.isActiveWindow():
                if not self.editor.hasFocus():
                    self.editor.setFocus(Qt.ActiveWindowFocusReason)
                QTimer.singleShot(10, self._enforce_english_mode)
            elif self.isVisible():
                if time.monotonic() < self._summon_guard_until:
                    QTimer.singleShot(12, self._acquire_focus_and_english_ime)
                else:
                    QTimer.singleShot(80, self._check_focus_loss)

    def _check_focus_loss(self) -> None:
        if not self.isVisible():
            return
        if time.monotonic() < self._summon_guard_until:
            return
        if self._drag_offset is not None:
            return
        if self.isActiveWindow():
            return
        self._capture_unsaved_draft_before_dismiss()
        self._set_completion_visible([])
        self.editor.clear_tabstops()
        self._edit_ctx = None
        self.hide()

    @staticmethod
    def _map_physical_to_logical(
        phys_x: int,
        phys_y: int,
        screens: Sequence[Tuple[int, int, int, int, float]],
    ) -> Tuple[int, int]:
        """Map physical pixels to Qt logical coordinates for `(left, top, width, height, dpr)` screens.

        Qt5 reports a screen's top-left in physical pixels and only divides its size by the DPR.
        Points outside every screen snap to the nearest one."""
        best: Optional[Tuple[float, int, int]] = None
        for left, top, width, height, raw_dpr in screens:
            dpr = raw_dpr or 1.0
            right = left + width * dpr
            bottom = top + height * dpr
            dx = max(left - phys_x, 0, phys_x - right + 1)
            dy = max(top - phys_y, 0, phys_y - bottom + 1)
            dist = dx * dx + dy * dy
            if best is None or dist < best[0]:
                lx = left + int((phys_x - left) / dpr)
                ly = top + int((phys_y - top) / dpr)
                best = (
                    dist,
                    min(max(lx, left), left + width - 1),
                    min(max(ly, top), top + height - 1),
                )
                if dist == 0:
                    break
        return (best[1], best[2]) if best is not None else (phys_x, phys_y)

    @classmethod
    def _physical_to_logical_point(cls, phys_x: int, phys_y: int) -> QPoint:
        screens = [
            (g.left(), g.top(), g.width(), g.height(), scr.devicePixelRatio())
            for scr in QGuiApplication.screens()
            for g in (scr.geometry(),)
        ]
        return QPoint(*cls._map_physical_to_logical(phys_x, phys_y, screens))

    def moveEvent(self, event: QMoveEvent) -> None:
        super().moveEvent(event)
        if self.isVisible() and self.config.show_live_preview:
            cur_dpr = self._current_screen_dpr()
            if abs(cur_dpr - self._last_render_dpr) > 0.05:
                self._last_render_dpr = cur_dpr
                if self.editor.text().strip():
                    self._trigger_preview(self.editor.text())

    def available_unsaved_draft(self) -> str:
        stored = self.usage_store.last_unsaved_draft if self.usage_store is not None else ""
        return (stored or self._session_unsaved_draft).strip()

    def _capture_unsaved_draft_before_dismiss(self) -> None:
        raw = self.editor.text().strip()
        if not raw or raw == "\\" or len(raw) < 3:
            return
        if self._edit_ctx is not None and raw == (self._edit_ctx.original_latex or "").strip():
            return
        self._session_unsaved_draft = raw
        if self.usage_store is not None:
            self.usage_store.save_unsaved_draft(raw, persist=self._persist_usage)

    def restore_unsaved_draft(self) -> bool:
        """Restore the last unsaved formula draft (`Ctrl + Z` when editor is empty / untouched `\\`)."""
        draft = self.available_unsaved_draft()
        if not draft:
            return False
        self._set_completion_visible([])
        self.editor.reset_for_session(initial_text=draft, opened_via_backslash=False, select_all=False)
        self._default_hint_key = "popup.hint_draft_restored"
        self._default_hint_text = self._tr(self._default_hint_key)
        self.hint_lbl.setText(self._default_hint_text)
        self._sync_pin_button_state()
        self._sync_card_height_and_position()
        return True

    def _sync_pin_button_state(self) -> None:
        raw = self.editor.text().strip()
        if not raw or raw == "\\":
            if self.btn_pin.isVisible():
                self.btn_pin.hide()
            return
        pinned = self.usage_store.is_pinned(raw) if self.usage_store is not None else False
        if self._last_pin_state != pinned:
            self._last_pin_state = pinned
            self.btn_pin.setText("★" if pinned else "☆")
            self.btn_pin.setProperty("pinned", "true" if pinned else "false")
            self.btn_pin.style().unpolish(self.btn_pin)
            self.btn_pin.style().polish(self.btn_pin)
        if not self.btn_pin.isVisible():
            self.btn_pin.show()

    def toggle_pin_current_formula(self) -> Optional[bool]:
        """Pin or unpin the current formula in `usage_store.pinned_formulas` (`Ctrl + D` or `☆`/`★`)."""
        raw = self.editor.text().strip()
        if not raw or raw == "\\":
            return None
        now_pinned = self.usage_store.toggle_pin(raw, persist=False)
        saved = self.usage_store.save() if self._persist_usage else True
        self._sync_pin_button_state()
        msg = self._tr("popup.hint_pinned" if now_pinned else "popup.hint_unpinned")
        if saved is False:
            msg = self._tr("popup.hint_pin_save_failed")
        self.hint_lbl.setText(msg)
        self._hint_reset_token += 1
        tok = self._hint_reset_token
        QTimer.singleShot(
            1400,
            lambda t=tok: self.hint_lbl.setText(self._default_hint_text) if t == self._hint_reset_token else None,
        )
        return now_pinned

    def copy_current_latex_to_clipboard(self) -> bool:
        """Copy clean `$...$` or `$$...$$` standard LaTeX source (macros expanded) to clipboard."""
        from wordtex.omml_engine import OMMLEngine

        raw = self.editor.text().strip()
        if not raw or raw == "\\":
            return False
        expanded = OMMLEngine.expand_macros(raw, self.config.custom_macros)
        is_block = (
            (self._edit_ctx is not None and self._edit_ctx.was_display)
            or (r"\begin{" in expanded)
        )
        wrapped = f"$${expanded}$$" if is_block else f"${expanded}$"
        clip = QGuiApplication.clipboard()
        if clip is not None:
            clip.setText(wrapped)
        self.hint_lbl.setText(self._tr("popup.hint_copied"))
        self._hint_reset_token += 1
        tok = self._hint_reset_token
        QTimer.singleShot(
            1400,
            lambda t=tok: self.hint_lbl.setText(self._default_hint_text) if t == self._hint_reset_token else None,
        )
        return True

    @staticmethod
    def _compute_instant_auto_macros(custom_macros: dict[str, str]) -> frozenset[str]:
        """Return custom macros that have NO longer prefix collision in built-in commands,
        other custom macros, their own expansion, or dynamic matrix prefixes — safe to expand
        instantly on the final typed character (even inside matrix cells with zero Tab)."""
        builtin_triggers = {item.trigger for item in BUILTIN_ITEMS}
        all_triggers = set(builtin_triggers) | set(custom_macros.keys())
        special_prefixes = (r"\ref", r"\eqref", r"\fav", r"\draft")
        safe: set[str] = set()
        for cmd, exp in custom_macros.items():
            if not cmd or not cmd.startswith("\\") or cmd == "\\" or cmd in builtin_triggers:
                continue
            if not exp or exp == cmd or exp.startswith(cmd):
                continue
            if any(t != cmd and t.startswith(cmd) for t in all_triggers):
                continue
            if is_dynamic_completion_prefix(cmd[1:]) or any(p.startswith(cmd) for p in special_prefixes):
                continue
            safe.add(cmd)
        return frozenset(safe)

    @staticmethod
    def _macro_has_snippet_placeholder(expansion: str) -> bool:
        """Return True when `expansion` contains `$1`/`${1:...}` placeholders or an interior `$0` stop."""
        clean, stops = parse_snippet_template(expansion)
        return any(s.index != 0 or s.pos < len(clean) for s in stops)

    def _try_auto_expand_macro_before_boundary(self, ch: str) -> Optional[bool]:
        """When `macro_expand_mode == 'auto'`, expand an exact custom macro immediately before
        a non-letter boundary character (LuaSnip-style), preserving snippet tabstops.

        Returns `None` when nothing expanded, `True` when expanded and the boundary key should be
        consumed (Space triggering a snippet-placeholder macro so it never leaks into `$1`), or
        `False` when expanded and Qt should still insert the boundary character."""
        if self.config.macro_expand_mode != "auto":
            return None
        if not ch or ch not in " +-*/=()[]{},.;:^_&\\":
            return None
        if self.editor.hasSelectedText():
            return None
        token, start_idx, end_idx = self.editor.get_active_backslash_token()
        if not token or start_idx < 0:
            return None
        expansion = self.config.custom_macros.get(token)
        if not expansion or expansion == token:
            return None
        # The pending key separates this token from any letters to the right of the caret.
        if (start_idx, end_idx) in si_unit_command_spans(self.editor.text()[:end_idx]):
            return None
        has_inner_stop = self._macro_has_snippet_placeholder(expansion)
        if has_inner_stop and ch != " ":
            # Avoid leaking `{`, `(`, `+`, `=`, etc. into `$1` or silently dropping the operator
            return None
        if self.usage_store is not None:
            self.usage_store.record_completion(token, persist=False)
        if has_inner_stop:
            self._set_completion_visible([])
        self.editor.apply_completion_snippet(start_idx, end_idx, expansion)
        if has_inner_stop:
            self._sync_card_height_and_position()
            return True
        return False

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self.editor and event.type() == QEvent.KeyPress:
            ke: QKeyEvent = event  # type: ignore[assignment]
            key = ke.key()
            mods = ke.modifiers()

            if key == Qt.Key_Escape:
                self.cancel_and_close()
                return True

            # LuaSnip-style auto macro expansion on boundary characters (` `, `+`, `=`, `^`, `_`, `\`, etc.)
            self._allow_instant_macro_expand = False
            if not (mods & (Qt.ControlModifier | Qt.AltModifier)) and ke.text():
                boundary_res = self._try_auto_expand_macro_before_boundary(ke.text())
                if boundary_res is not None:
                    # True consumes Space for snippet-placeholder macros; False lets Qt insert the boundary char
                    return boundary_res
                ch_in = ke.text()
                if (
                    len(ch_in) == 1
                    and (ch_in.isalnum() or ch_in in "@:_")
                    and key not in (
                        Qt.Key_Backspace, Qt.Key_Delete, Qt.Key_Return, Qt.Key_Enter,
                        Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Escape,
                    )
                ):
                    self._allow_instant_macro_expand = True

            # Copy as LaTeX (`Ctrl + Shift + C`)
            if key == Qt.Key_C and (mods & Qt.ControlModifier) and (mods & Qt.ShiftModifier):
                self.copy_current_latex_to_clipboard()
                return True

            # Pin / Unpin favorite formula (`Ctrl + D`)
            if key == Qt.Key_D and (mods & Qt.ControlModifier) and not (mods & (Qt.ShiftModifier | Qt.AltModifier)):
                self.toggle_pin_current_formula()
                return True

            # Recover last unsaved draft (`Ctrl + Z` when fresh / empty / single `\`);
            # while there is something to undo or redo, `Ctrl + Z` is a plain undo
            if key == Qt.Key_Z and (mods & Qt.ControlModifier) and not (mods & (Qt.ShiftModifier | Qt.AltModifier)):
                if (
                    self.editor.text().strip() in ("", "\\")
                    and not self.editor.isUndoAvailable()
                    and not self.editor.isRedoAvailable()
                    and self.available_unsaved_draft()
                ):
                    if self.restore_unsaved_draft():
                        return True

            # Explicit formula history cycling (`Alt + Up` / `Alt + Down`)
            if (mods & Qt.AltModifier) and key in (Qt.Key_Up, Qt.Key_Down):
                self._set_completion_visible([])
                if self.editor.navigate_history(older=(key == Qt.Key_Up)):
                    self._sync_card_height_and_position()
                    return True

            if self.completion_list.isVisible():
                if key == Qt.Key_Down:
                    self.completion_list.move_selection(+1)
                    return True
                if key == Qt.Key_Up:
                    self.completion_list.move_selection(-1)
                    return True
                if key == Qt.Key_PageDown:
                    self.completion_list.move_selection(+5)
                    return True
                if key == Qt.Key_PageUp:
                    self.completion_list.move_selection(-5)
                    return True
                if key == Qt.Key_Backtab or (key == Qt.Key_Tab and (mods & Qt.ShiftModifier)):
                    self._set_completion_visible([])
                    self._sync_card_height_and_position()
                    return False
                if key == Qt.Key_Tab and not (mods & Qt.ShiftModifier):
                    chosen = self.completion_list.current_item()
                    if chosen is not None:
                        token, _, _ = self.editor.get_active_backslash_token()
                        # If the user already typed the full leaf command (e.g. `\alpha` inside `\int_{\alpha}^{}`),
                        # or an exact custom macro in `auto` mode (e.g. `\aa` -> `\alpha` inside `\bmat22`),
                        # accept/expand it and advance straight to the next `{}` placeholder on a single Tab!
                        is_exact_auto_macro = (
                            self.config.macro_expand_mode == "auto"
                            and not chosen.action_kind
                            and token == chosen.trigger
                            and token in self.config.custom_macros
                            and not re.search(r"\$(?:[1-9]|\{[1-9])", chosen.snippet)
                        )
                        if (
                            not chosen.action_kind
                            and token == chosen.trigger
                            and (chosen.snippet == chosen.trigger or is_exact_auto_macro)
                            and self.editor.can_tab_navigate()
                        ):
                            if is_exact_auto_macro and chosen.snippet != token:
                                self._accept_completion(chosen)
                            else:
                                self._set_completion_visible([])
                                self._sync_card_height_and_position()
                            self.editor.jump_tabstop(forward=True)
                            return True
                        self._accept_completion(chosen)
                        return True
                if key in (Qt.Key_Return, Qt.Key_Enter) and not (mods & (Qt.ControlModifier | Qt.ShiftModifier)):
                    chosen = self.completion_list.current_item()
                    if chosen is not None:
                        token, _, _ = self.editor.get_active_backslash_token()
                        if not chosen.action_kind and token == chosen.trigger and (
                            chosen.snippet == chosen.trigger
                            or chosen.trigger in self._BARE_VALID_OPERATORS
                        ):
                            self._set_completion_visible([])
                            self._sync_card_height_and_position()
                            return False
                        self._accept_completion(chosen)
                        return True
            else:
                # When completion list is hidden, Up/Down cycles recent formula history seamlessly
                if not (mods & (Qt.ControlModifier | Qt.ShiftModifier)) and key in (Qt.Key_Up, Qt.Key_Down):
                    if self.editor.navigate_history(older=(key == Qt.Key_Up)):
                        self._sync_card_height_and_position()
                        return True

        return super().eventFilter(obj, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key_Escape:
            self.cancel_and_close()
            event.accept()
            return
        super().keyPressEvent(event)

    def _is_standalone_xref_context(self, start_idx: int, end_idx: int) -> bool:
        if self._edit_ctx is not None:
            return False
        full_txt = self.editor.text()
        if start_idx < 0:
            return not full_txt.strip() or full_txt.strip() == "\\"
        return not full_txt[:start_idx].strip() and not full_txt[end_idx:].strip()

    def _decorate_xref_item(self, item: CompletionItem, is_live: bool) -> CompletionItem:
        if self._lang == "en_US":
            prefix = "Live REF" if is_live else "Static text"
        else:
            prefix = "动态域" if is_live else "静态文本"
        return CompletionItem(
            trigger=item.trigger,
            snippet=item.snippet,
            symbol=item.symbol,
            detail=f"{prefix} · {item.detail}",
            category=item.category,
            priority=item.priority,
            action_kind=item.action_kind,
            action_payload=item.action_payload,
        )

    def _build_xref_candidates(self, token: str) -> List[CompletionItem]:
        """Once `\\ref` or `\\eqref` is fully typed, list the numbered equations of the active document;
        a number after it (`\\ref3`, `\\eqref(1-2)`) narrows the list, exact matches first.
        The document scan runs on the UI thread, so its result is kept for the popup session."""
        m_ref = re.match(r"\\(?:eq)?ref(?![A-Za-z])", token, re.IGNORECASE)
        if self._xref_provider_cb is None or m_ref is None:
            return []
        if self._session_xref_items is None:
            self._session_xref_items = []  # also while scanning: Word calls may deliver more keystrokes
            self._session_xref_items = self._scan_xref_items()
        _tok, tok_start, tok_end = self.editor.get_active_backslash_token()
        is_live = self._is_standalone_xref_context(tok_start, tok_end)
        items = [self._decorate_xref_item(it, is_live) for it in self._session_xref_items]
        number = token[m_ref.end() :].lower()
        wanted = number.strip("()[]")
        if not wanted:
            return items
        labels = [it.trigger.split(" ", 1)[1].strip("()[]").lower() for it in items]
        exact = [it for it, label in zip(items, labels) if label == wanted]
        if number.endswith((")", "]")):
            return exact
        return exact + [
            it for it, label in zip(items, labels) if label != wanted and label.startswith(wanted)
        ]

    def _scan_xref_items(self) -> List[CompletionItem]:
        try:
            entries = self._xref_provider_cb()
        except Exception:
            _log.warning("Could not list numbered equations", exc_info=True)
            return []
        items: List[CompletionItem] = []
        for idx, (num_label, xref_id, latex_summary) in enumerate(entries):
            short_tex = (latex_summary or "").strip()
            if len(short_tex) > 36:
                short_tex = short_tex[:35] + "…"
            items.append(
                CompletionItem(
                    trigger=f"\\ref {num_label}",
                    snippet=f"\\text{{{num_label}}}",
                    symbol=self._tr("popup.xref_symbol"),
                    detail=short_tex or self._tr("popup.xref_detail_fallback", label=num_label),
                    category=self._tr("popup.xref_category"),
                    priority=120 - idx,
                    action_kind="xref",
                    action_payload=xref_id,
                )
            )
        return items

    def _build_special_candidates(self, token: str) -> List[CompletionItem]:
        """Build context-aware items for `\\fav` (pinned formulas), `\\draft` (unsaved draft),
        and `\\ref` / `\\eqref` (live Word cross-references)."""
        t_low = token.lower()
        items: List[CompletionItem] = []

        # 1. `\fav`: Pinned favorite formulas; `\favN` means exactly number N
        if len(t_low) >= 3 and ("\\fav".startswith(t_low) or t_low.startswith("\\fav")):
            wanted = t_low[len("\\fav") :]
            for idx, fav_tex in enumerate(self.usage_store.pinned_formulas):
                if wanted and wanted != str(idx + 1):
                    continue
                short = fav_tex if len(fav_tex) <= 40 else (fav_tex[:39] + "…")
                items.append(
                    CompletionItem(
                        trigger=f"\\fav{idx + 1}",
                        snippet=fav_tex,
                        symbol="★",
                        detail=self._tr("popup.fav_detail", short=short),
                        category=self._tr("popup.fav_category"),
                        priority=130 - idx,
                        action_kind="fav",
                    )
                )

        # 2. `\draft`: Recover last unsaved draft
        draft = self.available_unsaved_draft()
        if draft and len(t_low) >= 3 and ("\\draft".startswith(t_low) or t_low.startswith("\\draft")):
            short_d = draft if len(draft) <= 40 else (draft[:39] + "…")
            items.append(
                CompletionItem(
                    trigger="\\draft",
                    snippet=draft,
                    symbol="↺",
                    detail=self._tr("popup.draft_detail", short=short_d),
                    category=self._tr("popup.draft_category"),
                    priority=135,
                    action_kind="draft",
                )
            )

        # 3. `\ref` / `\eqref`: Numbered equations in active Word document
        items.extend(self._build_xref_candidates(token))
        return items

    def _on_backslash_query(self, token: str, start_idx: int) -> None:
        allow_instant = self._allow_instant_macro_expand
        self._allow_instant_macro_expand = False
        self._active_token_start = start_idx
        if not token or start_idx < 0 or (
            token in self.config.custom_macros
            and (start_idx, start_idx + len(token)) in si_unit_command_spans(self.editor.text())
        ):
            self._set_completion_visible([])
            self._sync_card_height_and_position()
            return

        # Instant prefix-free macro expansion (`\aa` -> `\alpha`, `\sr` -> `^{2}`, `\:i` -> `\mathbf{i}`),
        # working seamlessly inside matrices, fractions, integrals, and superscripts with zero Tab needed!
        if (
            allow_instant
            and not self._in_instant_expand
            and self.config.macro_expand_mode == "auto"
            and token in self._instant_auto_macros
        ):
            expansion = self.config.custom_macros.get(token)
            if expansion and expansion != token:
                self._in_instant_expand = True
                try:
                    if self.usage_store is not None:
                        self.usage_store.record_completion(token, persist=False)
                    self._set_completion_visible([])
                    self.editor.apply_completion_snippet(start_idx, start_idx + len(token), expansion)
                    self._sync_card_height_and_position()
                    return
                finally:
                    self._in_instant_expand = False

        special_items = self._build_special_candidates(token)
        is_empty_xref = (
            self._xref_provider_cb is not None
            and re.match(r"\\(?:eq)?ref(?![A-Za-z])", token, re.IGNORECASE) is not None
            and not self._session_xref_items
        )
        if is_empty_xref:
            self._xref_empty_hint_active = True
            self.hint_lbl.setText(self._xref_empty_hint_text())
        elif self._xref_empty_hint_active:
            self._xref_empty_hint_active = False
            self.hint_lbl.setText(self._default_hint_text)
        usage_map = self.usage_store.command_usage if self.usage_store is not None else None
        matches = search_completions(token, self.catalog, limit=12, usage_counts=usage_map)
        # Only catalog matches are capped: every numbered equation and favorite must stay reachable
        combined = special_items + matches[: max(0, 12 - len(special_items))]
        self._set_completion_visible(combined)
        self._sync_card_height_and_position()

    def _accept_completion(self, item: CompletionItem) -> None:
        self._set_completion_visible([])
        _token, start_idx, end_idx = self.editor.get_active_backslash_token()
        if start_idx < 0:
            start_idx = self.editor.cursor_index()
            end_idx = start_idx

        if item.action_kind == "xref" and item.action_payload:
            full_txt = self.editor.text()
            outside_before = full_txt[:start_idx].strip()
            outside_after = full_txt[end_idx:].strip()
            if not outside_before and not outside_after and self._edit_ctx is None:
                # Standalone `\ref` invocation in Word prose -> insert live linked Word REF field!
                xref_id = item.action_payload
                self.editor.clear_tabstops()
                self.hide()
                QTimer.singleShot(30, lambda x=xref_id: self.xref_selected.emit(x))
                return

        if self.usage_store is not None and not item.action_kind:
            self.usage_store.record_completion(item.trigger, persist=False)

        self._insert_completion(item, start_idx, end_idx)
        self._sync_card_height_and_position()
        if self.isVisible():
            self.editor.setFocus(Qt.OtherFocusReason)

    def _insert_completion(self, item: CompletionItem, start_idx: int, end_idx: int) -> None:
        if item.action_kind in ("fav", "draft"):
            self.editor.insert_literal_text(start_idx, end_idx, item.snippet)
        else:
            snippet = self._contextual_snippet(item, start_idx, end_idx)
            self.editor.apply_completion_snippet(start_idx, end_idx, snippet)

    def _contextual_snippet(self, item: CompletionItem, start: int, end: int) -> str:
        """Keep standalone templates, but don't repeat an operator or delimiter the user already typed."""
        trigger = item.trigger
        if trigger not in (r"\limits", r"\nolimits", r"\middle", r"\bigr", r"\Bigr"):
            return item.snippet
        text = self.editor.text()
        before = text[:start].rstrip()
        if trigger in (r"\limits", r"\nolimits"):
            op = re.search(r"\\[A-Za-z]+$", before)
            if op and (op.group() in self._BARE_VALID_OPERATORS or op.group() in (r"\oiint", r"\oiiint")):
                return item.snippet.removeprefix(r"\sum")
            return item.snippet

        # Match the unclosed pair even when a nested pair has already been completed.
        opening, closing = (r"\left", r"\right") if trigger == r"\middle" else (trigger[:-1] + "l", trigger)
        pairs = []
        for command in re.finditer(r"\\(?:[A-Za-z]+|.)", before):
            if command.group() == opening:
                pairs.append(command.end())
            elif command.group() == closing and pairs:
                pairs.pop()
        if not pairs:
            return item.snippet
        delimiter = before[pairs[-1]:].lstrip()[:1]
        close = "|" if trigger == r"\middle" else {"(": ")", "[": "]", "|": "|"}.get(delimiter, "")
        return trigger if text.startswith(close, end) else trigger + close

    def _on_text_changed(self, _text: str) -> None:
        # Read the editor: after an instant macro expansion Qt still reports the pre-expansion text
        self._sync_pin_button_state()
        self._trigger_preview(self.editor.text())

    def _trigger_preview(self, text: str) -> None:
        if not self.config.show_live_preview:
            self._set_preview_visible(False)
            self._sync_card_height_and_position()
            return
        stripped = text.strip()
        if not stripped or stripped == "\\":
            self.preview_lbl.setPixmap(QPixmap())
            self.preview_lbl.setText("")
            self._set_preview_visible(False)
            self._sync_card_height_and_position()
            return
        cur_dpr = self._current_screen_dpr()
        self._last_render_dpr = cur_dpr
        ctx = self._edit_ctx
        display_style = (
            bool(self.config.display_math_style)
            or (
                ctx is not None
                and (bool(getattr(ctx, "was_display", False)) or bool(getattr(ctx, "was_numbered", False)))
            )
            or (r"\begin{" in text)
        )
        self._preview_ctrl.schedule(
            text,
            self._pal.preview_ink,
            self.config.custom_macros,
            dpr=cur_dpr,
            preferred_font=self.config.math_font,
            display_style=display_style,
        )

    def _on_preview_ready(self, pixmap: Optional[QPixmap], err: Optional[str]) -> None:
        stripped = self.editor.text().strip()
        if not stripped or stripped == "\\":
            self.preview_lbl.setPixmap(QPixmap())
            self.preview_lbl.setText("")
            self._set_preview_visible(False)
        elif pixmap is not None and not pixmap.isNull():
            self.preview_lbl.setText("")
            self.preview_lbl.setPixmap(pixmap)
            logical_h = int(pixmap.height() / max(1.0, pixmap.devicePixelRatio())) + 2
            self.preview_lbl.setMinimumHeight(logical_h)
            self.preview_zone.setMinimumHeight(max(42, logical_h + 14))
            self._set_preview_visible(True)
        elif err:
            cur_pix = self.preview_lbl.pixmap()
            if self.completion_list.isVisible():
                if cur_pix is None or cur_pix.isNull():
                    self._set_preview_visible(False)
            else:
                self.preview_lbl.setPixmap(QPixmap())
                msg_txt = localize_preview_error(err, self._lang)
                self.preview_lbl.setText(msg_txt)
                avail_w = max(120, self.width() - 28)
                fm = QFontMetrics(self.preview_lbl.font())
                wrapped_h = fm.boundingRect(0, 0, avail_w, 400, Qt.AlignCenter | Qt.TextWordWrap, msg_txt).height()
                lbl_h = max(20, wrapped_h + 2)
                self.preview_lbl.setMinimumHeight(lbl_h)
                self.preview_zone.setMinimumHeight(max(34, lbl_h + 14))
                self._set_preview_visible(True)
        else:
            self._set_preview_visible(False)

        self._sync_card_height_and_position()

    def _on_tabstop_status(self, status: str) -> None:
        if status:
            short = status.replace("Tab 下一空位 ", "").replace("(", "").replace(")", "") + " ⇥"
            self.tabstop_lbl.setText(short)
            self.tabstop_lbl.show()
        else:
            self.tabstop_lbl.setText("")
            self.tabstop_lbl.hide()

    # Valid standalone LaTeX operators that accept direct Enter submission even though
    # their completion snippet includes optional `$1`/`$2` limit placeholders.
    # Every other snippet with `$1` holes expands into the editor on Enter so raw/partial
    # triggers (like `\dint`, `\pder`, `\bra`, `\xrightarrow`) never crash or leak.
    _BARE_VALID_OPERATORS = frozenset({
        r"\sum", r"\prod", r"\coprod",
        r"\int", r"\oint", r"\iint", r"\iiint", r"\iiiint",
        r"\bigcap", r"\bigcup", r"\bigsqcup", r"\bigvee", r"\bigwedge",
        r"\bigodot", r"\bigotimes", r"\bigoplus", r"\biguplus",
        r"\lim", r"\liminf", r"\limsup", r"\max", r"\min", r"\sup", r"\inf",
    })

    def _on_editor_submit(self, mode: str) -> None:
        if self.completion_list.isVisible():
            chosen = self.completion_list.current_item()
            if chosen is not None:
                if chosen.action_kind == "xref":
                    self._accept_completion(chosen)
                    return
                token, start_idx, end_idx = self.editor.get_active_backslash_token()
                if token and start_idx >= 0:
                    has_holes = chosen.action_kind not in ("fav", "draft") and bool(
                        re.search(r"\$(?:[1-9]|\{[1-9])", chosen.snippet)
                    )
                    if not has_holes:
                        # Zero-hole command or shorthand (e.g. `\sumi` -> `\sum_{i=1}^{n}`, `\limn`, `\alpha`):
                        # auto-expand into editor and submit immediately in one keystroke!
                        if chosen.snippet != token:
                            if self.usage_store is not None and not chosen.action_kind:
                                self.usage_store.record_completion(chosen.trigger, persist=False)
                            self._insert_completion(chosen, start_idx, end_idx)
                    elif (
                        token != chosen.trigger
                        or chosen.trigger not in self._BARE_VALID_OPERATORS
                        or re.fullmatch(r"\\(?:[bpvVB]?mat|cases|align)\d*", chosen.trigger)
                    ):
                        # Unfinished prefix or template/snippet requiring `{}` arguments: expand into editor first!
                        self._accept_completion(chosen)
                        return

        self._set_completion_visible([])
        latex = self.editor.text().strip()
        if not latex or latex == "\\":
            self.cancel_and_close()
            return
        self._session_unsaved_draft = ""
        if self.usage_store is not None:
            self.usage_store.clear_unsaved_draft(persist=False)
            self.usage_store.record_formula(latex, persist=self._persist_usage)
        ctx = self._edit_ctx
        if mode == "inline" and ctx is not None:
            if getattr(ctx, "was_numbered", False):
                mode = "numbered"
            elif ctx.was_display:
                mode = "display"
        self._edit_ctx = None
        self.hide()
        QTimer.singleShot(
            35,
            lambda l=latex, m=mode, c=ctx: self.formula_submitted.emit(l, m, c),
        )

    def _on_literal_backslash(self) -> None:
        self._dismiss_for_literal()
        self.literal_backslash_triggered.emit()

    def _on_literal_dollar(self) -> None:
        self._dismiss_for_literal()
        self.literal_dollar_triggered.emit()

    def _dismiss_for_literal(self) -> None:
        self._set_completion_visible([])
        self._edit_ctx = None
        self.hide()

    def cancel_and_close(self) -> None:
        self._capture_unsaved_draft_before_dismiss()
        self._set_completion_visible([])
        self.editor.clear_tabstops()
        self._edit_ctx = None
        self.hide()
        self.popup_cancelled.emit()

    def showEvent(self, event) -> None:
        self.is_open = True
        super().showEvent(event)
        apply_toolwindow_exstyle(int(self.winId()))

    def hideEvent(self, event) -> None:
        if not event.spontaneous():
            self.is_open = False
        self._set_completion_visible([])
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            pos = event.pos()
            if self.input_zone.geometry().contains(pos) or self.footer_zone.geometry().contains(pos):
                self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self._user_dragged = True
            self.move(event.globalPos() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def shutdown(self) -> None:
        self._preview_ctrl.shutdown()


