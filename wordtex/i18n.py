"""Lightweight, zero-dependency internationalization (i18n) for WordTeX.

Default language is Simplified Chinese (``zh_CN``). Switching to English (``en_US``)
translates the Settings Center, Formula Input Popup, embedded completion list,
diagnostics rows, and updater feedback without mutating canonical config keys or
macro categories stored in ``config.json``.
"""

from __future__ import annotations

import re
import sys
from typing import Dict, List, Sequence, Tuple

DEFAULT_LANGUAGE = "zh_CN"

SUPPORTED_LANGUAGES: Tuple[Tuple[str, str], ...] = (
    ("zh_CN", "简体中文"),
    ("en_US", "English"),
)


def normalize_language(value: object) -> str:
    """Normalize any user/config language tag to ``'zh_CN'`` or ``'en_US'``."""
    raw = str(value or "").strip().lower().replace("-", "_")
    if raw in ("en", "en_us", "en_gb", "english"):
        return "en_US"
    if raw in ("zh", "zh_cn", "zh_hans", "zh_sg", "chinese"):
        return "zh_CN"
    return DEFAULT_LANGUAGE


STRINGS: Dict[str, Dict[str, str]] = {
    "zh_CN": {
        # Settings window shell & navigation
        "settings.window_title": "WordTeX 设置中心",
        "settings.status_default": "✓ 所有更改自动实时生效，无需手动保存或重启 Word。",
        "settings.status_applied": "✓ 设置更改已自动实时生效。",
        "settings.status_reset_done": "✓ 已恢复全部默认设置并实时生效。",
        "settings.status_save_failed": "设置已在本次运行中生效，但未能保存：{exc}",
        "settings.status_macro_partial": "! {err}宏表的更改尚未保存，其他设置已生效。",
        "settings.nav.general": "常规与输入",
        "settings.nav.typography": "字体与排版",
        "settings.nav.macros": "自定义宏",
        "settings.nav.shortcuts": "快捷键与诊断",
        "settings.nav.about": "关于与更新",
        "settings.nav.about_badge": "关于与更新  •",
        "settings.btn.reset_all": "恢复默认",
        "settings.btn.done": "完成",
        "settings.dlg.reset_title": "恢复默认设置",
        "settings.dlg.reset_body": "确定将界面皮肤、触发按键、排版参数与自定义宏全部恢复为推荐默认值吗？",
        "settings.dlg.save_failed_title": "设置未能保存",
        "settings.dlg.autostart_failed_title": "开机自启设置失败",
        "settings.dlg.autostart_failed_body": "无法写入系统启动项，WordTeX 可能不会随系统启动。",
        "settings.autostart.no_persist": "开机自启设置未写入系统（当前窗口不保存设置）。",
        "settings.autostart.ok": "✓ 开机自启设置已实时生效。",
        "settings.autostart.fail": "! 开机自启设置失败：无法写入系统启动项。",
        # Page 1: General & Input
        "general.title": "常规与输入",
        "general.subtitle": "切换经典界面皮肤，配置触发按键、编辑快捷键与输入辅助选项。",
        "general.skin_title": "Word 公式输入框皮肤",
        "general.skin_selected": "已选：{name}",
        "general.language_title": "界面语言",
        "general.language_subtitle": "切换设置中心与公式输入框的显示语言（立即生效，默认简体中文）",
        "general.trigger_title": "公式唤起方式",
        "general.trigger_subtitle": r"仅在 Word 正文生效；连按两次触发键（\ 或 $）输出原字符",
        "general.trigger.backslash": r"直接按 \ 键唤起 (推荐)",
        "general.trigger.dollar": "按 $ 键唤起 (Markdown 风格)",
        "general.trigger.hotkey": "仅通过快捷键唤起",
        "general.edit_hotkey_title": "唤起 / 二次编辑快捷键",
        "general.edit_hotkey_subtitle": "光标位于已有公式内按此键可无损还原 LaTeX 二次编辑，其他位置则新建公式",
        "general.macro_expand_title": "自定义宏展开时机",
        "general.macro_expand_subtitle": r"可选输 \aa 后自动展开为 \alpha、仅 Tab 展开，或不展开（输入框保留简写，预览与上屏自动转换）",
        "general.theme_title": "设置界面外观",
        "general.theme_subtitle": "切换设置中心窗口的明色或暗色外观",
        "general.theme.light": "明色模式 (清爽浅色)",
        "general.theme.dark": "暗色模式 (深色沉浸)",
        "general.preview_title": "实时公式渲染预览",
        "general.preview_subtitle": "输入公式后自动展开实时排版预览，空态自动收起保持小巧",
        "general.autopair_title": "括号自动配对与选区包裹",
        "general.autopair_subtitle": "输入 { 自动补全 }；选中表达式按 /、{、(、[ 自动包裹为分式或括号",
        "general.autostart_title": "开机自动启动",
        "general.autostart_subtitle": "登录系统时静默常驻托盘，打开 Word 即可直接输入公式",
        # Page 2: Typography
        "typo.title": "字体与排版",
        "typo.subtitle": "配置 OpenType 数学字体、字号比例、论文自动编号及双向批量转换。",
        "typo.font_title": "默认 LaTeX 数学字体",
        "typo.font_subtitle": "Latin Modern Math 还原经典 TeX 字形；STIX Two Math 适合搭配 Times 正文",
        "typo.font_installed_suffix": " (已安装)",
        "typo.font_preview_tag": "字形实时预览",
        "typo.font_preview_specimen_tag": "字体样张",
        "typo.font_preview_fallback_tag": "回退预览",
        "typo.font_installed_badge": "✓ 系统已安装",
        "typo.font_installed_tip": "{font} 已安装，Word 可直接使用该字体排版",
        "typo.font_install_btn": "一键免权限安装",
        "typo.font_install_tip": "当前未安装内置字体 {font}，左侧为回退字体预览；点击免权限一键安装，无需重启 Word",
        "typo.font_download_btn": "下载并安装",
        "typo.font_download_tip": "当前未安装 {font}，左侧为回退字体预览；点击从 CTAN 镜像免权限下载并安装（无需重启 Word）",
        "typo.font_download_specimen_tip": "当前未安装 {font}，左侧为该字体的真实样张预览；点击从 CTAN 镜像免权限下载并安装（无需重启 Word）",
        "typo.font_downloading_btn": "下载中...",
        "typo.font_downloading_pct": "下载中 {pct}%",
        "typo.font_cancel_btn": "取消",
        "typo.font_cancelling": "正在取消字体下载...",
        "typo.font_download_cancelled": "已取消下载字体。",
        "typo.font_refresh_btn": "↻",
        "typo.font_refresh_tip": "重新扫描系统已安装的数学字体并刷新预览",
        "typo.font_refreshed": "✓ 已刷新数学字体列表（检测到 {count} 款已安装字体）",
        "typo.font_download_started": "正在从 CTAN 镜像下载 {font} ...",
        "typo.font_download_ok": "已下载并安装 {font}（无需重启 Word，立即生效）",
        "typo.font_download_fail": "下载 {font} 失败：{err}",
        "typo.font_missing_badge": "未安装 · 自动回退",
        "typo.font_missing_tip": "当前系统尚未检测到 {font}，Word 将自动回退默认数学字体",
        "typo.font_install_err_title": "安装字体提示",
        "typo.font_size_title": "公式默认字号",
        "typo.font_size_subtitle": "默认 12 pt（小四号）；选“跟随当前段落字号”则自动继承正文大小",
        "typo.display_style_title": "行内公式强制使用展式尺寸 (Display Style)",
        "typo.display_style_subtitle": r"默认关闭（推荐）：遵循 LaTeX 论文规范，行内用紧凑小字型不撑乱行距，行间自动用舒展大字型；个别行内分式可用 \dfrac 单独放大",
        "typo.numbering_title": "论文右编号公式样式",
        "typo.numbering_subtitle": r"自适应单栏、双栏与表格列宽；输入框键入 \ref 可快速插入公式交叉引用",
        "typo.numbering.paren": "连续圆括号：(1), (2), (3)",
        "typo.numbering.chapter_hyphen": "章号连字符：(1-1), (1-2), (2-1)",
        "typo.numbering.chapter_dot": "章号圆点：(1.1), (1.2), (2.1)",
        "typo.numbering.bracket": "连续方括号：[1], [2], [3]",
        "typo.unify_title": "统一当前文档公式字体",
        "typo.unify_subtitle": "将当前活动 Word 文档中的所有公式统一替换为上方所选字体，支持单次 Ctrl + Z 撤销。",
        "typo.unify_btn": "应用到当前文档",
        "typo.convert_title": "批量转换选中文本中的 LaTeX 公式",
        "typo.convert_subtitle": r"自动识别 Word 选区（未选则扫描全文）中粘贴自 AI / Markdown 的 $...$、$$...$$、\(...\)、\[...\] 并转为原生公式。",
        "typo.convert_btn": "转换选中 / 全文",
        "typo.export_title": "反向导出选中内容为 LaTeX / Markdown",
        "typo.export_subtitle": r"将 Word 选区中的图文与原生公式（含编号公式 \tag）无损提取为 $...$ / $$...$$ 文本并复制到剪贴板。",
        "typo.export_btn": "复制为 LaTeX",
        # Page 3: Custom Macros
        "macros.title": "自定义宏",
        "macros.subtitle": r"按类别管理缩写宏（已预置 104 个零冲突希腊字母、上下标、单位矢量与数学符号速写），自动加入 \ 补全列表并实时生效。",
        "macros.cat_all": "全部",
        "macros.search_placeholder": r"搜索宏或展开式，如 \aa / \sr",
        "macros.btn_add": "+ 新增",
        "macros.btn_del": "删除",
        "macros.btn_import": "导入",
        "macros.btn_import_tip": "从 JSON 文件导入并合并自定义宏（兼容含分类包与纯映射）",
        "macros.btn_export": "导出",
        "macros.btn_export_tip": "将当前列表中的自定义宏与分类导出为 JSON 文件",
        "macros.btn_reset": "恢复默认",
        "macros.col_cmd": "缩写命令",
        "macros.col_exp": "展开 LaTeX",
        "macros.col_preview": "预览",
        "macros.col_cat": "分类 (双击修改)",
        "macros.err_prefix": "自定义宏名 `{cmd}` 必须以反斜杠 `\\` 开头。",
        "macros.err_empty_exp": "自定义宏 `{cmd}` 的展开内容不能为空。",
        "macros.err_duplicate": "自定义宏名 `{cmd}` 重复，请修改或删除重复行。",
        "macros.dlg_fmt_title": "宏格式提示",
        "macros.dlg_fmt_body_save": "{err}\n\n宏表的更改尚未保存，其他设置不受影响。",
        "macros.dlg_fmt_body_import": "{err}\n\n请先修正或删除该行，再导入。",
        "macros.dlg_import_title": "导入 WordTeX 宏配置文件",
        "macros.dlg_export_title": "导出 WordTeX 宏配置文件",
        "macros.dlg_file_filter": "JSON 宏文件 (*.json)",
        "macros.import_ok": "✓ 已导入并合并 {count} 条自定义宏（已实时生效）。",
        "macros.import_fail_title": "导入宏失败",
        "macros.import_fail_body": "无法解析所选 JSON 文件：{exc}",
        "macros.export_ok": "已导出 {count} 条宏及分类至 {name}",
        "macros.export_fail_title": "导出宏失败",
        "macros.export_fail_body": "写入文件失败：{exc}",
        # Page 4: Shortcuts & Diagnostics
        "diag.title": "快捷键与诊断",
        "diag.subtitle": "查看常用公式按键速查、运行环境与 UIPI 权限自检，以及配置文件位置管理。",
        "diag.scope.word_body": "Word 正文",
        "diag.scope.empty_box": "空框再按",
        "diag.scope.selected": "选中后按",
        "diag.shortcut.1": "在光标处弹出极简公式框（自动切换输入法英文模式）",
        "diag.shortcut.2": r"关闭公式框并在 Word 原样输出 \ 或中文顿号 、",
        "diag.shortcut.3": "光标位于公式内则无损还原 LaTeX 二次编辑；否则新建",
        "diag.shortcut.4": "接受补全项，或在 {} 空位及矩阵单元格之间前后跳转",
        "diag.shortcut.5": r"选中表达式后快速包裹为分式 \frac{选中}{□} 或成对括号",
        "diag.shortcut.6": r"翻阅最近历史公式 / 复制当前公式为 $...$ LaTeX 源码",
        "diag.shortcut.7": r"收藏常用公式 (输 \fav 调用) / 误关后恢复上次草稿",
        "diag.shortcut.8": "在当前光标处插入行内公式 (Inline)",
        "diag.shortcut.9": "插入独占一行的居中行间公式 (Display)",
        "diag.shortcut.10": "插入居中且带右侧自动递增编号的论文公式",
        "diag.env_title": "运行环境与权限自检",
        "diag.btn_open_log": "打开日志",
        "diag.btn_copy_report": "复制诊断报告",
        "diag.btn_refresh": "重新检测",
        "diag.cfg_title": "配置数据位置与迁移",
        "diag.cfg_tag_local": "（安装路径下默认目录）",
        "diag.cfg_tag_custom": "（自定义迁移目录）",
        "diag.cfg_current": "当前目录：{path} {tag}",
        "diag.btn_restore_local": "迁回安装目录",
        "diag.btn_migrate": "迁移配置...",
        "diag.btn_open_dir": "打开目录",
        "diag.dir_label_config": "配置目录",
        "diag.dir_label_app": "程序目录",
        "diag.dir_label_default": "目录",
        "diag.dlg_pick_dir": "选择新的 WordTeX 配置存放目录",
        "diag.err_migrate_title": "配置迁移失败",
        "diag.err_restore_title": "迁回安装目录失败",
        "diag.err_save_before_migrate": "当前设置无法保存，已取消迁移：\n{exc}",
        "diag.err_usage_before_migrate": "历史与收藏无法保存，已取消迁移。详情请查看日志。",
        "diag.dlg_existing_title": "发现已有配置",
        "diag.dlg_existing_body": (
            "所选目录中已存在 WordTeX 数据：\n{dest}\n\n"
            "选“是(Yes)”直接加载该目录中的已有配置；\n"
            "选“否(No)”用当前配置替换它（原文件会备份为 .bak）。"
        ),
        "diag.err_save_new_dir": "当前设置未能保存到新目录：{exc}",
        "diag.err_usage_new_dir": "历史与收藏未能保存到新目录，详情请查看日志。",
        "diag.err_check_row_label": "运行诊断",
        "diag.err_check_row_value": "检测异常：{exc}",
        "diag.err_open_dir_title": "无法打开{label}",
        "diag.err_open_dir_missing": "{label}不存在或暂时无法访问：\n{path}",
        "diag.err_open_dir_failed": "打开{label}失败：\n{path}\n\n{exc}",
        "diag.log_opened": "已打开日志：{name}",
        "diag.log_missing_parent": "日志文件尚未生成（当前尚无记录），已打开所在目录。",
        "diag.log_missing_created": "日志文件尚未生成，已打开配置目录。",
        "diag.log_open_failed": "无法打开日志：{exc}",
        "diag.report_copied": "✓ 已复制诊断报告（用户名、用户目录和公式命令已隐藏）。提交 Issue 前请先检查内容。",
        "diag.report_copy_failed": "无法访问系统剪贴板，请稍后重试。",
        # Page 5: About & Updates
        "about.title": "关于与更新",
        "about.subtitle": "WordTeX v{version} · 查看版本更新、项目信息、开源许可与赞赏支持。",
        "about.hero_sub": "TeX your Word · 原生 Word LaTeX 公式输入助手",
        "about.btn_check": "检查更新",
        "about.btn_checking": "检测中...",
        "about.btn_recheck": "重新检查",
        "about.btn_download": "立即下载升级",
        "about.btn_cancel_download": "取消下载",
        "about.btn_install": "立即安装升级",
        "about.btn_install_waiting": "继续安装升级 •",
        "about.btn_releases": "前往 Releases",
        "about.status_idle": "查询 GitHub Releases 最新版本，升级自动保留全部配置与宏。",
        "about.status_checking": "正在连接 GitHub Releases 检查最新版本...",
        "about.status_cancelling": "正在取消下载...",
        "about.status_up_to_date": "✓ 当前已是最新版本 (v{version})",
        "about.status_pub_date": " · 发布于 {date}",
        "about.status_manual_suffix": "（请前往 Releases 手动下载）",
        "about.status_footer_found": "发现新版本 WordTeX v{version}，可在“关于与更新”中一键升级。",
        "about.status_preparing": "正在准备下载 {name} ...",
        "about.status_dl_pct": "正在下载更新 {pct}%（{dl} / {total}）...",
        "about.status_dl_unknown": "正在下载更新（已接收 {dl}）...",
        "about.status_dl_ready": "✓ {msg}，点击“立即安装升级”即可自动完成更新并重启。",
        "about.status_waiting_install": "● 安装包已下载并通过 SHA-256 校验，等待确认后即可安装。",
        "about.notify_dl_failed": "WordTeX 更新下载失败",
        "about.notify_dl_ready_title": "WordTeX 更新已下载",
        "about.notify_dl_ready_body": "打开设置中心的“关于与更新”页，点击“立即安装升级”即可完成更新。",
        "about.auto_update_title": "后台自动检查更新",
        "about.auto_update_subtitle": "每天静默检测一次新版本，每个版本仅在托盘轻提醒一次，不弹窗打断写作",
        "about.edition_row_title": "当前运行版本 · {edition}",
        "about.btn_open_dir": "打开目录",
        "about.repo_title": "项目主页与源码仓库",
        "about.btn_visit_repo": "访问仓库",
        "about.issues_title": "问题反馈与功能建议",
        "about.issues_subtitle": "遇到异常排版或兼容问题欢迎通过 GitHub Issues 提交",
        "about.btn_issues": "反馈问题",
        "about.gpl_title": "GNU GPL v3.0 开源协议 ({spdx})",
        "about.gpl_subtitle": "自由使用、修改与再分发；创作的 Word 文档著作权完全归作者所有。",
        "about.btn_view_gpl": "查看协议",
        "about.gpl_dialog_title": "开源许可协议 — {spdx}",
        "about.font_lic_title": "随附字体与第三方依赖",
        "about.btn_view_font_lic": "字体许可",
        "about.font_lic_dialog_title": "随附字体授权说明 — Latin Modern Math",
        "about.sponsor_title": "赞赏与支持",
        "about.sponsor_desc": "WordTeX 是完全免费且开源的项目。如果它帮你节省了写论文、排公式的时间，欢迎点一个 Star，或微信扫码请作者喝杯咖啡，感谢支持！",
        "about.btn_star": "前往点 Star",
        "about.btn_zoom_qr": "放大赞赏码",
        "about.qr_tip": "点击放大赞赏码",
        "about.qr_caption": "微信扫码赞赏",
        "about.qr_fallback": "赞赏码",
        "about.qr_dialog_title": "赞赏与支持 — WordTeX",
        "about.qr_dialog_heading": "感谢支持 WordTeX",
        "about.qr_dialog_sub": "微信扫码请作者喝杯咖啡 · 开源项目持续维护中",
        "about.btn_close": "关闭",
        "about.upgrade_confirm_title": "确认升级 WordTeX",
        "about.upgrade_latest_label": "最新版本",
        "about.upgrade_confirm_src": (
            "安装包（{ver}）已下载并通过 SHA-256 完整性校验。\n\n"
            "检测到当前运行于源码仓库目录，为避免覆盖开发代码，升级将安装至：\n{target}\n\n"
            "是否立即安装并重启 WordTeX？"
        ),
        "about.upgrade_confirm_inplace": (
            "WordTeX {ver} 已下载并通过 SHA-256 完整性校验。\n\n"
            "目标目录：{target}\n"
            "升级过程将保留全部个人配置、皮肤、自定义宏与迁移目录。\n\n"
            "是否立即退出当前版本并完成原地升级？"
        ),
        "about.upgrade_launch_fail_title": "启动升级失败",
        "about.upgrade_launching_hint": "正在启动原地升级程序，WordTeX 将自动重启...",
        # Formula Input Popup
        "popup.placeholder": r"输入 LaTeX，如 \frac{a}{b} ...",
        "popup.pin_tooltip": r"收藏 / 取消收藏当前公式 (Ctrl + D)，输入 \fav 快速调用",
        "popup.btn_inline": "Enter 行内",
        "popup.btn_inline_tip": "按 Enter 键（或点击）：在光标处插入紧凑行内公式",
        "popup.btn_display": "Ctrl+Enter 行间",
        "popup.btn_display_tip": "按 Ctrl + Enter 键（或点击）：插入独占一行的居中行间公式",
        "popup.btn_numbered": "Ctrl+Shift+Enter 编号",
        "popup.btn_numbered_tip": "按 Ctrl + Shift + Enter 键（或点击）：插入居中且右侧自动递增编号的行间公式",
        "popup.badge_reedit": "编辑",
        "popup.badge_reedit_numbered": "编辑·编号",
        "popup.hint_default": "Tab 补全 · Esc",
        "popup.hint_backslash": r"Tab 补全 · \\ 原字 · Esc",
        "popup.hint_dollar": "Tab 补全 · $$ 原字 · Esc",
        "popup.hint_draft": "Ctrl+Z 恢复草稿 · Esc",
        "popup.hint_draft_restored": "已恢复上次草稿 ✓ · Enter 上屏",
        "popup.hint_pinned": r"已收藏 ★ · \fav",
        "popup.hint_unpinned": "已取消收藏",
        "popup.hint_pin_save_failed": "收藏更改未能保存到磁盘",
        "popup.hint_copied": "已复制 LaTeX ✓",
        "popup.preview_hint_prefix": "提示：{err}",
        "popup.xref_symbol": "引用",
        "popup.xref_detail_fallback": "交叉引用 {label}",
        "popup.xref_category": "交叉引用",
        "popup.fav_detail": "收藏公式：{short}",
        "popup.fav_category": "收藏夹",
        "popup.draft_detail": "恢复未完草稿：{short}",
        "popup.draft_category": "草稿恢复",
        "popup.tabstop_hint": "Tab 下一空位 ({cur}/{total})",
    },
    "en_US": {
        # Settings window shell & navigation
        "settings.window_title": "WordTeX Settings",
        "settings.status_default": "✓ All changes apply instantly — no manual save or Word restart needed.",
        "settings.status_applied": "✓ Settings applied immediately.",
        "settings.status_reset_done": "✓ All defaults restored and applied.",
        "settings.status_save_failed": "Applied for this session, but could not save: {exc}",
        "settings.status_macro_partial": "! {err} Macro changes not saved; other settings applied.",
        "settings.nav.general": "General & Input",
        "settings.nav.typography": "Fonts & Layout",
        "settings.nav.macros": "Custom Macros",
        "settings.nav.shortcuts": "Shortcuts & Health",
        "settings.nav.about": "About & Updates",
        "settings.nav.about_badge": "About & Updates  •",
        "settings.btn.reset_all": "Reset Defaults",
        "settings.btn.done": "Done",
        "settings.dlg.reset_title": "Reset to Defaults",
        "settings.dlg.reset_body": "Restore skin, trigger keys, typography options, and custom macros to recommended defaults?",
        "settings.dlg.save_failed_title": "Could Not Save Settings",
        "settings.dlg.autostart_failed_title": "Startup Option Failed",
        "settings.dlg.autostart_failed_body": "Could not write the Windows startup entry. WordTeX may not launch automatically.",
        "settings.autostart.no_persist": "Startup setting was not written (this window does not persist settings).",
        "settings.autostart.ok": "✓ Startup setting applied.",
        "settings.autostart.fail": "! Failed to update Windows startup entry.",
        # Page 1: General & Input
        "general.title": "General & Input",
        "general.subtitle": "Choose a classic popup skin and configure trigger keys, shortcuts, and input helpers.",
        "general.skin_title": "Word Formula Popup Skin",
        "general.skin_selected": "Selected: {name}",
        "general.language_title": "Display Language",
        "general.language_subtitle": "Switch language for Settings and the formula popup (applies instantly, default Chinese)",
        "general.trigger_title": "Popup Trigger Mode",
        "general.trigger_subtitle": r"Active in Word body only; press the trigger key (\ or $) twice to type it literally",
        "general.trigger.backslash": r"Press \ directly (Recommended)",
        "general.trigger.dollar": "Press $ (Markdown style)",
        "general.trigger.hotkey": "Shortcut key only",
        "general.edit_hotkey_title": "Summon / Re-edit Shortcut",
        "general.edit_hotkey_subtitle": "Inside an equation, restores LaTeX for lossless re-editing; elsewhere opens a new formula",
        "general.macro_expand_title": "Macro Expansion Mode",
        "general.macro_expand_subtitle": r"Expand \aa → \alpha automatically, on Tab only, or keep shorthand until preview/insert",
        "general.theme_title": "Settings Appearance",
        "general.theme_subtitle": "Switch Settings window between light and dark themes",
        "general.theme.light": "Light Mode",
        "general.theme.dark": "Dark Mode",
        "general.preview_title": "Live Formula Preview",
        "general.preview_subtitle": "Expand a live preview while typing and collapse smoothly when empty",
        "general.autopair_title": "Auto-pair Braces & Selection Wrap",
        "general.autopair_subtitle": "Type { to insert }; select text and press /, {, (, or [ to wrap as fraction or delimiters",
        "general.autostart_title": "Launch at Windows Startup",
        "general.autostart_subtitle": "Start quietly in the system tray so WordTeX is ready whenever Word opens",
        # Page 2: Typography
        "typo.title": "Fonts & Layout",
        "typo.subtitle": "Configure OpenType math fonts, sizing, equation numbering, and batch document tools.",
        "typo.font_title": "Default LaTeX Math Font",
        "typo.font_subtitle": "Latin Modern Math matches classic TeX glyphs; STIX Two Math pairs well with Times text",
        "typo.font_installed_suffix": " (Installed)",
        "typo.font_preview_tag": "Live Glyph Preview",
        "typo.font_preview_specimen_tag": "Specimen Preview",
        "typo.font_preview_fallback_tag": "Fallback Preview",
        "typo.font_installed_badge": "✓ Installed",
        "typo.font_installed_tip": "{font} is installed and ready to use in Word",
        "typo.font_install_btn": "Install Font",
        "typo.font_install_tip": "Bundled font {font} is not installed (showing fallback preview). Click to install without admin rights or Word restart",
        "typo.font_download_btn": "Download & Install",
        "typo.font_download_tip": "{font} is not installed (showing fallback preview). Click to download and install from CTAN mirror without admin rights",
        "typo.font_download_specimen_tip": "{font} is not installed (showing real font specimen). Click to download and install from CTAN mirror without admin rights",
        "typo.font_downloading_btn": "Downloading...",
        "typo.font_downloading_pct": "Downloading {pct}%",
        "typo.font_cancel_btn": "Cancel",
        "typo.font_cancelling": "Cancelling font download...",
        "typo.font_download_cancelled": "Font download cancelled.",
        "typo.font_refresh_btn": "↻",
        "typo.font_refresh_tip": "Rescan installed math fonts and refresh previews",
        "typo.font_refreshed": "✓ Math font list refreshed ({count} installed font(s) detected)",
        "typo.font_download_started": "Downloading {font} from CTAN mirror...",
        "typo.font_download_ok": "Downloaded and installed {font} (ready immediately, no Word restart needed)",
        "typo.font_download_fail": "Failed to download {font}: {err}",
        "typo.font_missing_badge": "Not installed · Fallback",
        "typo.font_missing_tip": "{font} was not detected; Word will fall back to the default math font",
        "typo.font_install_err_title": "Font Installation",
        "typo.font_size_title": "Default Equation Size",
        "typo.font_size_subtitle": "Default 12 pt; choose 'Follow paragraph size' to match surrounding body text",
        "typo.display_style_title": "Force Display Style in Inline Equations",
        "typo.display_style_subtitle": r"Off by default (recommended): keeps inline spacing compact while display equations stay full-size; use \dfrac to enlarge individual fractions",
        "typo.numbering_title": "Right-Aligned Numbering Style",
        "typo.numbering_subtitle": r"Adapts to single/two-column and table widths; type \ref in popup to insert cross-references",
        "typo.numbering.paren": "Parentheses: (1), (2), (3)",
        "typo.numbering.chapter_hyphen": "Chapter hyphen: (1-1), (1-2), (2-1)",
        "typo.numbering.chapter_dot": "Chapter dot: (1.1), (1.2), (2.1)",
        "typo.numbering.bracket": "Brackets: [1], [2], [3]",
        "typo.unify_title": "Unify Equation Font in Active Document",
        "typo.unify_subtitle": "Apply the selected math font to every equation in the active Word document (single Ctrl+Z undo).",
        "typo.unify_btn": "Apply to Document",
        "typo.convert_title": "Batch Convert LaTeX Text to Native Equations",
        "typo.convert_subtitle": r"Detect $...$, $$...$$, \(...\), \[...\] in selection (or full document) and convert to native Word equations.",
        "typo.convert_btn": "Convert Selection / Doc",
        "typo.export_title": "Export Selection to LaTeX / Markdown",
        "typo.export_subtitle": r"Extract text and native equations (including \tag numbers) as $...$ / $$...$$ and copy to clipboard.",
        "typo.export_btn": "Copy as LaTeX",
        # Page 3: Custom Macros
        "macros.title": "Custom Macros",
        "macros.subtitle": r"Manage shorthand macros by category (104 conflict-free presets for Greek, scripts, unit vectors & symbols), synced to \ completion.",
        "macros.cat_all": "All",
        "macros.search_placeholder": r"Search macro or expansion, e.g. \aa / \sr",
        "macros.btn_add": "+ Add",
        "macros.btn_del": "Delete",
        "macros.btn_import": "Import",
        "macros.btn_import_tip": "Import and merge custom macros from a JSON file (supports bundles or flat maps)",
        "macros.btn_export": "Export",
        "macros.btn_export_tip": "Export current macros and categories to a JSON file",
        "macros.btn_reset": "Defaults",
        "macros.col_cmd": "Command",
        "macros.col_exp": "LaTeX Expansion",
        "macros.col_preview": "Preview",
        "macros.col_cat": "Category (dbl-click)",
        "macros.err_prefix": "Macro name `{cmd}` must start with a backslash `\\`.",
        "macros.err_empty_exp": "Expansion for macro `{cmd}` cannot be empty.",
        "macros.err_duplicate": "Duplicate macro name `{cmd}`. Rename or delete the duplicate row.",
        "macros.dlg_fmt_title": "Macro Format",
        "macros.dlg_fmt_body_save": "{err}\n\nMacro table changes were not saved; other settings are unaffected.",
        "macros.dlg_fmt_body_import": "{err}\n\nPlease fix or remove that row before importing.",
        "macros.dlg_import_title": "Import WordTeX Macro Config",
        "macros.dlg_export_title": "Export WordTeX Macro Config",
        "macros.dlg_file_filter": "JSON Macro Files (*.json)",
        "macros.import_ok": "✓ Imported and merged {count} custom macro(s) live.",
        "macros.import_fail_title": "Import Failed",
        "macros.import_fail_body": "Could not parse the selected JSON file: {exc}",
        "macros.export_ok": "Exported {count} macro(s) and categories to {name}",
        "macros.export_fail_title": "Export Failed",
        "macros.export_fail_body": "Could not write file: {exc}",
        # Page 4: Shortcuts & Diagnostics
        "diag.title": "Shortcuts & Health",
        "diag.subtitle": "Quick shortcut reference, runtime/UIPI diagnostics, and config directory management.",
        "diag.scope.word_body": "Word Body",
        "diag.scope.empty_box": "Empty Box",
        "diag.scope.selected": "Selected",
        "diag.shortcut.1": "Open compact formula popup at caret (switches IME to English)",
        "diag.shortcut.2": r"Close popup and insert a literal \ or pause mark in Word",
        "diag.shortcut.3": "Re-edit equation under caret losslessly, or create a new one",
        "diag.shortcut.4": "Accept completion, or jump between {} slots and matrix cells",
        "diag.shortcut.5": r"Wrap selection as fraction \frac{sel}{□} or matching delimiters",
        "diag.shortcut.6": "Cycle recent formula history / copy as $...$ LaTeX source",
        "diag.shortcut.7": r"Pin favorite (\fav) / recover last unsaved draft",
        "diag.shortcut.8": "Insert inline equation at caret (Inline)",
        "diag.shortcut.9": "Insert centered display equation on its own line (Display)",
        "diag.shortcut.10": "Insert numbered centered equation with auto-incrementing label",
        "diag.env_title": "Runtime & Permission Diagnostics",
        "diag.btn_open_log": "Open Log",
        "diag.btn_copy_report": "Copy Report",
        "diag.btn_refresh": "Re-check",
        "diag.cfg_title": "Config Directory & Migration",
        "diag.cfg_tag_local": "(default install folder)",
        "diag.cfg_tag_custom": "(custom migrated folder)",
        "diag.cfg_current": "Current folder: {path} {tag}",
        "diag.btn_restore_local": "Move Back",
        "diag.btn_migrate": "Migrate...",
        "diag.btn_open_dir": "Open Folder",
        "diag.dir_label_config": "Config folder",
        "diag.dir_label_app": "App folder",
        "diag.dir_label_default": "Folder",
        "diag.dlg_pick_dir": "Choose New WordTeX Config Directory",
        "diag.err_migrate_title": "Migration Failed",
        "diag.err_restore_title": "Restore Failed",
        "diag.err_save_before_migrate": "Current settings could not be saved; migration cancelled:\n{exc}",
        "diag.err_usage_before_migrate": "History and favorites could not be saved; migration cancelled. Check logs.",
        "diag.dlg_existing_title": "Existing Config Found",
        "diag.dlg_existing_body": (
            "WordTeX data already exists in:\n{dest}\n\n"
            "Click Yes to load the existing config from that folder;\n"
            "Click No to replace it with your current config (originals backed up as .bak)."
        ),
        "diag.err_save_new_dir": "Could not save current settings to the new folder: {exc}",
        "diag.err_usage_new_dir": "Could not save history and favorites to the new folder. Check logs.",
        "diag.err_check_row_label": "Diagnostics",
        "diag.err_check_row_value": "Check error: {exc}",
        "diag.err_open_dir_title": "Cannot Open {label}",
        "diag.err_open_dir_missing": "{label} does not exist or is unreachable:\n{path}",
        "diag.err_open_dir_failed": "Failed to open {label}:\n{path}\n\n{exc}",
        "diag.log_opened": "Opened log: {name}",
        "diag.log_missing_parent": "Log file not yet created (no entries yet); opened its folder.",
        "diag.log_missing_created": "Log file not yet created; opened config folder.",
        "diag.log_open_failed": "Could not open log: {exc}",
        "diag.report_copied": "✓ Diagnostic report copied (username, home folder, and formula commands redacted). Please review before posting.",
        "diag.report_copy_failed": "Could not access the clipboard. Please try again.",
        # Page 5: About & Updates
        "about.title": "About & Updates",
        "about.subtitle": "WordTeX v{version} · Updates, project info, open-source licenses, and support.",
        "about.hero_sub": "TeX your Word · Native Word LaTeX equation assistant",
        "about.btn_check": "Check Updates",
        "about.btn_checking": "Checking...",
        "about.btn_recheck": "Check Again",
        "about.btn_download": "Download Update",
        "about.btn_cancel_download": "Cancel",
        "about.btn_install": "Install & Restart",
        "about.btn_install_waiting": "Install Ready •",
        "about.btn_releases": "Open Releases",
        "about.status_idle": "Check GitHub Releases for updates; config and macros are preserved.",
        "about.status_checking": "Connecting to GitHub Releases...",
        "about.status_cancelling": "Cancelling download...",
        "about.status_up_to_date": "✓ You are up to date (v{version})",
        "about.status_pub_date": " · Released {date}",
        "about.status_manual_suffix": " (download manually from Releases)",
        "about.status_footer_found": "New version WordTeX v{version} available in About & Updates.",
        "about.status_preparing": "Preparing download for {name} ...",
        "about.status_dl_pct": "Downloading update {pct}% ({dl} / {total})...",
        "about.status_dl_unknown": "Downloading update ({dl} received)...",
        "about.status_dl_ready": "✓ {msg}. Click 'Install & Restart' to finish upgrading.",
        "about.status_waiting_install": "● Verified installer is ready and waiting; click 'Install Ready' to install.",
        "about.notify_dl_failed": "WordTeX Update Download Failed",
        "about.notify_dl_ready_title": "WordTeX Update Ready",
        "about.notify_dl_ready_body": "Open Settings → About & Updates and click 'Install & Restart' to finish.",
        "about.auto_update_title": "Check for Updates Automatically",
        "about.auto_update_subtitle": "Silently check once every 24h and send one tray reminder per version without popups",
        "about.edition_row_title": "Running Edition · {edition}",
        "about.btn_open_dir": "Open Folder",
        "about.repo_title": "Homepage & Source Repository",
        "about.btn_visit_repo": "Open Repo",
        "about.issues_title": "Issues & Feature Requests",
        "about.issues_subtitle": "Report rendering or compatibility issues via GitHub Issues",
        "about.btn_issues": "Report Issue",
        "about.gpl_title": "GNU GPL v3.0 License ({spdx})",
        "about.gpl_subtitle": "Free to use, modify, and redistribute; you own full copyright to your documents.",
        "about.btn_view_gpl": "View License",
        "about.gpl_dialog_title": "Open-Source License — {spdx}",
        "about.font_lic_title": "Bundled Font & Third-Party Notices",
        "about.btn_view_font_lic": "Font License",
        "about.font_lic_dialog_title": "Bundled Font License — Latin Modern Math",
        "about.sponsor_title": "Sponsor & Support",
        "about.sponsor_desc": "WordTeX is completely free and open source. If it saves you time writing papers or equations, consider starring the repo or buying the author a coffee via WeChat Pay!",
        "about.btn_star": "Star on GitHub",
        "about.btn_zoom_qr": "Enlarge QR",
        "about.qr_tip": "Click to enlarge sponsor QR code",
        "about.qr_caption": "WeChat Pay",
        "about.qr_fallback": "QR Code",
        "about.qr_dialog_title": "Support WordTeX",
        "about.qr_dialog_heading": "Thanks for Supporting WordTeX",
        "about.qr_dialog_sub": "Scan with WeChat to buy the author a coffee",
        "about.btn_close": "Close",
        "about.upgrade_confirm_title": "Confirm WordTeX Upgrade",
        "about.upgrade_latest_label": "latest version",
        "about.upgrade_confirm_src": (
            "Installer ({ver}) downloaded and passed SHA-256 verification.\n\n"
            "Running from a source checkout; to protect local code, upgrade will install to:\n{target}\n\n"
            "Install and restart WordTeX now?"
        ),
        "about.upgrade_confirm_inplace": (
            "WordTeX {ver} downloaded and passed SHA-256 verification.\n\n"
            "Target directory: {target}\n"
            "All settings, skins, custom macros, and migrated paths will be preserved.\n\n"
            "Exit and upgrade in place now?"
        ),
        "about.upgrade_launch_fail_title": "Upgrade Launch Failed",
        "about.upgrade_launching_hint": "Launching in-place upgrader; WordTeX will restart automatically...",
        # Formula Input Popup
        "popup.placeholder": r"Enter LaTeX, e.g. \frac{a}{b} ...",
        "popup.pin_tooltip": r"Pin / unpin formula (Ctrl + D), type \fav to recall",
        "popup.btn_inline": "Enter Inline",
        "popup.btn_inline_tip": "Press Enter (or click): insert compact inline equation at caret",
        "popup.btn_display": "Ctrl+Enter Display",
        "popup.btn_display_tip": "Press Ctrl + Enter (or click): insert centered display equation",
        "popup.btn_numbered": "Ctrl+Shift+Enter #",
        "popup.btn_numbered_tip": "Press Ctrl + Shift + Enter (or click): insert centered auto-numbered equation",
        "popup.badge_reedit": "Edit",
        "popup.badge_reedit_numbered": "Edit·#",
        "popup.hint_default": "Tab Complete · Esc",
        "popup.hint_backslash": r"Tab · \\ Literal · Esc",
        "popup.hint_dollar": "Tab · $$ Literal · Esc",
        "popup.hint_draft": "Ctrl+Z Draft · Esc",
        "popup.hint_draft_restored": "Draft restored ✓ · Enter",
        "popup.hint_pinned": r"Pinned ★ · \fav",
        "popup.hint_unpinned": "Unpinned",
        "popup.hint_pin_save_failed": "Could not save favorite",
        "popup.hint_copied": "Copied LaTeX ✓",
        "popup.preview_hint_prefix": "Hint: {err}",
        "popup.xref_symbol": "Ref",
        "popup.xref_detail_fallback": "Cross-ref {label}",
        "popup.xref_category": "Cross-reference",
        "popup.fav_detail": "Pinned: {short}",
        "popup.fav_category": "Favorites",
        "popup.draft_detail": "Recover draft: {short}",
        "popup.draft_category": "Draft",
        "popup.tabstop_hint": "Tab Next ({cur}/{total})",
    },
}


# The Linux controller shares the editor and settings, but offers a DOCX export
# in place of Word's numbered field and works without a COM selection.
if sys.platform == "linux":
    STRINGS["zh_CN"].update({
        "general.trigger_subtitle": "仅限 X11 文档窗口，连按两次触发键（\\ 或 $）输出原字符",
        "general.edit_hotkey_title": "新建公式快捷键",
        "general.edit_hotkey_subtitle": "X11 下在支持的文档窗口打开公式框",
        "typo.subtitle": "字体用于预览、WPS 和 DOCX。Writer 和 ONLYOFFICE 自行排版。",
        "typo.font_size_subtitle": "WPS 和 DOCX 默认使用 12 pt",
        "diag.subtitle": "查看公式快捷键、桌面环境及配置文件位置。",
        "diag.scope.word_body": "X11 文档窗口",
        "diag.shortcut.1": "在鼠标附近打开公式框",
        "diag.shortcut.2": "关闭公式框并输出触发字符",
        "diag.shortcut.3": "新建公式",
        "diag.shortcut.8": "提交行内样式公式",
        "diag.shortcut.9": "提交展式公式",
        "diag.shortcut.10": "导出可编辑公式到 DOCX",
        "about.hero_sub": "LibreOffice Writer · ONLYOFFICE · WPS 文字",
        "about.status_idle": "Linux 版请通过 Python 包管理器升级。",
        "popup.btn_inline_tip": "提交行内样式公式",
        "popup.btn_display": "Ctrl+Enter 展式",
        "popup.btn_display_tip": "使用展式排版，不自动另起一行",
        "popup.btn_numbered": "Ctrl+Shift+Enter DOCX",
        "popup.btn_numbered_tip": "导出包含可编辑公式的 DOCX 文件",
    })
    STRINGS["en_US"].update({
        "general.trigger_subtitle": "X11 document windows only. Press \\ or $ twice to type it literally.",
        "general.edit_hotkey_title": "New equation shortcut",
        "general.edit_hotkey_subtitle": "Open the popup in a supported X11 document window",
        "typo.subtitle": "Font selection applies to previews, WPS and DOCX. Writer and ONLYOFFICE use their own layout.",
        "typo.font_size_subtitle": "WPS and DOCX default to 12 pt.",
        "diag.subtitle": "Shortcuts, desktop environment and config location.",
        "diag.scope.word_body": "X11 document",
        "diag.shortcut.1": "Open the popup near the pointer",
        "diag.shortcut.2": "Close the popup and output the trigger character",
        "diag.shortcut.3": "New equation",
        "diag.shortcut.8": "Submit inline style",
        "diag.shortcut.9": "Submit display style",
        "diag.shortcut.10": "Export an editable equation to DOCX",
        "about.hero_sub": "LibreOffice Writer · ONLYOFFICE · WPS Writer",
        "about.status_idle": "Use your Python package manager to upgrade the Linux version.",
        "popup.btn_inline_tip": "Submit an inline-style equation",
        "popup.btn_display_tip": "Use display style on the current line",
        "popup.btn_numbered": "Ctrl+Shift+Enter DOCX",
        "popup.btn_numbered_tip": "Export an editable equation to a DOCX file",
    })


def tr(key: str, lang: str = DEFAULT_LANGUAGE, **kwargs: object) -> str:
    """Translate ``key`` for ``lang`` with safe fallback to ``zh_CN`` and ``key``."""
    code = normalize_language(lang)
    table = STRINGS.get(code) or STRINGS[DEFAULT_LANGUAGE]
    template = table.get(key)
    if template is None:
        template = STRINGS[DEFAULT_LANGUAGE].get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except Exception:
            return template
    return template


def btn_text(text: str) -> str:
    """Escape single ``&`` as ``&&`` so Qt ``QPushButton`` renders literal ampersands instead of mnemonics."""
    return text.replace("&", "&&")


_SKIN_NAMES_EN: Dict[str, str] = {
    "mono_light": "Pure White · Bold Frame (Default)",
    "warm_ivory": "Warm Ivory · Eye-Care",
    "oxford_navy": "Oxford Navy · Academic",
    "forest_sage": "Forest Sage · Classic",
    "bordeaux_ink": "Bordeaux Ink · Vintage",
    "nordic_slate": "Nordic Slate · Minimal",
    "mono_dark": "Obsidian Dark · Minimal",
    "midnight_slate": "Midnight Slate · Dark",
}

_SKIN_SHORT_EN: Dict[str, str] = {
    "mono_light": "Monochrome",
    "warm_ivory": "Warm Ivory",
    "oxford_navy": "Oxford Navy",
    "forest_sage": "Forest Sage",
    "bordeaux_ink": "Bordeaux",
    "nordic_slate": "Nordic Slate",
    "mono_dark": "Obsidian",
    "midnight_slate": "Midnight",
}


def skin_name(skin_id: str, fallback: str, lang: str = DEFAULT_LANGUAGE, short: bool = False) -> str:
    if normalize_language(lang) == "en_US":
        mapping = _SKIN_SHORT_EN if short else _SKIN_NAMES_EN
        return mapping.get(skin_id, fallback)
    return fallback


_MACRO_CAT_EN: Dict[str, str] = {
    "全部": "All",
    "希腊字母": "Greek",
    "上下标": "Scripts",
    "数集与字体": "Sets & Fonts",
    "微积分与导数": "Calculus",
    "数学符号": "Symbols",
    "常用算子": "Operators",
    "物理与化学": "Phys & Chem",
    "自定义": "Custom",
}

_MACRO_CAT_SHORT_ZH: Dict[str, str] = {
    "微积分与导数": "微积分",
}


def macro_category_label(category: str, lang: str = DEFAULT_LANGUAGE, short: bool = False) -> str:
    """Display label for a canonical Chinese macro category key."""
    if normalize_language(lang) == "en_US":
        return _MACRO_CAT_EN.get(category, category)
    if short:
        return _MACRO_CAT_SHORT_ZH.get(category, category)
    return category


def edit_hotkey_label(spec: str, fallback: str, lang: str = DEFAULT_LANGUAGE) -> str:
    if sys.platform == "linux":
        return fallback.split("(")[0].strip()
    if normalize_language(lang) == "en_US":
        if spec == "Ctrl+\\":
            return r"Ctrl + \ (Recommended, conflict-free)"
        if spec == "Alt+=":
            return "Alt + = (Overrides Word equation key)"
        return fallback.split("(")[0].strip()
    return fallback


def font_size_label(pt_val: float, fallback: str, lang: str = DEFAULT_LANGUAGE) -> str:
    if normalize_language(lang) == "en_US":
        if abs(pt_val) < 0.05:
            return "Follow paragraph size"
        if abs(pt_val - 12.0) < 0.05:
            return "12 pt (Recommended)"
        return f"{pt_val:g} pt"
    return fallback


def macro_expand_label(mode: str, fallback: str, lang: str = DEFAULT_LANGUAGE) -> str:
    if normalize_language(lang) == "en_US":
        return {
            "auto": "Auto-expand to standard LaTeX (Rec.)",
            "on_tab": "Expand on Tab completion only",
            "keep": "Keep shorthand in input box",
        }.get(mode, fallback)
    return fallback


def runtime_edition_label(edition_zh: str, lang: str = DEFAULT_LANGUAGE) -> str:
    if normalize_language(lang) == "en_US":
        return {
            "独立运行时版": "Standalone Runtime",
            "源码开发版": "Source Checkout",
            "已安装桌面版": "Installed Desktop",
            "便携目录版": "Portable Folder",
        }.get(edition_zh, edition_zh)
    return edition_zh


_CATALOG_DETAIL_EN_OVERRIDES: Dict[str, str] = {
    "无穷积分快捷片段": "Improper integral snippet",
    "求和 i=1..n 快捷片段": "Sum i=1..n snippet",
    "小于等于 (简写)": "Less or equal (short)",
    "大于等于 (简写)": "Greater or equal (short)",
    "不等于 (简写)": "Not equal (short)",
    "细空格 Thin Space (微分 dx 前常用)": "Thin Space (for dx)",
}


def concise_completion_detail(detail: str, lang: str = DEFAULT_LANGUAGE, action_kind: str = "") -> str:
    """Format a completion row's right-hand description concisely in the active language."""
    text = (detail or "").strip()
    if action_kind == "xref":
        return text
    if normalize_language(lang) != "en_US":
        m = re.match(r"^([^\x00-\x7F0-9A-Za-z]*[\u4e00-\u9fff][^\sA-Za-z]{0,14})\s+[A-Z][A-Za-z\s/-]+$", text)
        if m:
            return m.group(1).strip()
        return text

    if text in _CATALOG_DETAIL_EN_OVERRIDES:
        return _CATALOG_DETAIL_EN_OVERRIDES[text]

    # Dynamic matrix / environment entries: e.g. `2×3 方括号矩阵 (bmatrix 快捷生成)`
    m_mat = re.match(r"^(\d+×\d+)\s+.+?\(([A-Za-z]+)\s+快捷生成\)$", text)
    if m_mat:
        return f"{m_mat.group(1)} {m_mat.group(2)}"
    m_cases = re.match(r"^(\d+)\s+分支分段函数\s+\(cases\s+快捷生成\)$", text)
    if m_cases:
        return f"{m_cases.group(1)}-branch cases"
    m_align = re.match(r"^(\d+)\s+行等号对齐公式组\s+\(aligned\s+快捷生成\)$", text)
    if m_align:
        return f"{m_align.group(1)}-row aligned"
    m_iden = re.match(r"^(\d+×\d+)\s+单位矩阵\s+\(identity\s+快捷生成\)$", text)
    if m_iden:
        return f"{m_iden.group(1)} identity"

    # Custom macro entries: `希腊字母 → \alpha`
    if " → " in text:
        head, tail = text.split(" → ", 1)
        if head in _MACRO_CAT_EN:
            return f"{_MACRO_CAT_EN[head]} → {tail}"

    # Bilingual built-ins: `分式 Fraction`, `自适应圆括号 \left( ... \right)`
    m_bili = re.match(r"^.+?([A-Za-z\\][A-Za-z0-9\s/.,'’()\[\]{}|\\=-]+)$", text)
    if m_bili and not re.search(r"[\u4e00-\u9fff]", m_bili.group(1)):
        return m_bili.group(1).strip()

    # Strip any remaining CJK prefix cleanly
    stripped = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+", " ", text).strip()
    stripped = re.sub(r"\s{2,}", " ", stripped)
    return stripped or text


def localize_preview_error(err: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Return a concise preview error message in the active UI language."""
    text = (err or "").strip()
    if not text or normalize_language(lang) != "en_US":
        if not text:
            return ""
        if text.startswith("未知") or text.startswith("上下标") or text.startswith("花括号"):
            return text
        return tr("popup.preview_hint_prefix", lang, err=text[:46])

    if "百分号请写成" in text:
        return r"Use \% for a literal percent sign"
    m_env = re.match(r"未知环境\s+(\S+?)(?:，是否指\s+(\S+?)？)?$", text)
    if m_env:
        base = f"Unknown env: {m_env.group(1)}"
        return f"{base} (did you mean {m_env.group(2)}?)" if m_env.group(2) else base
    m_cmd = re.match(r"未知命令\s+(\S+?)(?:[，(].*?(\\[A-Za-z]+).*)?$", text)
    if m_cmd:
        hint = m_cmd.group(2)
        return f"Unknown command: {m_cmd.group(1)}" + (f" ({hint}?)" if hint else "")
    m_arg = re.match(r"(\\[A-Za-z]+)\s+缺少花括号参数", text)
    if m_arg:
        return f"{m_arg.group(1)} requires braces {{}}"
    if "公式内容为空" in text:
        return "Empty formula"
    if "上下标连续重叠" in text:
        return "Double script — wrap in braces, e.g. x^{a^b}"
    if "不匹配" in text and r"\left" in text:
        return r"Unmatched \left / \right delimiter"
    if "矩阵或公式环境结构待完善" in text:
        return r"Incomplete environment — check \begin / \end"
    m_arr_arg = re.match(r"^数组列格式无效，(.+?) 后面缺少花括号参数$", text)
    if m_arr_arg:
        return f"Invalid array column spec: {m_arr_arg.group(1)} requires braces {{}}"
    m_arr_unsup = re.match(r"^数组列格式 (.+?)\{\.\.\.\} 中的内容无法插入 Word", text)
    if m_arr_unsup:
        return f"Array column spec {m_arr_unsup.group(1)}{{...}} is not supported in Word; put it inside cells"
    m_arr_char = re.match(r"^数组列格式无效，不支持 (.+?)，请使用", text)
    if m_arr_char:
        return f"Invalid array alignment '{m_arr_char.group(1)}' (use l, c, r, |)"
    m_arr_cols = re.match(r"^数组列数过多，最多 (\d+) 列$", text)
    if m_arr_cols:
        return f"Too many array columns (max {m_arr_cols.group(1)})"
    if "数组列格式缺少右花括号" in text:
        return "Missing closing brace in array column spec"
    if "数组列格式无效" in text:
        return "Invalid array alignment (use l, c, r, |)"
    m_too_long = re.match(r"^公式过长（展开宏后超过 (\d+) 个字符）", text)
    if m_too_long:
        return f"Formula too long (exceeds {m_too_long.group(1)} chars after macro expansion) — please split it"
    m_macro_def = re.match(r"^公式内不能定义宏（(.+?)）", text)
    if m_macro_def:
        return f"Macro definition ({m_macro_def.group(1)}) is not allowed inside a formula — add it in Custom Macros"
    if "对齐符 &" in text:
        return r"Stray & outside matrix — use \&"
    if "嵌套过深" in text:
        return "Nesting too deep — split the expression"
    if "公式结构待完善" in text:
        return "Incomplete formula — check braces or arguments"
    if re.search(r"[\u4e00-\u9fff]", text):
        return tr("popup.preview_hint_prefix", lang, err="Incomplete syntax")
    return tr("popup.preview_hint_prefix", lang, err=text[:46])


def localize_diag_rows(
    rows: Sequence[Tuple[object, object, bool]],
    lang: str = DEFAULT_LANGUAGE,
) -> List[Tuple[str, str, bool]]:
    """Translate standard diagnostics rows when ``lang == 'en_US'``."""
    if normalize_language(lang) != "en_US":
        return [(str(k), str(v), bool(ok)) for k, v, ok in rows]

    out: List[Tuple[str, str, bool]] = []
    for raw_k, raw_v, ok in rows:
        k = str(raw_k)
        v = str(raw_v)
        if k == "全局键盘监听钩子 (WH_KEYBOARD_LL)":
            k = "Global Keyboard Hook (WH_KEYBOARD_LL)"
        elif k == "公式转换引擎 (Word / WPS 通用)":
            k = "Formula Engine (Word / WPS)"
        elif k == "Windows 权限隔离匹配 (UIPI)":
            k = "Windows Elevation Parity (UIPI)"
        elif k.startswith("当前数学字体 ("):
            k = k.replace("当前数学字体 (", "Active Math Font (", 1)
        elif k == "运行诊断":
            k = "Diagnostics"

        if v == "运行正常（自动保活已开启）":
            v = "Active (auto-keepalive enabled)"
        elif v == "未激活或已暂停":
            v = "Inactive or paused"
        elif v.startswith("Office 原生 XSLT 已就绪"):
            v = v.replace("Office 原生 XSLT 已就绪", "Office native XSLT ready", 1)
        elif v == "内置纯 Python 引擎已就绪（无需安装 Office）":
            v = "Built-in Python engine ready (no Office required)"
        elif v.startswith("警告：") and "以管理员运行" in v:
            host = v.replace("警告：", "", 1).split(" 以管理员运行", 1)[0].replace("WPS 文字", "WPS Writer")
            v = f"Warning: {host} is elevated; hotkeys will be blocked"
        elif v.startswith("权限一致（") and "通信正常" in v:
            host = v[len("权限一致（") :].split(" 通信正常", 1)[0].replace("WPS 文字", "WPS Writer")
            v = f"Matched ({host} accessible)"
        elif v == "正常（待打开 Word / WPS 文档）":
            v = "OK (waiting for Word / WPS document)"
        elif v == "已安装，可直接排版":
            v = "Installed and ready"
        elif v.startswith("未安装（可在"):
            v = "Not installed (click Install Font in Fonts & Layout)"
        elif v == "未安装，建议切换或安装该字体":
            v = "Not installed — install or switch font"
        elif v.startswith("检测异常："):
            v = "Check error: " + v[len("检测异常：") :]
        out.append((k, v, bool(ok)))
    return out


def localize_updater_message(msg: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Translate standard Chinese messages returned by ``wordtex.updater`` for English UI."""
    text = (msg or "").strip()
    if not text or normalize_language(lang) != "en_US":
        return text

    m_found = re.match(r"^发现新版本\s+(v?\S+)(?:\s*·\s*(.+))?$", text)
    if m_found:
        size = f" · {m_found.group(2)}" if m_found.group(2) else ""
        return f"New version {m_found.group(1)} available{size}"
    m_cur = re.match(r"^当前已是最新版本\s*\((.+)\)$", text)
    if m_cur:
        return f"You are up to date ({m_cur.group(1)})"
    m_ok = re.match(r"^已下载并通过 SHA-256 校验：(.+)$", text)
    if m_ok:
        return f"Downloaded & SHA-256 verified: {m_ok.group(1)}"
    m_upg = re.match(r"^正在升级 WordTeX 至\s+(.+?)\s*\.\.\.$", text)
    if m_upg:
        return f"Upgrading WordTeX at {m_upg.group(1)} ..."
    m_http = re.match(r"^检查更新失败（HTTP\s+(\d+)），请稍后重试。$", text)
    if m_http:
        return f"Update check failed (HTTP {m_http.group(1)}). Please try again later."

    exact = {
        "仓库尚未发布正式 Release 版本，您可前往 GitHub 查看。": "No official Release published yet. Visit GitHub Releases to check.",
        "GitHub API 访问频率暂时受限，请稍后再试或手动前往 Releases 下载。": "GitHub API rate limit reached. Try again later or download from Releases.",
        "无法连接到 GitHub 服务器，请检查网络连接或系统代理。": "Cannot connect to GitHub. Check your network or proxy settings.",
        "检查更新超时，请检查网络连接后重试。": "Update check timed out. Check your connection and retry.",
        "服务器返回的版本数据格式无效。": "Invalid release metadata returned by server.",
        "未检测到已正式发布的 Release 版本。": "No published Release found.",
        "未检测到有效的发布版本号。": "No valid release version tag found.",
        "该版本未附带受信任的 HTTPS 安装包地址，请前往 Releases 页面手动下载。": "Release has no trusted HTTPS installer URL. Please download manually.",
        "下载资源不是有效的 Windows 安装程序 (.exe)。": "Release asset is not a valid Windows installer (.exe).",
        "该版本未附带 SHA-256 校验文件，无法确认安装包完整，请前往 Releases 页面手动下载。": "Missing SHA256SUMS.txt; please download manually from Releases.",
        "校验文件 SHA256SUMS.txt 地址不受信任，已中止升级。": "Untrusted SHA256SUMS.txt URL; upgrade aborted.",
        "下载内容不是有效的 Windows 可执行安装程序。": "Downloaded file is not a valid Windows executable.",
        "正在校验安装包 SHA-256 完整性...": "Verifying SHA-256 checksum...",
        "安装包 SHA-256 校验未通过，已自动丢弃以保障安全。": "SHA-256 checksum mismatch; file discarded for safety.",
        "已取消下载更新。": "Update download cancelled.",
        "正在获取 SHA-256 校验文件...": "Fetching SHA256SUMS.txt...",
        "校验文件 SHA256SUMS.txt 中未找到该安装包记录，已中止升级。": "Installer entry missing from SHA256SUMS.txt; upgrade aborted.",
        "下载重定向到了不受信任的地址": "Download redirected to an untrusted host",
        "下载安装包失败。": "Failed to download installer.",
        "未找到已下载的安装程序文件。": "Downloaded installer file was not found.",
        "检查更新失败，请稍后再试。": "Update check failed. Please try again later.",
        "服务器返回的内容过大，已停止接收": "Server response exceeded size limit; download stopped.",
        "连接提前中断，内容不完整": "Connection closed early; response incomplete.",
        "安装包大小与发布信息不符，已停止下载": "Installer size does not match release metadata; download stopped.",
        "安装包在下载后发生了变化或无法读取，未通过 SHA-256 复核，已取消升级。请重新下载。": (
            "Installer changed or could not be read after download (SHA-256 re-check failed). "
            "Upgrade cancelled; please download again."
        ),
    }
    if text in exact:
        return exact[text]
    m_retry = re.match(r"^网络波动，正在重试下载\s+(.+?)（第\s*(\d+)/(\d+)\s*次）\.\.\.$", text)
    if m_retry:
        return (
            f"Network issue, retrying download {m_retry.group(1)} "
            f"(attempt {m_retry.group(2)}/{m_retry.group(3)})..."
        )
    m_incomp = re.match(r"^下载的安装包文件不完整（已接收\s*(\d+)\s*/\s*(\S+)\s*字节）$", text)
    if m_incomp:
        total_str = "unknown" if m_incomp.group(2) == "未知" else m_incomp.group(2)
        return f"Downloaded installer is incomplete ({m_incomp.group(1)} / {total_str} bytes received)"
    if text.startswith("无法获取 SHA-256 校验文件，已中止升级以保障安全："):
        reason = localize_updater_message(text[len("无法获取 SHA-256 校验文件，已中止升级以保障安全：") :], lang)
        return "Could not fetch SHA-256 checksum file; upgrade aborted: " + reason
    if text.startswith("检查更新失败："):
        reason = localize_updater_message(text[len("检查更新失败：") :], lang)
        return "Update check failed: " + reason
    if text.startswith("解析版本信息失败："):
        return "Failed to parse release info: " + text[len("解析版本信息失败：") :]
    if text.startswith("下载更新失败："):
        reason = localize_updater_message(text[len("下载更新失败：") :], lang)
        return "Download failed: " + reason
    if text.startswith("下载安装包失败："):
        reason = localize_updater_message(text[len("下载安装包失败：") :], lang)
        return "Failed to download installer: " + reason
    if text.startswith("保存安装包失败："):
        return "Failed to save installer: " + text[len("保存安装包失败：") :]
    if text.startswith("无法创建临时下载目录："):
        return "Could not create temp download folder: " + text[len("无法创建临时下载目录：") :]
    if text.startswith("启动升级程序失败："):
        return "Failed to launch upgrader: " + text[len("启动升级程序失败：") :]
    if text.startswith("正在下载 "):
        return "Downloading " + text[len("正在下载 ") :]
    if text.startswith("网络波动，正在重试下载 "):
        return "Network issue, retrying download: " + text[len("网络波动，正在重试下载 ") :]
    return text


def localize_font_message(msg: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Translate ``install_bundled_math_font`` / ``download_and_install_math_font`` messages."""
    text = (msg or "").strip()
    if not text:
        return text

    code = normalize_language(lang)
    if code == "zh_CN":
        zh_exact = {
            "No download URL configured": "未配置下载地址",
            "Untrusted non-HTTPS URL": "不受信任的非 HTTPS 地址",
            "Redirected to non-HTTPS URL": "重定向到了非 HTTPS 地址",
            "Invalid OpenType/TrueType font header": "无效的 OpenType/TrueType 字体文件头",
            "Incomplete font download (connection closed early)": "字体下载不完整（连接提前中断）",
            "Font download cancelled": "已取消下载字体。",
        }
        if text in zh_exact:
            return zh_exact[text]
        m_inc = re.match(r"^Incomplete font download \((\d+)/(\d+) B\)$", text)
        if m_inc:
            return f"字体下载不完整（{m_inc.group(1)}/{m_inc.group(2)} 字节）"
        m_small = re.match(r"^File too small \((\d+) B\)$", text)
        if m_small:
            return f"下载的字体文件过小（{m_small.group(1)} 字节）"
        m_large = re.match(r"^Font file too large \((\d+) B\)$", text)
        if m_large:
            return f"字体文件过大（{m_large.group(1)} 字节）"
        m_cap = re.match(r"^Font file exceeds maximum size \((\d+) B\)$", text)
        if m_cap:
            return f"字体文件超过大小上限（{m_cap.group(1)} 字节）"
        return text

    # en_US
    if text == "无法解析当前用户的 LOCALAPPDATA 字体目录":
        return "Could not resolve the current user's LOCALAPPDATA Fonts directory."
    m_missing = re.match(r"^内置资源中未包含\s+(.+?)\s+字体文件$", text)
    if m_missing:
        return f"Bundled resources do not include font {m_missing.group(1)}."
    m_inst_ok = re.match(r"^已为当前用户安装\s+(.+?)（无需重启 Word，立即生效）$", text)
    if m_inst_ok:
        return f"Installed {m_inst_ok.group(1)} for the current user (active immediately, no Word restart needed)."
    m_dl_ok = re.match(r"^已下载并安装\s+(.+?)（无需重启 Word，立即生效）$", text)
    if m_dl_ok:
        return f"Downloaded and installed {m_dl_ok.group(1)} (active immediately, no Word restart needed)."
    m_inst_err = re.match(r"^安装\s+(.+?)\s+失败：(.+)$", text)
    if m_inst_err:
        return f"Failed to install {m_inst_err.group(1)}: {m_inst_err.group(2)}"
    m_no_url = re.match(r"^暂无\s+(.+?)\s+的在线下载地址$", text)
    if m_no_url:
        return f"No download URL configured for {m_no_url.group(1)}."
    if text.startswith("无法创建字体目录："):
        return "Could not create Fonts directory: " + text[len("无法创建字体目录：") :]
    return text


def localize_config_message(msg: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Translate ``WordTeXConfig.load_warning()`` lines for English UI."""
    text = (msg or "").strip()
    if not text or normalize_language(lang) != "en_US":
        return text
    out_lines: List[str] = []
    for line in text.splitlines():
        s = line.strip()
        m_ro = re.match(r"^自定义配置目录不可写：(.+?)。可以读取现有配置，但更改无法保存。$", s)
        if m_ro:
            out_lines.append(f"Custom config directory is read-only: {m_ro.group(1)}. Existing settings can be read, but changes cannot be saved.")
            continue
        m_empty = re.match(r"^自定义配置目录中没有找到配置文件：(.+?)。当前使用默认设置，更改设置后会在该目录新建配置。$", s)
        if m_empty:
            out_lines.append(f"No config files found in custom directory: {m_empty.group(1)}. Using defaults until you save changes.")
            continue
        m_unavail = re.match(r"^自定义配置目录当前不可用：(.+?)。本次使用临时设置运行", s)
        if m_unavail:
            out_lines.append(f"Custom config directory is unavailable: {m_unavail.group(1)}. Running with temporary defaults; changes will not be saved.")
            continue
        m_ptr = re.match(r"^无法读取配置目录记录文件：(.+?)。本次使用临时设置运行", s)
        if m_ptr:
            out_lines.append(f"Could not read data_location.json: {m_ptr.group(1)}. Running with temporary defaults; changes will not be saved.")
            continue
        m_locked = re.match(r"^无法读取\s+(.+?)（可能正被其他程序占用）。", s)
        if m_locked:
            out_lines.append(f"Could not read {m_locked.group(1)} (it may be locked by another program). Changes will not be saved this session.")
            continue
        m_bak = re.match(r"^(.+?)\s+已损坏，已恢复为默认设置。原文件已备份到：(.+)$", s)
        if m_bak:
            out_lines.append(f"{m_bak.group(1)} was corrupted and reset to defaults. Backup saved to: {m_bak.group(2)}")
            continue
        out_lines.append(s)
    return "\n".join(out_lines)


_WORD_SCOPE_EN: Dict[str, str] = {
    "选中文本": "selection",
    "选区": "selection",
    "选中": "selection",
    "文档": "document",
    "全文": "document",
}


def localize_word_action_message(msg: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Translate standard Chinese feedback returned by ``wordtex.word_bridge`` for English UI."""
    text = (msg or "").strip()
    if not text or normalize_language(lang) != "en_US":
        return text

    exact = {
        "未检测到已打开的 Word / WPS 文档，或无法确认当前窗口对应的文档": (
            "No active Word / WPS document detected, or the foreground window could not be verified."
        ),
        "已将当前光标处的公式复制为 LaTeX 源码": "Copied equation at caret as LaTeX.",
        "无法写入剪贴板（可能被其他程序占用），请重试": (
            "Could not write to clipboard (it may be busy). Please try again."
        ),
        "当前文档中没有需要刷新的域或编号": "No fields or equation numbers to refresh.",
        "未找到对应的公式编号书签": "Could not locate the referenced equation bookmark.",
        "已插入公式交叉引用": "Inserted equation cross-reference.",
        "已取消转换。": "Conversion cancelled.",
        "未检测到可用的 Word 文档，或 Word 正忙，请稍后重试。": (
            "No active Word document detected, or Word is busy. Please try again later."
        ),
    }
    if text in exact:
        return exact[text]

    m_none = re.match(r"^当前(.+?)内未检测到待转换的 \$", text)
    if m_none:
        scope = _WORD_SCOPE_EN.get(m_none.group(1), m_none.group(1))
        return f"No $...$ or $$...$$ LaTeX found in the {scope}."

    m_conv = re.match(r"^已在(.+?)内将 (\d+) 处 LaTeX 文本转换为原生公式(.*)$", text)
    if m_conv:
        scope = _WORD_SCOPE_EN.get(m_conv.group(1), m_conv.group(1))
        count = m_conv.group(2)
        tail = m_conv.group(3)
        extra = ""
        m_fail = re.search(r"(\d+) 处未能(?:转换|处理)", tail)
        if m_fail:
            extra += f" ({m_fail.group(1)} could not be converted)"
        m_kept = re.search(r"此前已转换的 (\d+) 处保留", tail)
        if m_kept:
            extra += f" ({m_kept.group(1)} earlier conversion(s) kept)"
        return f"Converted {count} LaTeX expression(s) in {scope}{extra}."

    m_no_exp = re.match(r"^当前(.+?)内没有可导出的文本或公式内容$", text)
    if m_no_exp:
        scope = _WORD_SCOPE_EN.get(m_no_exp.group(1), m_no_exp.group(1))
        return f"No text or equations to export in the {scope}."

    m_exp = re.match(r"^已将(.+?)内容（含 (\d+) 个公式）复制为 LaTeX / Markdown 文本$", text)
    if m_exp:
        scope = _WORD_SCOPE_EN.get(m_exp.group(1), m_exp.group(1))
        return f"Copied {scope} ({m_exp.group(2)} equation(s)) as LaTeX / Markdown."

    m_unify_ok = re.match(r"^已将文档中全部 (\d+) 个公式统一设置为 (.+)$", text)
    if m_unify_ok:
        return f"Updated all {m_unify_ok.group(1)} equation(s) to {m_unify_ok.group(2)}."

    m_unify_part = re.match(r"^已将 (\d+) 个公式设置为 (.+?)，另有 (\d+) 处未能处理$", text)
    if m_unify_part:
        return (
            f"Updated {m_unify_part.group(1)} equation(s) to {m_unify_part.group(2)} "
            f"({m_unify_part.group(3)} failed)."
        )

    m_refresh = re.match(r"^已刷新全文 (\d+) 个域", text)
    if m_refresh:
        return f"Refreshed {m_refresh.group(1)} field(s) (numbering & cross-references)."

    prefixes = (
        ("无法读取文档内容，文档未作改动：", "Could not read document (no changes made): "),
        ("导出 LaTeX 文本失败：", "Failed to export LaTeX: "),
        ("批量转换失败：", "Batch update failed: "),
        ("批量切换字体失败：", "Failed to switch font: "),
        ("批量切换字体失败: ", "Failed to switch font: "),
        ("刷新全文域失败：", "Failed to refresh fields: "),
        ("LaTeX 解析失败: ", "LaTeX parse error: "),
    )
    for zh_p, en_p in prefixes:
        if text.startswith(zh_p):
            return en_p + text[len(zh_p) :]
    return text
