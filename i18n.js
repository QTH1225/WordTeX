/* WordTeX Online Demo i18n (zh_CN default + live en_US switching).
 * English skin names, categories, and completion overrides mirror wordtex/i18n.py.
 */
(function () {
  const STORAGE_KEY = "wtx_demo_lang";
  const DEFAULT_LANG = "zh_CN";

  function normalizeLang(val) {
    const raw = String(val || "").trim().toLowerCase().replace(/-/g, "_");
    if (["en", "en_us", "en_gb", "english"].includes(raw)) return "en_US";
    if (["zh", "zh_cn", "zh_hans", "zh_sg", "chinese"].includes(raw)) return "zh_CN";
    return DEFAULT_LANG;
  }

  function detectInitialLang() {
    try {
      const q = new URLSearchParams(window.location.search).get("lang");
      if (q && q.trim()) return normalizeLang(q);
    } catch (e) {}
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) return normalizeLang(saved);
    } catch (e) {}
    return DEFAULT_LANG;
  }

  function saveLangPref(lang) {
    try {
      localStorage.setItem(STORAGE_KEY, normalizeLang(lang));
    } catch (e) {}
  }

  const STRINGS = {
    zh_CN: {
      htmlLang: "zh-CN",
      pageTitle: "WordTeX 在线对比体验 — 免下载感受装与没装的区别",
      brandVer: "v0.3.1 在线对比体验",
      topTipHtml: "像 VimTutor 一样下滑逐节练习 · 左侧与右侧各有独立 Jupyter 式 <strong>▶</strong> 播放演示",
      btnCheat: "速查练习",
      langBtnLabel: "EN",
      langBtnTitle: "Switch to English",
      themeDark: "☾ 深色",
      themeLight: "☀ 浅色",
      btnDownload: "下载 v0.3.1",
      leftPaneTitle: "没有 WordTeX",
      leftFontBadge: "Cambria Math · Word 默认",
      wdEqBanner: "公式工具",
      wdDocName: "WordTeX对比练习.docx - Word",
      wdTabEq: "公式",
      wdTabNoteLeft: "（已固定保留完整公式栏，点任一符号/结构插入当前激活节）",
      wdRibbonAria: "Word 原生公式功能区",
      wdBtnEqTitle: "内置公式模板",
      wdBtnEqLbl: "公式",
      wdBtnInkTitle: "演示占位：墨迹公式",
      wdBtnInkLbl: "墨迹",
      wdGrpTools: "工具",
      wdModeText: "abc 文本",
      wdBtnConvTitle: "转换为专业公式",
      wdBtnConvLbl: "转换",
      wdGrpConv: "转换",
      wdSymMoreTitle: "展开全部符号（5 大类）",
      wdGrpSym: "符号（点 ▾）",
      wdGrpStruct: "结构（全部 11 类）",
      wdPopAria: "Word 公式栏下拉面板",
      gutterProgressTitle: "已掌握节数",
      rightPaneTitle: "装了 WordTeX",
      rightFontBadge: "Latin Modern Math · 562 补全",
      skinBtnTitle: "切换真实内置 8 套浮窗皮肤",
      wdTabNoteRight: "正文任意节直接按 \\ 唤出，无需打开公式功能区",
      wtBandPill: "● 已接管正文键盘流 · 562 补全 + 104 速写宏",
      btnRightInvoke: "在当前节按 \\ 唤出",
      wtChipsTitle: "点击填入当前节试打",
      chipFavTitle: "打开收藏列表 (\\fav)",
      chipFavLbl: "★ 收藏",
      chipHistTitle: "回溯上次插入公式 (Alt+↑)",
      chipHistLbl: "↻ 历史",
      chipRefTitle: "交叉引用已编号公式 (\\ref)",
      statusLeft: "共 7 节连续练习 · Cambria Math",
      statusRight: "共 7 节连续练习 · Latin Modern Math",
      statusLocale: "中文（中国）",
      footerPrefix: "WordTeX v0.3.1 · 开源 GPL-3.0-or-later · Windows 10/11（Microsoft Word 与 WPS 文字通用） ·",
      footerSrc: "GitHub 源码",
      leftGripTitle: "公式拖拽柄",
      leftInputPlaceholder: "在此处键入公式，也可点顶部固定「公式」栏符号 / 结构",
      leftEqActionsHint: "Enter 插入正文 · Esc 取消",
      btnLeftCommit: "完成插入",
      leftCaretTitle: "公式选项",
      rightInputPlaceholder: "输 \\aa / \\fr / \\fav / \\ref 或按 Alt+↑ 回溯历史…",
      wtStarTitle: "收藏 / 取消收藏当前公式 (Ctrl+D)",
      wtFootLeft: "Enter 行内 · Ctrl+Enter 行间 · Ctrl+Shift+Enter 编号",
      wtFootRight: "Ctrl+D 收藏 · Alt+↑ 历史 · Tab 补全",
      cheatAria: "WordTeX 速查与练习册",
      cheatTitle: "WordTeX 速查练习册（来自真实内置 104 速写宏与语法糖）",
      cheatClose: "关闭 ×",
      cheatSearchPlaceholder: "搜索简写或命令，如 \\aa / frac / 矩阵",
      cheatTry: "去试打",
      cheatEmpty: "没有匹配的指令。",
      waitInput: "等待输入…",
      leftPreviewEmpty: "Cambria Math 实时预览（无补全 · 无宏展开）",
      rightPreviewEmpty: "Latin Modern Math 实时预览",
      targetLbl: "目标公式",
      targetSubLeft: "Word 默认字体",
      targetSubRight: "真实 OTF 字体",
      starterGoal: "设目标表达式为：",
      starterFreeLeft: "自由输入正文，或点右侧插入公式：",
      starterFreeRight: "直接按 \\ 唤出浮窗，双击公式可无损再编辑：",
      btnOpenLeft: "插入公式",
      btnOpenRight: "按 \\ 唤出",
      playLeftTitle: "独立播放左侧 Word 原生输入演示（人类速度）",
      playRightTitle: "独立播放右侧 WordTeX 输入演示（人类速度）",
      resetLeftTitle: "重置左侧本节",
      resetRightTitle: "重置右侧本节",
      statTitle: "静默计时（输入完成后显示总用时，无操作 5 秒或收起自动暂停）",
      statDone: "✓ 总用时",
      statRun: "● 输入中",
      statPause: "⏸ 已暂停",
      statIdle: "待开始",
      statKeysClicks: "{k}键+{c}点",
      statKeys: "{k} 键",
      statExpands: "{n} 展开",
      masteredBadge: "已掌握 ✓",
      stepLabel: "第 {n} 步：",
      fillStep: "填入本步",
      leftDoneRow: "✓ 已完成（点击公式可再编辑）",
      rightDoneRow: "✓ 本节已掌握！（双击公式无损再编辑，继续下滑练下一节 ↓）",
      chipTitleLeft: "点击再次编辑",
      chipTitleRight: "双击无损二次编辑",
      keylogIdleLeft: "本节按键记录：等待输入…",
      keylogIdleRight: "本节实时按键：等待输入…",
      keylogDone: "✓ 已完成",
      keylogRun: "进行中",
      keylogAllOps: "全部 {n} 项操作",
      keylogTailDone: "末尾按键",
      keylogTailRun: "实时按键",
      keylogCollapse: "收起总览",
      keylogExpand: "键入总览 ({n})",
      keylogFullHdr: "本节完整键入总览（共 {total}）",
      keylogTotalLeft: "{k} 键",
      keylogTotalLeftClicks: "{k} 键 + {c} 点",
      keylogTotalRight: "{k} 键 · {e} 次展开",
      sumPrefixDemo: "同速拟人对比",
      sumPrefixLive: "本节实测对比",
      sumLeftKeysClicks: "{k} 键 + {c} 点 / {s}s",
      sumLeftKeys: "{k} 键 / {s}s",
      sumFewer: "少操作 <strong>{pct}%</strong>。",
      sumSame: "操作次数相同。",
      sumMore: "多操作 <strong>{diff} 次</strong>（可能含修正按键或左侧使用了内置模板）。",
      sumBody: "{prefix}：WordTeX <strong>{rk} 键 / {rs}s</strong>（{re} 次展开），比原生 Word（{lt}）{tail}",
      popSymPrefix: "符号：",
      popStructSuffix: "（点选插入当前节）",
      popBuiltinTitle: "内置常用公式（Word 原生列表）",
      popInsertTitle: "插入 {cmd}",
      popExpandSuffix: "（点选展开）",
      warnMacro: "原生 Word 无法识别速写宏 {m}，必须手敲完整命令（如 {exp}）",
      warnSugar: "原生 Word 不支持 \\fr / \\bmat / \\SI / \\ce 等快捷指令",
      favDetail: "收藏公式（Tab 插入）",
      favEmpty: "暂无收藏，按 Ctrl+D 添加",
      refPrefix: "式 {label} ",
      refEmpty: "暂无编号公式，按 Ctrl+Shift+Enter 插入",
      macroGlyph: "宏",
      macroDetail: "速写 → {v}",
      toastNeedFormula: "请先输入公式再收藏",
      toastUnpinned: "已取消收藏",
      toastPinned: "★ 已收藏（输入 \\fav 随时复用）",
      toastAlreadyPinned: "★ 已在收藏列表中",
      toastNoHist: "暂无历史记录，先插入一条公式试试",
      toastHistRecalled: "已回溯历史 #{i}/{n}",
      keyHistStatus: "历史 {i}/{n}",
      keyFavListed: "已列出 {n} 条收藏",
      keyFavToggle: "切换收藏",
      keyTabNext: "Tab 跳入下一空位",
      keyTry: "试打",
      keyTryHint: "填入 {v}，按空格或 Tab 展开",
      keyClickPrefix: "点选 {s}",
      dynMatDetail: "{r}×{c} {label}（{env} 快捷生成）",
      dynCasesDetail: "{r} 分支分段函数（cases 快捷生成）",
      dynAlignedDetail: "{r} 行等号对齐公式组（aligned 快捷生成）",
      dynIdenDetail: "{n}×{n} 单位矩阵（identity 快捷生成）",
      cheatCatAll: "全部",
      cheatCatRec: "推荐必背",
      cheatMacroDesc: "内置速写宏（空格展开）"
    },
    en_US: {
      htmlLang: "en",
      pageTitle: "WordTeX Live Comparison — Try Before You Install",
      brandVer: "v0.3.1 Live Demo",
      topTipHtml: "Scroll like VimTutor to practice · Independent Jupyter-style <strong>▶</strong> demos on both sides",
      btnCheat: "Cheat Sheet",
      langBtnLabel: "中文",
      langBtnTitle: "切换到简体中文",
      themeDark: "☾ Dark",
      themeLight: "☀ Light",
      btnDownload: "Download v0.3.1",
      leftPaneTitle: "Without WordTeX",
      leftFontBadge: "Cambria Math · Word Default",
      wdEqBanner: "Equation Tools",
      wdDocName: "WordTeX-Practice.docx - Word",
      wdTabEq: "Equation",
      wdTabNoteLeft: "(Full Equation ribbon pinned — click any symbol/structure)",
      wdRibbonAria: "Word native Equation ribbon",
      wdBtnEqTitle: "Built-in equation templates",
      wdBtnEqLbl: "Eq",
      wdBtnInkTitle: "Demo placeholder: Ink Equation",
      wdBtnInkLbl: "Ink",
      wdGrpTools: "Tools",
      wdModeText: "abc Text",
      wdBtnConvTitle: "Convert to professional",
      wdBtnConvLbl: "Convert",
      wdGrpConv: "Conversions",
      wdSymMoreTitle: "Show all symbols (5 categories)",
      wdGrpSym: "Symbols (click ▾)",
      wdGrpStruct: "Structures (all 11 groups)",
      wdPopAria: "Word Equation ribbon popover",
      gutterProgressTitle: "Mastered sections",
      rightPaneTitle: "With WordTeX",
      rightFontBadge: "Latin Modern Math · 562 Completions",
      skinBtnTitle: "Switch among 8 built-in popup skins",
      wdTabNoteRight: "Press \\ anywhere in the body — no ribbon needed",
      wtBandPill: "● Keyboard flow active · 562 completions + 104 macros",
      btnRightInvoke: "Press \\ Here",
      wtChipsTitle: "Click to try in active section",
      chipFavTitle: "Open favorites (\\fav)",
      chipFavLbl: "★ Favs",
      chipHistTitle: "Recall last formula (Alt+↑)",
      chipHistLbl: "↻ History",
      chipRefTitle: "Cross-reference numbered equations (\\ref)",
      statusLeft: "7 sections · Cambria Math",
      statusRight: "7 sections · Latin Modern Math",
      statusLocale: "English (US)",
      footerPrefix: "WordTeX v0.3.1 · GPL-3.0-or-later · Windows 10/11 (Microsoft Word & WPS Writer) ·",
      footerSrc: "GitHub Source",
      leftGripTitle: "Equation drag handle",
      leftInputPlaceholder: "Type equation here, or click symbols/structures above",
      leftEqActionsHint: "Enter insert · Esc cancel",
      btnLeftCommit: "Insert",
      leftCaretTitle: "Equation options",
      rightInputPlaceholder: "Type \\aa / \\fr / \\fav / \\ref or press Alt+↑ for history…",
      wtStarTitle: "Pin / unpin formula (Ctrl+D)",
      wtFootLeft: "Enter Inline · Ctrl+Enter Display · Ctrl+Shift+Enter #",
      wtFootRight: "Ctrl+D Pin · Alt+↑ History · Tab Complete",
      cheatAria: "WordTeX Cheat Sheet & Practice",
      cheatTitle: "WordTeX Cheat Sheet (104 built-in shorthand macros & syntax sugar)",
      cheatClose: "Close ×",
      cheatSearchPlaceholder: "Search macro or command, e.g. \\aa / frac / matrix",
      cheatTry: "Try",
      cheatEmpty: "No matching commands.",
      waitInput: "Waiting for input…",
      leftPreviewEmpty: "Cambria Math live preview (no completion · no macros)",
      rightPreviewEmpty: "Latin Modern Math live preview",
      targetLbl: "Target",
      targetSubLeft: "Word default font",
      targetSubRight: "True OTF font",
      starterGoal: "Target expression:",
      starterFreeLeft: "Type freely, or click Insert Equation on the right:",
      starterFreeRight: "Press \\ to open popup; double-click an equation to re-edit:",
      btnOpenLeft: "Insert Eq",
      btnOpenRight: "Press \\",
      playLeftTitle: "Play Word native typing demo independently (human pace)",
      playRightTitle: "Play WordTeX typing demo independently (human pace)",
      resetLeftTitle: "Reset left side",
      resetRightTitle: "Reset right side",
      statTitle: "Silent timer (shows total when done; auto-pauses after 5s idle or close)",
      statDone: "✓ Total",
      statRun: "● Typing",
      statPause: "⏸ Paused",
      statIdle: "Ready",
      statKeysClicks: "{k}k+{c}c",
      statKeys: "{k} keys",
      statExpands: "{n} exp.",
      masteredBadge: "Done ✓",
      stepLabel: "Step {n}: ",
      fillStep: "Fill step",
      leftDoneRow: "✓ Completed (click equation to re-edit)",
      rightDoneRow: "✓ Mastered! (double-click to re-edit losslessly, scroll down ↓)",
      chipTitleLeft: "Click to edit again",
      chipTitleRight: "Double-click to re-edit losslessly",
      keylogIdleLeft: "Keylog: waiting for input…",
      keylogIdleRight: "Live keys: waiting for input…",
      keylogDone: "✓ Done",
      keylogRun: "Active",
      keylogAllOps: "{n} ops total",
      keylogTailDone: "Final keys",
      keylogTailRun: "Live keys",
      keylogCollapse: "Hide log",
      keylogExpand: "Keylog ({n})",
      keylogFullHdr: "Full section keylog ({total})",
      keylogTotalLeft: "{k} keys",
      keylogTotalLeftClicks: "{k} keys + {c} clicks",
      keylogTotalRight: "{k} keys · {e} exp.",
      sumPrefixDemo: "Same-pace demo",
      sumPrefixLive: "Your comparison",
      sumLeftKeysClicks: "{k} keys + {c} clicks / {s}s",
      sumLeftKeys: "{k} keys / {s}s",
      sumFewer: "<strong>{pct}%</strong> fewer ops.",
      sumSame: "same number of ops.",
      sumMore: "<strong>{diff}</strong> more ops (may include edits or a template on the left).",
      sumBody: "{prefix}: WordTeX <strong>{rk} keys / {rs}s</strong> ({re} exp.) vs Word ({lt}), {tail}",
      popSymPrefix: "Symbols: ",
      popStructSuffix: " (click to insert)",
      popBuiltinTitle: "Built-in Equations (Word native list)",
      popInsertTitle: "Insert {cmd}",
      popExpandSuffix: " (click to expand)",
      warnMacro: "Native Word does not recognize {m}; type full LaTeX ({exp})",
      warnSugar: "Native Word does not support \\fr / \\bmat / \\SI / \\ce shorthands",
      favDetail: "Pinned formula (Tab to insert)",
      favEmpty: "No favorites yet — press Ctrl+D to pin",
      refPrefix: "Eq. {label} ",
      refEmpty: "No numbered equations — press Ctrl+Shift+Enter",
      macroGlyph: "M",
      macroDetail: "Macro → {v}",
      toastNeedFormula: "Type a formula first to pin it",
      toastUnpinned: "Unpinned",
      toastPinned: "★ Pinned (type \\fav to recall)",
      toastAlreadyPinned: "★ Already pinned",
      toastNoHist: "No history yet — insert a formula first",
      toastHistRecalled: "Recalled history #{i}/{n}",
      keyHistStatus: "History {i}/{n}",
      keyFavListed: "Listed {n} favorite(s)",
      keyFavToggle: "Toggle pin",
      keyTabNext: "Tab next slot",
      keyTry: "Try",
      keyTryHint: "Inserted {v} — press Space or Tab",
      keyClickPrefix: "Click {s}",
      dynMatDetail: "{r}×{c} {label} ({env} generator)",
      dynCasesDetail: "{r}-branch cases (cases generator)",
      dynAlignedDetail: "{r}-row aligned (aligned generator)",
      dynIdenDetail: "{n}×{n} identity (identity generator)",
      cheatCatAll: "All",
      cheatCatRec: "Recommended",
      cheatMacroDesc: "Built-in macro (Space to expand)"
    }
  };

  // Exact match with wordtex/i18n.py
  const SKIN_NAMES_EN = {
    mono_light: "Pure White · Bold Frame (Default)",
    warm_ivory: "Warm Ivory · Eye-Care",
    oxford_navy: "Oxford Navy · Academic",
    forest_sage: "Forest Sage · Classic",
    bordeaux_ink: "Bordeaux Ink · Vintage",
    nordic_slate: "Nordic Slate · Minimal",
    mono_dark: "Obsidian Dark · Minimal",
    midnight_slate: "Midnight Slate · Dark"
  };

  const SKIN_SHORT_EN = {
    mono_light: "Monochrome",
    warm_ivory: "Warm Ivory",
    oxford_navy: "Oxford Navy",
    forest_sage: "Forest Sage",
    bordeaux_ink: "Bordeaux",
    nordic_slate: "Nordic Slate",
    mono_dark: "Obsidian",
    midnight_slate: "Midnight"
  };

  const DETAIL_OVERRIDES_EN = {
    "无穷积分快捷片段": "Improper integral snippet",
    "求和 i=1..n 快捷片段": "Sum i=1..n snippet",
    "小于等于 (简写)": "Less or equal (short)",
    "大于等于 (简写)": "Greater or equal (short)",
    "不等于 (简写)": "Not equal (short)",
    "细空格 Thin Space (微分 dx 前常用)": "Thin Space (for dx)"
  };

  const DYN_MATRIX_EN = {
    "": "plain matrix",
    b: "bmatrix",
    p: "pmatrix",
    v: "determinant",
    V: "norm matrix",
    B: "Bmatrix"
  };

  const SYM_CATS_EN = {
    "基础数学": "Basic Math",
    "希腊字母": "Greek",
    "运算符": "Operators",
    "箭头": "Arrows",
    "字母类符号": "Letterlike"
  };

  const BUILTIN_EQS_EN = {
    "圆的面积": "Area of Circle",
    "二项式定理": "Binomial Theorem",
    "二次求根公式": "Quadratic Formula",
    "傅里叶级数": "Fourier Series"
  };

  const STRUCT_LABELS_EN = {
    frac: ["Frac", "Fractions"],
    script: ["Script", "Scripts"],
    rad: ["Root", "Radicals"],
    int: ["Int", "Integrals"],
    bigop: ["Op", "Large Operators"],
    brack: ["Brk", "Brackets & Cases"],
    func: ["Func", "Trig & Hyperbolic"],
    acc: ["Acc", "Accents"],
    lim: ["Lim", "Limits & Logs"],
    op: ["Rel", "Operators & Relations"],
    mat: ["Mat", "Matrices"]
  };

  const STRUCT_ITEMS_EN = {
    "上下式分数": "Stacked Fraction", "斜式分数": "Skewed Fraction", "大型分数": "Display Fraction", "紧凑分数": "Text Fraction", "偏导分数": "Partial Derivative", "常导分数": "Derivative",
    "上标": "Superscript", "下标": "Subscript", "上下标": "Sub & Super", "左上下标": "Left Sub & Super", "自然指数": "Exponential",
    "平方根": "Square Root", "n 次根": "n-th Root", "立方根": "Cube Root", "四次根": "4th Root", "二次公式": "Quadratic Formula",
    "不定积分": "Indefinite", "定积分": "Definite", "双重积分": "Double", "带限双重积分": "Double (D)", "三重积分": "Triple", "环路积分": "Contour",
    "求和": "Sum", "上下限求和": "Sum (i=1..n)", "连乘": "Product", "上下限连乘": "Product (i=1..n)", "并集": "Big Union", "交集": "Big Intersection",
    "圆括号": "Parentheses", "方括号": "Brackets", "花括号": "Braces", "绝对值": "Abs Value", "范数": "Norm", "尖括号": "Angle Brackets", "分段函数": "Cases",
    "上点": "Dot", "双上点": "Double Dot", "上横线": "Bar", "尖帽": "Hat", "宽尖帽": "Wide Hat", "波浪线": "Tilde", "向量箭头": "Vector", "长箭头": "Over Arrow", "上花括号": "Overbrace",
    "趋于 0 极限": "Limit x→0", "趋于 ∞ 极限": "Limit n→∞", "对数 log": "Log", "自然对数 ln": "Natural Log", "常用对数 lg": "Common Log", "最大值 max": "Max", "最小值 min": "Min", "上确界 sup": "Sup", "下确界 inf": "Inf",
    "定义为": "Defined As", "约等于": "Approx", "全等于": "Equivalent", "同构": "Congruent", "带字箭头": "Labeled Arrow", "等号上方字": "Text Over =",
    "2×1 列向量": "2×1 Column", "2×2 方括号": "2×2 Brackets", "2×3 矩阵": "2×3 Matrix", "3×3 方括号": "3×3 Brackets", "2×2 圆括号": "2×2 Parens", "2×2 行列式": "2×2 Det", "3 阶单位阵": "3×3 Identity", "m×n 通式": "m×n General"
  };

  const LESSONS_EN = {
    greek: {
      num: "1/6",
      label: "Greek Letters & Scripts",
      leftSteps: [
        "Click “Insert Eq” in this section (or press <code>Alt+=</code>)",
        "Type <code>\\alpha^{2} + \\beta^{3} = \\infty</code> (or use the ribbon above)",
        "Press <code>Enter</code> to insert into the document"
      ],
      rightSteps: [
        "Press <code>\\</code> in this section to open the popup",
        "Type <code>\\aa</code> + <code>Space</code> → auto-expands to <code>\\alpha</code>",
        "Continue with <code>\\sr + \\bb\\cb = \\ooo</code> (Space expands each)",
        "Press <code>Enter</code> to insert and close the popup"
      ]
    },
    dirichlet: {
      num: "2/6",
      label: "Dirichlet Integral",
      leftSteps: [
        "Click “Insert Eq” in this section (or press <code>Alt+=</code>)",
        "Type <code>\\int_0^\\infty \\frac{\\sin x}{x}\\,\\mathrm{d}x</code> (43 keys)",
        "Press <code>Enter</code> to insert into the document"
      ],
      rightSteps: [
        "Press <code>\\</code>, type <code>\\int_0^\\ooo</code> + <code>Space</code>",
        "Type <code>\\fr</code> + <code>Tab</code> to scaffold the fraction",
        "Fill numerator <code>\\sin x</code>, press <code>Tab</code>, fill <code>x</code>",
        "Type <code>\\,\\dd</code> + <code>Space</code> for <code>\\mathrm{d}</code>, then <code>x</code>",
        "Press <code>Ctrl+Shift+Enter</code> for a numbered equation"
      ]
    },
    cases: {
      num: "3/6",
      label: "Dynamic Piecewise Cases",
      leftSteps: [
        "Open “Brk ▾” above and pick Cases (or click “Insert Eq”)",
        "Manually fill all 3 branches with <code>&amp;</code> and <code>\\\\</code>",
        "Press <code>Enter</code> to insert into the document"
      ],
      rightSteps: [
        "Press <code>\\</code>, type <code>f(x)=\\cases3</code> + <code>Tab</code> for a 3-branch frame",
        "Type <code>x\\sr</code> + <code>Space</code> for <code>x^{2}</code>, <code>Tab</code> to enter <code>x&gt;0</code>",
        "Press <code>Tab</code> through the last two rows (<code>0, x=0</code> and <code>-x, x&lt;0</code>)",
        "Press <code>Ctrl+Enter</code> for a centered display equation"
      ]
    },
    matrix: {
      num: "4/6",
      label: "Dynamic Matrix",
      leftSteps: [
        "Open “Mat ▾” above and pick 2×2 Brackets (or click “Insert Eq”)",
        "Fill in <code>\\alpha, \\beta, \\gamma, \\delta</code>",
        "Press <code>Enter</code> to insert into the document"
      ],
      rightSteps: [
        "Press <code>\\</code>, type <code>\\bmat22</code> + <code>Tab</code> to create a 2×2 matrix",
        "Inside cells, type <code>\\aa</code> and <code>\\bb</code> directly",
        "Press <code>Tab</code> to jump to row 2 and fill <code>\\gm</code>, <code>\\delta</code>",
        "Press <code>Ctrl+Enter</code> to insert"
      ]
    },
    sugar: {
      num: "5/6",
      label: "Units & Chemistry",
      leftSteps: [
        "Click “Insert Eq” in this section (or press <code>Alt+=</code>)",
        "Type <code>\\text{9.8 m/s}^2,\\;\\text{H}_2\\text{O}</code>",
        "Press <code>Enter</code> to insert into the document"
      ],
      rightSteps: [
        "Press <code>\\</code>, type SI unit <code>\\SI{9.8}{m/s^2}</code>",
        "Continue with chemical formula <code>,\\;\\ce{H2O}</code>",
        "Press <code>Enter</code> to insert"
      ]
    },
    features: {
      num: "6/6",
      label: "Favorites, History & Refs",
      leftSteps: [
        "Native Word has no formula favorites or input history",
        "Repeating an equation means retyping or copy-pasting from the doc",
        "Cross-references require manual field insertion and refreshes"
      ],
      rightSteps: [
        "Type <code>\\LL(\\the) = \\fr</code> + <code>Tab</code> (<code>1</code>/<code>n</code>), then <code>\\sumi</code> + <code>Tab</code> and <code>(y_i-\\hat{y}_i)\\sr</code>",
        "Click <code>☆</code> or press <code>Ctrl+D</code> to pin (recall later via <code>\\fav</code>)",
        "Press <code>Ctrl+Shift+Enter</code> to insert numbered (history via <code>Alt+↑</code>, ref via <code>\\ref</code>)"
      ]
    },
    free: {
      num: "Free",
      label: "Free Sandbox",
      leftSteps: [],
      rightSteps: []
    }
  };

  const DEMO_EXP_EN = {
    "Tab 跳入分母 {}": "Tab jumps to denominator {}",
    "\\cases3 + Tab → 3 分支 cases": "\\cases3 + Tab → 3-branch cases",
    "Tab 跳至条件位": "Tab jumps to condition",
    "\\aa → \\alpha（矩阵内免 Tab）": "\\aa → \\alpha (no Tab needed)",
    "Tab 跳至下一单元格": "Tab jumps to next cell",
    "\\SI 自动直立排版单位": "\\SI formats upright units",
    "\\ce 自动生成化学下标": "\\ce auto-subscripts formulas",
    "★ 已收藏，\\fav 随时复用": "★ Pinned — recall with \\fav",
    "已入历史（Alt+↑ · \\ref）": "Saved to history (Alt+↑ · \\ref)"
  };

  const CHEAT_CATS_EN = {
    "推荐必背": "Recommended",
    "希腊字母": "Greek",
    "微积分": "Calculus",
    "上下标": "Scripts",
    "常用符号": "Common",
    "全部": "All"
  };

  const CHEAT_DESC_EN = {
    "\\aa": "Greek letter α (Space to expand)",
    "\\bb": "Greek letter β",
    "\\gm": "Greek letter γ (not \\gg)",
    "\\sr": "Squared superscript",
    "\\cb": "Cubed superscript",
    "\\ooo": "Infinity symbol ∞",
    "\\dd": "Upright differential d",
    "\\ee": "Upright Euler constant e",
    "\\fr": "Fraction with Tab slots",
    "\\bmat22 / \\bmatMN": "Dynamic 1–8×1–8 matrix (\\mat/\\bmat/\\pmat/\\vmat/\\Vmat/\\Bmat, x or * separator)",
    "\\iden2–\\iden8": "Dynamic 2–8 identity matrix (e.g. \\iden2, \\iden3, \\iden4, outputs pmatrix)",
    "\\cases2–\\cases8": "Dynamic 2–8 branch piecewise cases (e.g. \\cases3)",
    "\\aligned2–\\aligned8": "Dynamic 2–8 row aligned equations (also \\align3)",
    "\\SI{9.8}{m/s^2}": "Upright SI physical units",
    "\\ce{H2O}": "Auto-subscripted chemical formula"
  };

  function t(lang, key, vars) {
    const code = normalizeLang(lang);
    const tbl = STRINGS[code] || STRINGS[DEFAULT_LANG];
    let s = tbl[key] != null ? tbl[key] : (STRINGS[DEFAULT_LANG][key] != null ? STRINGS[DEFAULT_LANG][key] : key);
    if (vars) {
      s = s.replace(/\{([a-zA-Z0-9_]+)\}/g, (_, k) => (vars[k] != null ? String(vars[k]) : `{${k}}`));
    }
    return s;
  }

  function skinName(skin, lang, isShort) {
    if (!skin) return "";
    if (normalizeLang(lang) === "en_US") {
      if (isShort) return SKIN_SHORT_EN[skin.id] || skin.name.split(" · ")[0];
      return SKIN_NAMES_EN[skin.id] || skin.name;
    }
    return isShort ? skin.name.split(" · ")[0] : skin.name;
  }

  function completionDetail(detail, lang) {
    const text = String(detail || "").trim();
    if (normalizeLang(lang) !== "en_US") return text;
    if (DETAIL_OVERRIDES_EN[text]) return DETAIL_OVERRIDES_EN[text];
    const m = text.match(/^.+?([A-Za-z\\][A-Za-z0-9\s/.,'’()\[\]{}|\\=-]+)$/);
    if (m && !/[\u4e00-\u9fff]/.test(m[1])) return m[1].trim();
    const stripped = text.replace(/[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+/g, " ").replace(/\s{2,}/g, " ").trim();
    return stripped || text;
  }

  function localizeExp(exp, lang) {
    const text = String(exp || "");
    if (!text || normalizeLang(lang) !== "en_US") return text;
    if (DEMO_EXP_EN[text]) return DEMO_EXP_EN[text];
    if (text.startsWith("填入 ") && text.includes("按空格或 Tab 展开")) {
      const m = text.match(/^填入\s+(.+?)，按空格或 Tab 展开$/);
      if (m) return `Inserted ${m[1]} — press Space or Tab`;
    }
    if (text.startsWith("点选 ")) return "Click " + text.slice(3);
    if (text === "Tab 跳入下一空位") return "Tab next slot";
    if (text === "切换收藏") return "Toggle pin";
    const mh = text.match(/^历史\s+(\d+\/\d+)$/);
    if (mh) return `History ${mh[1]}`;
    const mf = text.match(/^已列出\s+(\d+)\s+条收藏$/);
    if (mf) return `Listed ${mf[1]} favorite(s)`;
    if (text === "暂无收藏，按 Ctrl+D 添加") return "No favorites yet — press Ctrl+D to pin";
    return text;
  }

  window.WORDTEX_DEMO_I18N = {
    STORAGE_KEY,
    DEFAULT_LANG,
    normalizeLang,
    detectInitialLang,
    saveLangPref,
    t,
    skinName,
    completionDetail,
    localizeExp,
    DYN_MATRIX_EN,
    SYM_CATS_EN,
    BUILTIN_EQS_EN,
    STRUCT_LABELS_EN,
    STRUCT_ITEMS_EN,
    LESSONS_EN,
    CHEAT_CATS_EN,
    CHEAT_DESC_EN
  };
})();
