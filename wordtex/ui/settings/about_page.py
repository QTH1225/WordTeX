"""Settings page 5: version and update card, project links, licenses, and sponsoring."""

from __future__ import annotations

import sys

from PyQt5.QtCore import QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices, QFont, QPixmap
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wordtex import __version__
from wordtex.config import WordTeXConfig
from wordtex.i18n import runtime_edition_label
from wordtex.ui.icons import FluentToggleSwitch, create_wordtex_icon
from wordtex.ui.settings.widgets import _make_card, _make_divider, _make_setting_row
from wordtex.ui.win11_dwm import (
    CODE_FONT_CSS,
    UI_FONT_CSS,
    ThemePalette,
    apply_win11_window_frame,
    make_code_font,
    make_ui_font,
)
from wordtex.updater import (
    COPYRIGHT_NOTICE,
    GITHUB_ISSUES_URL,
    GITHUB_REPO,
    GITHUB_REPO_URL,
    LICENSE_SPDX,
    detect_runtime_edition,
    read_license_document,
)


class LicenseViewerDialog(QDialog):
    """Clean themed modal viewer displaying verbatim GPL-3.0 or font license text."""

    def __init__(
        self,
        title: str,
        license_text: str,
        pal: ThemePalette,
        dark: bool,
        parent: QWidget | None = None,
        close_text: str = "关闭",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(create_wordtex_icon(paused=False))
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.resize(660, 520)
        self.setMinimumSize(480, 360)

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(12)

        hdr = QLabel(title)
        hdr.setFont(make_ui_font(15, QFont.DemiBold))
        v.addWidget(hdr)

        text_box = QPlainTextEdit()
        text_box.setReadOnly(True)
        text_box.setFont(make_code_font(12, bold=False))
        text_box.setPlainText(license_text)
        v.addWidget(text_box, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_close = QPushButton(close_text)
        btn_close.setFont(make_ui_font(12, QFont.Normal))
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setMinimumSize(84, 32)
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        v.addLayout(btn_row)

        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {pal.bg_window};
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
            }}
            QLabel {{
                color: {pal.text_primary};
                background: transparent;
            }}
            QPlainTextEdit {{
                background-color: {pal.bg_card};
                color: {pal.text_primary};
                border: 1px solid {pal.border};
                border-radius: 6px;
                padding: 10px;
                font-family: {CODE_FONT_CSS};
            }}
            QPushButton {{
                background-color: {pal.accent};
                color: {pal.accent_fg};
                border: 1px solid {pal.accent};
                border-radius: 5px;
                padding: 5px 14px;
            }}
            QPushButton:hover {{
                background-color: {pal.accent_hover};
                border-color: {pal.accent_hover};
            }}
            """
        )
        apply_win11_window_frame(self, dark=dark, caption_hex=pal.bg_window)


class AboutPageMixin:
    def _build_page_about(self) -> QWidget:
        # Card 1: Version & In-App One-Click Upgrade
        card_ver = _make_card()
        cv_v = QVBoxLayout(card_ver)
        cv_v.setContentsMargins(0, 0, 0, 0)
        cv_v.setSpacing(0)

        hero_wrap = QWidget()
        hero_h = QHBoxLayout(hero_wrap)
        hero_h.setContentsMargins(16, 15, 16, 15)
        hero_h.setSpacing(14)

        self.about_logo_lbl = QLabel()
        self.about_logo_lbl.setFixedSize(46, 46)
        self.about_logo_lbl.setPixmap(create_wordtex_icon(paused=False).pixmap(QSize(46, 46)))
        self.about_logo_lbl.setAlignment(Qt.AlignCenter)
        hero_h.addWidget(self.about_logo_lbl, 0, Qt.AlignVCenter)

        hero_txt = QVBoxLayout()
        hero_txt.setSpacing(4)
        title_line = QHBoxLayout()
        title_line.setSpacing(8)

        about_name = QLabel("WordTeX")
        about_name.setProperty("role", "pageTitle")
        about_name.setFont(make_ui_font(17, QFont.DemiBold))
        title_line.addWidget(about_name)

        self.about_ver_badge = QLabel(f"v{__version__}")
        self.about_ver_badge.setProperty("versionPill", "true")
        self.about_ver_badge.setFont(make_ui_font(11, QFont.Normal))
        title_line.addWidget(self.about_ver_badge)
        title_line.addStretch(1)
        hero_txt.addLayout(title_line)

        self._about_hero_sub = QLabel(self._tr("about.hero_sub"))
        self._about_hero_sub.setProperty("role", "rowSub")
        self._about_hero_sub.setFont(make_ui_font(12, QFont.Normal))
        self._about_hero_sub.setWordWrap(True)
        hero_txt.addWidget(self._about_hero_sub)
        hero_h.addLayout(hero_txt, 1)

        self.btn_update_action = QPushButton(self._tr("about.btn_check"))
        self.btn_update_action.setProperty("primaryBtn", "true")
        self.btn_update_action.setFont(make_ui_font(12, QFont.Normal))
        self.btn_update_action.setCursor(Qt.PointingHandCursor)
        self.btn_update_action.setMinimumSize(116, 34)
        self.btn_update_action.clicked.connect(self._on_update_action_clicked)
        hero_h.addWidget(self.btn_update_action, 0, Qt.AlignVCenter)
        cv_v.addWidget(hero_wrap)

        cv_v.addWidget(_make_divider())

        upd_wrap = QWidget()
        uv = QVBoxLayout(upd_wrap)
        uv.setContentsMargins(16, 11, 16, 12)
        uv.setSpacing(8)

        upd_top = QHBoxLayout()
        upd_top.setSpacing(10)
        self.lbl_update_status = QLabel(self._tr("about.status_idle"))
        self.lbl_update_status.setProperty("role", "rowSub")
        self.lbl_update_status.setFont(make_ui_font(12, QFont.Normal))
        self.lbl_update_status.setWordWrap(True)
        upd_top.addWidget(self.lbl_update_status, 1)

        self.btn_open_releases = QPushButton(self._tr("about.btn_releases"))
        self.btn_open_releases.setProperty("secondaryBtn", "true")
        self.btn_open_releases.setFont(make_ui_font(11, QFont.Normal))
        self.btn_open_releases.setCursor(Qt.PointingHandCursor)
        self.btn_open_releases.setFixedHeight(28)
        self.btn_open_releases.clicked.connect(self._on_open_releases_page)
        upd_top.addWidget(self.btn_open_releases, 0, Qt.AlignVCenter)
        uv.addLayout(upd_top)

        self.update_progress = QProgressBar()
        self.update_progress.setObjectName("UpdateProgress")
        self.update_progress.setTextVisible(False)
        self.update_progress.setFixedHeight(6)
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.hide()
        uv.addWidget(self.update_progress)

        self.update_notes_box = QPlainTextEdit()
        self.update_notes_box.setObjectName("UpdateNotes")
        self.update_notes_box.setReadOnly(True)
        self.update_notes_box.setFont(make_ui_font(11, QFont.Normal))
        self.update_notes_box.setMaximumHeight(112)
        self.update_notes_box.hide()
        uv.addWidget(self.update_notes_box)

        cv_v.addWidget(upd_wrap)
        cv_v.addWidget(_make_divider())

        self.sw_auto_update = FluentToggleSwitch(checked=True)
        self._row_auto_update = _make_setting_row(
            self._tr("about.auto_update_title"),
            self._tr("about.auto_update_subtitle"),
            self.sw_auto_update,
        )
        cv_v.addWidget(self._row_auto_update)

        # Card 2: Project Information
        card_proj = _make_card()
        cp_v = QVBoxLayout(card_proj)
        cp_v.setContentsMargins(0, 0, 0, 0)
        cp_v.setSpacing(0)

        self._edition_raw_zh = detect_runtime_edition()
        app_root_path = WordTeXConfig.app_root()

        self._btn_open_app = QPushButton(self._tr("about.btn_open_dir"))
        self._btn_open_app.setProperty("secondaryBtn", "true")
        self._btn_open_app.setFont(make_ui_font(12, QFont.Normal))
        self._btn_open_app.setCursor(Qt.PointingHandCursor)
        self._btn_open_app.setMinimumSize(92, 30)
        self._btn_open_app.clicked.connect(
            lambda: self._open_directory_safely(app_root_path, self._tr("diag.dir_label_app"))
        )
        self._row_edition = _make_setting_row(
            self._tr("about.edition_row_title", edition=runtime_edition_label(self._edition_raw_zh, self._lang)),
            str(app_root_path),
            self._btn_open_app,
        )
        cp_v.addWidget(self._row_edition)
        cp_v.addWidget(_make_divider())

        self._btn_repo = QPushButton(self._tr("about.btn_visit_repo"))
        self._btn_repo.setProperty("secondaryBtn", "true")
        self._btn_repo.setFont(make_ui_font(12, QFont.Normal))
        self._btn_repo.setCursor(Qt.PointingHandCursor)
        self._btn_repo.setMinimumSize(92, 30)
        self._btn_repo.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        self._row_repo = _make_setting_row(
            self._tr("about.repo_title"),
            f"{GITHUB_REPO} · {COPYRIGHT_NOTICE}",
            self._btn_repo,
        )
        cp_v.addWidget(self._row_repo)
        cp_v.addWidget(_make_divider())

        self._btn_issues = QPushButton(self._tr("about.btn_issues"))
        self._btn_issues.setProperty("secondaryBtn", "true")
        self._btn_issues.setFont(make_ui_font(12, QFont.Normal))
        self._btn_issues.setCursor(Qt.PointingHandCursor)
        self._btn_issues.setMinimumSize(92, 30)
        self._btn_issues.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_ISSUES_URL)))
        self._row_issues = _make_setting_row(
            self._tr("about.issues_title"),
            self._tr("about.issues_subtitle"),
            self._btn_issues,
        )
        cp_v.addWidget(self._row_issues)

        # Card 3: License & Third-Party Open-Source Notices
        card_lic = _make_card()
        cl_v = QVBoxLayout(card_lic)
        cl_v.setContentsMargins(0, 0, 0, 0)
        cl_v.setSpacing(0)

        self._btn_view_gpl = QPushButton(self._tr("about.btn_view_gpl"))
        self._btn_view_gpl.setProperty("secondaryBtn", "true")
        self._btn_view_gpl.setFont(make_ui_font(12, QFont.Normal))
        self._btn_view_gpl.setCursor(Qt.PointingHandCursor)
        self._btn_view_gpl.setMinimumSize(92, 30)
        self._btn_view_gpl.clicked.connect(
            lambda: self._open_license_viewer(
                self._tr("about.gpl_dialog_title", spdx=LICENSE_SPDX),
                read_license_document("LICENSE"),
            )
        )
        self._row_gpl = _make_setting_row(
            self._tr("about.gpl_title", spdx=LICENSE_SPDX),
            self._tr("about.gpl_subtitle"),
            self._btn_view_gpl,
        )
        cl_v.addWidget(self._row_gpl)
        cl_v.addWidget(_make_divider())

        self._btn_view_font_lic = QPushButton(self._tr("about.btn_view_font_lic"))
        self._btn_view_font_lic.setProperty("secondaryBtn", "true")
        self._btn_view_font_lic.setFont(make_ui_font(12, QFont.Normal))
        self._btn_view_font_lic.setCursor(Qt.PointingHandCursor)
        self._btn_view_font_lic.setMinimumSize(92, 30)
        self._btn_view_font_lic.clicked.connect(
            lambda: self._open_license_viewer(
                self._tr("about.font_lic_dialog_title"),
                read_license_document("FONT-LICENSE.txt"),
            )
        )
        desktop_lib = "python-xlib (LGPL)" if sys.platform == "linux" else "pywin32 (PSF)"
        self._row_font_lic = _make_setting_row(
            self._tr("about.font_lic_title"),
            f"PyQt5 (GPL-3.0) · {desktop_lib} · lxml (BSD-3) · latex2mathml (MIT) · Latin Modern Math (GFL / LPPL 1.3c+)",
            self._btn_view_font_lic,
        )
        cl_v.addWidget(self._row_font_lic)

        # Card 4: Sponsor & Support
        card_sponsor = _make_card()
        sp_h = QHBoxLayout(card_sponsor)
        sp_h.setContentsMargins(16, 15, 16, 15)
        sp_h.setSpacing(18)

        sp_left = QVBoxLayout()
        sp_left.setSpacing(6)
        self._sp_title = QLabel(self._tr("about.sponsor_title"))
        self._sp_title.setProperty("role", "rowTitle")
        self._sp_title.setFont(make_ui_font(13, QFont.DemiBold))
        sp_left.addWidget(self._sp_title)

        self._sp_desc = QLabel(self._tr("about.sponsor_desc"))
        self._sp_desc.setProperty("role", "rowSub")
        self._sp_desc.setFont(make_ui_font(12, QFont.Normal))
        self._sp_desc.setWordWrap(True)
        sp_left.addWidget(self._sp_desc)

        sp_btns = QHBoxLayout()
        sp_btns.setContentsMargins(0, 4, 0, 0)
        sp_btns.setSpacing(8)
        self._btn_star = QPushButton(self._tr("about.btn_star"))
        self._btn_star.setProperty("secondaryBtn", "true")
        self._btn_star.setFont(make_ui_font(12, QFont.Normal))
        self._btn_star.setCursor(Qt.PointingHandCursor)
        self._btn_star.setFixedHeight(30)
        self._btn_star.setMinimumWidth(96)
        self._btn_star.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        sp_btns.addWidget(self._btn_star)

        self._btn_zoom_qr = QPushButton(self._tr("about.btn_zoom_qr"))
        self._btn_zoom_qr.setProperty("secondaryBtn", "true")
        self._btn_zoom_qr.setFont(make_ui_font(12, QFont.Normal))
        self._btn_zoom_qr.setCursor(Qt.PointingHandCursor)
        self._btn_zoom_qr.setFixedHeight(30)
        self._btn_zoom_qr.setMinimumWidth(96)
        self._btn_zoom_qr.clicked.connect(self._open_sponsor_qr_dialog)
        sp_btns.addWidget(self._btn_zoom_qr)
        sp_btns.addStretch(1)
        sp_left.addLayout(sp_btns)
        sp_left.addStretch(1)
        sp_h.addLayout(sp_left, 1)

        self._sponsor_qr_path = WordTeXConfig.app_root() / "docs" / "assets" / "sponsor-qr.jpg"
        self.sponsor_qr_frame = QFrame()
        self.sponsor_qr_frame.setObjectName("SponsorQrMat")
        self.sponsor_qr_frame.setStyleSheet(
            "QFrame#SponsorQrMat { background-color: #FFFFFF; border: 1px solid #E2E5EA; border-radius: 10px; }"
        )
        qr_v = QVBoxLayout(self.sponsor_qr_frame)
        qr_v.setContentsMargins(7, 7, 7, 6)
        qr_v.setSpacing(4)

        self.sponsor_qr_lbl = QLabel()
        self.sponsor_qr_lbl.setFixedSize(124, 124)
        self.sponsor_qr_lbl.setAlignment(Qt.AlignCenter)
        self.sponsor_qr_lbl.setCursor(Qt.PointingHandCursor)
        self.sponsor_qr_lbl.setToolTip(self._tr("about.qr_tip"))
        self.sponsor_qr_lbl.mousePressEvent = lambda _e: QTimer.singleShot(0, self._open_sponsor_qr_dialog)
        self._load_sponsor_qr_pixmap(self.sponsor_qr_lbl, 124)
        qr_v.addWidget(self.sponsor_qr_lbl, 0, Qt.AlignCenter)

        self._qr_cap = QLabel(self._tr("about.qr_caption"))
        self._qr_cap.setAlignment(Qt.AlignCenter)
        self._qr_cap.setFont(make_ui_font(10, QFont.Normal))
        self._qr_cap.setStyleSheet("color: #6B7280; background: transparent;")
        qr_v.addWidget(self._qr_cap, 0, Qt.AlignCenter)

        sp_h.addWidget(self.sponsor_qr_frame, 0, Qt.AlignVCenter)

        self._page_about = self._wrap_scroll_page(
            self._tr("about.title"),
            self._tr("about.subtitle", version=__version__),
            [card_ver, card_proj, card_lic, card_sponsor],
        )
        return self._page_about

    def _retranslate_about_page(self) -> None:
        self._page_about.title_label.setText(self._tr("about.title"))
        self._page_about.subtitle_label.setText(self._tr("about.subtitle", version=__version__))
        self._about_hero_sub.setText(self._tr("about.hero_sub"))
        self.btn_open_releases.setText(self._tr("about.btn_releases"))
        self._row_auto_update.title_label.setText(self._tr("about.auto_update_title"))
        self._row_auto_update.subtitle_label.setText(self._tr("about.auto_update_subtitle"))
        self._row_edition.title_label.setText(
            self._tr("about.edition_row_title", edition=runtime_edition_label(self._edition_raw_zh, self._lang))
        )
        self._btn_open_app.setText(self._tr("about.btn_open_dir"))
        self._row_repo.title_label.setText(self._tr("about.repo_title"))
        self._btn_repo.setText(self._tr("about.btn_visit_repo"))
        self._row_issues.title_label.setText(self._tr("about.issues_title"))
        self._row_issues.subtitle_label.setText(self._tr("about.issues_subtitle"))
        self._btn_issues.setText(self._tr("about.btn_issues"))
        self._row_gpl.title_label.setText(self._tr("about.gpl_title", spdx=LICENSE_SPDX))
        self._row_gpl.subtitle_label.setText(self._tr("about.gpl_subtitle"))
        self._btn_view_gpl.setText(self._tr("about.btn_view_gpl"))
        self._row_font_lic.title_label.setText(self._tr("about.font_lic_title"))
        self._btn_view_font_lic.setText(self._tr("about.btn_view_font_lic"))
        self._sp_title.setText(self._tr("about.sponsor_title"))
        self._sp_desc.setText(self._tr("about.sponsor_desc"))
        self._btn_star.setText(self._tr("about.btn_star"))
        self._btn_zoom_qr.setText(self._tr("about.btn_zoom_qr"))
        self.sponsor_qr_lbl.setToolTip(self._tr("about.qr_tip"))
        self._qr_cap.setText(self._tr("about.qr_caption"))
        if self.sponsor_qr_lbl.pixmap() is None or self.sponsor_qr_lbl.pixmap().isNull():
            self.sponsor_qr_lbl.setText(self._tr("about.qr_fallback"))

    def _load_sponsor_qr_pixmap(self, target_lbl: QLabel, logical_size: int) -> None:
        if not self._sponsor_qr_path.exists():
            target_lbl.setText(self._tr("about.qr_fallback"))
            return
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.5))
        px = int(round(logical_size * dpr))
        src = QPixmap(str(self._sponsor_qr_path))
        if src.isNull():
            target_lbl.setText(self._tr("about.qr_fallback"))
            return
        scaled = src.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        target_lbl.setPixmap(scaled)

    def _open_sponsor_qr_dialog(self) -> None:
        pal = self._pal
        dlg = QDialog(self)
        dlg.setWindowTitle(self._tr("about.qr_dialog_title"))
        dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        dlg.setStyleSheet(
            f"QDialog {{ background-color: {pal.bg_window}; font-family: {UI_FONT_CSS}; }}"
            f"QLabel {{ color: {pal.text_primary}; font-family: {UI_FONT_CSS}; }}"
        )
        root = QVBoxLayout(dlg)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        t_lbl = QLabel(self._tr("about.qr_dialog_heading"))
        t_lbl.setAlignment(Qt.AlignCenter)
        t_lbl.setFont(make_ui_font(15, QFont.DemiBold))
        root.addWidget(t_lbl)

        sub_lbl = QLabel(self._tr("about.qr_dialog_sub"))
        sub_lbl.setAlignment(Qt.AlignCenter)
        sub_lbl.setFont(make_ui_font(11, QFont.Normal))
        sub_lbl.setStyleSheet(f"color: {pal.text_muted};")
        root.addWidget(sub_lbl)

        mat = QFrame()
        mat.setObjectName("SponsorQrBigMat")
        mat.setStyleSheet(
            "QFrame#SponsorQrBigMat { background-color: #FFFFFF; border: 1px solid #E2E5EA; border-radius: 12px; }"
            "QLabel { border: none; background: transparent; }"
        )
        mv = QVBoxLayout(mat)
        mv.setContentsMargins(12, 12, 12, 12)
        qr_big = QLabel()
        qr_big.setFixedSize(276, 276)
        qr_big.setAlignment(Qt.AlignCenter)
        self._load_sponsor_qr_pixmap(qr_big, 276)
        mv.addWidget(qr_big, 0, Qt.AlignCenter)
        root.addWidget(mat, 0, Qt.AlignCenter)

        btn_close = QPushButton(self._tr("about.btn_close"))
        btn_close.setFont(make_ui_font(12, QFont.Normal))
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setFixedSize(96, 32)
        btn_close.setStyleSheet(
            f"QPushButton {{ background-color: {pal.bg_card}; color: {pal.text_primary}; "
            f"border: 1px solid {pal.border_control}; border-radius: 6px; }}"
            f"QPushButton:hover {{ background-color: {pal.bg_hover}; }}"
        )
        btn_close.clicked.connect(dlg.accept)
        root.addWidget(btn_close, 0, Qt.AlignCenter)

        dlg.adjustSize()
        apply_win11_window_frame(dlg, dark=self._dark, caption_hex=pal.bg_window)
        dlg.exec_()

    def _open_license_viewer(self, title: str, text: str) -> None:
        viewer = LicenseViewerDialog(
            title,
            text,
            pal=self._pal,
            dark=self._dark,
            parent=self,
            close_text=self._tr("about.btn_close"),
        )
        viewer.exec_()
