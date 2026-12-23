"""Settings page 4: shortcut reference, runtime diagnostics, and the configuration folder."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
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
from wordtex.logger import format_diagnostic_report, get_log_path
from wordtex.ui.settings.widgets import KeycapCluster, _make_card, _make_divider, _make_setting_row
from wordtex.ui.win11_dwm import make_ui_font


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
            scope_prefix="Word 正文",
        )
        shortcuts: List[tuple[str, KeycapCluster]] = [
            (
                "在光标处弹出极简公式框（自动切换输入法英文模式）",
                KeycapCluster(groups=[["\\"]], scope_prefix="Word 正文"),
            ),
            (
                r"关闭公式框并在 Word 原样输出 \ 或中文顿号 、",
                KeycapCluster(groups=[["\\"]], scope_prefix="空框再按"),
            ),
            (
                "光标位于公式内则无损还原 LaTeX 二次编辑；否则新建",
                self.edit_hotkey_cluster,
            ),
            (
                "接受补全项，或在 {} 空位及矩阵单元格之间前后跳转",
                KeycapCluster(groups=[["Tab"], ["Shift", "Tab"]], group_sep="/"),
            ),
            (
                r"选中表达式后快速包裹为分式 \frac{选中}{□} 或成对括号",
                KeycapCluster(groups=[["/"], ["{"], ["("], ["["]], scope_prefix="选中后按", group_sep="·"),
            ),
            (
                r"翻阅最近历史公式 / 复制当前公式为 $...$ LaTeX 源码",
                KeycapCluster(groups=[["Alt", "↑/↓"], ["Ctrl", "Shift", "C"]], group_sep="/"),
            ),
            (
                r"收藏常用公式 (输 \fav 调用) / 误关后恢复上次草稿",
                KeycapCluster(groups=[["Ctrl", "D"], ["Ctrl", "Z"]], group_sep="/"),
            ),
            (
                "在当前光标处插入行内公式 (Inline)",
                KeycapCluster(groups=[["Enter"]]),
            ),
            (
                "插入独占一行的居中行间公式 (Display)",
                KeycapCluster(groups=[["Ctrl", "Enter"]]),
            ),
            (
                "插入居中且带右侧自动递增编号的论文公式",
                KeycapCluster(groups=[["Ctrl", "Shift", "Enter"]]),
            ),
        ]
        for idx, (desc, cluster) in enumerate(shortcuts):
            cs_v.addWidget(_make_setting_row(desc, "", cluster))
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
        ci_title = QLabel("配置数据位置与迁移")
        ci_title.setProperty("role", "rowTitle")
        ci_title.setFont(make_ui_font(13, QFont.Normal))
        self.lbl_cfg_dir = QLabel("")
        self.lbl_cfg_dir.setProperty("role", "rowSub")
        self.lbl_cfg_dir.setFont(make_ui_font(12, QFont.Normal))
        self.lbl_cfg_dir.setWordWrap(True)
        ci_txt_col.addWidget(ci_title)
        ci_txt_col.addWidget(self.lbl_cfg_dir)
        ci_top.addLayout(ci_txt_col, 1)

        self.btn_restore_local_dir = QPushButton("迁回安装目录")
        self.btn_restore_local_dir.setProperty("secondaryBtn", "true")
        self.btn_restore_local_dir.setFont(make_ui_font(12, QFont.Normal))
        self.btn_restore_local_dir.setCursor(Qt.PointingHandCursor)
        self.btn_restore_local_dir.setFixedHeight(32)
        self.btn_restore_local_dir.clicked.connect(self._on_restore_config_to_install_dir)
        ci_top.addWidget(self.btn_restore_local_dir)

        btn_migrate_dir = QPushButton("迁移配置...")
        btn_migrate_dir.setProperty("secondaryBtn", "true")
        btn_migrate_dir.setFont(make_ui_font(12, QFont.Normal))
        btn_migrate_dir.setCursor(Qt.PointingHandCursor)
        btn_migrate_dir.setFixedHeight(32)
        btn_migrate_dir.clicked.connect(self._on_migrate_config_dir)
        ci_top.addWidget(btn_migrate_dir)

        btn_open_dir = QPushButton("打开目录")
        btn_open_dir.setProperty("secondaryBtn", "true")
        btn_open_dir.setFont(make_ui_font(12, QFont.Normal))
        btn_open_dir.setCursor(Qt.PointingHandCursor)
        btn_open_dir.setFixedHeight(32)
        btn_open_dir.clicked.connect(lambda: self._open_directory_safely(WordTeXConfig.data_dir(), "配置目录"))
        ci_top.addWidget(btn_open_dir)

        ci_v.addLayout(ci_top)
        self._refresh_config_dir_display()

        # Runtime Health & UIPI Diagnostics Card
        card_diag = _make_card()
        cd_v = QVBoxLayout(card_diag)
        cd_v.setContentsMargins(16, 11, 16, 11)
        cd_v.setSpacing(6)

        cd_hdr = QHBoxLayout()
        cd_hdr.setSpacing(10)
        cd_title = QLabel("运行环境与权限自检")
        cd_title.setProperty("role", "rowTitle")
        cd_title.setFont(make_ui_font(13, QFont.Normal))
        cd_hdr.addWidget(cd_title, 1)

        self._last_diag: dict = {}

        self.btn_open_log = QPushButton("打开日志")
        self.btn_open_log.setProperty("secondaryBtn", "true")
        self.btn_open_log.setFont(make_ui_font(12, QFont.Normal))
        self.btn_open_log.setCursor(Qt.PointingHandCursor)
        self.btn_open_log.setFixedHeight(28)
        self.btn_open_log.clicked.connect(self._on_open_log_clicked)
        cd_hdr.addWidget(self.btn_open_log)

        self.btn_copy_diag = QPushButton("复制诊断报告")
        self.btn_copy_diag.setProperty("secondaryBtn", "true")
        self.btn_copy_diag.setFont(make_ui_font(12, QFont.Normal))
        self.btn_copy_diag.setCursor(Qt.PointingHandCursor)
        self.btn_copy_diag.setFixedHeight(28)
        self.btn_copy_diag.clicked.connect(self._on_copy_diag_clicked)
        cd_hdr.addWidget(self.btn_copy_diag)

        self.btn_refresh_diag = QPushButton("重新检测")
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

        return self._wrap_scroll_page(
            "快捷键与诊断",
            "查看常用公式按键速查、运行环境与 UIPI 权限自检，以及配置文件位置管理。",
            [card_shortcuts, card_diag, card_info],
        )

    def _refresh_config_dir_display(self) -> None:
        cur_dir = WordTeXConfig.data_dir().resolve()
        default_dir = WordTeXConfig.default_install_config_dir().resolve()
        is_local = cur_dir == default_dir
        tag = "（安装路径下默认目录）" if is_local else "（自定义迁移目录）"
        warning = WordTeXConfig.load_warning()
        self.lbl_cfg_dir.setText(f"当前目录：{cur_dir} {tag}" + (f"\n! {warning}" if warning else ""))
        # While a custom folder is offline the install folder is only a temporary stand-in,
        # so switching to it for good must stay possible
        self.btn_restore_local_dir.setVisible(not is_local or bool(warning))

    def _on_migrate_config_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "选择新的 WordTeX 配置存放目录",
            str(WordTeXConfig.data_dir()),
        )
        if chosen:
            self._migrate_config_to(Path(chosen).resolve(), "配置迁移失败")

    def _on_restore_config_to_install_dir(self) -> None:
        self._migrate_config_to(WordTeXConfig.default_install_config_dir().resolve(), "迁回安装目录失败")

    def _migrate_config_to(self, dest: Path, error_title: str) -> None:
        if dest == WordTeXConfig.data_dir().resolve() and not WordTeXConfig.load_warning():
            return

        # Flush the in-memory state first, so that the files being moved are current
        try:
            self.config.save()
            config_flushed = True
        except ConfigWriteBlockedError:
            config_flushed = False  # e.g. the folder is offline: choosing another one is the way out
        except OSError as exc:
            QMessageBox.warning(self, error_title, f"当前设置无法保存，已取消迁移：\n{exc}")
            return
        usage_flushed = self._usage_store is None or self._usage_store.save()
        if not usage_flushed and config_flushed and not WordTeXConfig.load_warning():
            QMessageBox.warning(self, error_title, "历史与收藏无法保存，已取消迁移。详情请查看日志。")
            return

        adopt_existing = False
        if config_dir_has_data(dest):
            ans = QMessageBox.question(
                self,
                "发现已有配置",
                f"所选目录中已存在 WordTeX 数据：\n{dest}\n\n"
                "选“是(Yes)”直接加载该目录中的已有配置；\n"
                "选“否(No)”用当前配置替换它（原文件会备份为 .bak）。",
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
            self.config = WordTeXConfig.load()
            if self._usage_store is not None:
                loaded_usage = WordTeXUsageStore.load()
                self._usage_store.formula_history = loaded_usage.formula_history
                self._usage_store.command_usage = loaded_usage.command_usage
                self._usage_store.pinned_formulas = loaded_usage.pinned_formulas
                self._usage_store.last_unsaved_draft = loaded_usage.last_unsaved_draft
            self._loading_ui = True
            self._load_values()
            self._loading_ui = False
            self._apply_settings_theme(self.config.theme == "dark")
            self._on_save_cb(self.config)
            self._refresh_diagnostics_card()
            problem = WordTeXConfig.load_warning() or ""
        elif not (config_flushed and usage_flushed):
            # What could not be written before now belongs in the new folder
            try:
                self.config.save()
            except OSError as exc:
                problem = f"当前设置未能保存到新目录：{exc}"
            if self._usage_store is not None and not self._usage_store.save():
                problem = problem or "历史与收藏未能保存到新目录，详情请查看日志。"

        self._refresh_config_dir_display()
        self._set_status(f"! {msg}。{problem}" if problem else msg, error=bool(problem))

    def _refresh_diagnostics_card(self) -> None:
        while self._diag_rows_box.count():
            item = self._diag_rows_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        try:
            if self._on_diag_cb is not None:
                diag = self._on_diag_cb()
            else:
                from wordtex.host_health import check_word_uipi_and_health

                diag = check_word_uipi_and_health(math_font=self._selected_font_name(), hook_active=True)
        except Exception as exc:
            diag = {"rows": [("运行诊断", f"检测异常：{exc}", False)]}

        self._last_diag = diag if isinstance(diag, dict) else {}
        rows = self._last_diag.get("rows", [])
        for label, status_txt, is_ok in rows:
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
                v_lbl.setStyleSheet(f"color: {self._pal.danger_text};")
            rh.addWidget(k_lbl, 1)
            rh.addWidget(v_lbl, 0, Qt.AlignRight)
            self._diag_rows_box.addWidget(row_w)

    def _open_directory_safely(self, target_dir: Path, label: str = "目录") -> None:
        try:
            if not target_dir.exists():
                QMessageBox.warning(self, f"无法打开{label}", f"{label}不存在或暂时无法访问：\n{target_dir}")
                return
            os.startfile(str(target_dir))
        except OSError as exc:
            QMessageBox.warning(self, f"无法打开{label}", f"打开{label}失败：\n{target_dir}\n\n{exc}")

    def _on_open_log_clicked(self) -> None:
        log_path = get_log_path()
        try:
            if log_path.exists():
                os.startfile(str(log_path))
                self._diag_feedback_lbl.setText(f"已打开日志：{log_path.name}")
            elif log_path.parent.exists():
                os.startfile(str(log_path.parent))
                self._diag_feedback_lbl.setText("日志文件尚未生成（当前尚无记录），已打开所在目录。")
            else:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                os.startfile(str(log_path.parent))
                self._diag_feedback_lbl.setText("日志文件尚未生成，已打开配置目录。")
        except OSError as exc:
            self._diag_feedback_lbl.setText(f"无法打开日志：{exc}")
        self._diag_feedback_lbl.show()

    def _on_copy_diag_clicked(self) -> None:
        report = format_diagnostic_report(
            self._last_diag,
            math_font=self._selected_font_name(),
            config_dir=WordTeXConfig.data_dir(),
        )
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(report)
        msg = "✓ 已复制诊断报告（用户名、用户目录和公式命令已隐藏）。提交 Issue 前请先检查内容。"
        self._diag_feedback_lbl.setText(msg)
        self._diag_feedback_lbl.show()
        self.status_hint.setText(msg)
