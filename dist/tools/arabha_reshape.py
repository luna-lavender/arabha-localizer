"""مشكّل عربي RTL نظيف (Clean-room).

يحوّل النص العربي المنطقي إلى أشكال عرض متصلة (Presentation Forms)
مع عكس بصري، ليناسب محركات ألعاب لا تدعم تشكيل العربية ولا اتجاه RTL.
يحمي المتغيرات {..} والوسوم <..> وصيغ % والأرقام والمقاطع الإنجليزية
من التشكيل والعكس.
"""
from __future__ import annotations

import re

# (منعزل، أخير، أول، وسط) — None تعني أن الشكل غير موجود
_FORMS: dict[str, tuple[str | None, ...]] = {
    "ء": ("\uFE80", None, None, None),
    "آ": ("\uFE81", "\uFE82", None, None),
    "أ": ("\uFE83", "\uFE84", None, None),
    "ؤ": ("\uFE85", "\uFE86", None, None),
    "إ": ("\uFE87", "\uFE88", None, None),
    "ئ": ("\uFE89", "\uFE8A", "\uFE8B", "\uFE8C"),
    "ا": ("\uFE8D", "\uFE8E", None, None),
    "ب": ("\uFE8F", "\uFE90", "\uFE91", "\uFE92"),
    "ة": ("\uFE93", "\uFE94", None, None),
    "ت": ("\uFE95", "\uFE96", "\uFE97", "\uFE98"),
    "ث": ("\uFE99", "\uFE9A", "\uFE9B", "\uFE9C"),
    "ج": ("\uFE9D", "\uFE9E", "\uFE9F", "\uFEA0"),
    "ح": ("\uFEA1", "\uFEA2", "\uFEA3", "\uFEA4"),
    "خ": ("\uFEA5", "\uFEA6", "\uFEA7", "\uFEA8"),
    "د": ("\uFEA9", "\uFEAA", None, None),
    "ذ": ("\uFEAB", "\uFEAC", None, None),
    "ر": ("\uFEAD", "\uFEAE", None, None),
    "ز": ("\uFEAF", "\uFEB0", None, None),
    "س": ("\uFEB1", "\uFEB2", "\uFEB3", "\uFEB4"),
    "ش": ("\uFEB5", "\uFEB6", "\uFEB7", "\uFEB8"),
    "ص": ("\uFEB9", "\uFEBA", "\uFEBB", "\uFEBC"),
    "ض": ("\uFEBD", "\uFEBE", "\uFEBF", "\uFEC0"),
    "ط": ("\uFEC1", "\uFEC2", "\uFEC3", "\uFEC4"),
    "ظ": ("\uFEC5", "\uFEC6", "\uFEC7", "\uFEC8"),
    "ع": ("\uFEC9", "\uFECA", "\uFECB", "\uFECC"),
    "غ": ("\uFECD", "\uFECE", "\uFECF", "\uFED0"),
    "ف": ("\uFED1", "\uFED2", "\uFED3", "\uFED4"),
    "ق": ("\uFED5", "\uFED6", "\uFED7", "\uFED8"),
    "ك": ("\uFED9", "\uFEDA", "\uFEDB", "\uFEDC"),
    "ل": ("\uFEDD", "\uFEDE", "\uFEDF", "\uFEE0"),
    "م": ("\uFEE1", "\uFEE2", "\uFEE3", "\uFEE4"),
    "ن": ("\uFEE5", "\uFEE6", "\uFEE7", "\uFEE8"),
    "ه": ("\uFEE9", "\uFEEA", "\uFEEB", "\uFEEC"),
    "و": ("\uFEED", "\uFEEE", None, None),
    "ى": ("\uFEEF", "\uFEF0", None, None),
    "ي": ("\uFEF1", "\uFEF2", "\uFEF3", "\uFEF4"),
    "ـ": ("\u0640", "\u0640", "\u0640", "\u0640"),  # تطويل
}

# حروف تتصل بما قبلها فقط (لا تتصل بما بعدها)
_RIGHT_JOINING = set("آأؤإاةدذرزوؤى")
_NON_JOINING = {"ء"}
_DUAL_JOINING = set(_FORMS) - _RIGHT_JOINING - _NON_JOINING

# لام-ألف: (منعزل، أخير)
_LAM_ALEF = {
    "آ": ("\uFEF5", "\uFEF6"),
    "أ": ("\uFEF7", "\uFEF8"),
    "إ": ("\uFEF9", "\uFEFA"),
    "ا": ("\uFEFB", "\uFEFC"),
}

_DIACRITICS = set(chr(c) for c in range(0x064B, 0x0653)) | {"\u0670"}

# مقاطع محمية: متغيرات، وسوم، صيغ printf، أرقام، إنجليزي
_PROTECTED_RE = re.compile(
    r"\{[^{}]*\}"                      # {s:val} {0} {name}
    r"|<[^<>]*>"                       # <color=red> </b>
    r"|%[-+0-9.]*[sdifxX%]"            # %s %d %.1f %%
    r"|\[[^\[\]]*\]"                   # [i] [player]
    # أسماء/عبارات إنجليزية متعددة الكلمات تبقى وحدة LTR واحدة
    # (Le Retailer / Vulcan's Forge / The Wooden Hat) فلا تنعكس كلماتها
    r"|[A-Za-z][A-Za-z0-9_.\-]*(?:'[A-Za-z]+)?"
    r"(?: [A-Za-z][A-Za-z0-9_.\-]*(?:'[A-Za-z]+)?)*"
    r"|[0-9]+(?:[.,][0-9]+)?%?"        # أرقام ونسب
    r"|\\[nrt]"                        # \n \r \t حرفيًا
)

# فواصل أسطر/صفحات تفهمها اللعبة نفسها (I2 Localization): تُحفظ حرفيًا
# ولا تدخل التشكيل أو العكس، وإلا ظهرت رموزًا مشوهة مثل ){n}(
_LINE_BREAK_RE = re.compile(r"(\(n\)|\\n|\n)")


def _joins_prev(ch: str) -> bool:
    """هل يتصل الحرف بما قبله؟"""
    return ch in _DUAL_JOINING or ch in _RIGHT_JOINING


def _joins_next(ch: str) -> bool:
    """هل يتصل الحرف بما بعده؟"""
    return ch in _DUAL_JOINING


def shape_arabic(text: str) -> str:
    """تشكيل الحروف العربية فقط دون عكس الترتيب (ترتيب منطقي)."""
    chars = list(text)
    out: list[str] = []
    i = 0
    while i < len(chars):
        ch = chars[i]
        if ch not in _FORMS:
            out.append(ch)
            i += 1
            continue
        # الحرف السابق/التالي المؤثر في الاتصال (تجاوز التشكيل)
        prev = next((c for c in reversed(chars[:i]) if c not in _DIACRITICS), "")
        nxt_idx = i + 1
        while nxt_idx < len(chars) and chars[nxt_idx] in _DIACRITICS:
            nxt_idx += 1
        nxt = chars[nxt_idx] if nxt_idx < len(chars) else ""

        connected_prev = bool(prev) and _joins_next(prev) and _joins_prev(ch)

        # لام-ألف
        if ch == "ل" and nxt in _LAM_ALEF:
            iso, final = _LAM_ALEF[nxt]
            out.append(final if connected_prev else iso)
            # التشكيل بين اللام والألف يبقى بعد المركّب
            out.extend(chars[i + 1:nxt_idx])
            i = nxt_idx + 1
            continue

        connected_next = bool(nxt) and _joins_next(ch) and _joins_prev(nxt)
        forms = _FORMS[ch]
        if connected_prev and connected_next:
            form = forms[3] or forms[1] or forms[0]
        elif connected_prev:
            form = forms[1] or forms[0]
        elif connected_next:
            form = forms[2] or forms[0]
        else:
            form = forms[0]
        out.append(form or ch)
        i += 1
    return "".join(out)


def _visual_line(line: str) -> str:
    """عكس بصري لسطر واحد مع حماية المقاطع غير العربية."""
    # تقسيم إلى مقاطع: محمي / عربي+مسافات وترقيم
    parts: list[tuple[bool, str]] = []  # (محمي؟, نص)
    pos = 0
    for m in _PROTECTED_RE.finditer(line):
        if m.start() > pos:
            parts.append((False, line[pos:m.start()]))
        parts.append((True, m.group()))
        pos = m.end()
    if pos < len(line):
        parts.append((False, line[pos:]))

    # وسوم الفتح/الإغلاق تتبادل أماكنها عند العكس حتى يبقى الوسم
    # فاتحًا قبل نصه في الترتيب البصري الذي يقرأه المحرك
    pair: dict[int, int] = {}
    stack: list[tuple[str, int]] = []
    for idx, (protected, seg) in enumerate(parts):
        if not protected:
            continue
        m = re.fullmatch(r"<(/?)([A-Za-z][\w-]*)[^>]*>", seg)
        if not m:
            continue
        if m.group(1):
            for j in range(len(stack) - 1, -1, -1):
                if stack[j][0] == m.group(2):
                    pair[idx] = stack[j][1]
                    pair[stack[j][1]] = idx
                    del stack[j]
                    break
        elif not seg.endswith("/>"):
            stack.append((m.group(2), idx))

    rendered: list[str] = []
    for idx, (protected, seg) in enumerate(parts):
        if protected:
            rendered.append(parts[pair[idx]][1] if idx in pair else seg)
        else:
            rendered.append(shape_arabic(seg)[::-1])
    return "".join(reversed(rendered))


def _visible_len(text: str) -> int:
    """طول تقريبي بلا الوسوم وعلامات التمييز [d]/[i]."""
    return len(re.sub(r"<[^<>]*>|\[[di]\]", "", text))


def _wrap_logical(segment: str, width: int) -> list[str]:
    """لفّ فقرة منطقية إلى أسطر قصيرة قبل التشكيل.

    المحرك يلفّ النص بصريًا من اليسار، فالفقرة الطويلة المعكوسة دفعة
    واحدة تظهر أسطرها بترتيب مقلوب. اللفّ المسبق بأسطر حقيقية يجعل
    كل سطر يُشكَّل ويُعكس وحده فيبقى ترتيب القراءة صحيحًا.
    """
    if _visible_len(segment) <= width:
        return [segment]
    lines: list[str] = []
    current = ""
    for word in segment.split(" "):
        candidate = f"{current} {word}" if current else word
        if current and _visible_len(candidate) > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def reshape_rtl(text: str, wrap_width: int | None = None) -> str:
    """تشكيل + عكس بصري كامل، سطرًا سطرًا، مع حماية المتغيرات والوسوم.

    فواصل اللعبة (n) و\\n الحرفية والأسطر الحقيقية تُحفظ كما هي
    ويُشكَّل كل مقطع بينها وحده. مع wrap_width تُلفّ المقاطع الطويلة
    إلى أسطر حقيقية قصيرة قبل التشكيل حتى لا يلفّها المحرك بترتيب مقلوب.
    """
    if not any("\u0600" <= c <= "\u06FF" for c in text):
        return text
    out: list[str] = []
    for part in _LINE_BREAK_RE.split(text):
        if _LINE_BREAK_RE.fullmatch(part or ""):
            out.append(part)
        elif part:
            lines = _wrap_logical(part, wrap_width) if wrap_width else [part]
            out.append("\n".join(_visual_line(line) for line in lines))
    return "".join(out)


def placeholders(text: str) -> list[str]:
    """كل المتغيرات والوسوم في النص (للفحص والمقارنة)."""
    return re.findall(r"\{[^{}]*\}|<[^<>]*>|%[-+0-9.]*[sdifxX%]|\[[^\[\]]*\]", text)
