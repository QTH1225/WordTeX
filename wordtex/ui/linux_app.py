"""Linux controller. Keep the editor accessible without a tray or global shortcuts."""

from __future__ import annotations

import os
from pathlib import Path

from PyQt5.QtCore import QIODevice, QLockFile, QSaveFile, QStandardPaths, Qt, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from wordtex.config import WordTeXConfig, WordTeXUsageStore, format_hotkey_display
from wordtex.linux_office import equation_docx, equation_mime
from wordtex.logger import get_logger
from wordtex.ui.floating_window import WordTeXPopup

_log = get_logger("linux_app")


class LinuxApp(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("WordTeX")
        self.config = WordTeXConfig.load()
        self.usage = WordTeXUsageStore.load()
        self.settings = None
        self.shortcuts = None
        self.target = None
        self.popup = WordTeXPopup(self.config, usage_store=self.usage)
        self.popup.setWindowTitle("WordTeX")
        self.popup.formula_submitted.connect(self._submit)
        self.popup.literal_backslash_triggered.connect(lambda: self._literal("\\"))
        self.popup.literal_dollar_triggered.connect(lambda: self._literal("$"))

        wayland = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland"
        if QApplication.platformName() == "xcb" and not wayland:
            try:
                from wordtex.linux_x11 import OfficeShortcuts

                self.shortcuts = OfficeShortcuts(self.config)
                self.shortcuts.triggered.connect(self.summon)
            except Exception:
                _log.exception("X11 shortcuts unavailable, using clipboard mode")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setMinimumWidth(360)
        layout.addWidget(self.info)
        self.editor = QComboBox()
        self.editor.addItem("LibreOffice Writer · Math", "libreoffice")
        self.editor.addItem("ONLYOFFICE · MathML", "onlyoffice")
        self.editor.addItem("WPS · OMML", "wps")
        layout.addWidget(self.editor)
        buttons = QHBoxLayout()
        self.new_button = QPushButton()
        self.new_button.setDefault(True)
        self.new_button.clicked.connect(lambda: self.summon())
        buttons.addWidget(self.new_button)
        self.options = QPushButton()
        self.options.clicked.connect(self.open_settings)
        buttons.addWidget(self.options)
        layout.addLayout(buttons)
        self.pause = QCheckBox()
        self.pause.setVisible(self.shortcuts is not None)
        self.pause.toggled.connect(self._update_shortcuts)
        layout.addWidget(self.pause)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.tray = QSystemTrayIcon(QApplication.windowIcon(), self)
        self.tray.setToolTip("WordTeX")
        menu = QMenu(self)
        menu.addAction("WordTeX", self.present)
        self.quit_action = menu.addAction("", self.close)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        if self.tray.isSystemTrayAvailable():
            self.tray.show()
        self._apply(self.config)
        self.status.setText(WordTeXConfig.load_warning() or "")

    def _text(self, zh, en):
        return en if self.config.language == "en_US" else zh

    def _apply(self, config):
        self.config = config
        self.popup.apply_config(config)
        self.new_button.setText(self._text("新建公式", "New equation"))
        self.options.setText(self._text("设置", "Settings"))
        self.quit_action.setText(self._text("退出", "Quit"))
        self.pause.setText(self._text("暂停文档快捷键", "Pause document shortcuts"))
        self._update_shortcuts()

    def _update_shortcuts(self):
        hint = self._text(
            "手动粘贴时，先选择目标软件，再新建公式。回车复制，切回文档按 Ctrl+V。",
            "For manual paste, select an editor and create an equation. Press Enter to copy, then Ctrl+V in your document.",
        )
        if self.shortcuts:
            self.shortcuts.configure(self.config, self.pause.isChecked())
            if not self.pause.isChecked():
                key = format_hotkey_display(self.config.edit_hotkey)
                hint = (
                    self._text(
                        f"在支持的 X11 文档窗口按 {key} 打开公式框。\n",
                        f"Press {key} in a supported X11 document window.\n",
                    )
                    + hint
                )
        self.info.setText(hint)

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.present()

    def present(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def summon(self, target=None, mode="hotkey"):
        if self.popup.isVisible() or QApplication.activeModalWidget():
            return
        self.target = target
        self.host = target.host if target else self.editor.currentData()
        pos = QCursor.pos()
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        origin = screen.geometry().topLeft()
        point = origin + (pos - origin) * screen.devicePixelRatio()
        self.popup.summon(
            point.x(),
            point.y(),
            initial_text="\\" if mode == "backslash" else "",
            opened_via_backslash=mode == "backslash",
            opened_via_dollar=mode == "dollar",
        )

    def _literal(self, text):
        QApplication.clipboard().setText(text)
        self._paste()

    def _submit(self, latex, mode, _ctx):
        try:
            if mode == "numbered":
                self._export(latex)
                return
            data = equation_mime(latex, self.config, mode == "display", self.host)
            QApplication.clipboard().setMimeData(data)
            self._paste()
        except Exception as exc:
            _log.exception("Equation conversion failed")
            QMessageBox.warning(self, "WordTeX", str(exc))
            self.summon(self.target)
            self.popup.editor.setText(latex)

    def _export(self, latex):
        content = equation_docx(latex, self.config)
        name, _ = QFileDialog.getSaveFileName(self, "WordTeX", "WordTeX.docx", "Word (*.docx)")
        if name:
            output = QSaveFile(name)
            if (
                not output.open(QIODevice.WriteOnly)
                or output.write(content) != len(content)
                or not output.commit()
            ):
                raise OSError(output.errorString())
            self.status.setText(name)

    def _paste(self):
        target, self.target = self.target, None
        clipboard = QApplication.clipboard()
        content = clipboard.mimeData()

        def attempt(retries):
            if clipboard.mimeData() is not content or self.popup.isVisible():
                return
            if target and self.shortcuts and self.shortcuts.paste(target):
                return
            if target and retries and self.shortcuts and self.shortcuts.has_xtest:
                QTimer.singleShot(50, lambda: attempt(retries - 1))
                return
            msg = self._text("已复制，请在文档中按 Ctrl+V 粘贴。", "Copied. Press Ctrl+V in your document.")
            self.status.setText(msg)
            if target or not self.isVisible() or self.isMinimized():
                if self.tray.isVisible():
                    self.tray.showMessage("WordTeX", msg)
                else:
                    self.present()

        attempt(6)

    def open_settings(self):
        if self.settings is None:
            from wordtex.ui.settings_dialog import SettingsDialog

            self.settings = SettingsDialog(
                self.config,
                self._apply,
                on_batch_font_cb=None,
                usage_store=self.usage,
                on_diag_cb=self._diagnostics,
                parent=self,
            )
        self.settings.present_without_flash()

    def _diagnostics(self):
        return {
            "rows": [
                ("Qt", QApplication.platformName(), True),
                (
                    "X11",
                    self._text("快捷键", "Shortcuts")
                    if self.shortcuts
                    else self._text("手动粘贴", "Manual paste"),
                    True,
                ),
                (
                    "XTEST",
                    self._text("自动粘贴", "Auto paste")
                    if self.shortcuts and self.shortcuts.has_xtest
                    else "Ctrl+V",
                    True,
                ),
            ]
        }

    def shutdown(self):
        if self.shortcuts:
            self.shortcuts.close()
        if self.settings:
            self.settings.cancel_background_work()
        self.tray.hide()
        self.popup.shutdown()

    def closeEvent(self, event):
        QApplication.quit()
        super().closeEvent(event)


def run_linux(app: QApplication, popup: bool = False) -> int:
    """Route repeat launches (including a desktop shortcut to --popup) to this session."""
    runtime = QStandardPaths.writableLocation(QStandardPaths.RuntimeLocation)
    path = str(Path(runtime) / "wordtex.sock")
    lock = QLockFile(path + ".lock")
    if not lock.tryLock(0):
        sock = QLocalSocket()
        sock.connectToServer(path)
        if not sock.waitForConnected(1000):
            _log.error("Cannot contact running WordTeX instance")
            return 1
        sock.write(b"popup" if popup else b"show")
        sock.waitForBytesWritten(1000)
        sock.disconnectFromServer()
        return 0

    app.setQuitOnLastWindowClosed(False)
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    QLocalServer.removeServer(path)
    if not server.listen(path):
        _log.error("Cannot start local server: %s", server.errorString())
        return 1
    controller = LinuxApp()

    def activate():
        sock = server.nextPendingConnection()
        if sock is None:
            return
        if sock.bytesAvailable() or sock.waitForReadyRead(200):
            if bytes(sock.read(16)) == b"popup":
                controller.summon()
            else:
                controller.present()
        sock.disconnectFromServer()
        sock.deleteLater()

    server.newConnection.connect(activate)
    app.aboutToQuit.connect(controller.shutdown)
    if popup:
        controller.summon()
    else:
        controller.present()
    try:
        return app.exec_()
    finally:
        server.close()
        lock.unlock()
