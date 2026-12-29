"""VS Code LaTeX Workshop-inspired autocomplete command & snippet catalog
covering the full 4-page 'LaTeX Mathematical Symbols' (NFSS + amssymb) reference."""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence


@dataclass(frozen=True)
class CompletionItem:
    trigger: str        # e.g. r"\frac"
    snippet: str        # e.g. r"\frac{$1}{$2}$0"
    symbol: str         # Short glyph/icon badge shown on the left, e.g. "𝑎/𝑏", "α", "∑"
    detail: str         # Human-readable description (Chinese + English)
    category: str       # Group name
    priority: int = 50  # Higher = ranked earlier on prefix ties (0..100)
    action_kind: str = ""     # Optional special action, e.g. "xref" for live Word REF field
    action_payload: str = ""  # Optional payload, e.g. Word bookmark name for `\ref`


# Built-in curated catalog covering the classic 4-page LaTeX Mathematical Symbols
# sheet (amssymb + NFSS): Greek & Hebrew, constructs, delimiters, big operators,
# standard functions, binary operators, relations, negated relations, arrows,
# miscellaneous symbols, math accents, arrays/environments, and font styles.
BUILTIN_ITEMS: List[CompletionItem] = [
    # =========================================================================
    # 1. Constructs & Calculus Shortcuts (结构与微积分快捷结构)
    # =========================================================================
    CompletionItem(r"\frac", r"\frac{$1}{$2}$0", "𝑎/𝑏", "分式 Fraction", "结构", 100),
    CompletionItem(r"\dfrac", r"\dfrac{$1}{$2}$0", "𝑎/𝑏", "行间标准分式 Display Fraction", "结构", 96),
    CompletionItem(r"\tfrac", r"\tfrac{$1}{$2}$0", "ᵃ⁄ᵦ", "行内紧凑分式 Text Fraction", "结构", 88),
    CompletionItem(r"\cfrac", r"\cfrac{$1}{$2}$0", "𝑎/𝑏", "连分式 Continued Fraction", "结构", 82),
    CompletionItem(r"\sqrt", r"\sqrt{$1}$0", "√𝑥", "平方根 Square Root", "结构", 99),
    CompletionItem(r"\sqrtn", r"\sqrt[$1]{$2}$0", "ⁿ√𝑥", "n 次方根 n-th Root", "结构", 92),
    CompletionItem(r"\overline", r"\overline{$1}$0", "𝑥̅", "长上划线 Overline", "结构", 92),
    CompletionItem(r"\underline", r"\underline{$1}$0", "𝑥̲", "下划线 Underline", "结构", 87),
    CompletionItem(r"\widehat", r"\widehat{$1}$0", "𝑥̂", "宽尖帽 Wide Hat", "结构", 89),
    CompletionItem(r"\widetilde", r"\widetilde{$1}$0", "𝑥̃", "宽波浪号 Wide Tilde", "结构", 88),
    CompletionItem(r"\overrightarrow", r"\overrightarrow{$1}$0", "𝐴𝐵⃗", "长右向量箭头 Over Right Arrow", "结构", 87),
    CompletionItem(r"\overleftarrow", r"\overleftarrow{$1}$0", "⃖𝐴𝐵", "长左向量箭头 Over Left Arrow", "结构", 83),
    CompletionItem(r"\overbrace", r"\overbrace{$1}^{$2}$0", "⏞", "上花括号标注 Overbrace", "结构", 85),
    CompletionItem(r"\underbrace", r"\underbrace{$1}_{$2}$0", "⏟", "下花括号标注 Underbrace", "结构", 86),
    CompletionItem(r"\overset", r"\overset{$1}{$2}$0", "ᵃ𝑥", "上方堆叠标注 Overset", "结构", 83),
    CompletionItem(r"\underset", r"\underset{$1}{$2}$0", "ₓ𝑎", "下方堆叠标注 Underset", "结构", 83),
    CompletionItem(r"\binom", r"\binom{$1}{$2}$0", "(ⁿₖ)", "二项式系数 Binomial", "结构", 86),
    CompletionItem(r"\overleftrightarrow", r"\overleftrightarrow{$1}$0", "𝐴𝐵↔", "长双向箭头 Over Left-Right Arrow", "结构", 83),
    CompletionItem(r"\boxed", r"\boxed{$1}$0", "□", "公式加框 Boxed Formula", "结构", 88),
    CompletionItem(r"\cancel", r"\cancel{$1}$0", "⁄𝑥", "斜线消去 Cancel", "结构", 85),
    CompletionItem(r"\bcancel", r"\bcancel{$1}$0", "╲𝑥", "反斜线消去 Back Cancel", "结构", 80),
    CompletionItem(r"\xcancel", r"\xcancel{$1}$0", "✕", "交叉消去 Cross Cancel", "结构", 80),
    CompletionItem(r"\substack", r"\substack{$1 \\ $2}$0", "ᵃ⁄ᵦ", "多行上下标 Substack", "结构", 84),
    CompletionItem(r"\pfrac", r"\frac{\partial $1}{\partial $2}$0", "∂𝑦/∂𝑥", "偏导分式 Partial Derivative", "微积分", 94),
    CompletionItem(r"\dfrac_d", r"\frac{\mathrm{d} $1}{\mathrm{d} $2}$0", "d𝑦/d𝑥", "常导分式 Derivative", "微积分", 91),

    # =========================================================================
    # 2. Big Operators (大型运算符)
    # =========================================================================
    CompletionItem(r"\sum", r"\sum_{$1}^{$2} $0", "∑", "求和 Summation", "大型算子", 99),
    CompletionItem(r"\sumi", r"\sum_{i=1}^{n} $0", "∑ᵢ", "求和 i=1..n 快捷片段", "大型算子", 91),
    CompletionItem(r"\prod", r"\prod_{$1}^{$2} $0", "∏", "连乘 Product", "大型算子", 92),
    CompletionItem(r"\coprod", r"\coprod_{$1}^{$2} $0", "∐", "余积 Coproduct", "大型算子", 78),
    CompletionItem(r"\int", r"\int_{$1}^{$2} $0", "∫", "定积分/不定积分 Integral", "大型算子", 99),
    CompletionItem(r"\inti", r"\int_{-\infty}^{+\infty} $1 \,\mathrm{d}$2$0", "∫∞", "无穷积分快捷片段", "大型算子", 89),
    CompletionItem(r"\oint", r"\oint_{$1} $0", "∮", "环路积分 Contour Integral", "大型算子", 87),
    CompletionItem(r"\iint", r"\iint_{$1} $0", "∬", "二重积分 Double Integral", "大型算子", 88),
    CompletionItem(r"\iiint", r"\iiint_{$1} $0", "∭", "三重积分 Triple Integral", "大型算子", 85),
    CompletionItem(r"\iiiint", r"\iiiint_{$1} $0", "⨌", "四重积分 Quadruple Integral", "大型算子", 78),
    CompletionItem(r"\oiint", r"\oiint_{$1} $0", "∯", "闭曲面积分 Surface Integral", "大型算子", 82),
    CompletionItem(r"\oiiint", r"\oiiint_{$1} $0", "∰", "闭体积分 Volume Integral", "大型算子", 78),
    CompletionItem(r"\limits", r"\sum\limits_{$1}^{$2} $0", "∑ₐᵇ", "上下正中限 Limits", "大型算子", 79),
    CompletionItem(r"\nolimits", r"\sum\nolimits_{$1}^{$2} $0", "∑ᵃᵇ", "侧边上下限 Nolimits", "大型算子", 79),
    CompletionItem(r"\bigcap", r"\bigcap_{$1}^{$2} $0", "⋂", "大交集 Big Intersection", "大型算子", 87),
    CompletionItem(r"\bigcup", r"\bigcup_{$1}^{$2} $0", "⋃", "大并集 Big Union", "大型算子", 87),
    CompletionItem(r"\bigsqcup", r"\bigsqcup_{$1}^{$2} $0", "⨆", "大方并集 Big Square Union", "大型算子", 75),
    CompletionItem(r"\bigvee", r"\bigvee_{$1}^{$2} $0", "⋁", "大析取/上确界 Big Vee", "大型算子", 77),
    CompletionItem(r"\bigwedge", r"\bigwedge_{$1}^{$2} $0", "⋀", "大合取/外积 Big Wedge", "大型算子", 77),
    CompletionItem(r"\bigodot", r"\bigodot_{$1}^{$2} $0", "⨀", "大圆点积 Big Odot", "大型算子", 76),
    CompletionItem(r"\bigotimes", r"\bigotimes_{$1}^{$2} $0", "⨂", "大张量积 Big Otimes", "大型算子", 80),
    CompletionItem(r"\bigoplus", r"\bigoplus_{$1}^{$2} $0", "⨁", "大直和 Big Oplus", "大型算子", 81),
    CompletionItem(r"\biguplus", r"\biguplus_{$1}^{$2} $0", "⨄", "大多重集并 Big Uplus", "大型算子", 74),

    # =========================================================================
    # 3. Arrays, Matrices & Environments (数组与矩阵环境)
    # =========================================================================
    CompletionItem(r"\array", r"\begin{array}{${1:cc}} $2 & $3 \\ $4 & $5 \end{array}$0", "arr", "对齐数组环境 Array Table", "矩阵/环境", 93),
    CompletionItem(r"\bmatrix", r"\begin{bmatrix} $1 & $2 \\ $3 & $4 \end{bmatrix}$0", "[⋯]", "方括号矩阵 [ ] Matrix", "矩阵/环境", 96),
    CompletionItem(r"\pmatrix", r"\begin{pmatrix} $1 & $2 \\ $3 & $4 \end{pmatrix}$0", "(⋯)", "圆括号矩阵 ( ) Matrix", "矩阵/环境", 95),
    CompletionItem(r"\vmatrix", r"\begin{vmatrix} $1 & $2 \\ $3 & $4 \end{vmatrix}$0", "|⋯|", "行列式 | | Determinant", "矩阵/环境", 92),
    CompletionItem(r"\Vmatrix", r"\begin{Vmatrix} $1 & $2 \\ $3 & $4 \end{Vmatrix}$0", "‖⋯‖", "范数矩阵 ‖ ‖ Matrix", "矩阵/环境", 84),
    CompletionItem(r"\Bmatrix", r"\begin{Bmatrix} $1 & $2 \\ $3 & $4 \end{Bmatrix}$0", "{⋯}", "花括号矩阵 { } Matrix", "矩阵/环境", 83),
    CompletionItem(r"\matrix", r"\begin{matrix} $1 & $2 \\ $3 & $4 \end{matrix}$0", "⋯", "无括号矩阵 Plain Matrix", "矩阵/环境", 85),
    CompletionItem(r"\cases", r"\begin{cases} $1, & $2 \\ $3, & $4 \end{cases}$0", "{=", "分段函数 Piecewise Cases", "矩阵/环境", 96),
    CompletionItem(r"\aligned", r"\begin{aligned} $1 &= $2 \\ $3 &= $4 \end{aligned}$0", "≡", "多行等号对齐 Aligned Equations", "矩阵/环境", 94),
    CompletionItem(r"\smallmatrix", r"\begin{smallmatrix} $1 & $2 \\ $3 & $4 \end{smallmatrix}$0", "⋯", "行内小型矩阵 Small Matrix", "矩阵/环境", 84),
    CompletionItem(r"\pmatrix*", r"\begin{pmatrix*}[${1:r}] $2 & $3 \\ $4 & $5 \end{pmatrix*}$0", "(⋯)", "可对齐圆括号矩阵 Aligned pmatrix*", "矩阵/环境", 80),
    CompletionItem(r"\bmatrix*", r"\begin{bmatrix*}[${1:r}] $2 & $3 \\ $4 & $5 \end{bmatrix*}$0", "[⋯]", "可对齐方括号矩阵 Aligned bmatrix*", "矩阵/环境", 81),
    CompletionItem(r"\vmatrix*", r"\begin{vmatrix*}[${1:r}] $2 & $3 \\ $4 & $5 \end{vmatrix*}$0", "|⋯|", "可对齐行列式 Aligned vmatrix*", "矩阵/环境", 79),
    CompletionItem(r"\rcases", r"\begin{rcases} $1, & $2 \\ $3, & $4 \end{rcases}$0", "=}", "右花括号分段 Right Cases", "矩阵/环境", 82),
    CompletionItem(r"\dcases", r"\begin{dcases} $1, & $2 \\ $3, & $4 \end{dcases}$0", "{=", "展示尺寸分段函数 Display Cases", "矩阵/环境", 82),
    CompletionItem(r"\begin", r"\begin{${1:matrix}} $2 \end{${1:matrix}}$0", "env", "通用环境 Begin/End Environment", "矩阵/环境", 90),

    # =========================================================================
    # 4. Delimiters (定界符与自适应括号)
    # =========================================================================
    CompletionItem(r"\lr()", r"\left( $1 \right)$0", "(⋅)", "自适应圆括号 \\left( ... \\right)", "括号", 94),
    CompletionItem(r"\lr[]", r"\left[ $1 \right]$0", "[⋅]", "自适应方括号 \\left[ ... \\right]", "括号", 93),
    CompletionItem(r"\lr{}", r"\left\{ $1 \right\}$0", "{⋅}", "自适应花括号 \\left\\{ ... \\right\\}", "括号", 92),
    CompletionItem(r"\lr||", r"\left| $1 \right|$0", "|⋅|", "自适应绝对值 \\left| ... \\right|", "括号", 91),
    CompletionItem(r"\norm", r"\left\| $1 \right\|$0", "‖⋅‖", "自适应范数 \\left\\| ... \\right\\|", "括号", 91),
    CompletionItem(r"\ang", r"\left\langle $1 \right\rangle$0", "⟨⋅⟩", "自适应内积尖括号 Angle Pair", "括号", 87),
    CompletionItem(r"\left", r"\left", "left", "左自适应定界符 Left Delimiter", "括号", 85),
    CompletionItem(r"\right", r"\right", "rght", "右自适应定界符 Right Delimiter", "括号", 82),
    CompletionItem(r"\vert", r"\vert", "|", "单竖线定界符 Vertical Bar", "括号", 80),
    CompletionItem(r"\lvert", r"\lvert", "|", "左单竖线 Left Vertical Bar", "括号", 78),
    CompletionItem(r"\rvert", r"\rvert", "|", "右单竖线 Right Vertical Bar", "括号", 78),
    CompletionItem(r"\Vert", r"\Vert", "‖", "双竖线定界符 Double Vertical Bar", "括号", 80),
    CompletionItem(r"\lVert", r"\lVert", "‖", "左双竖线 Left Double Bar", "括号", 78),
    CompletionItem(r"\rVert", r"\rVert", "‖", "右双竖线 Right Double Bar", "括号", 78),
    CompletionItem(r"\llbracket", r"\llbracket", "⟦", "左双线方括号 Left Double Bracket", "括号", 79),
    CompletionItem(r"\rrbracket", r"\rrbracket", "⟧", "右双线方括号 Right Double Bracket", "括号", 79),
    CompletionItem(r"\middle", r"\left( $1 \middle| $2 \right)$0", "∣", "中间自适应定界符 Middle Delimiter", "括号", 79),
    CompletionItem(r"\bigl", r"\bigl( $1 \bigr)$0", "(", "大号左定界符 Big Left Delimiter", "括号", 76),
    CompletionItem(r"\bigr", r"\bigl( $1 \bigr)$0", ")", "大号右定界符 Big Right Delimiter", "括号", 75),
    CompletionItem(r"\Bigl", r"\Bigl( $1 \Bigr)$0", "(", "特大左定界符 Bigl Delimiter", "括号", 75),
    CompletionItem(r"\Bigr", r"\Bigl( $1 \Bigr)$0", ")", "特大右定界符 Bigr Delimiter", "括号", 74),
    CompletionItem(r"\|", r"\|", "‖", "双竖线范数符 Double Bar", "括号", 81),
    CompletionItem(r"\{", r"\{", "{", "左花括号 Left Curly Brace", "括号", 82),
    CompletionItem(r"\}", r"\}", "}", "右花括号 Right Curly Brace", "括号", 82),
    CompletionItem(r"\langle", r"\langle", "⟨", "左尖括号 Left Angle Bracket", "括号", 82),
    CompletionItem(r"\rangle", r"\rangle", "⟩", "右尖括号 Right Angle Bracket", "括号", 82),
    CompletionItem(r"\lfloor", r"\lfloor", "⌊", "左向下取整括号 Left Floor", "括号", 82),
    CompletionItem(r"\rfloor", r"\rfloor", "⌋", "右向下取整括号 Right Floor", "括号", 81),
    CompletionItem(r"\lceil", r"\lceil", "⌈", "左向上取整括号 Left Ceiling", "括号", 82),
    CompletionItem(r"\rceil", r"\rceil", "⌉", "右向上取整括号 Right Ceiling", "括号", 81),
    CompletionItem(r"\backslash", r"\backslash", "\\", "反斜杠定界符 Backslash", "括号", 76),
    CompletionItem(r"\ulcorner", r"\ulcorner", "⌜", "左上角括号 Upper-Left Corner", "括号", 72),
    CompletionItem(r"\urcorner", r"\urcorner", "⌝", "右上角括号 Upper-Right Corner", "括号", 72),
    CompletionItem(r"\llcorner", r"\llcorner", "⌞", "左下角括号 Lower-Left Corner", "括号", 72),
    CompletionItem(r"\lrcorner", r"\lrcorner", "⌟", "右下角括号 Lower-Right Corner", "括号", 72),
    CompletionItem(r"\uparrow", r"\uparrow", "↑", "上箭头定界符 Up Arrow", "括号", 84),
    CompletionItem(r"\Uparrow", r"\Uparrow", "⇑", "双线上箭头 Double Up Arrow", "括号", 78),
    CompletionItem(r"\downarrow", r"\downarrow", "↓", "下箭头定界符 Down Arrow", "括号", 84),
    CompletionItem(r"\Downarrow", r"\Downarrow", "⇓", "双线下箭头 Double Down Arrow", "括号", 78),
    CompletionItem(r"\updownarrow", r"\updownarrow", "↕", "上下双向箭头 Up-Down Arrow", "括号", 76),
    CompletionItem(r"\Updownarrow", r"\Updownarrow", "⇕", "双线上下箭头 Double Up-Down Arrow", "括号", 74),

    # =========================================================================
    # 5. Math Accents (数学重音与顶部修饰符)
    # =========================================================================
    CompletionItem(r"\hat", r"\hat{$1}$0", "𝑥̂", "尖帽符号 Hat", "修饰", 95),
    CompletionItem(r"\bar", r"\bar{$1}$0", "𝑥̄", "上横线均值 Bar", "修饰", 95),
    CompletionItem(r"\vec", r"\vec{$1}$0", "𝑥⃗", "向量箭头 Vector", "修饰", 95),
    CompletionItem(r"\tilde", r"\tilde{$1}$0", "𝑥̃", "波浪号 Tilde", "修饰", 93),
    CompletionItem(r"\dot", r"\dot{$1}$0", "𝑥̇", "一阶导单点 Dot", "修饰", 92),
    CompletionItem(r"\ddot", r"\ddot{$1}$0", "𝑥̈", "二阶导双点 Double Dot", "修饰", 91),
    CompletionItem(r"\dddot", r"\dddot{$1}$0", "𝑥⃛", "三阶导三点 Triple Dot", "修饰", 83),
    CompletionItem(r"\mathring", r"\mathring{$1}$0", "𝑥̊", "顶圆环 Math Ring", "修饰", 80),
    CompletionItem(r"\acute", r"\acute{$1}$0", "𝑥́", "锐音符 Acute Accent", "修饰", 80),
    CompletionItem(r"\grave", r"\grave{$1}$0", "𝑥̀", "抑音符 Grave Accent", "修饰", 79),
    CompletionItem(r"\breve", r"\breve{$1}$0", "𝑥̆", "短音符 Breve Accent", "修饰", 79),
    CompletionItem(r"\check", r"\check{$1}$0", "𝑥̌", "抑扬符 Check / Caron", "修饰", 81),

    # =========================================================================
    # 6. Fonts, Styles & Text Boxes (字体样式与文本框)
    # =========================================================================
    CompletionItem(r"\text", r"\text{$1}$0", "Abc", "正文字体文本 Text in Math", "字体", 96),
    CompletionItem(r"\textbf", r"\textbf{$1}$0", "B", "粗体文本 Bold Text", "字体", 86),
    CompletionItem(r"\textit", r"\textit{$1}$0", "I", "斜体文本 Italic Text", "字体", 84),
    CompletionItem(r"\textsf", r"\textsf{$1}$0", "sf", "无衬线文本 Sans Text", "字体", 79),
    CompletionItem(r"\texttt", r"\texttt{$1}$0", "tt", "等宽文本 Monospace Text", "字体", 79),
    CompletionItem(r"\emph", r"\emph{$1}$0", "em", "强调斜体 Emphasized Text", "字体", 80),
    CompletionItem(r"\mbox", r"\mbox{$1}$0", "mbox", "水平文本框 Text Box (mbox)", "字体", 89),
    CompletionItem(r"\mathrm", r"\mathrm{$1}$0", "rm", "直立体 Roman (如 d, e, i)", "字体", 95),
    CompletionItem(r"\mathbf", r"\mathbf{$1}$0", "𝐁", "粗体矩阵/向量 Bold", "字体", 95),
    CompletionItem(r"\mathit", r"\mathit{$1}$0", "𝐴", "数学斜体 Math Italic", "字体", 84),
    CompletionItem(r"\mathsf", r"\mathsf{$1}$0", "𝖠", "无衬线数学体 Sans-serif", "字体", 80),
    CompletionItem(r"\mathtt", r"\mathtt{$1}$0", "𝙰", "等宽打字机体 Monospace", "字体", 78),
    CompletionItem(r"\mathcal", r"\mathcal{$1}$0", "ℒ", "花体字 Calligraphic", "字体", 94),
    CompletionItem(r"\mathbb", r"\mathbb{$1}$0", "ℝ", "黑板粗体/数集 Blackboard Bold", "字体", 95),
    CompletionItem(r"\mathfrak", r"\mathfrak{$1}$0", "𝔤", "哥特体 Fraktur", "字体", 82),
    CompletionItem(r"\mathscr", r"\mathscr{$1}$0", "ℋ", "手写花体 Script", "字体", 86),
    CompletionItem(r"\bm", r"\boldsymbol{$1}$0", "𝜷", "粗斜体符号 Bold Symbol (bm)", "字体", 94),
    CompletionItem(r"\boldsymbol", r"\boldsymbol{$1}$0", "𝜷", "粗斜体符号 Boldsymbol", "字体", 91),
    CompletionItem(r"\operatorname", r"\operatorname{$1}$0", "op", "自定义算子名 Operator Name", "字体", 89),
    CompletionItem(r"\operatorname*", r"\operatorname*{$1}_{$2} $0", "op*", "带上下限自定义算子 Operator Name*", "字体", 86),
    CompletionItem(r"\displaystyle", r"{\displaystyle $1}$0", "disp", "行间展示尺寸 Display Style", "字体", 84),
    CompletionItem(r"\textstyle", r"{\textstyle $1}$0", "txt", "行内紧凑尺寸 Text Style", "字体", 78),

    # =========================================================================
    # 7. Greek & Hebrew Letters (希腊字母与希伯来字母)
    # =========================================================================
    CompletionItem(r"\alpha", r"\alpha", "α", "希腊字母 Alpha", "希腊/希伯来", 98),
    CompletionItem(r"\beta", r"\beta", "β", "希腊字母 Beta", "希腊/希伯来", 97),
    CompletionItem(r"\gamma", r"\gamma", "γ", "希腊字母 Gamma", "希腊/希伯来", 96),
    CompletionItem(r"\delta", r"\delta", "δ", "希腊字母 Delta", "希腊/希伯来", 96),
    CompletionItem(r"\epsilon", r"\epsilon", "ϵ", "希腊字母 Epsilon", "希腊/希伯来", 93),
    CompletionItem(r"\varepsilon", r"\varepsilon", "ε", "常用花体 Epsilon (varepsilon)", "希腊/希伯来", 95),
    CompletionItem(r"\zeta", r"\zeta", "ζ", "希腊字母 Zeta", "希腊/希伯来", 86),
    CompletionItem(r"\eta", r"\eta", "η", "希腊字母 Eta", "希腊/希伯来", 92),
    CompletionItem(r"\theta", r"\theta", "θ", "希腊字母 Theta", "希腊/希伯来", 96),
    CompletionItem(r"\vartheta", r"\vartheta", "ϑ", "变体 Theta (vartheta)", "希腊/希伯来", 83),
    CompletionItem(r"\iota", r"\iota", "ι", "希腊字母 Iota", "希腊/希伯来", 80),
    CompletionItem(r"\kappa", r"\kappa", "κ", "希腊字母 Kappa", "希腊/希伯来", 90),
    CompletionItem(r"\varkappa", r"\varkappa", "ϰ", "变体 Kappa (varkappa)", "希腊/希伯来", 74),
    CompletionItem(r"\lambda", r"\lambda", "λ", "希腊字母 Lambda", "希腊/希伯来", 96),
    CompletionItem(r"\mu", r"\mu", "μ", "希腊字母 Mu", "希腊/希伯来", 95),
    CompletionItem(r"\nu", r"\nu", "ν", "希腊字母 Nu", "希腊/希伯来", 90),
    CompletionItem(r"\xi", r"\xi", "ξ", "希腊字母 Xi", "希腊/希伯来", 91),
    CompletionItem(r"\pi", r"\pi", "π", "圆周率 Pi", "希腊/希伯来", 97),
    CompletionItem(r"\varpi", r"\varpi", "ϖ", "变体 Pi (varpi)", "希腊/希伯来", 78),
    CompletionItem(r"\rho", r"\rho", "ρ", "希腊字母 Rho", "希腊/希伯来", 94),
    CompletionItem(r"\varrho", r"\varrho", "ϱ", "变体 Rho (varrho)", "希腊/希伯来", 80),
    CompletionItem(r"\sigma", r"\sigma", "σ", "希腊字母 Sigma", "希腊/希伯来", 96),
    CompletionItem(r"\varsigma", r"\varsigma", "ς", "词尾变体 Sigma (varsigma)", "希腊/希伯来", 78),
    CompletionItem(r"\tau", r"\tau", "τ", "希腊字母 Tau", "希腊/希伯来", 92),
    CompletionItem(r"\upsilon", r"\upsilon", "υ", "希腊字母 Upsilon", "希腊/希伯来", 82),
    CompletionItem(r"\phi", r"\phi", "ϕ", "希腊字母 Phi", "希腊/希伯来", 94),
    CompletionItem(r"\varphi", r"\varphi", "φ", "常用开口 Phi (varphi)", "希腊/希伯来", 95),
    CompletionItem(r"\chi", r"\chi", "χ", "希腊字母 Chi", "希腊/希伯来", 89),
    CompletionItem(r"\psi", r"\psi", "ψ", "希腊字母 Psi", "希腊/希伯来", 93),
    CompletionItem(r"\omega", r"\omega", "ω", "希腊字母 Omega", "希腊/希伯来", 96),
    CompletionItem(r"\digamma", r"\digamma", "ϝ", "古希腊字母 Digamma", "希腊/希伯来", 73),

    # Uppercase Greek
    CompletionItem(r"\Gamma", r"\Gamma", "Γ", "大写 Gamma", "希腊/希伯来", 92),
    CompletionItem(r"\Delta", r"\Delta", "Δ", "大写增量 Delta", "希腊/希伯来", 96),
    CompletionItem(r"\Theta", r"\Theta", "Θ", "大写 Theta", "希腊/希伯来", 91),
    CompletionItem(r"\Lambda", r"\Lambda", "Λ", "大写 Lambda", "希腊/希伯来", 91),
    CompletionItem(r"\Xi", r"\Xi", "Ξ", "大写 Xi", "希腊/希伯来", 84),
    CompletionItem(r"\Pi", r"\Pi", "Π", "大写 Pi", "希腊/希伯来", 89),
    CompletionItem(r"\Sigma", r"\Sigma", "Σ", "大写 Sigma", "希腊/希伯来", 93),
    CompletionItem(r"\Upsilon", r"\Upsilon", "Υ", "大写 Upsilon", "希腊/希伯来", 78),
    CompletionItem(r"\Phi", r"\Phi", "Φ", "大写 Phi", "希腊/希伯来", 92),
    CompletionItem(r"\Psi", r"\Psi", "Ψ", "大写 Psi", "希腊/希伯来", 90),
    CompletionItem(r"\Omega", r"\Omega", "Ω", "大写欧姆/区域 Omega", "希腊/希伯来", 94),

    # Hebrew Letters
    CompletionItem(r"\aleph", r"\aleph", "ℵ", "阿列夫基数 Aleph", "希腊/希伯来", 82),
    CompletionItem(r"\beth", r"\beth", "ℶ", "贝特基数 Beth", "希腊/希伯来", 75),
    CompletionItem(r"\gimel", r"\gimel", "ℷ", "吉梅尔基数 Gimel", "希腊/希伯来", 73),
    CompletionItem(r"\daleth", r"\daleth", "ℸ", "达列特基数 Daleth", "希腊/希伯来", 73),

    # =========================================================================
    # 8. Standard Functions (标准初等与代数算子函数)
    # =========================================================================
    CompletionItem(r"\sin", r"\sin", "sin", "正弦函数 Sine", "函数", 93),
    CompletionItem(r"\cos", r"\cos", "cos", "余弦函数 Cosine", "函数", 93),
    CompletionItem(r"\tan", r"\tan", "tan", "正切函数 Tangent", "函数", 91),
    CompletionItem(r"\cot", r"\cot", "cot", "余切函数 Cotangent", "函数", 84),
    CompletionItem(r"\sec", r"\sec", "sec", "正割函数 Secant", "函数", 82),
    CompletionItem(r"\csc", r"\csc", "csc", "余割函数 Cosecant", "函数", 82),
    CompletionItem(r"\arcsin", r"\arcsin", "asin", "反正弦 Arcsin", "函数", 86),
    CompletionItem(r"\arccos", r"\arccos", "acos", "反余弦 Arccos", "函数", 86),
    CompletionItem(r"\arctan", r"\arctan", "atan", "反正切 Arctan", "函数", 88),
    CompletionItem(r"\sinh", r"\sinh", "sinh", "双曲正弦 Sinh", "函数", 83),
    CompletionItem(r"\cosh", r"\cosh", "cosh", "双曲余弦 Cosh", "函数", 83),
    CompletionItem(r"\tanh", r"\tanh", "tanh", "双曲正切 Tanh", "函数", 87),
    CompletionItem(r"\coth", r"\coth", "coth", "双曲余切 Coth", "函数", 79),
    CompletionItem(r"\ln", r"\ln", "ln", "自然对数 Natural Log", "函数", 93),
    CompletionItem(r"\log", r"\log", "log", "对数 Logarithm", "函数", 93),
    CompletionItem(r"\lg", r"\lg", "lg", "常用对数 Base-10 / Binary Log", "函数", 82),
    CompletionItem(r"\exp", r"\exp", "exp", "指数函数 Exponential", "函数", 92),
    CompletionItem(r"\lim", r"\lim_{$1 \to $2} $0", "lim", "极限 Limit", "函数", 96),
    CompletionItem(r"\limn", r"\lim_{n \to \infty} $0", "lim∞", "数列极限 n→∞", "函数", 88),
    CompletionItem(r"\liminf", r"\liminf_{$1 \to $2} $0", "lim_", "下极限 Limit Inferior", "函数", 81),
    CompletionItem(r"\limsup", r"\limsup_{$1 \to $2} $0", "lim¯", "上极限 Limit Superior", "函数", 81),
    CompletionItem(r"\max", r"\max_{$1} $0", "max", "最大值 Maximum", "函数", 91),
    CompletionItem(r"\min", r"\min_{$1} $0", "min", "最小值 Minimum", "函数", 91),
    CompletionItem(r"\sup", r"\sup_{$1} $0", "sup", "上确界 Supremum", "函数", 86),
    CompletionItem(r"\inf", r"\inf_{$1} $0", "inf", "下确界 Infimum", "函数", 86),
    CompletionItem(r"\arg", r"\arg", "arg", "辐角 Argument", "函数", 84),
    CompletionItem(r"\deg", r"\deg", "deg", "次数 Degree", "函数", 81),
    CompletionItem(r"\det", r"\det", "det", "行列式算子 Determinant", "函数", 88),
    CompletionItem(r"\dim", r"\dim", "dim", "维数 Dimension", "函数", 84),
    CompletionItem(r"\gcd", r"\gcd", "gcd", "最大公约数 GCD", "函数", 80),
    CompletionItem(r"\hom", r"\hom", "hom", "态射集 Homomorphism", "函数", 78),
    CompletionItem(r"\ker", r"\ker", "ker", "核空间 Kernel", "函数", 82),
    CompletionItem(r"\bmod", r"\bmod", "mod", "二元取模算子 Binary Modulo", "函数", 82),
    CompletionItem(r"\pmod", r"\pmod{$1}$0", "(mod)", "括号取模 Parenthesized Modulo", "函数", 83),
    CompletionItem(r"\Pr", r"\Pr", "Pr", "概率算子 Probability", "函数", 82),

    # =========================================================================
    # 9. Binary Operators (二元运算符，含 amssymb)
    # =========================================================================
    CompletionItem(r"\cdot", r"\cdot", "⋅", "点乘 Center Dot", "运算符", 96),
    CompletionItem(r"\times", r"\times", "×", "叉乘/乘号 Times", "运算符", 96),
    CompletionItem(r"\div", r"\div", "÷", "除号 Divide", "运算符", 88),
    CompletionItem(r"\pm", r"\pm", "±", "正负号 Plus-Minus", "运算符", 95),
    CompletionItem(r"\mp", r"\mp", "∓", "负正号 Minus-Plus", "运算符", 87),
    CompletionItem(r"\ast", r"\ast", "∗", "星号算子 Asterisk", "运算符", 84),
    CompletionItem(r"\star", r"\star", "⋆", "五角星号 Star", "运算符", 83),
    CompletionItem(r"\circ", r"\circ", "∘", "复合圆圈 Circle", "运算符", 88),
    CompletionItem(r"\bullet", r"\bullet", "•", "实心圆点 Bullet", "运算符", 83),
    CompletionItem(r"\bigcirc", r"\bigcirc", "◯", "大空心圆 Big Circle", "运算符", 75),
    CompletionItem(r"\diamond", r"\diamond", "⋄", "菱形算子 Diamond", "运算符", 75),
    CompletionItem(r"\centerdot", r"\centerdot", "⋅", "居中方点 Center Dot (amssymb)", "运算符", 72),
    CompletionItem(r"\circledast", r"\circledast", "⊛", "圆圈星号 Circled Asterisk", "运算符", 73),
    CompletionItem(r"\circledcirc", r"\circledcirc", "⊚", "双层圆圈 Circled Circle", "运算符", 73),
    CompletionItem(r"\circleddash", r"\circleddash", "⊝", "圆圈短横 Circled Dash", "运算符", 72),
    CompletionItem(r"\dotplus", r"\dotplus", "∔", "加号上点 Dot Plus", "运算符", 73),
    CompletionItem(r"\divideontimes", r"\divideontimes", "⋇", "乘除复合算子 Divide on Times", "运算符", 71),
    CompletionItem(r"\amalg", r"\amalg", "⨿", "自由积/余积 Amalgamation", "运算符", 72),
    CompletionItem(r"\oplus", r"\oplus", "⊕", "直和/异或 Direct Sum", "运算符", 89),
    CompletionItem(r"\ominus", r"\ominus", "⊖", "圆圈减号 Circled Minus", "运算符", 78),
    CompletionItem(r"\otimes", r"\otimes", "⊗", "张量积 Tensor Product", "运算符", 90),
    CompletionItem(r"\oslash", r"\oslash", "⊘", "圆圈斜杠 Circled Slash", "运算符", 77),
    CompletionItem(r"\odot", r"\odot", "⊙", "哈达玛积 Hadamard Product", "运算符", 88),
    CompletionItem(r"\wr", r"\wr", "≀", "圈积 Wreath Product", "运算符", 74),
    CompletionItem(r"\Box", r"\Box", "□", "方框算子/达朗贝尔符 Box", "运算符", 78),
    CompletionItem(r"\square", r"\square", "□", "空心正方形 Square", "运算符", 79),
    CompletionItem(r"\boxplus", r"\boxplus", "⊞", "方框加号 Box Plus", "运算符", 75),
    CompletionItem(r"\boxminus", r"\boxminus", "⊟", "方框减号 Box Minus", "运算符", 74),
    CompletionItem(r"\boxtimes", r"\boxtimes", "⊠", "方框乘号 Box Times", "运算符", 75),
    CompletionItem(r"\boxdot", r"\boxdot", "⊡", "方框圆点 Box Dot", "运算符", 74),
    CompletionItem(r"\cap", r"\cap", "∩", "交集 Intersection", "运算符", 92),
    CompletionItem(r"\cup", r"\cup", "∪", "并集 Union", "运算符", 92),
    CompletionItem(r"\uplus", r"\uplus", "⊎", "多重集并 Multiset Union", "运算符", 76),
    CompletionItem(r"\sqcap", r"\sqcap", "⊓", "方交集 Square Cap", "运算符", 75),
    CompletionItem(r"\sqcup", r"\sqcup", "⊔", "方并集 Square Cup", "运算符", 75),
    CompletionItem(r"\wedge", r"\wedge", "∧", "外积/合取 Wedge", "运算符", 86),
    CompletionItem(r"\vee", r"\vee", "∨", "析取/上确界 Vee", "运算符", 86),
    CompletionItem(r"\land", r"\land", "∧", "逻辑与 Logical And", "运算符", 86),
    CompletionItem(r"\lor", r"\lor", "∨", "逻辑或 Logical Or", "运算符", 86),
    CompletionItem(r"\dagger", r"\dagger", "†", "厄米共轭伴随 Dagger", "运算符", 85),
    CompletionItem(r"\ddagger", r"\ddagger", "‡", "双剑号 Double Dagger", "运算符", 77),
    CompletionItem(r"\barwedge", r"\barwedge", "⊼", "与非符 Bar Wedge (NAND)", "运算符", 71),
    CompletionItem(r"\veebar", r"\veebar", "⊻", "异或符 Vee Bar (XOR)", "运算符", 73),
    CompletionItem(r"\doublebarwedge", r"\doublebarwedge", "⩞", "双横线合取 Double Bar Wedge", "运算符", 68),
    CompletionItem(r"\curlywedge", r"\curlywedge", "⋏", "卷曲合取 Curly Wedge", "运算符", 70),
    CompletionItem(r"\curlyvee", r"\curlyvee", "⋎", "卷曲析取 Curly Vee", "运算符", 70),
    CompletionItem(r"\Cap", r"\Cap", "⋒", "双层交集 Double Cap", "运算符", 71),
    CompletionItem(r"\Cup", r"\Cup", "⋓", "双层并集 Double Cup", "运算符", 71),
    CompletionItem(r"\bot", r"\bot", "⊥", "底元/矛盾 Bottom", "运算符", 82),
    CompletionItem(r"\top", r"\top", "⊤", "顶元/转置 Top", "运算符", 85),
    CompletionItem(r"\intercal", r"\intercal", "⊺", "矩阵转置符 Intercalate", "运算符", 78),
    CompletionItem(r"\lhd", r"\lhd", "⊲", "正规子群左三角 Left Triangle (lhd)", "运算符", 73),
    CompletionItem(r"\rhd", r"\rhd", "⊳", "正规子群右三角 Right Triangle (rhd)", "运算符", 73),
    CompletionItem(r"\unlhd", r"\unlhd", "⊴", "左三角等于 Unlhd", "运算符", 72),
    CompletionItem(r"\unrhd", r"\unrhd", "⊵", "右三角等于 Unrhd", "运算符", 72),
    CompletionItem(r"\triangleleft", r"\triangleleft", "◁", "左空心小三角 Triangle Left", "运算符", 75),
    CompletionItem(r"\triangleright", r"\triangleright", "▷", "右空心小三角 Triangle Right", "运算符", 75),
    CompletionItem(r"\bigtriangleup", r"\bigtriangleup", "△", "大上三角形 Big Triangle Up", "运算符", 76),
    CompletionItem(r"\bigtriangledown", r"\bigtriangledown", "▽", "大下三角形 Big Triangle Down", "运算符", 76),
    CompletionItem(r"\setminus", r"\setminus", "∖", "集合差集 Set Minus", "运算符", 87),
    CompletionItem(r"\ltimes", r"\ltimes", "⋉", "左半直积 Left Semidirect Product", "运算符", 76),
    CompletionItem(r"\rtimes", r"\rtimes", "⋊", "右半直积 Right Semidirect Product", "运算符", 76),
    CompletionItem(r"\leftthreetimes", r"\leftthreetimes", "⋋", "左三叉乘 Left Three Times", "运算符", 69),
    CompletionItem(r"\rightthreetimes", r"\rightthreetimes", "⋌", "右三叉乘 Right Three Times", "运算符", 69),
    CompletionItem(r"\bowtie", r"\bowtie", "⋈", "自然连接领结符 Bowtie", "运算符", 76),
    CompletionItem(r"\Join", r"\Join", "⋈", "数据库自然连接 Join", "运算符", 74),

    # =========================================================================
    # 10. Relations & Comparisons (关系符与比较符，含 amssymb)
    # =========================================================================
    CompletionItem(r"\leq", r"\leq", "≤", "小于等于 Less or Equal", "关系", 95),
    CompletionItem(r"\le", r"\le", "≤", "小于等于 (简写)", "关系", 93),
    CompletionItem(r"\leqq", r"\leqq", "≦", "双横小于等于 Less-Equal (leqq)", "关系", 74),
    CompletionItem(r"\leqslant", r"\leqslant", "⩽", "斜线小于等于 Slanted Less-Equal", "关系", 84),
    CompletionItem(r"\geq", r"\geq", "≥", "大于等于 Greater or Equal", "关系", 95),
    CompletionItem(r"\ge", r"\ge", "≥", "大于等于 (简写)", "关系", 93),
    CompletionItem(r"\geqq", r"\geqq", "≧", "双横大于等于 Greater-Equal (geqq)", "关系", 74),
    CompletionItem(r"\geqslant", r"\geqslant", "⩾", "斜线大于等于 Slanted Greater-Equal", "关系", 84),
    CompletionItem(r"\neq", r"\neq", "≠", "不等于 Not Equal", "关系", 96),
    CompletionItem(r"\ne", r"\ne", "≠", "不等于 (简写)", "关系", 92),
    CompletionItem(r"\equiv", r"\equiv", "≡", "恒等于/同余 Equivalent", "关系", 93),
    CompletionItem(r"\cong", r"\cong", "≅", "全等/同构 Congruent", "关系", 87),
    CompletionItem(r"\sim", r"\sim", "∼", "服从分布/相似 Sim", "关系", 92),
    CompletionItem(r"\simeq", r"\simeq", "≃", "渐近相等/同伦 Simeq", "关系", 85),
    CompletionItem(r"\approx", r"\approx", "≈", "约等于 Approximately", "关系", 95),
    CompletionItem(r"\approxeq", r"\approxeq", "≊", "约等号 Approxeq", "关系", 74),
    CompletionItem(r"\asymp", r"\asymp", "≍", "渐近同阶 Asymptotic", "关系", 77),
    CompletionItem(r"\doteq", r"\doteq", "≐", "定义为/点等号 Dot Equal", "关系", 81),
    CompletionItem(r"\doteqdot", r"\doteqdot", "≑", "上下双点等号 Doteqdot", "关系", 72),
    CompletionItem(r"\propto", r"\propto", "∝", "正比于 Proportional to", "关系", 91),
    CompletionItem(r"\varpropto", r"\varpropto", "∝", "变体正比号 Var Proportional", "关系", 73),
    CompletionItem(r"\models", r"\models", "⊨", "语义蕴含/模型 Models", "关系", 82),
    CompletionItem(r"\prec", r"\prec", "≺", "序关系先于 Precedes", "关系", 80),
    CompletionItem(r"\preceq", r"\preceq", "⪯", "先于或等于 Precedes or Equal", "关系", 79),
    CompletionItem(r"\preccurlyeq", r"\preccurlyeq", "≼", "卷曲先于等于 Preccurlyeq", "关系", 74),
    CompletionItem(r"\curlyeqprec", r"\curlyeqprec", "⋞", "等号卷曲先于 Curlyeqprec", "关系", 70),
    CompletionItem(r"\succ", r"\succ", "≻", "序关系后于 Succeeds", "关系", 80),
    CompletionItem(r"\succeq", r"\succeq", "⪰", "后于或等于 Succeeds or Equal", "关系", 79),
    CompletionItem(r"\succcurlyeq", r"\succcurlyeq", "≽", "卷曲后于等于 Succcurlyeq", "关系", 74),
    CompletionItem(r"\curlyeqsucc", r"\curlyeqsucc", "⋟", "等号卷曲后于 Curlyeqsucc", "关系", 70),
    CompletionItem(r"\ll", r"\ll", "≪", "远小于 Much Less", "关系", 86),
    CompletionItem(r"\lll", r"\lll", "⋘", "极小于 Triple Less", "关系", 73),
    CompletionItem(r"\gg", r"\gg", "≫", "远大于 Much Greater", "关系", 86),
    CompletionItem(r"\ggg", r"\ggg", "⋙", "极大于 Triple Greater", "关系", 73),
    CompletionItem(r"\subset", r"\subset", "⊂", "真子集 Subset", "关系", 91),
    CompletionItem(r"\subseteq", r"\subseteq", "⊆", "子集 Subset or Equal", "关系", 92),
    CompletionItem(r"\subseteqq", r"\subseteqq", "⫅", "双横线子集 Subseteqq", "关系", 73),
    CompletionItem(r"\Subset", r"\Subset", "⋐", "双层子集/紧包含 Double Subset", "关系", 74),
    CompletionItem(r"\supset", r"\supset", "⊃", "真超集 Superset", "关系", 85),
    CompletionItem(r"\supseteq", r"\supseteq", "⊇", "超集 Superset or Equal", "关系", 85),
    CompletionItem(r"\supseteqq", r"\supseteqq", "⫆", "双横线超集 Supseteqq", "关系", 73),
    CompletionItem(r"\Supset", r"\Supset", "⋑", "双层超集 Double Superset", "关系", 74),
    CompletionItem(r"\sqsubset", r"\sqsubset", "⊏", "方子集 Square Subset", "关系", 73),
    CompletionItem(r"\sqsubseteq", r"\sqsubseteq", "⊑", "方子集等于 Square Subseteq", "关系", 75),
    CompletionItem(r"\sqsupset", r"\sqsupset", "⊐", "方超集 Square Superset", "关系", 73),
    CompletionItem(r"\sqsupseteq", r"\sqsupseteq", "⊒", "方超集等于 Square Supseteq", "关系", 75),
    CompletionItem(r"\in", r"\in", "∈", "属于 Element of", "关系", 96),
    CompletionItem(r"\ni", r"\ni", "∋", "包含元素 Contains Element", "关系", 80),
    CompletionItem(r"\notin", r"\notin", "∉", "不属于 Not Element of", "关系", 92),
    CompletionItem(r"\vdash", r"\vdash", "⊢", "语法可证 Turnstile (vdash)", "关系", 82),
    CompletionItem(r"\dashv", r"\dashv", "⊣", "左伴随/反可证 Left Turnstile", "关系", 76),
    CompletionItem(r"\vDash", r"\vDash", "⊨", "语义真双横可证 Double Turnstile", "关系", 79),
    CompletionItem(r"\Vdash", r"\Vdash", "⊩", "双竖可证/力迫 Forcing (Vdash)", "关系", 76),
    CompletionItem(r"\Vvdash", r"\Vvdash", "⊪", "三竖可证 Triple Turnstile", "关系", 70),
    CompletionItem(r"\perp", r"\perp", "⊥", "垂直/正交独立 Perpendicular", "关系", 89),
    CompletionItem(r"\mid", r"\mid", "∣", "整除/条件竖线 Divides / Given", "关系", 88),
    CompletionItem(r"\shortmid", r"\shortmid", "∣", "短竖线整除 Short Mid", "关系", 72),
    CompletionItem(r"\parallel", r"\parallel", "∥", "平行 Parallel", "关系", 88),
    CompletionItem(r"\shortparallel", r"\shortparallel", "∥", "短双竖平行 Short Parallel", "关系", 72),
    CompletionItem(r"\smile", r"\smile", "⌣", "上弧笑脸符 Smile", "关系", 73),
    CompletionItem(r"\smallsmile", r"\smallsmile", "⌣", "小上弧 Small Smile", "关系", 70),
    CompletionItem(r"\frown", r"\frown", "⌢", "下弧皱眉符 Frown", "关系", 73),
    CompletionItem(r"\smallfrown", r"\smallfrown", "⌢", "小下弧 Small Frown", "关系", 70),
    CompletionItem(r"\thicksim", r"\thicksim", "∼", "粗相似波浪号 Thick Sim", "关系", 72),
    CompletionItem(r"\thickapprox", r"\thickapprox", "≈", "粗约等号 Thick Approx", "关系", 72),
    CompletionItem(r"\backsim", r"\backsim", "∽", "反向相似符 Back Sim", "关系", 71),
    CompletionItem(r"\backsimeq", r"\backsimeq", "⋍", "反向渐近相等 Back Simeq", "关系", 71),
    CompletionItem(r"\triangleq", r"\triangleq", "≜", "三角定义为 Triangle Equal", "关系", 84),
    CompletionItem(r"\circeq", r"\circeq", "≗", "圆圈等号 Circle Equal", "关系", 73),
    CompletionItem(r"\eqcirc", r"\eqcirc", "≖", "等号嵌圆圈 Equal Circle", "关系", 72),
    CompletionItem(r"\bumpeq", r"\bumpeq", "≏", "单拱等号 Bumpeq", "关系", 71),
    CompletionItem(r"\Bumpeq", r"\Bumpeq", "≎", "双拱等号 Double Bumpeq", "关系", 71),
    CompletionItem(r"\fallingdotseq", r"\fallingdotseq", "≒", "降点约等号 Falling Dots Equal", "关系", 73),
    CompletionItem(r"\risingdotseq", r"\risingdotseq", "≓", "升点约等号 Rising Dots Equal", "关系", 73),
    CompletionItem(r"\therefore", r"\therefore", "∴", "所以 Therefore", "关系", 88),
    CompletionItem(r"\because", r"\because", "∵", "因为 Because", "关系", 88),
    CompletionItem(r"\lesssim", r"\lesssim", "≲", "小于或渐近同阶 Less or Sim", "关系", 82),
    CompletionItem(r"\gtrsim", r"\gtrsim", "≳", "大于或渐近同阶 Greater or Sim", "关系", 82),
    CompletionItem(r"\lessapprox", r"\lessapprox", "⪅", "小于或约等于 Less or Approx", "关系", 75),
    CompletionItem(r"\gtrapprox", r"\gtrapprox", "⪆", "大于或约等于 Greater or Approx", "关系", 75),
    CompletionItem(r"\lessdot", r"\lessdot", "⋖", "带点小于/覆盖 Less Dot", "关系", 73),
    CompletionItem(r"\gtrdot", r"\gtrdot", "⋗", "带点大于 Greater Dot", "关系", 73),
    CompletionItem(r"\eqslantless", r"\eqslantless", "⪕", "等斜小于 Eqslantless", "关系", 71),
    CompletionItem(r"\eqslantgtr", r"\eqslantgtr", "⪖", "等斜大于 Eqslantgtr", "关系", 71),
    CompletionItem(r"\precsim", r"\precsim", "≾", "先于或相似 Precedes or Sim", "关系", 72),
    CompletionItem(r"\succsim", r"\succsim", "≿", "后于或相似 Succeeds or Sim", "关系", 72),
    CompletionItem(r"\precapprox", r"\precapprox", "⪷", "先于或约等 Precedes or Approx", "关系", 70),
    CompletionItem(r"\succapprox", r"\succapprox", "⪸", "后于或约等 Succeeds or Approx", "关系", 70),
    CompletionItem(r"\lessgtr", r"\lessgtr", "≶", "小于或大于 Less or Greater", "关系", 75),
    CompletionItem(r"\gtrless", r"\gtrless", "≷", "大于或小于 Greater or Less", "关系", 75),
    CompletionItem(r"\lesseqgtr", r"\lesseqgtr", "⋚", "小于等于大于 Lesseqgtr", "关系", 72),
    CompletionItem(r"\gtreqless", r"\gtreqless", "⋛", "大于等于小于 Gtreqless", "关系", 72),
    CompletionItem(r"\lesseqqgtr", r"\lesseqqgtr", "⪋", "双横小等大 Lesseqqgtr", "关系", 69),
    CompletionItem(r"\gtreqqless", r"\gtreqqless", "⪌", "双横大等小 Gtreqqless", "关系", 69),
    CompletionItem(r"\backepsilon", r"\backepsilon", "϶", "反向属于号/使得 Such That", "关系", 72),
    CompletionItem(r"\between", r"\between", "≬", "介于关系 Between", "关系", 71),
    CompletionItem(r"\pitchfork", r"\pitchfork", "⋔", "横截相交叉符 Pitchfork", "关系", 71),
    CompletionItem(r"\vartriangleleft", r"\vartriangleleft", "⊲", "正规子群真包含 Normal Subgroup", "关系", 77),
    CompletionItem(r"\vartriangleright", r"\vartriangleright", "⊳", "反向正规子群 Contains Normal", "关系", 76),
    CompletionItem(r"\trianglelefteq", r"\trianglelefteq", "⊴", "正规子群或相等 Normal Subgroup Eq", "关系", 78),
    CompletionItem(r"\trianglerighteq", r"\trianglerighteq", "⊵", "含正规子群或等 Contains Normal Eq", "关系", 77),
    CompletionItem(r"\blacktriangleleft", r"\blacktriangleleft", "◀", "实心左三角 Black Triangle Left", "关系", 73),
    CompletionItem(r"\blacktriangleright", r"\blacktriangleright", "▶", "实心右三角 Black Triangle Right", "关系", 73),

    # --- Negated Relations (否定关系符 amssymb) ---
    CompletionItem(r"\nless", r"\nless", "≮", "不小于 Not Less", "否定关系", 78),
    CompletionItem(r"\ngtr", r"\ngtr", "≯", "不大于 Not Greater", "否定关系", 78),
    CompletionItem(r"\nleq", r"\nleq", "≰", "不小于等于 Not Less or Equal", "否定关系", 80),
    CompletionItem(r"\ngeq", r"\ngeq", "≱", "不大于等于 Not Greater or Equal", "否定关系", 80),
    CompletionItem(r"\nleqslant", r"\nleqslant", "≰", "斜线不小于等于 Not Slanted Leq", "否定关系", 75),
    CompletionItem(r"\ngeqslant", r"\ngeqslant", "≱", "斜线不大于等于 Not Slanted Geq", "否定关系", 75),
    CompletionItem(r"\nleqq", r"\nleqq", "≰", "双横不小于等于 Not Leqq", "否定关系", 71),
    CompletionItem(r"\ngeqq", r"\ngeqq", "≱", "双横不大于等于 Not Geqq", "否定关系", 71),
    CompletionItem(r"\lneq", r"\lneq", "⪇", "小于且不等于 Less Not Equal", "否定关系", 75),
    CompletionItem(r"\gneq", r"\gneq", "⪈", "大于且不等于 Greater Not Equal", "否定关系", 75),
    CompletionItem(r"\lneqq", r"\lneqq", "≨", "双横小于不等 Lneqq", "否定关系", 72),
    CompletionItem(r"\gneqq", r"\gneqq", "≩", "双横大于不等 Gneqq", "否定关系", 72),
    CompletionItem(r"\lnsim", r"\lnsim", "⋦", "小于但不相似 Less Not Sim", "否定关系", 69),
    CompletionItem(r"\gnsim", r"\gnsim", "⋧", "大于但不相似 Greater Not Sim", "否定关系", 69),
    CompletionItem(r"\lnapprox", r"\lnapprox", "⪉", "小于不约等 Less Not Approx", "否定关系", 69),
    CompletionItem(r"\gnapprox", r"\gnapprox", "⪊", "大于不约等 Greater Not Approx", "否定关系", 69),
    CompletionItem(r"\nprec", r"\nprec", "⊀", "不先于 Does Not Precede", "否定关系", 74),
    CompletionItem(r"\nsucc", r"\nsucc", "⊁", "不后于 Does Not Succeed", "否定关系", 74),
    CompletionItem(r"\npreceq", r"\npreceq", "⋠", "不先于等于 Not Preceq", "否定关系", 72),
    CompletionItem(r"\nsucceq", r"\nsucceq", "⋡", "不后于等于 Not Succeq", "否定关系", 72),
    CompletionItem(r"\nsim", r"\nsim", "≁", "不相似 Not Similar", "否定关系", 77),
    CompletionItem(r"\ncong", r"\ncong", "≇", "不全等/不同构 Not Congruent", "否定关系", 77),
    CompletionItem(r"\nmid", r"\nmid", "∤", "不整除 Does Not Divide", "否定关系", 81),
    CompletionItem(r"\nshortmid", r"\nshortmid", "∤", "短竖不整除 Not Short Mid", "否定关系", 69),
    CompletionItem(r"\nparallel", r"\nparallel", "∦", "不平行 Not Parallel", "否定关系", 79),
    CompletionItem(r"\nshortparallel", r"\nshortparallel", "∦", "短双竖不平行 Not Short Parallel", "否定关系", 69),
    CompletionItem(r"\nvdash", r"\nvdash", "⊬", "不可证 Does Not Prove", "否定关系", 75),
    CompletionItem(r"\nvDash", r"\nvDash", "⊭", "非模型/语义不蕴含 Not True (nvDash)", "否定关系", 75),
    CompletionItem(r"\nVdash", r"\nVdash", "⊮", "不力迫 Does Not Force (nVdash)", "否定关系", 71),
    CompletionItem(r"\nVDash", r"\nVDash", "⊯", "否定双竖双横 Negated VDash", "否定关系", 70),
    CompletionItem(r"\nsubseteq", r"\nsubseteq", "⊈", "非子集 Not Subset or Equal", "否定关系", 80),
    CompletionItem(r"\nsupseteq", r"\nsupseteq", "⊉", "非超集 Not Superset or Equal", "否定关系", 77),
    CompletionItem(r"\subsetneq", r"\subsetneq", "⊊", "真子集(显式不等) Proper Subset", "否定关系", 81),
    CompletionItem(r"\supsetneq", r"\supsetneq", "⊋", "真超集(显式不等) Proper Superset", "否定关系", 76),
    CompletionItem(r"\varsubsetneq", r"\varsubsetneq", "⊊", "变体真子集 Var Proper Subset", "否定关系", 75),
    CompletionItem(r"\varsupsetneq", r"\varsupsetneq", "⊋", "变体真超集 Var Proper Superset", "否定关系", 74),
    CompletionItem(r"\subsetneqq", r"\subsetneqq", "⫋", "双横真子集 Subsetneqq", "否定关系", 72),
    CompletionItem(r"\supsetneqq", r"\supsetneqq", "⫌", "双横真超集 Supsetneqq", "否定关系", 72),
    CompletionItem(r"\varsubsetneqq", r"\varsubsetneqq", "⫋", "变体双横真子集 Varsubsetneqq", "否定关系", 70),
    CompletionItem(r"\varsupsetneqq", r"\varsupsetneqq", "⫌", "变体双横真超集 Varsupsetneqq", "否定关系", 70),
    CompletionItem(r"\nsubseteqq", r"\nsubseteqq", "⊈", "非双横子集 Not Subseteqq", "否定关系", 70),
    CompletionItem(r"\nsupseteqq", r"\nsupseteqq", "⊉", "非双横超集 Not Supseteqq", "否定关系", 70),
    CompletionItem(r"\ntriangleleft", r"\ntriangleleft", "⋪", "非正规子群 Not Normal Subgroup", "否定关系", 72),
    CompletionItem(r"\ntriangleright", r"\ntriangleright", "⋫", "不含正规子群 Not Right Normal", "否定关系", 72),
    CompletionItem(r"\ntrianglelefteq", r"\ntrianglelefteq", "⋬", "非正规子群等于 Not Trianglelefteq", "否定关系", 72),
    CompletionItem(r"\ntrianglerighteq", r"\ntrianglerighteq", "⋭", "非右正规等于 Not Trianglerighteq", "否定关系", 72),

    # =========================================================================
    # 11. Arrows (箭头符号，含 amssymb)
    # =========================================================================
    CompletionItem(r"\to", r"\to", "→", "趋向/映射右箭头 To", "箭头", 96),
    CompletionItem(r"\rightarrow", r"\rightarrow", "→", "右箭头 Right Arrow", "箭头", 93),
    CompletionItem(r"\leftarrow", r"\leftarrow", "←", "左箭头 Left Arrow", "箭头", 89),
    CompletionItem(r"\leftrightarrow", r"\leftrightarrow", "↔", "双向箭头 Left-Right Arrow", "箭头", 88),
    CompletionItem(r"\Rightarrow", r"\Rightarrow", "⇒", "推出双线右箭头 Implies", "箭头", 95),
    CompletionItem(r"\Leftarrow", r"\Leftarrow", "⇐", "双线左箭头 Implied by", "箭头", 88),
    CompletionItem(r"\Leftrightarrow", r"\Leftrightarrow", "⇔", "充要双线双箭头 Equivalent / Iff", "箭头", 93),
    CompletionItem(r"\longrightarrow", r"\longrightarrow", "⟶", "长右箭头 Long Right Arrow", "箭头", 88),
    CompletionItem(r"\longleftarrow", r"\longleftarrow", "⟵", "长左箭头 Long Left Arrow", "箭头", 84),
    CompletionItem(r"\longleftrightarrow", r"\longleftrightarrow", "⟷", "长双向箭头 Long Left-Right Arrow", "箭头", 83),
    CompletionItem(r"\Longrightarrow", r"\Longrightarrow", "⟹", "长双线推出箭头 Long Implies", "箭头", 89),
    CompletionItem(r"\Longleftarrow", r"\Longleftarrow", "⟸", "长双线左推箭头 Long Implied by", "箭头", 83),
    CompletionItem(r"\Longleftrightarrow", r"\Longleftrightarrow", "⟺", "长双线等价箭头 Long Iff", "箭头", 88),
    CompletionItem(r"\implies", r"\implies", "⟹", "蕴含长右箭头 Implies", "箭头", 91),
    CompletionItem(r"\iff", r"\iff", "⟺", "当且仅当长双箭头 If and Only If", "箭头", 91),
    CompletionItem(r"\mapsto", r"\mapsto", "↦", "元素映射箭头 Maps to", "箭头", 90),
    CompletionItem(r"\longmapsto", r"\longmapsto", "⟼", "长元素映射箭头 Long Maps to", "箭头", 85),
    CompletionItem(r"\hookrightarrow", r"\hookrightarrow", "↪", "嵌入右钩箭头 Hook Right Arrow", "箭头", 84),
    CompletionItem(r"\hookleftarrow", r"\hookleftarrow", "↩", "左钩箭头 Hook Left Arrow", "箭头", 80),
    CompletionItem(r"\rightharpoonup", r"\rightharpoonup", "⇀", "右上鱼叉(弱收敛) Right Harpoon Up", "箭头", 82),
    CompletionItem(r"\rightharpoondown", r"\rightharpoondown", "⇁", "右下鱼叉箭头 Right Harpoon Down", "箭头", 76),
    CompletionItem(r"\leftharpoonup", r"\leftharpoonup", "↼", "左上鱼叉箭头 Left Harpoon Up", "箭头", 77),
    CompletionItem(r"\leftharpoondown", r"\leftharpoondown", "↽", "左下鱼叉箭头 Left Harpoon Down", "箭头", 75),
    CompletionItem(r"\rightleftharpoons", r"\rightleftharpoons", "⇌", "可逆平衡双鱼叉 Right-Left Harpoons", "箭头", 83),
    CompletionItem(r"\leftrightharpoons", r"\leftrightharpoons", "⇋", "左右双鱼叉 Left-Right Harpoons", "箭头", 76),
    CompletionItem(r"\upharpoonleft", r"\upharpoonleft", "↿", "上左鱼叉箭头 Up Harpoon Left", "箭头", 72),
    CompletionItem(r"\upharpoonright", r"\upharpoonright", "↾", "限制映射上右鱼叉 Restriction", "箭头", 76),
    CompletionItem(r"\downharpoonleft", r"\downharpoonleft", "⇃", "下左鱼叉箭头 Down Harpoon Left", "箭头", 71),
    CompletionItem(r"\downharpoonright", r"\downharpoonright", "⇂", "下右鱼叉箭头 Down Harpoon Right", "箭头", 71),
    CompletionItem(r"\nearrow", r"\nearrow", "↗", "东北斜上箭头 North-East Arrow", "箭头", 79),
    CompletionItem(r"\searrow", r"\searrow", "↘", "东南斜下箭头 South-East Arrow", "箭头", 79),
    CompletionItem(r"\swarrow", r"\swarrow", "↙", "西南斜下箭头 South-West Arrow", "箭头", 76),
    CompletionItem(r"\nwarrow", r"\nwarrow", "↖", "西北斜上箭头 North-West Arrow", "箭头", 76),
    CompletionItem(r"\leadsto", r"\leadsto", "↝", "波浪导出箭头 Leads to", "箭头", 79),
    CompletionItem(r"\rightsquigarrow", r"\rightsquigarrow", "⇝", "右波浪箭头 Right Squiggly Arrow", "箭头", 77),
    CompletionItem(r"\leftrightsquigarrow", r"\leftrightsquigarrow", "↭", "双向波浪箭头 Left-Right Squiggly", "箭头", 73),
    CompletionItem(r"\dashrightarrow", r"\dashrightarrow", "⇢", "虚线右箭头 Dashed Right Arrow", "箭头", 75),
    CompletionItem(r"\dashleftarrow", r"\dashleftarrow", "⇠", "虚线左箭头 Dashed Left Arrow", "箭头", 73),
    CompletionItem(r"\rightleftarrows", r"\rightleftarrows", "⇄", "右左双排箭头 Right-Left Arrows", "箭头", 77),
    CompletionItem(r"\leftrightarrows", r"\leftrightarrows", "⇆", "左右双排箭头 Left-Right Arrows", "箭头", 77),
    CompletionItem(r"\leftleftarrows", r"\leftleftarrows", "⇇", "双左平行箭头 Double Left Arrows", "箭头", 73),
    CompletionItem(r"\rightrightarrows", r"\rightrightarrows", "⇉", "双右平行箭头 Double Right Arrows", "箭头", 75),
    CompletionItem(r"\upuparrows", r"\upuparrows", "⇈", "双上平行箭头 Double Up Arrows", "箭头", 74),
    CompletionItem(r"\downdownarrows", r"\downdownarrows", "⇊", "双下平行箭头 Double Down Arrows", "箭头", 74),
    CompletionItem(r"\twoheadrightarrow", r"\twoheadrightarrow", "↠", "满射双头右箭头 Surjective Arrow", "箭头", 81),
    CompletionItem(r"\twoheadleftarrow", r"\twoheadleftarrow", "↞", "双头左箭头 Two-Head Left Arrow", "箭头", 74),
    CompletionItem(r"\rightarrowtail", r"\rightarrowtail", "↣", "单射燕尾右箭头 Injective Tail Arrow", "箭头", 78),
    CompletionItem(r"\leftarrowtail", r"\leftarrowtail", "↢", "燕尾左箭头 Left Arrow Tail", "箭头", 73),
    CompletionItem(r"\looparrowright", r"\looparrowright", "↬", "带环右箭头 Loop Arrow Right", "箭头", 71),
    CompletionItem(r"\looparrowleft", r"\looparrowleft", "↫", "带环左箭头 Loop Arrow Left", "箭头", 71),
    CompletionItem(r"\curvearrowright", r"\curvearrowright", "↷", "顺时针弯右箭头 Curve Arrow Right", "箭头", 75),
    CompletionItem(r"\curvearrowleft", r"\curvearrowleft", "↶", "逆时针弯左箭头 Curve Arrow Left", "箭头", 74),
    CompletionItem(r"\circlearrowright", r"\circlearrowright", "↻", "顺时针环形箭头 Circle Arrow Right", "箭头", 75),
    CompletionItem(r"\circlearrowleft", r"\circlearrowleft", "↺", "逆时针环形箭头 Circle Arrow Left", "箭头", 75),
    CompletionItem(r"\Lsh", r"\Lsh", "↰", "上折左拐箭头 Lsh", "箭头", 69),
    CompletionItem(r"\Rsh", r"\Rsh", "↱", "上折右拐箭头 Rsh", "箭头", 69),
    CompletionItem(r"\multimap", r"\multimap", "⊸", "线性逻辑多映射 Multimap", "箭头", 73),
    CompletionItem(r"\Lleftarrow", r"\Lleftarrow", "⇚", "三线左箭头 Triple Left Arrow", "箭头", 70),
    CompletionItem(r"\Rrightarrow", r"\Rrightarrow", "⇛", "三线右箭头 Triple Right Arrow", "箭头", 70),
    CompletionItem(r"\nleftarrow", r"\nleftarrow", "↚", "否定左箭头 Not Left Arrow", "箭头", 73),
    CompletionItem(r"\nrightarrow", r"\nrightarrow", "↛", "否定右箭头 Not Right Arrow", "箭头", 75),
    CompletionItem(r"\nLeftarrow", r"\nLeftarrow", "⇍", "否定双线左箭头 Not Implied by", "箭头", 73),
    CompletionItem(r"\nRightarrow", r"\nRightarrow", "⇏", "不推出双线右箭头 Does Not Imply", "箭头", 78),
    CompletionItem(r"\nleftrightarrow", r"\nleftrightarrow", "↮", "否定双向箭头 Not Left-Right Arrow", "箭头", 72),
    CompletionItem(r"\nLeftrightarrow", r"\nLeftrightarrow", "⇎", "不等价双线箭头 Not Equivalent", "箭头", 76),
    CompletionItem(r"\xrightarrow", r"\xrightarrow{$1}$0", "→ᵃ", "带上方文字长右箭头 Extensible Right", "箭头", 88),
    CompletionItem(r"\xleftarrow", r"\xleftarrow{$1}$0", "←ᵃ", "带上方文字长左箭头 Extensible Left", "箭头", 82),
    CompletionItem(r"\xrightarrow[]", r"\xrightarrow[$1]{$2}$0", "→ᵃ_ᵇ", "带上下文字长右箭头 Extensible Right (Sub/Sup)", "箭头", 80),
    CompletionItem(r"\xleftarrow[]", r"\xleftarrow[$1]{$2}$0", "←ᵃ_ᵇ", "带上下文字长左箭头 Extensible Left (Sub/Sup)", "箭头", 76),

    # =========================================================================
    # 12. Miscellaneous Symbols, Logic, Dots & Geometry (杂项符号、逻辑与几何)
    # =========================================================================
    CompletionItem(r"\infty", r"\infty", "∞", "无穷大 Infinity", "杂项/逻辑", 97),
    CompletionItem(r"\partial", r"\partial", "∂", "偏导符号 Partial", "杂项/逻辑", 97),
    CompletionItem(r"\nabla", r"\nabla", "∇", "梯度算子 Nabla / Gradient", "杂项/逻辑", 93),
    CompletionItem(r"\forall", r"\forall", "∀", "任意/全称量词 For All", "杂项/逻辑", 93),
    CompletionItem(r"\exists", r"\exists", "∃", "存在量词 Exists", "杂项/逻辑", 93),
    CompletionItem(r"\nexists", r"\nexists", "∄", "不存在 Not Exists", "杂项/逻辑", 82),
    CompletionItem(r"\neg", r"\neg", "¬", "逻辑非 Negation", "杂项/逻辑", 85),
    CompletionItem(r"\emptyset", r"\emptyset", "∅", "空集 Empty Set", "杂项/逻辑", 88),
    CompletionItem(r"\varnothing", r"\varnothing", "∅", "圆空集 Var Empty Set", "杂项/逻辑", 89),
    CompletionItem(r"\complement", r"\complement", "∁", "集合补集符号 Complement", "杂项/逻辑", 77),
    CompletionItem(r"\cdots", r"\cdots", "⋯", "居中省略号 Centered Dots", "杂项/逻辑", 94),
    CompletionItem(r"\ldots", r"\ldots", "…", "底部省略号 Lower Dots", "杂项/逻辑", 92),
    CompletionItem(r"\dots", r"\dots", "…", "自动省略号 Dots", "杂项/逻辑", 91),
    CompletionItem(r"\dotsb", r"\dotsb", "⋯", "二元运算省略号 Dots Binary", "杂项/逻辑", 79),
    CompletionItem(r"\dotsc", r"\dotsc", "…", "逗号后省略号 Dots Comma", "杂项/逻辑", 79),
    CompletionItem(r"\dotsm", r"\dotsm", "⋯", "乘法省略号 Dots Multiplication", "杂项/逻辑", 79),
    CompletionItem(r"\vdots", r"\vdots", "⋮", "竖向省略号 Vertical Dots", "杂项/逻辑", 88),
    CompletionItem(r"\ddots", r"\ddots", "⋱", "对角省略号 Diagonal Dots", "杂项/逻辑", 88),
    CompletionItem(r"\Re", r"\Re", "ℜ", "复数实部 Real Part", "杂项/逻辑", 85),
    CompletionItem(r"\Im", r"\Im", "ℑ", "复数虚部 Imaginary Part", "杂项/逻辑", 85),
    CompletionItem(r"\wp", r"\wp", "℘", "魏尔斯特拉斯椭圆函数/幂集 Weierstrass p", "杂项/逻辑", 76),
    CompletionItem(r"\ell", r"\ell", "ℓ", "手写体小 l Script Small l", "杂项/逻辑", 89),
    CompletionItem(r"\hbar", r"\hbar", "ℏ", "约化普朗克常数 Reduced Planck h-bar", "杂项/逻辑", 86),
    CompletionItem(r"\hslash", r"\hslash", "ℏ", "斜杠普朗克常数 h-slash", "杂项/逻辑", 76),
    CompletionItem(r"\imath", r"\imath", "ı", "无点 i Dotless i", "杂项/逻辑", 79),
    CompletionItem(r"\jmath", r"\jmath", "ȷ", "无点 j Dotless j", "杂项/逻辑", 78),
    CompletionItem(r"\Bbbk", r"\Bbbk", "𝕜", "黑板粗体小写 k Blackboard Bold k", "杂项/逻辑", 75),
    CompletionItem(r"\eth", r"\eth", "ð", "古英语/自旋权算子 Eth", "杂项/逻辑", 71),
    CompletionItem(r"\o", r"\o", "ø", "斜杠小 o Slashed o", "杂项/逻辑", 70),
    CompletionItem(r"\O", r"\O", "Ø", "斜杠大 O Slashed O", "杂项/逻辑", 72),
    CompletionItem(r"\mho", r"\mho", "℧", "电导姆欧倒欧姆符 Mho", "杂项/逻辑", 73),
    CompletionItem(r"\Finv", r"\Finv", "Ⅎ", "倒置大写 F Finv", "杂项/逻辑", 68),
    CompletionItem(r"\Game", r"\Game", "⅁", "博弈量词倒 G Game", "杂项/逻辑", 68),
    CompletionItem(r"\circledS", r"\circledS", "Ⓢ", "圆圈大写 S Circled S", "杂项/逻辑", 69),
    CompletionItem(r"\prime", r"\prime", "′", "撇号/导数符 Prime", "杂项/逻辑", 83),
    CompletionItem(r"\backprime", r"\backprime", "‵", "反向撇号 Back Prime", "杂项/逻辑", 71),
    CompletionItem(r"\surd", r"\surd", "√", "独立根号符 Surd", "杂项/逻辑", 74),
    CompletionItem(r"\angle", r"\angle", "∠", "几何角 Angle", "杂项/逻辑", 84),
    CompletionItem(r"\measuredangle", r"\measuredangle", "∡", "带弧度量角 Measured Angle", "杂项/逻辑", 77),
    CompletionItem(r"\sphericalangle", r"\sphericalangle", "∢", "球面角 Spherical Angle", "杂项/逻辑", 75),
    CompletionItem(r"\triangle", r"\triangle", "△", "空心正三角形 Triangle", "杂项/逻辑", 83),
    CompletionItem(r"\vartriangle", r"\vartriangle", "△", "变体正三角形 Var Triangle", "杂项/逻辑", 76),
    CompletionItem(r"\triangledown", r"\triangledown", "▽", "倒空心三角形 Triangle Down", "杂项/逻辑", 77),
    CompletionItem(r"\blacktriangle", r"\blacktriangle", "▲", "实心上三角形 Black Triangle", "杂项/逻辑", 74),
    CompletionItem(r"\blacktriangledown", r"\blacktriangledown", "▼", "实心下三角形 Black Triangle Down", "杂项/逻辑", 73),
    CompletionItem(r"\blacksquare", r"\blacksquare", "■", "证毕实心方块 Black Square / QED", "杂项/逻辑", 79),
    CompletionItem(r"\Diamond", r"\Diamond", "◇", "模态可能菱形符 Diamond", "杂项/逻辑", 76),
    CompletionItem(r"\lozenge", r"\lozenge", "◊", "狭长空心菱形 Lozenge", "杂项/逻辑", 74),
    CompletionItem(r"\blacklozenge", r"\blacklozenge", "⧫", "实心菱形 Black Lozenge", "杂项/逻辑", 72),
    CompletionItem(r"\bigstar", r"\bigstar", "★", "实心大五角星 Big Star", "杂项/逻辑", 75),
    CompletionItem(r"\diagup", r"\diagup", "╱", "右上对角斜线 Diagonal Up", "杂项/逻辑", 72),
    CompletionItem(r"\diagdown", r"\diagdown", "╲", "右下对角斜线 Diagonal Down", "杂项/逻辑", 72),
    CompletionItem(r"\clubsuit", r"\clubsuit", "♣", "梅花牌色 Club Suit", "杂项/逻辑", 70),
    CompletionItem(r"\diamondsuit", r"\diamondsuit", "♢", "方块牌色 Diamond Suit", "杂项/逻辑", 70),
    CompletionItem(r"\heartsuit", r"\heartsuit", "♡", "红桃牌色 Heart Suit", "杂项/逻辑", 70),
    CompletionItem(r"\spadesuit", r"\spadesuit", "♠", "黑桃牌色 Spade Suit", "杂项/逻辑", 70),
    CompletionItem(r"\sharp", r"\sharp", "♯", "升号/音乐同构 Sharp", "杂项/逻辑", 73),
    CompletionItem(r"\flat", r"\flat", "♭", "降号/音乐同构 Flat", "杂项/逻辑", 73),
    CompletionItem(r"\natural", r"\natural", "♮", "还原号 Natural", "杂项/逻辑", 72),

    # =========================================================================
    # 13. Spacing (公式间距)
    # =========================================================================
    CompletionItem(r"\quad", r"\quad", "␣␣", "1em 宽空格 Quad Space", "间距", 88),
    CompletionItem(r"\qquad", r"\qquad", "␣␣␣", "2em 双倍宽空格 Qquad Space", "间距", 85),
    CompletionItem(r"\,", r"\,", "␣", "细空格 Thin Space (微分 dx 前常用)", "间距", 90),
    CompletionItem(r"\;", r"\;", "␣", "中等空格 Medium Space", "间距", 82),
    CompletionItem(r"\!", r"\!", "⇤", "负缩进紧贴间距 Negative Thin Space", "间距", 82),

    # =========================================================================
    # 14. STEM Domain Extensions: SI Units & Chemistry (国际单位制与化学方程式)
    # =========================================================================
    CompletionItem(r"\SI", r"\SI{$1}{$2}$0", "SI", "数值与国际单位排版 (如 \\SI{9.8}{m/s^2})", "学科扩展", 94),
    CompletionItem(r"\unit", r"\unit{$1}$0", "m/s", "物理量国际单位制直立排版 (如 \\unit{kN.m^{-2}})", "学科扩展", 93),
    CompletionItem(r"\qty", r"\qty{$1}{$2}$0", "qty", "数值与单位排版 Quantity + Unit", "学科扩展", 86),
    CompletionItem(r"\num", r"\num{$1}$0", "10ⁿ", "科学计数法数值格式化 (如 \\num{1.5e-3})", "学科扩展", 87),
    CompletionItem(r"\ce", r"\ce{$1}$0", "H₂O", "化学分子式与反应方程式 (如 \\ce{H2O}, \\ce{A -> B})", "学科扩展", 95),
    CompletionItem(r"\pu", r"\unit{$1}$0", "SI", "物理单位速写 Physical Unit (Mynvim)", "学科扩展", 86),
    CompletionItem(r"\iso", r"{}^{$1}_{$2}\mathrm{$3}$0", "⁴₂He", "同位素角标速写 Isotope (Mynvim)", "学科扩展", 84),

    # =========================================================================
    # High-Speed Shorthand Snippets (adapted from QTH1225/Mynvim_config)
    # =========================================================================
    CompletionItem(r"\sq", r"\sqrt{$1}$0", "√𝑥", "平方根速写 Square Root", "快捷片段", 91),
    CompletionItem(r"\rd", r"^{$1}$0", "𝑥ⁿ", "任意次幂上标 Power", "快捷片段", 90),
    CompletionItem(r"\sts", r"_{\text{$1}}$0", "𝑥ₜ", "文本下标 Text Subscript", "快捷片段", 86),
    CompletionItem(r"\mbb", r"\mathbb{$1}$0", "ℝ", "黑板粗体速写 Blackboard Bold", "快捷片段", 90),
    CompletionItem(r"\mcal", r"\mathcal{$1}$0", "ℒ", "花体字速写 Calligraphic", "快捷片段", 90),
    CompletionItem(r"\bf", r"\mathbf{$1}$0", "𝐁", "粗体速写 Bold Math", "快捷片段", 89),
    CompletionItem(r"\rm", r"\mathrm{$1}$0", "rm", "直立体速写 Roman", "快捷片段", 88),
    CompletionItem(r"\te", r"\text{$1}$0", "Abc", "文本速写 Text", "快捷片段", 86),
    CompletionItem(r"\und", r"\underline{$1}$0", "𝑥̲", "下划线速写 Underline", "快捷片段", 84),
    CompletionItem(r"\2dot", r"\ddot{$1}$0", "𝑥̈", "二阶导双点速写 Double Dot", "快捷片段", 85),
    CompletionItem(r"\pder", r"\frac{\partial $1}{\partial $2}$0", "∂/∂", "偏导数速写 Partial Derivative", "快捷片段", 93),
    CompletionItem(r"\pa2", r"\frac{\partial^{2} $1}{\partial $2^{2}}$0", "∂²", "二阶偏导数 Second Partial", "快捷片段", 90),
    CompletionItem(r"\pa3", r"\frac{\partial^{3} $1}{\partial $2^{3}}$0", "∂³", "三阶偏导数 Third Partial", "快捷片段", 85),
    CompletionItem(r"\dint", r"\int_{$1}^{$2} $3 \,\mathrm{d}$4$0", "∫ₐᵇ", "定积分完整模板 Definite Integral", "快捷片段", 94),
    CompletionItem(r"\oinf", r"\int_{0}^{\infty} $1 \,\mathrm{d}$2$0", "∫₀∞", "零到无穷积分 0→∞ Integral", "快捷片段", 90),
    CompletionItem(r"\infi", r"\int_{-\infty}^{\infty} $1 \,\mathrm{d}$2$0", "∫±∞", "全实轴积分 −∞→∞ Integral", "快捷片段", 90),
    CompletionItem(r"\bra", r"\langle $1 |$0", "⟨ψ|", "狄拉克左矢 Bra", "快捷片段", 86),
    CompletionItem(r"\ket", r"| $1 \rangle$0", "|ψ⟩", "狄拉克右矢 Ket", "快捷片段", 86),
    CompletionItem(r"\brk", r"\langle $1 \mid $2 \rangle$0", "⟨a|b⟩", "狄拉克内积 Braket", "快捷片段", 86),
    CompletionItem(r"\outp", r"| $1 \rangle \langle $1 |$0", "|ψ⟩⟨ψ|", "外积投影 Outer Product", "快捷片段", 82),
    CompletionItem(r"\avg", r"\langle $1 \rangle$0", "⟨𝑥⟩", "系综平均/期望尖括号 Average", "快捷片段", 85),
    CompletionItem(r"\lra", r"\left\langle $1 \right\rangle$0", "⟨⋅⟩", "自适应尖括号 Angle Pair", "快捷片段", 84),
    CompletionItem(r"\set", r"\{ $1 \}$0", "{⋅}", "集合花括号 Set", "快捷片段", 86),
    CompletionItem(r"\tayl", r"$1($2 + $3) = $1($2) + $1'($2)$3 + $1''($2)\frac{$3^{2}}{2!} + \dots$0", "T(x)", "泰勒展开模板 Taylor Expansion", "快捷片段", 82),
    CompletionItem(r"\larr", r"\left\{\begin{array}{${1:l}} $2 \end{array}\right.$0", "{arr", "左花括号数组 Left-Braced Array", "快捷片段", 83),
    CompletionItem(r"\rarr", r"\left.\begin{array}{${1:l}} $2 \end{array}\right\}$0", "arr}", "右花括号数组 Right-Braced Array", "快捷片段", 82),
    CompletionItem(r"\dsp", r"{\displaystyle $1}$0", "disp", "展式大字型速写 Display Style", "快捷片段", 87),
    CompletionItem(r"\fr", r"\frac{$1}{$2}$0", "𝑎/𝑏", "分式速写 Fraction Shorthand", "快捷片段", 99),
]


_MACRO_SYMBOL_BADGES: Dict[str, str] = {
    r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\Gamma": "Γ",
    r"\delta": "δ", r"\Delta": "Δ", r"\epsilon": "ϵ", r"\varepsilon": "ε",
    r"\zeta": "ζ", r"\theta": "θ", r"\Theta": "Θ", r"\kappa": "κ",
    r"\lambda": "λ", r"\Lambda": "Λ", r"\mu": "μ", r"\rho": "ρ",
    r"\sigma": "σ", r"\Sigma": "Σ", r"\chi": "χ", r"\omega": "ω", r"\Omega": "Ω",
    r"^{2}": "𝑥²", r"^{3}": "𝑥³", r"^{-1}": "𝑥⁻¹", r"^{*}": "𝑥*",
    r"^{\dagger}": "𝑥†", r"^{\mathrm{T}}": "𝑥ᵀ",
    r"_{j}": "𝑥ⱼ", r"_{n}": "𝑥ₙ", r"_{i+1}": "ᵢ₊₁", r"_{j+1}": "ⱼ₊₁", r"_{n+1}": "ₙ₊₁",
    r"\mathbb{R}": "ℝ", r"\mathbb{N}": "ℕ", r"\mathbb{Z}": "ℤ", r"\mathbb{Q}": "ℚ",
    r"\mathbb{C}": "ℂ", r"\mathbb{E}": "𝔼", r"\mathbb{1}": "𝟙",
    r"\mathcal{L}": "ℒ", r"\mathcal{H}": "ℋ", r"\mathcal{A}": "𝒜",
    r"\mathbf{B}": "𝐁", r"\mathbf{E}": "𝐄",
    r"\mathbf{i}": "𝐢", r"\mathbf{j}": "𝐣", r"\mathbf{k}": "𝐤",
    r"\hat{\mathbf{x}}": "x̂", r"\hat{\mathbf{y}}": "ŷ", r"\hat{\mathbf{z}}": "ẑ",
    r"\mathrm{d}": "d", r"\mathrm{e}": "e", r"\mathrm{i}": "i",
    r"\displaystyle": "disp", r"\frac{\mathrm{d}}{\mathrm{d}t}": "d/dt",
    r"\nabla": "∇", r"\infty": "∞", r"\iint": "∬", r"\iiint": "∭",
    r"\times": "×", r"\in": "∈", r"\subseteq": "⊆", r"\propto": "∝",
    r"\cap": "∩", r"\cup": "∪", r"\square": "□", r"\hbar": "ℏ",
    r"\ell": "ℓ", r"\parallel": "∥", r"\otimes": "⊗", r"\oplus": "⊕",
    r"\operatorname{arg\,max}": "arg", r"\operatorname{arg\,min}": "arg",
    r"\operatorname{rank}": "rk", r"\operatorname{tr}": "tr", r"\mathrm{Tr}": "Tr",
    r"\operatorname{diag}": "dg", r"\operatorname{Var}": "Var", r"\operatorname{Cov}": "Cov",
    r"\mathrm{Re}": "Re", r"\mathrm{Im}": "Im",
    r"\sinh": "sh", r"\cosh": "ch", r"\tanh": "th",
    r"k_{B}T": "kBT", r"M_{\odot}": "M☉",
    r"{}^{4}_{2}\mathrm{He}": "⁴He", r"{}^{3}_{2}\mathrm{He}": "³He",
}


def build_catalog(
    custom_macros: Dict[str, str] | None = None,
    macro_categories: Dict[str, str] | None = None,
    expand_macros_in_snippet: bool = False,
) -> List[CompletionItem]:
    """Merge built-in catalog with user-defined custom LaTeX macros and optional categories.
    When `expand_macros_in_snippet=True`, accepting a macro via Tab expands it in the editor box."""
    items = list(BUILTIN_ITEMS)
    existing_triggers = {item.trigger for item in items}

    if custom_macros:
        for macro, expansion in custom_macros.items():
            if not macro.startswith("\\"):
                continue
            if macro in existing_triggers:
                continue
            cat = (macro_categories or {}).get(macro) or "自定义宏"
            sym = _MACRO_SYMBOL_BADGES.get(expansion, "宏")
            items.append(
                CompletionItem(
                    trigger=macro,
                    snippet=expansion if expand_macros_in_snippet else macro,
                    symbol=sym,
                    detail=f"{cat} → {expansion}",
                    category=cat,
                    priority=94,
                )
            )
    return items


def _usage_boost(trigger: str, usage_counts: Optional[Dict[str, int]]) -> int:
    if not usage_counts:
        return 0
    cnt = usage_counts.get(trigger, 0)
    if cnt <= 0:
        return 0
    return min(45, int(round(math.log2(1 + cnt) * 10)))


_DYN_MATRIX_RE = re.compile(r"^(b|p|v|V|B|s)?mat(?:rix)?([1-8])(?:[xX\*])?([1-8])$")
_DYN_SQ_MATRIX_RE = re.compile(r"^(b|p|v|V|B|s)?mat(?:rix)?([1-8])$")
_DYN_CASES_RE = re.compile(r"^cases([2-8])$")
_DYN_ALIGN_RE = re.compile(r"^align(?:ed)?([2-8])$")
_DYN_IDEN_RE = re.compile(r"^(b|p|B)?iden([2-8])$")

_DYN_MATRIX_META = {
    "": ("matrix", "⋯", "无括号矩阵"),
    "b": ("bmatrix", "[⋯]", "方括号矩阵"),
    "p": ("pmatrix", "(⋯)", "圆括号矩阵"),
    "v": ("vmatrix", "|⋯|", "行列式"),
    "V": ("Vmatrix", "‖⋯‖", "范数矩阵"),
    "B": ("Bmatrix", "{⋯}", "花括号矩阵"),
    "s": ("smallmatrix", "⋯", "小型矩阵"),
}


_DYNAMIC_STEMS = (
    *(prefix + stem for prefix in _DYN_MATRIX_META for stem in ("mat", "matrix")),
    "iden", "biden", "piden", "Biden", "cases", "align", "aligned",
)


def is_dynamic_completion_prefix(needle: str) -> bool:
    """A square shorthand can still gain a column count, e.g. bmat3 -> bmat34 or bmat3x4."""
    return any(stem.startswith(needle) for stem in _DYNAMIC_STEMS) or bool(_DYN_MATRIX_RE.fullmatch(needle + "1"))


def synthesize_dynamic_completions(needle: str) -> List[CompletionItem]:
    """Synthesize on-the-fly dynamic dimension snippets such as `\\bmat34` -> 3×4 bmatrix,
    `\\bmat3` -> 3×3 bmatrix, `\\smat23` -> 2×3 smallmatrix, `\\biden3`, `\\cases3`, or `\\aligned3`."""
    if not needle:
        return []

    m_mat = _DYN_MATRIX_RE.match(needle)
    m_sq = None if m_mat else _DYN_SQ_MATRIX_RE.match(needle)
    if m_mat or m_sq:
        match = m_mat or m_sq
        prefix = match.group(1) or ""
        rows = int(match.group(2))
        cols = int(match.group(3)) if m_mat else rows
        env_name, sym, label = _DYN_MATRIX_META[prefix]
        idx = 1
        row_strs: List[str] = []
        for _r in range(rows):
            cells = []
            for _c in range(cols):
                cells.append(f"${idx}")
                idx += 1
            row_strs.append(" & ".join(cells))
        body = r" \\ ".join(row_strs)
        snippet = rf"\begin{{{env_name}}} {body} \end{{{env_name}}}$0"
        return [
            CompletionItem(
                trigger="\\" + needle,
                snippet=snippet,
                symbol=sym,
                detail=f"{rows}×{cols} {label} ({env_name} 快捷生成)",
                category="动态矩阵",
                priority=108,
            )
        ]

    m_cases = _DYN_CASES_RE.match(needle)
    if m_cases:
        rows = int(m_cases.group(1))
        idx = 1
        branches: List[str] = []
        for _r in range(rows):
            branches.append(f"${idx}, & ${idx + 1}")
            idx += 2
        body = r" \\ ".join(branches)
        return [
            CompletionItem(
                trigger="\\" + needle,
                snippet=rf"\begin{{cases}} {body} \end{{cases}}$0",
                symbol="{=",
                detail=f"{rows} 分支分段函数 (cases 快捷生成)",
                category="动态环境",
                priority=106,
            )
        ]

    m_align = _DYN_ALIGN_RE.match(needle)
    if m_align:
        rows = int(m_align.group(1))
        idx = 1
        lines: List[str] = []
        for _r in range(rows):
            lines.append(f"${idx} &= ${idx + 1}")
            idx += 2
        body = r" \\ ".join(lines)
        return [
            CompletionItem(
                trigger="\\" + needle,
                snippet=rf"\begin{{aligned}} {body} \end{{aligned}}$0",
                symbol="≡",
                detail=f"{rows} 行等号对齐公式组 (aligned 快捷生成)",
                category="动态环境",
                priority=106,
            )
        ]

    m_iden = _DYN_IDEN_RE.match(needle)
    if m_iden:
        prefix = m_iden.group(1) or "p"
        env_name = _DYN_MATRIX_META[prefix][0]
        size = int(m_iden.group(2))
        rows_txt = [
            " & ".join("1" if r == c else "0" for c in range(size))
            for r in range(size)
        ]
        body = r" \\ ".join(rows_txt)
        return [
            CompletionItem(
                trigger="\\" + needle,
                snippet=rf"\begin{{{env_name}}} {body} \end{{{env_name}}}$0",
                symbol=f"I{size}",
                detail=f"{size}×{size} 单位矩阵 ({env_name} identity 快捷生成)",
                category="动态矩阵",
                priority=107,
            )
        ]

    return []


def search_completions(
    query: str,
    catalog: Sequence[CompletionItem],
    limit: int = 12,
    usage_counts: Optional[Dict[str, int]] = None,
) -> List[CompletionItem]:
    """VS Code-style fuzzy + adaptive frecency ranking for a backslash token like `\\fr` or `\\veps`.

    Scoring tiers:
      0. Dynamic N×M matrix / multi-row environment shorthands (`\\bmat34`, `\\pmat23`, `\\cases3`)
      1. Exact match (`\\pi` == `\\pi`)
      2. Case-sensitive prefix match (`\\Phi` vs `\\phi`)
      3. Case-insensitive prefix match
      4. Ordered subsequence / substring fuzzy match (`\\veps` -> `\\varepsilon`, `\\bmat` -> `\\bmatrix`)
    """
    if not query or not query.startswith("\\"):
        return []

    needle = query[1:]  # strip leading `\`
    if not needle:
        # Just typed `\`: show top high-frequency + user's most-used commands
        ranked = sorted(
            catalog,
            key=lambda it: (-(it.priority + _usage_boost(it.trigger, usage_counts)), it.trigger),
        )
        return ranked[:limit]

    dynamic_items = synthesize_dynamic_completions(needle)

    needle_lower = needle.lower()
    scored: List[tuple[int, CompletionItem]] = []

    for item in catalog:
        cmd = item.trigger[1:]
        cmd_lower = cmd.lower()
        u_bonus = _usage_boost(item.trigger, usage_counts)

        if cmd == needle:
            score = 10000 + item.priority + u_bonus
        elif cmd.startswith(needle):
            # Prefer shorter commands with exact case prefix + adaptive frecency boost
            score = 8000 + item.priority * 3 + u_bonus * 4 - len(cmd) * 4
        elif cmd_lower.startswith(needle_lower):
            score = 6500 + item.priority * 3 + u_bonus * 3 - len(cmd) * 4
        elif needle_lower in cmd_lower:
            idx = cmd_lower.index(needle_lower)
            score = 4500 + item.priority * 2 + u_bonus * 2 - idx * 25 - len(cmd) * 3
        else:
            # Check ordered subsequence match (e.g. `veps` in `varepsilon`)
            pos = 0
            matched = True
            gap_penalty = 0
            for ch in needle_lower:
                found_at = cmd_lower.find(ch, pos)
                if found_at == -1:
                    matched = False
                    break
                gap_penalty += found_at - pos
                pos = found_at + 1
            if not matched:
                continue
            score = 2500 + item.priority * 2 + u_bonus * 2 - gap_penalty * 18 - len(cmd) * 2

        scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1].trigger))
    merged = list(dynamic_items) + [item for _, item in scored]
    return merged[:limit]


_VALID_ALIAS_TRIGGERS = frozenset({r"\bm", r"\displaystyle", r"\textstyle"})


def _is_suggestible_command(item: CompletionItem) -> bool:
    """Exclude snippet-only triggers (e.g. `\\pu`, `\\bf`, `\\rm`, `\\norm`) from typo hints."""
    trig = item.trigger
    if not re.fullmatch(r"\\[A-Za-z]+", trig):
        return False
    if trig in _VALID_ALIAS_TRIGGERS or item.detail.startswith(f"{item.category} → "):
        return True
    if item.category == "快捷片段":
        return False
    snip = item.snippet.strip()
    if snip.startswith(r"\begin{"):
        return False
    return snip == trig or bool(re.match(re.escape(trig) + r"(?![A-Za-z])", snip))


def suggest_closest_command(
    bad_cmd: str,
    catalog: Sequence[CompletionItem] | None = None,
) -> Optional[str]:
    """Suggest the closest valid LaTeX command for a typo like `\\frax` -> `\\frac`."""
    token = (bad_cmd or "").strip()
    if not token:
        return None
    if not token.startswith("\\"):
        token = "\\" + token
    pool = catalog if catalog is not None else BUILTIN_ITEMS
    triggers = [it.trigger for it in pool if _is_suggestible_command(it)]
    matches = difflib.get_close_matches(token, triggers, n=1, cutoff=0.62)
    return matches[0] if matches else None
