"""Settings page 5: version and update card, project links, licenses, and sponsoring."""

from __future__ import annotations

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
        btn_close = QPushButton("关闭")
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

        about_sub = QLabel("TeX your Word · 原生 Word LaTeX 公式输入助手")
        about_sub.setProperty("role", "rowSub")
        about_sub.setFont(make_ui_font(12, QFont.Normal))
        about_sub.setWordWrap(True)
        hero_txt.addWidget(about_sub)
        hero_h.addLayout(hero_txt, 1)

        self.btn_update_action = QPushButton("检查更新")
        self.btn_update_action.setProperty("primaryBtn", "true")
        self.btn_update_action.setFont(make_ui_font(12, QFont.Normal))
        self.btn_update_action.setCursor(Qt.PointingHandCursor)
        self.btn_update_action.setMinimumSize(108, 34)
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
        self.lbl_update_status = QLabel("查询 GitHub Releases 最新版本，升级自动保留全部配置与宏。")
        self.lbl_update_status.setProperty("role", "rowSub")
        self.lbl_update_status.setFont(make_ui_font(12, QFont.Normal))
        self.lbl_update_status.setWordWrap(True)
        upd_top.addWidget(self.lbl_update_status, 1)

        self.btn_open_releases = QPushButton("前往 Releases")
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
        cv_v.addWidget(
            _make_setting_row(
                "后台自动检查更新",
                "每天静默检测一次新版本，每个版本仅在托盘轻提醒一次，不弹窗打断写作",
                self.sw_auto_update,
            )
        )

        # Card 2: Project Information
        card_proj = _make_card()
        cp_v = QVBoxLayout(card_proj)
        cp_v.setContentsMargins(0, 0, 0, 0)
        cp_v.setSpacing(0)

        edition_str = detect_runtime_edition()
        app_root_path = WordTeXConfig.app_root()

        btn_open_app = QPushButton("打开目录")
        btn_open_app.setProperty("secondaryBtn", "true")
        btn_open_app.setFont(make_ui_font(12, QFont.Normal))
        btn_open_app.setCursor(Qt.PointingHandCursor)
        btn_open_app.setFixedSize(88, 30)
        btn_open_app.clicked.connect(lambda: self._open_directory_safely(app_root_path, "程序目录"))
        cp_v.addWidget(
            _make_setting_row(
                f"当前运行版本 · {edition_str}",
                str(app_root_path),
                btn_open_app,
            )
        )
        cp_v.addWidget(_make_divider())

        btn_repo = QPushButton("访问仓库")
        btn_repo.setProperty("secondaryBtn", "true")
        btn_repo.setFont(make_ui_font(12, QFont.Normal))
        btn_repo.setCursor(Qt.PointingHandCursor)
        btn_repo.setFixedSize(88, 30)
        btn_repo.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        cp_v.addWidget(
            _make_setting_row(
                "项目主页与源码仓库",
                f"{GITHUB_REPO} · {COPYRIGHT_NOTICE}",
                btn_repo,
            )
        )
        cp_v.addWidget(_make_divider())

        btn_issues = QPushButton("反馈问题")
        btn_issues.setProperty("secondaryBtn", "true")
        btn_issues.setFont(make_ui_font(12, QFont.Normal))
        btn_issues.setCursor(Qt.PointingHandCursor)
        btn_issues.setFixedSize(88, 30)
        btn_issues.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_ISSUES_URL)))
        cp_v.addWidget(
            _make_setting_row(
                "问题反馈与功能建议",
                "遇到异常排版或兼容问题欢迎通过 GitHub Issues 提交",
                btn_issues,
            )
        )

        # Card 3: License & Third-Party Open-Source Notices
        card_lic = _make_card()
        cl_v = QVBoxLayout(card_lic)
        cl_v.setContentsMargins(0, 0, 0, 0)
        cl_v.setSpacing(0)

        btn_view_gpl = QPushButton("查看协议")
        btn_view_gpl.setProperty("secondaryBtn", "true")
        btn_view_gpl.setFont(make_ui_font(12, QFont.Normal))
        btn_view_gpl.setCursor(Qt.PointingHandCursor)
        btn_view_gpl.setFixedSize(88, 30)
        btn_view_gpl.clicked.connect(
            lambda: self._open_license_viewer(
                f"开源许可协议 — {LICENSE_SPDX}",
                read_license_document("LICENSE"),
            )
        )
        cl_v.addWidget(
            _make_setting_row(
                f"GNU GPL v3.0 开源协议 ({LICENSE_SPDX})",
                "自由使用、修改与再分发；创作的 Word 文档著作权完全归作者所有。",
                btn_view_gpl,
            )
        )
        cl_v.addWidget(_make_divider())

        btn_view_font_lic = QPushButton("字体许可")
        btn_view_font_lic.setProperty("secondaryBtn", "true")
        btn_view_font_lic.setFont(make_ui_font(12, QFont.Normal))
        btn_view_font_lic.setCursor(Qt.PointingHandCursor)
        btn_view_font_lic.setFixedSize(88, 30)
        btn_view_font_lic.clicked.connect(
            lambda: self._open_license_viewer(
                "随附字体授权说明 — Latin Modern Math",
                read_license_document("FONT-LICENSE.txt"),
            )
        )
        cl_v.addWidget(
            _make_setting_row(
                "随附字体与第三方依赖",
                "PyQt5 (GPL-3.0) · pywin32 (PSF) · lxml (BSD-3) · latex2mathml (MIT) · Latin Modern Math (GFL / LPPL 1.3c+)",
                btn_view_font_lic,
            )
        )

        # Card 4: Sponsor & Support
        card_sponsor = _make_card()
        sp_h = QHBoxLayout(card_sponsor)
        sp_h.setContentsMargins(16, 15, 16, 15)
        sp_h.setSpacing(18)

        sp_left = QVBoxLayout()
        sp_left.setSpacing(6)
        sp_title = QLabel("赞赏与支持")
        sp_title.setProperty("role", "rowTitle")
        sp_title.setFont(make_ui_font(13, QFont.DemiBold))
        sp_left.addWidget(sp_title)

        sp_desc = QLabel(
            "WordTeX 是完全免费且开源的项目。如果它帮你节省了写论文、排公式的时间，欢迎点一个 Star，或微信扫码请作者喝杯咖啡，感谢支持！"
        )
        sp_desc.setProperty("role", "rowSub")
        sp_desc.setFont(make_ui_font(12, QFont.Normal))
        sp_desc.setWordWrap(True)
        sp_left.addWidget(sp_desc)

        sp_btns = QHBoxLayout()
        sp_btns.setContentsMargins(0, 4, 0, 0)
        sp_btns.setSpacing(8)
        btn_star = QPushButton("前往点 Star")
        btn_star.setProperty("secondaryBtn", "true")
        btn_star.setFont(make_ui_font(12, QFont.Normal))
        btn_star.setCursor(Qt.PointingHandCursor)
        btn_star.setFixedHeight(30)
        btn_star.setMinimumWidth(96)
        btn_star.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        sp_btns.addWidget(btn_star)

        btn_zoom_qr = QPushButton("放大赞赏码")
        btn_zoom_qr.setProperty("secondaryBtn", "true")
        btn_zoom_qr.setFont(make_ui_font(12, QFont.Normal))
        btn_zoom_qr.setCursor(Qt.PointingHandCursor)
        btn_zoom_qr.setFixedHeight(30)
        btn_zoom_qr.setMinimumWidth(96)
        btn_zoom_qr.clicked.connect(self._open_sponsor_qr_dialog)
        sp_btns.addWidget(btn_zoom_qr)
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
        self.sponsor_qr_lbl.setToolTip("点击放大赞赏码")
        self.sponsor_qr_lbl.mousePressEvent = lambda _e: QTimer.singleShot(0, self._open_sponsor_qr_dialog)
        self._load_sponsor_qr_pixmap(self.sponsor_qr_lbl, 124)
        qr_v.addWidget(self.sponsor_qr_lbl, 0, Qt.AlignCenter)

        qr_cap = QLabel("微信扫码赞赏")
        qr_cap.setAlignment(Qt.AlignCenter)
        qr_cap.setFont(make_ui_font(10, QFont.Normal))
        qr_cap.setStyleSheet("color: #6B7280; background: transparent;")
        qr_v.addWidget(qr_cap, 0, Qt.AlignCenter)

        sp_h.addWidget(self.sponsor_qr_frame, 0, Qt.AlignVCenter)

        return self._wrap_scroll_page(
            "关于与更新",
            f"WordTeX v{__version__} · 查看版本更新、项目信息、开源许可与赞赏支持。",
            [card_ver, card_proj, card_lic, card_sponsor],
        )

    def _load_sponsor_qr_pixmap(self, target_lbl: QLabel, logical_size: int) -> None:
        if not self._sponsor_qr_path.exists():
            target_lbl.setText("赞赏码")
            return
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.5))
        px = int(round(logical_size * dpr))
        src = QPixmap(str(self._sponsor_qr_path))
        if src.isNull():
            target_lbl.setText("赞赏码")
            return
        scaled = src.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        target_lbl.setPixmap(scaled)

    def _open_sponsor_qr_dialog(self) -> None:
        pal = self._pal
        dlg = QDialog(self)
        dlg.setWindowTitle("赞赏与支持 — WordTeX")
        dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        dlg.setStyleSheet(
            f"QDialog {{ background-color: {pal.bg_window}; font-family: {UI_FONT_CSS}; }}"
            f"QLabel {{ color: {pal.text_primary}; font-family: {UI_FONT_CSS}; }}"
        )
        root = QVBoxLayout(dlg)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        t_lbl = QLabel("感谢支持 WordTeX")
        t_lbl.setAlignment(Qt.AlignCenter)
        t_lbl.setFont(make_ui_font(15, QFont.DemiBold))
        root.addWidget(t_lbl)

        sub_lbl = QLabel("微信扫码请作者喝杯咖啡 · 开源项目持续维护中")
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

        btn_close = QPushButton("关闭")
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
        viewer = LicenseViewerDialog(title, text, pal=self._pal, dark=self._dark, parent=self)
        viewer.exec_()
