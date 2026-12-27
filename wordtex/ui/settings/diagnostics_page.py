"""Settings page 4: shortcut reference, runtime diagnostics, and the configuration folder."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QDesktopServices, QFont
from PyQt5.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wordtex.config import (
    ConfigWriteBlockedError,
    WordTeXConfig,
    WordTeXUsageStore,
    config_dir_has_data,
    migrate_config_data,
    split_hotkey_tokens,
)
from wordtex.i18n import localize_config_message, localize_diag_rows, normalize_language
from wordtex.logger import format_diagnostic_report, get_log_path, get_logger
from wordtex.ui.settings.widgets import KeycapCluster, _make_card, _make_divider, _make_setting_row
from wordtex.ui.win11_dwm import make_ui_font

_log = get_logger("settings_dialog")


def _open_local_path(path: Path) -> None:
    if sys.platform == "win32":
        import os
        os.startfile(str(path))
    elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise OSError(str(path))


class DiagnosticsPageMixin:
    @staticmethod
    def _hotkey_to_keycap_group(spec: str) -> List[str]:
        mods, key = split_hotkey_tokens(spec)
        return [*mods, key] if mods else [key]

    def _build_page_shortcuts(self) -> QWidget:
        card_shortcuts = _make_card()
        cs_v = QVBoxLayout(card_shortcuts)
        cs_v.setContentsMargins(0, 0, 0, 0)
        cs_v.setSpacing(0)

        self.edit_hotkey_cluster = KeycapCluster(
            groups=[self._hotkey_to_keycap_group(self.config.edit_hotkey)],
            scope_prefix=self._tr("diag.scope.word_body"),
        )
        self._sc_backslash_cluster = KeycapCluster(groups=[["\\"]], scope_prefix=self._tr("diag.scope.word_body"))
        self._sc_escape_cluster = KeycapCluster(groups=[["\\"]], scope_prefix=self._tr("diag.scope.empty_box"))
        self._sc_wrap_cluster = KeycapCluster(
            groups=[["/"], ["{"], ["("], ["["]],
            scope_prefix=self._tr("diag.scope.selected"),
            group_sep="·",
        )
        shortcuts: List[tuple[str, KeycapCluster]] = [
            ("diag.shortcut.1", self._sc_backslash_cluster),
            ("diag.shortcut.2", self._sc_escape_cluster),
            ("diag.shortcut.3", self.edit_hotkey_cluster),
            ("diag.shortcut.4", KeycapCluster(groups=[["Tab"], ["Shift", "Tab"]], group_sep="/")),
            ("diag.shortcut.5", self._sc_wrap_cluster),
            ("diag.shortcut.6", KeycapCluster(groups=[["Alt", "↑/↓"], ["Ctrl", "Shift", "C"]], group_sep="/")),
            ("diag.shortcut.7", KeycapCluster(groups=[["Ctrl", "D"], ["Ctrl", "Z"]], group_sep="/")),
            ("diag.shortcut.8", KeycapCluster(groups=[["Enter"]])),
            ("diag.shortcut.9", KeycapCluster(groups=[["Ctrl", "Enter"]])),
            ("diag.shortcut.10", KeycapCluster(groups=[["Ctrl", "Shift", "Enter"]])),
        ]
        self._shortcut_rows: List[tuple[str, QWidget]] = []
        for idx, (skey, cluster) in enumerate(shortcuts):
            row = _make_setting_row(self._tr(skey), "", cluster)
            self._shortcut_rows.append((skey, row))
            cs_v.addWidget(row)
            if idx < len(shortcuts) - 1:
                cs_v.addWidget(_make_divider())

        card_info = _make_card()
        ci_v = QVBoxLayout(card_info)
        ci_v.setContentsMargins(16, 11, 16, 11)
        ci_v.setSpacing(6)

        ci_top = QHBoxLayout()
        ci_top.setSpacing(10)
        ci_txt_col = QVBoxLayout()
        ci_txt_col.setSpacing(2)
        self._cfg_title_lbl = QLabel(self._tr("diag.cfg_title"))
        self._cfg_title_lbl.setProperty("role", "rowTitle")
        self._cfg_title_lbl.setFont(make_ui_font(13, QFont.Normal))
        self.lbl_cfg_dir = QLabel("")
        self.lbl_cfg_dir.setProperty("role", "rowSub")
        self.lbl_cfg_dir.setFont(make_ui_font(12, QFont.Normal))
        self.lbl_cfg_dir.setWordWrap(True)
        ci_txt_col.addWidget(self._cfg_title_lbl)
        ci_txt_col.addWidget(self.lbl_cfg_dir)
        ci_top.addLayout(ci_txt_col, 1)

        self.btn_restore_local_dir = QPushButton(self._tr("diag.btn_restore_local"))
        self.btn_restore_local_dir.setProperty("secondaryBtn", "true")
        self.btn_restore_local_dir.setFont(make_ui_font(12, QFont.Normal))
        self.btn_restore_local_dir.setCursor(Qt.PointingHandCursor)
        self.btn_restore_local_dir.setFixedHeight(32)
        self.btn_restore_local_dir.clicked.connect(self._on_restore_config_to_install_dir)
        ci_top.addWidget(self.btn_restore_local_dir)

        self._btn_migrate_dir = QPushButton(self._tr("diag.btn_migrate"))
        self._btn_migrate_dir.setProperty("secondaryBtn", "true")
        self._btn_migrate_dir.setFont(make_ui_font(12, QFont.Normal))
        self._btn_migrate_dir.setCursor(Qt.PointingHandCursor)
        self._btn_migrate_dir.setFixedHeight(32)
        self._btn_migrate_dir.clicked.connect(self._on_migrate_config_dir)
        ci_top.addWidget(self._btn_migrate_dir)

        self._btn_open_cfg_dir = QPushButton(self._tr("diag.btn_open_dir"))
        self._btn_open_cfg_dir.setProperty("secondaryBtn", "true")
        self._btn_open_cfg_dir.setFont(make_ui_font(12, QFont.Normal))
        self._btn_open_cfg_dir.setCursor(Qt.PointingHandCursor)
        self._btn_open_cfg_dir.setFixedHeight(32)
        self._btn_open_cfg_dir.clicked.connect(
            lambda: self._open_directory_safely(WordTeXConfig.data_dir(), self._tr("diag.dir_label_config"))
        )
        ci_top.addWidget(self._btn_open_cfg_dir)

        ci_v.addLayout(ci_top)
        self.lbl_cfg_warning = QLabel("")
        self.lbl_cfg_warning.setFont(make_ui_font(11, QFont.Normal))
        self.lbl_cfg_warning.setWordWrap(True)
        self._set_label_color(self.lbl_cfg_warning, "danger")
        self.lbl_cfg_warning.hide()
        ci_v.addWidget(self.lbl_cfg_warning)
        self._refresh_config_dir_display()

        # Runtime Health & UIPI Diagnostics Card
        card_diag = _make_card()
        cd_v = QVBoxLayout(card_diag)
        cd_v.setContentsMargins(16, 11, 16, 11)
        cd_v.setSpacing(6)

        cd_hdr = QHBoxLayout()
        cd_hdr.setSpacing(10)
        self._diag_env_title = QLabel(self._tr("diag.env_title"))
        self._diag_env_title.setProperty("role", "rowTitle")
        self._diag_env_title.setFont(make_ui_font(13, QFont.Normal))
        cd_hdr.addWidget(self._diag_env_title, 1)

        self._last_diag: dict = {}

        self.btn_open_log = QPushButton(self._tr("diag.btn_open_log"))
        self.btn_open_log.setProperty("secondaryBtn", "true")
        self.btn_open_log.setFont(make_ui_font(12, QFont.Normal))
        self.btn_open_log.setCursor(Qt.PointingHandCursor)
        self.btn_open_log.setFixedHeight(28)
        self.btn_open_log.clicked.connect(self._on_open_log_clicked)
        cd_hdr.addWidget(self.btn_open_log)

        self.btn_copy_diag = QPushButton(self._tr("diag.btn_copy_report"))
        self.btn_copy_diag.setProperty("secondaryBtn", "true")
        self.btn_copy_diag.setFont(make_ui_font(12, QFont.Normal))
        self.btn_copy_diag.setCursor(Qt.PointingHandCursor)
        self.btn_copy_diag.setFixedHeight(28)
        self.btn_copy_diag.clicked.connect(self._on_copy_diag_clicked)
        cd_hdr.addWidget(self.btn_copy_diag)

        self.btn_refresh_diag = QPushButton(self._tr("diag.btn_refresh"))
        self.btn_refresh_diag.setProperty("secondaryBtn", "true")
        self.btn_refresh_diag.setFont(make_ui_font(12, QFont.Normal))
        self.btn_refresh_diag.setCursor(Qt.PointingHandCursor)
        self.btn_refresh_diag.setFixedHeight(28)
        self.btn_refresh_diag.clicked.connect(self._refresh_diagnostics_card)
        cd_hdr.addWidget(self.btn_refresh_diag)
        cd_v.addLayout(cd_hdr)

        self._diag_rows_box = QVBoxLayout()
        self._diag_rows_box.setContentsMargins(0, 2, 0, 0)
        self._diag_rows_box.setSpacing(4)
        cd_v.addLayout(self._diag_rows_box)

        self._diag_feedback_lbl = QLabel("")
        self._diag_feedback_lbl.setProperty("role", "rowSub")
        self._diag_feedback_lbl.setFont(make_ui_font(11, QFont.Normal))
        self._diag_feedback_lbl.hide()
        cd_v.addWidget(self._diag_feedback_lbl)

        self._page_shortcuts = self._wrap_scroll_page(
            self._tr("diag.title"),
            self._tr("diag.subtitle"),
            [card_shortcuts, card_diag, card_info],
        )
        return self._page_shortcuts

    def _retranslate_diagnostics_page(self) -> None:
        self._page_shortcuts.title_label.setText(self._tr("diag.title"))
        self._page_shortcuts.subtitle_label.setText(self._tr("diag.subtitle"))
        for skey, row in self._shortcut_rows:
            row.title_label.setText(self._tr(skey))
        self._sc_backslash_cluster.set_shortcut(groups=[["\\"]], scope_prefix=self._tr("diag.scope.word_body"))
        self._sc_escape_cluster.set_shortcut(groups=[["\\"]], scope_prefix=self._tr("diag.scope.empty_box"))
        self._sc_wrap_cluster.set_shortcut(
            groups=[["/"], ["{"], ["("], ["["]],
            scope_prefix=self._tr("diag.scope.selected"),
            group_sep="·",
        )
        self._cfg_title_lbl.setText(self._tr("diag.cfg_title"))
        self.btn_restore_local_dir.setText(self._tr("diag.btn_restore_local"))
        self._btn_migrate_dir.setText(self._tr("diag.btn_migrate"))
        self._btn_open_cfg_dir.setText(self._tr("diag.btn_open_dir"))
        self._diag_env_title.setText(self._tr("diag.env_title"))
        self.btn_open_log.setText(self._tr("diag.btn_open_log"))
        self.btn_copy_diag.setText(self._tr("diag.btn_copy_report"))
        self.btn_refresh_diag.setText(self._tr("diag.btn_refresh"))
        self._refresh_config_dir_display()
        self._render_diag_rows(self._last_diag.get("rows", []))

    def _refresh_config_dir_display(self) -> None:
        cur_dir = WordTeXConfig.data_dir().resolve()
        default_dir = WordTeXConfig.default_install_config_dir().resolve()
        is_local = cur_dir == default_dir
        tag = self._tr("diag.cfg_tag_local") if is_local else self._tr("diag.cfg_tag_custom")
        warning = WordTeXConfig.load_warning()
        self.lbl_cfg_dir.setText(self._tr("diag.cfg_current", path=cur_dir, tag=tag))
        if warning:
            loc_warn = localize_config_message(warning, self._lang)
            self._set_label_color(self.lbl_cfg_warning, "danger")
            self.lbl_cfg_warning.setText(f"! {loc_warn}")
            self.lbl_cfg_warning.show()
        else:
            self.lbl_cfg_warning.clear()
            self.lbl_cfg_warning.hide()
        # While a custom folder is offline the install folder is only a temporary stand-in,
        # so switching to it for good must stay possible
        self.btn_restore_local_dir.setVisible(not is_local or bool(warning))

    def _on_migrate_config_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            self._tr("diag.dlg_pick_dir"),
            str(WordTeXConfig.data_dir()),
        )
        if chosen:
            self._migrate_config_to(Path(chosen).resolve(), self._tr("diag.err_migrate_title"))

    def _on_restore_config_to_install_dir(self) -> None:
        self._migrate_config_to(
            WordTeXConfig.default_install_config_dir().resolve(),
            self._tr("diag.err_restore_title"),
        )

    def _migrate_config_to(self, dest: Path, error_title: str) -> None:
        cur_dir = WordTeXConfig.data_dir().resolve()
        if dest == cur_dir and not WordTeXConfig.load_warning():
            return

        # Flush the in-memory state first, so that the files being moved are current
        try:
            self.config.save()
            config_flushed = True
        except ConfigWriteBlockedError:
            config_flushed = False  # e.g. the folder is offline: choosing another one is the way out
        except OSError as exc:
            if isinstance(exc, PermissionError) or not WordTeXConfig._is_dir_writable(cur_dir):
                # Read-only / non-writable folder: proceed so users can escape to a writable one
                _log.warning(
                    "Could not save config to %s before migrating (%s); proceeding with in-memory state",
                    cur_dir,
                    exc,
                )
                config_flushed = False
            else:
                QMessageBox.warning(self, error_title, self._tr("diag.err_save_before_migrate", exc=exc))
                return
        usage_flushed = self._usage_store is None or self._usage_store.save()
        if not usage_flushed and config_flushed and not WordTeXConfig.load_warning():
            QMessageBox.warning(self, error_title, self._tr("diag.err_usage_before_migrate"))
            return

        adopt_existing = False
        if config_dir_has_data(dest):
            ans = QMessageBox.question(
                self,
                self._tr("diag.dlg_existing_title"),
                self._tr("diag.dlg_existing_body", dest=dest),
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if ans not in (QMessageBox.Yes, QMessageBox.No):
                return
            adopt_existing = ans == QMessageBox.Yes

        ok, msg, _final = migrate_config_data(
            dest,
            adopt_existing_if_present=adopt_existing,
            remove_old_files=not adopt_existing,
        )
        if not ok:
            QMessageBox.warning(self, error_title, msg)
            return

        problem = ""
        if adopt_existing:
            prev_lang = self._lang
            self.config = WordTeXConfig.load()
            if self._usage_store is not None:
                loaded_usage = WordTeXUsageStore.load()
                self._usage_store.formula_history = loaded_usage.formula_history
                self._usage_store.command_usage = loaded_usage.command_usage
                self._usage_store.pinned_formulas = loaded_usage.pinned_formulas
                self._usage_store.last_unsaved_draft = loaded_usage.last_unsaved_draft
            self._lang = normalize_language(getattr(self.config, "language", self._lang))
            self._loading_ui = True
            self._load_values()
            self._loading_ui = False
            if self._lang != prev_lang:
                self.retranslate_ui()
            self._apply_settings_theme(self.config.theme == "dark")
            self._on_save_cb(self.config)
            self._refresh_diagnostics_card()
            problem = WordTeXConfig.load_warning() or ""
        elif not (config_flushed and usage_flushed):
            # What could not be written before now belongs in the new folder
            try:
                self.config.save()
            except OSError as exc:
                problem = self._tr("diag.err_save_new_dir", exc=exc)
            if self._usage_store is not None and not self._usage_store.save():
                problem = problem or self._tr("diag.err_usage_new_dir")

        self._refresh_config_dir_display()
        self._set_status(f"! {msg}。{problem}" if problem else msg, error=bool(problem))

    def _render_diag_rows(self, rows) -> None:
        while self._diag_rows_box.count():
            item = self._diag_rows_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        for label, status_txt, is_ok in localize_diag_rows(rows, self._lang):
            row_w = QWidget()
            rh = QHBoxLayout(row_w)
            rh.setContentsMargins(0, 1, 0, 1)
            rh.setSpacing(10)
            k_lbl = QLabel(str(label))
            k_lbl.setProperty("role", "rowSub")
            k_lbl.setFont(make_ui_font(12, QFont.Normal))
            v_lbl = QLabel(("✓ " if is_ok else "! ") + str(status_txt))
            v_lbl.setProperty("role", "rowTitle" if is_ok else "rowSub")
            v_lbl.setFont(make_ui_font(12, QFont.Normal))
            if not is_ok:
                self._set_label_color(v_lbl, "danger")
            rh.addWidget(k_lbl, 1)
            rh.addWidget(v_lbl, 0, Qt.AlignRight)
            self._diag_rows_box.addWidget(row_w)

    def _refresh_diagnostics_card(self) -> None:
        try:
            if self._on_diag_cb is not None:
                diag = self._on_diag_cb()
            else:
                from wordtex.host_health import check_word_uipi_and_health

                diag = check_word_uipi_and_health(math_font=self._selected_font_name(), hook_active=True)
        except Exception as exc:
            diag = {
                "rows": [
                    (self._tr("diag.err_check_row_label"), self._tr("diag.err_check_row_value", exc=exc), False)
                ]
            }

        self._last_diag = diag if isinstance(diag, dict) else {}
        self._render_diag_rows(self._last_diag.get("rows", []))

    def _open_directory_safely(self, target_dir: Path, label: str = "") -> None:
        disp_label = label or self._tr("diag.dir_label_default")
        try:
            if not target_dir.exists():
                QMessageBox.warning(
                    self,
                    self._tr("diag.err_open_dir_title", label=disp_label),
                    self._tr("diag.err_open_dir_missing", label=disp_label, path=target_dir),
                )
                return
            _open_local_path(target_dir)
        except OSError as exc:
            QMessageBox.warning(
                self,
                self._tr("diag.err_open_dir_title", label=disp_label),
                self._tr("diag.err_open_dir_failed", label=disp_label, path=target_dir, exc=exc),
            )

    def _on_open_log_clicked(self) -> None:
        log_path = get_log_path()
        try:
            if log_path.exists():
                _open_local_path(log_path)
                self._diag_feedback_lbl.setText(self._tr("diag.log_opened", name=log_path.name))
            elif log_path.parent.exists():
                _open_local_path(log_path.parent)
                self._diag_feedback_lbl.setText(self._tr("diag.log_missing_parent"))
            else:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                _open_local_path(log_path.parent)
                self._diag_feedback_lbl.setText(self._tr("diag.log_missing_created"))
        except OSError as exc:
            self._diag_feedback_lbl.setText(self._tr("diag.log_open_failed", exc=exc))
        self._diag_feedback_lbl.show()

    def _on_copy_diag_clicked(self) -> None:
        report = format_diagnostic_report(
            self._last_diag,
            math_font=self._selected_font_name(),
            config_dir=WordTeXConfig.data_dir(),
            config=self.config,
        )
        clip = QApplication.clipboard()
        if clip is None:
            msg = "! " + self._tr("diag.report_copy_failed")
            self._diag_feedback_lbl.setText(msg)
            self._diag_feedback_lbl.show()
            self._set_status(msg, error=True)
            return
        clip.setText(report)
        msg = self._tr("diag.report_copied")
        self._diag_feedback_lbl.setText(msg)
        self._diag_feedback_lbl.show()
        self._set_status(msg, error=False)
