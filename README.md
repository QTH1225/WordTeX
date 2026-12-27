<h1 align="center">
  <img src="docs/assets/wordtex-logo.png" width="96" height="96" alt=""><br>
  WordTeX：TeX your Word
</h1>

<p align="center">
  <strong>简体中文</strong> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="https://github.com/QTH1225/WordTeX/releases"><img src="https://img.shields.io/github/v/release/QTH1225/WordTeX?style=flat&amp;color=111111&amp;label=version" alt="Version"></a>
  <a href="https://github.com/QTH1225/WordTeX/actions/workflows/ci.yml"><img src="https://github.com/QTH1225/WordTeX/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/QTH1225/WordTeX/actions/workflows/codeql.yml"><img src="https://github.com/QTH1225/WordTeX/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="https://github.com/QTH1225/WordTeX/stargazers"><img src="https://img.shields.io/github/stars/QTH1225/WordTeX?style=flat&amp;color=111111&amp;label=Stars" alt="GitHub Stars"></a>
  <a href="https://github.com/QTH1225/WordTeX/releases"><img src="https://img.shields.io/github/downloads/QTH1225/WordTeX/total?style=flat&amp;color=0078D4&amp;label=Downloads" alt="GitHub Downloads"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-blue?style=flat" alt="GPL-3.0 License"></a>
  <a href="#安装卸载与独立字体包"><img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-0078D4?style=flat" alt="Windows / Linux"></a>
  <a href="#配置与开发"><img src="https://img.shields.io/badge/Idle%20RAM-~25%20MB-2ea44f?style=flat" alt="Idle RAM"></a>
</p>

<p align="center">
  <a href="https://qth1225.github.io/WordTeX/">在线体验</a> ·
  <a href="#实机演示">实机演示</a> ·
  <a href="#与常见公式编辑器对比">方案对比</a> ·
  <a href="#界面展示">界面展示</a> ·
  <a href="#安装卸载与独立字体包">安装与字体包</a> ·
  <a href="#快捷键与功能速查">快捷键</a> ·
  <a href="#常见问题">常见问题</a> ·
  <a href="#配置与开发">配置与开发</a> ·
  <a href="#许可证">许可证</a> ·
  <a href="#赞赏与支持">赞赏与支持</a> ·
  <a href="#linux">Linux</a> ·
  <a href="#star-history">Star History</a>
</p>

**[Linux 用户请看这里](#linux)**，支持 LibreOffice Writer、ONLYOFFICE 和 WPS 文字。

在 Windows 桌面版 Microsoft Word 或 WPS 文字正文中直接按 `\`，即可在光标旁唤出极简公式框，通过 600+ 命令补全、`Tab` 空位跳格与实时预览编写 LaTeX，回车直接写入绑定 OpenType 数学字体的原生公式（OMML）；无 Microsoft Office 环境时自动启用内置纯 Python MathML→OMML 引擎。

- **原生 TeX 出版级排版**：行内（`Enter`）默认采用紧凑 `\textstyle`，行间/编号公式（`Ctrl + Enter` / `Ctrl + Shift + Enter`）采用展式 `\displaystyle`；内置开源 `Latin Modern Math` 字体，可切换 `STIX Two Math` 等（未安装字体亦支持矢量字形预览）。
- **高效键盘流与学科语法糖**：竖向输入法式光标跟随、自动切换输入法英文模式；内置 104 个分类速写宏（支持无前缀冲突宏**即打即展开**、矩阵内免 `Tab` 展开，与实时符号预览）、`\bmat34` / `\biden3` / `\smat22` 动态矩阵、`\SI` 单位与 `\ce` 化学式。
- **编号引用与无损双向流转**：自适应单双栏与表格列宽的右编号（`(1)` / `(1-1)` 等）、`\ref` 原生 `REF` 引用域、二次编辑保编号书签；支持选区 `$...$` / `$$...$$` 批量转原生公式（未选中文本时会先显示文档名，确认后才转换全文），也可一键反向复制为标准 LaTeX。
- **极简轻量与实时设置**：零 `matplotlib` / `numpy` / `Pillow` 依赖，空闲约 **25 MB**，打开 Word 并预热后约 **40 MB**（私有内存，开发环境测得）；8 套公式框经典皮肤，设置中心支持**中英文切换**与明暗双色且修改实时生效，支持软件内检查并一键原地升级。

> [!TIP]
> **Windows 普通用户不需要安装 Python。** 请到 [最新版本下载页](https://github.com/QTH1225/WordTeX/releases/latest) 下载 **`WordTeX-<版本>-Setup.exe`**，双击即可安装。不要下载 `Source code (zip)`，那是给开发者的源码。
>
> 想先免下载感受效果？可直接打开 [在线互动对比演示](https://qth1225.github.io/WordTeX/)。

> [!NOTE]
> 插入的公式均为标准 `.docx` 原生 `OMath` 对象，未安装 WordTeX 的协作者、导师与审稿人可直接打开和双击编辑。旧的 `.doc` 格式不支持原生公式，请使用 `.docx`。

## 实机演示

<p align="center">
  <a href="docs/assets/wordtex-demo.mp4">
    <img src="docs/assets/wordtex-demo.gif" alt="WordTeX 实机功能演示（点击观看高清 MP4）" width="100%">
  </a>
</p>

## 与常见公式编辑器对比

| 维度 | **WordTeX** | Word 原生 (`Alt + =`) | MathType | AxMath |
| --- | --- | --- | --- | --- |
| **唤起与输入流** | **正文按 `\` 光标旁直输**，自动切英文模式 | `Alt + =` 行内框，无候选补全 | 独立弹窗，写完关闭写回 | 独立窗口/面板，需进出编辑器 |
| **补全与速写** | **600+ 模糊补全 + `Tab` 跳格 + 分类速写宏** | 无补全与占位符跳格 | 鼠标点选面板为主 | 部分 LaTeX 语法，无动态矩阵速写 |
| **底层格式与协作** | **100% 原生 OMML**，免插件跨机双击可编辑 | 100% 原生 OMML | OLE 对象，无插件常为只读图 | 专属对象/图片，跨机依赖插件 |
| **字体与排版** | **内置开源 `Latin Modern Math`**，行内 `\textstyle` / 行间 `\displaystyle` | 默认 `Cambria Math` | 需授权与字体包匹配 | 仿 TeX 字体仅限自有对象 |
| **编号与引用** | **自适应单双栏右编号 + `\ref` 原生域**，重编保书签 | 需手工无框表排版 | 成熟（依赖专属插件域） | 成熟（依赖自有插件管理） |
| **学科语法糖 & 互转** | `\SI` / `\ce` 直出；**Word ⇄ LaTeX 双向流转** | 需手工排版 | 需手工切换样式 | 支持单条互转与部分模板 |
| **开销与授权** | **开源免费（GPL-3.0）**，空闲约 25 MB | 随 Office 内置 | 商业按年订阅 | 商业付费授权 |

> <sub>MathType 与 AxMath 在可视化鼠标点选符号面板与传统期刊模板上各有积累；WordTeX 聚焦于**键盘流 LaTeX 写作、原生 OMML 跨机协作与正统 TeX 字体美学**。</sub>

## 界面展示

<table>
  <tr>
    <td width="136" valign="middle"><strong>实时预览与补全</strong><br>一体式极简框，原生 OpenType 数学预览与 <code>Tab</code> 跳格。</td>
    <td width="250" align="center"><a href="docs/assets/popup-preview.png"><img src="docs/assets/popup-preview.png" alt="实时预览与补全" width="250"></a></td>
    <td width="136" valign="middle"><strong>交叉引用</strong><br>输入 <code>\ref</code> 列出已编号公式，回车插入 <code>REF</code> 域。</td>
    <td width="250" align="center"><a href="docs/assets/popup-xref.png"><img src="docs/assets/popup-xref.png" alt="交叉引用" width="250"></a></td>
  </tr>
  <tr>
    <td width="136" valign="middle"><strong>常规与皮肤</strong><br>8 套公式框皮肤、宏展开时机、明暗外观与自启。</td>
    <td width="250" align="center"><a href="docs/assets/settings-general.png"><img src="docs/assets/settings-general.png" alt="常规与皮肤设置" width="250"></a></td>
    <td width="136" valign="middle"><strong>字体与排版</strong><br>字形对比预览、一键装字体与 <code>$...$</code> 批量转换。</td>
    <td width="250" align="center"><a href="docs/assets/settings-typography.png"><img src="docs/assets/settings-typography.png" alt="字体与排版设置" width="250"></a></td>
  </tr>
  <tr>
    <td width="136" valign="middle"><strong>自定义宏</strong><br>8 大类筛选、实时数学符号预览列与 JSON 导入导出。</td>
    <td width="250" align="center"><a href="docs/assets/settings-macros.png"><img src="docs/assets/settings-macros.png" alt="自定义宏管理" width="250"></a></td>
    <td width="136" valign="middle"><strong>诊断与迁移</strong><br>快捷键速查、UIPI 权限自检与配置目录迁移。</td>
    <td width="250" align="center"><a href="docs/assets/settings-shortcuts.png"><img src="docs/assets/settings-shortcuts.png" alt="快捷键与诊断" width="250"></a></td>
  </tr>
  <tr>
    <td width="136" valign="middle"><strong>关于与在线升级</strong><br>GitHub Releases 检查、SHA-256 校验（缺少校验文件时拒绝自动安装）与原地升级。</td>
    <td width="250" align="center"><a href="docs/assets/settings-about.png"><img src="docs/assets/settings-about.png" alt="关于与在线升级" width="250"></a></td>
    <td colspan="2" valign="middle"><strong>统一极简外观</strong><br>以上均为简体中文明色模式实拍；设置中心另支持英文界面（<code>en_US</code>）与沉浸暗色，升级完整保留个人配置与自定义宏。</td>
  </tr>
</table>

## Linux

支持 LibreOffice Writer、ONLYOFFICE 桌面版和 Linux 版 WPS 文字。在项目根目录运行以下命令，建议使用 Python 3.12。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/WordTeX
```

**X11 自动插入**　保持 WordTeX 运行，可以最小化主窗口。在文档正文放好插入点，按 `Ctrl + \` 新建公式，或直接按 `\` 开始输入命令。公式框在鼠标附近打开，支持补全、宏、预览、收藏和历史。按 `Enter` 插入行内公式，`Ctrl + Enter` 使用展式排版，实际段落对齐和换行由办公软件决定。快捷键按窗口识别，同一窗口的搜索框等控件也可能触发，可在设置中改为仅快捷键或在主窗口暂停监听。

| 桌面软件 | 粘贴内容 | 验证方式 |
| --- | --- | --- |
| LibreOffice Writer | 包含 MathML 的 ODT 片段 | 双击公式进入 LibreOffice Math 编辑 |
| ONLYOFFICE 文档编辑器 | 含 MathML 的 HTML | 在支持 MathML 粘贴的版本中编辑原生公式 |
| WPS 文字 | WPS 原生剪贴板格式中的 DOCX 片段 | 在文档中编辑 OMML 公式 |

**Wayland 和手动粘贴**　在主窗口选好目标软件，点击「新建公式」，按回车复制后切回文档按 `Ctrl + V`。也可将 `.venv/bin/WordTeX --popup` 的绝对路径命令绑定到桌面快捷键。自动插入依赖 X11 的活动窗口信息和 XTEST，检测不到原文档焦点时请手动粘贴。两种方式都会替换剪贴板内容，请保持 WordTeX 运行至粘贴完成。

**兼容性**　建议在已保存的 `.docx` 或 `.odt` 文档中使用。旧版软件、沙箱或跨 Wayland/XWayland 的剪贴板可能不传递原生格式。可用 `Ctrl + Shift + Enter` 将当前公式单独导出为可编辑的 DOCX，或用 `Ctrl + Shift + C` 复制 LaTeX。Linux 版暂不提供 Word COM 的光标处二次编辑、自动编号、引用域和全文批处理。配置默认保存在 `$XDG_CONFIG_HOME/WordTeX`（通常为 `~/.config/WordTeX`）。下文的安装包和 Word 专用快捷键说明适用于 Windows。

## 安装、卸载与独立字体包

从 [GitHub Releases](https://github.com/QTH1225/WordTeX/releases)（或本地构建目录 `dist/`）获取：

| 资源 | 说明 | 使用方式 |
| --- | --- | --- |
| **`WordTeX-<版本>-Setup.exe`** | Windows 免 Python 图形安装向导（推荐） | 已内置精简 Python 3.12 运行时与全部依赖，离线双击即装即用，支持自选安装路径、迁移旧配置并自动部署数学字体 |
| **`WordTeX-<版本>-windows.zip`** | 免 Python 便携压缩包 | 内置运行环境，解压到固定位置后直接运行 `WordTeX.exe`；运行 `Install.cmd` 会为当前文件夹创建快捷方式与开机自启（不复制文件，移动文件夹后需重新运行），运行 `Uninstall.cmd` 卸载（删除其中的程序文件，可选保留配置） |
| **`WordTeX-Fonts-LatinModernMath.zip`** | **独立数学字体包**（约 `475 KB`，免装主程序） | 解压后双击 **`Install-Font.cmd`** 即可免管理员一键安装（供协作者或仅需字体的电脑使用）；也可直接下载单个字体文件 [`latinmodern-math.otf`](wordtex/assets/fonts/latinmodern-math.otf) 右键安装（[GFL 许可](wordtex/assets/fonts/FONT-LICENSE.txt)） |

- **环境要求**：Windows 10 / 11 x64（仅写 `HKCU` 用户目录，免管理员） · 桌面版 Microsoft Word 2016–365 或 WPS 文字（无 Office 时自动切换内置纯 Python MathML→OMML 引擎） · **无需安装 Python，无需联网配置环境**。
- **配置与迁移**：配置默认存放在 **`<安装路径>\config\`**；可在安装向导换路径时自动迁移（旧目录默认原样保留，会询问是否清理其中的程序文件），也可在 **设置中心 → 快捷键与诊断** 一键迁至 OneDrive 等目录或随时迁回。
- **停用与卸载**：右键托盘 `∑` 图标可随时**暂停监听**；通过 **Windows 设置 → 应用** 或运行 `<安装路径>\Uninstall.exe` 卸载，支持卸载前备份配置或同时删除配置。卸载只删除 WordTeX 自己的文件，目录中的其他文件与已安装的数学字体会保留。
- **升级失败**：新版先在安装目录内暂存并自检，替换失败会自动恢复旧版；日志位于 `%LOCALAPPDATA%\WordTeX\setup.log`。

## 快捷键与功能速查

| 场景 | 按键 | 功能 |
| --- | --- | --- |
| Word 正文 | `\` | 在光标旁唤出公式框并自动切为英文输入模式（可在设置改为 `$` 或仅快捷键） |
| 空框状态 | `\` | 关闭公式框并在 Word 原样输出 `\` 或中文顿号 `、` |
| Word 正文 | `Ctrl + \` | 光标在公式处无损还原 LaTeX 二次编辑，否则新建公式 |
| 候选列表 / 公式框 | `Tab` / `Shift + Tab` | 接受补全项，或在 `{}` 占位符与矩阵 `&` 单元格之间前后跳转 |
| 公式框选区 | `/`、`{`、`(`、`[` | 包裹为 `\frac{选中}{}` 或成对括号 |
| 公式框粘贴 | `Ctrl + V` | Excel / MATLAB 二维表格粘贴自动转为 `bmatrix` |
| 动态速写 & 宏 | `\bmat34`、`\biden3`、`\smat22`、`\aa`、`\sr` | 生成任意维矩阵 / 单位阵 / 分段函数；速写宏输入分隔符自动展开为标准 LaTeX |
| 学科语法糖 | `\SI{9.8}{m/s^2}`、`\ce{H2O}` | 直立排版国际单位制与化学方程式 |
| 收藏 / 草稿 / 历史 | `Ctrl + D` / `\fav`、`Ctrl + Z`、`Alt + ↑/↓` | 收藏常用公式、误关恢复上次草稿、翻阅最近 30 条历史 |
| 复制 / 取消 | `Ctrl + Shift + C` / `Esc` | 复制为标准 `$...$` / `$$...$$` LaTeX / 关闭浮窗交还焦点 |
| **上屏插入** | **`Enter`** / **`Ctrl + Enter`** / **`Ctrl + Shift + Enter`** | 分别插入 **行内公式**（`\textstyle`）、**居中行间**（`\displaystyle`）、**论文右编号**（如 `(1)`、`(1-1)`） |

> <sub>托盘 `∑` 菜单另提供：**打开设置中心**、**转换选中文本公式**（`$...$` → 原生公式）、**复制选区为 LaTeX**、**统一文档公式字体**与**暂停 / 恢复监听**。</sub>

## 常见问题

| 情况 | 处理 |
| --- | --- |
| 保存时提示“公式将被转换为图像” | 文档正在存为旧的 `.doc` 格式，它不支持 Word 原生公式。请点 **取消**，再用 **文件 → 另存为** 选择 **Word 文档 (\*.docx)**。点“继续”会让保存的文件里公式变成无法编辑的图片。 |
| 提示未找到 Python | 你运行的是源码版。普通用户请改用 [下载页](https://github.com/QTH1225/WordTeX/releases/latest) 的 `Setup.exe`，无需安装 Python。 |
| 按 `\` 未弹出输入框 | 检查托盘是否处于“暂停监听”；仅在文档正文画布（`_WwG`）响应；若 Word 以管理员运行，WordTeX 也需同等权限。 |
| 中文需要输入顿号 `、` | 空框再按一次 `\`（即连按 `\\`）即可原样输出顿号；也可改为 `$` 或仅快捷键唤起。 |
| 公式仍显示 Cambria Math | 安装包已内置 `Latin Modern Math`：在 **字体与排版** 点 **一键免权限安装**，或使用上方的 **独立数学字体包** 部署后重启 Word。 |
| 行内分式偏小 / 编号未更新 | 行内默认遵循 `\textstyle` 规范，局部放大请用 `\dfrac` 或 `\displaystyle`（或改用 `Ctrl + Enter`）；增删编号公式后在 Word 按 `Ctrl + A` + **`F9`** 刷新全部编号与引用域。 |

## 配置与开发

```powershell
# 源码运行需 Python 3.10–3.13
pip install -r requirements.txt -r requirements-dev.txt                                               # 安装 4 个轻量依赖与测试工具
python WordTeX.pyw                                                                                    # 从源码启动托盘
pytest tests --ignore=tests/test_word_com_e2e.py                                                      # 单元与界面测试（去掉 --ignore 会另外启动本机 Word）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1                         # 快速构建开发包（目标电脑需自备 Python）

# 构建与 Release 相同的免 Python 发行版：先按锁定版本准备 runtime\，再打包
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\prepare_runtime.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1 -Standalone -PlainName
```

版本号只在 `wordtex/__init__.py` 维护；发行版依赖在 `requirements-release.txt` 中锁定版本与哈希，需手动升级。

<details>
<summary>查看项目目录结构</summary>

```text
WordTeX/
├─ wordtex/
│  ├─ assets/fonts/         内置 Latin Modern Math 字体与 GFL 许可
│  ├─ assets/font_previews/ 未安装数学字体矢量 SVG 预览与许可声明
│  ├─ config.py             便携配置读写、目录迁移、104 个分类速写宏与词频历史
│  ├─ host_health.py        Word/WPS UIPI 权限与钩子健康自检
│  ├─ i18n.py               简体中文 / 英文双语界面文案
│  ├─ keyboard_hook.py      64 位 Win32 低级键盘钩子（限定 _WwG 画布）
│  ├─ latex_catalog.py      600+ LaTeX 补全库、动态矩阵速写与词频排序
│  ├─ mml2omml_fallback.py  零依赖纯 Python MathML → OMML 转换引擎（WPS / 无 Office 通用）
│  ├─ omml_engine.py        LaTeX -> MathML -> Word OMML 编译器与字体注入
│  ├─ preview_renderer.py   纯原生 QPainter OpenType 数学盒模型预览引擎
│  ├─ updater.py            GitHub Releases 检查、SHA-256 校验与原地升级
│  ├─ word_bridge.py        Word COM 光标定位、双栏右编号、\ref 域与双向转换
│  ├─ linux_office.py       Writer、ONLYOFFICE 和 WPS 原生剪贴板格式与 DOCX 导出
│  ├─ linux_x11.py          X11 文档窗口识别、快捷键与粘贴
│  └─ ui/                   光标跟随公式框、补全弹窗、托盘菜单与五页设置中心
├─ installer/               .NET 4.8 原生安装向导 Setup.cs、文件规则 InstallFiles.cs 与无黑框启动器 Launcher.cs
├─ scripts/                 安装、运行时准备、打包、冒烟检查与图标截图生成脚本
├─ docs/assets/             图标、统一明色界面截图、演示视频与封面素材
├─ docs/demo/               浏览器在线互动对比演示站（发布至 GitHub Pages）
├─ tests/                   补全/UI/OMML 与隔离 Word COM 端到端测试
└─ WordTeX.pyw、README.md、README.en.md、LICENSE
```

</details>

## 许可证

Copyright (C) 2026 QTH1225 · 采用 **[GPL-3.0-or-later](LICENSE)** 开源协议。依据 GPL-3.0 第 2 条，您使用 WordTeX 创作的 `.docx` 文档与公式不受传染限制，版权完全归作者所有。

| 组件 | 协议 | 用途 |
| --- | --- | --- |
| `PyQt5` | GPL-3.0 | 托盘、浮窗、设置中心与原生矢量渲染 |
| `pywin32` | PSF | Word COM 自动化与 Win32 交互 |
| `python-xlib` | LGPL-2.0-or-later | Linux X11 文档窗口快捷键和自动粘贴 |
| `lxml` | BSD-3-Clause | MathML / OpenXML 树解析 |
| `latex2mathml` | MIT | LaTeX 至 MathML 转换 |
| `latinmodern-math.otf` | [GUST Font License (GFL)](wordtex/assets/fonts/FONT-LICENSE.txt) | 内置及独立分发的开源数学字体 |

## 赞赏与支持

WordTeX 是完全免费且开源的项目。如果它帮你节省了写论文、排公式的时间，欢迎点一个 Star，或微信扫码请作者喝杯咖啡，感谢支持！

<p align="center">
  <img src="docs/assets/sponsor-qr.jpg" alt="微命书生的赞赏码" width="320">
</p>

## Star History

<a href="https://www.star-history.com/#QTH1225/WordTeX&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=QTH1225/WordTeX&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=QTH1225/WordTeX&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=QTH1225/WordTeX&type=Date" width="100%" />
 </picture>
</a>
