#!/usr/bin/env python3
"""خط ترجمة عرّبها المحلي — مسودة قاموس/قواعد فقط، لا API خارجي.

المراحل: قاموس مصطلحات ثابت ← مسودة محلية (عبارات ثم كلمات) مع حماية
المتغيرات {name} و%s والوسوم ← فحص جودة (متغيرات/وسوم/طول/عربية/بقايا)
← تشكيل RTL بالمشكّل الموجود (arabha_reshape) ← رقعة فرق JSON ببصمة
← دمج تحديث لعبة بالمفتاح (ثابت/متغير/جديد/محذوف).

قاعدة صارمة: المسودة لا تُنشر بلا مراجعة بشرية. build_patch يرفض
إنتاج رقعة قابلة للنشر ما لم يُمرَّر reviewed=True صراحة بعد المراجعة،
وكل مدخل فيه كلمات غير معروفة يبقى موسومًا needsReview.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from arabha_reshape import placeholders, reshape_rtl  # noqa: E402

_PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}|<[^<>]*>|%[-+0-9.]*[sdifxX%]|\[[^\[\]]*\]")
_TAG_RE = re.compile(r"</?([A-Za-z][\w-]*)[^>]*>")
_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_WORD_RE = re.compile(r"[A-Za-z']+")


class PipelineError(Exception):
    pass


def protect(text: str, glossary: dict[str, str]) -> tuple[str, list[str]]:
    """يستبدل المتغيرات/الوسوم ومصطلحات القاموس برموز مؤقتة."""
    saved: list[str] = []

    def stash(value: str) -> str:
        saved.append(value)
        return f"\uE000{len(saved) - 1}\uE001"

    text = _PLACEHOLDER_RE.sub(lambda m: stash(m.group()), text)
    for term in sorted(glossary, key=len, reverse=True):
        text = re.sub(re.escape(term), lambda m: stash(glossary[term]),
                      text, flags=re.IGNORECASE)
    return text, saved


def restore(text: str, saved: list[str]) -> str:
    return re.sub("\uE000(\\d+)\uE001",
                  lambda m: saved[int(m.group(1))]
                  if int(m.group(1)) < len(saved) else m.group(), text)


class DictionaryRulesProvider:
    """مسودة محلية: عبارات كاملة، ثم ترجمة كلمة-كلمة بقواعد بسيطة.

    ما لا يعرفه القاموس يبقى إنجليزيًا موسومًا في unknown — لا اختراع.
    """

    name = "dictionary-rules-local"

    def __init__(self, phrases: dict[str, str], words: dict[str, str]):
        self.phrases = {k.lower(): v for k, v in phrases.items()}
        self.words = {k.lower(): v for k, v in words.items()}

    def draft_one(self, text: str) -> tuple[str, list[str]]:
        hit = self.phrases.get(text.strip().lower())
        if hit is not None:
            return hit, []
        unknown: list[str] = []

        def sub(m: re.Match) -> str:
            word = m.group()
            ar = self.words.get(word.lower())
            if ar is None:
                unknown.append(word)
                return word
            return ar

        drafted = re.sub(r" {2,}", " ", _WORD_RE.sub(sub, text)).strip()
        return drafted, unknown


def draft_entries(source: dict[str, str], glossary: dict[str, str],
                  provider: DictionaryRulesProvider) -> dict[str, dict]:
    """مسودة لكل مفتاح: {translation, unknown, needsReview}."""
    out: dict[str, dict] = {}
    for key, text in source.items():
        protected, saved = protect(text, glossary)
        drafted, unknown = provider.draft_one(protected)
        translation = restore(drafted, saved)
        out[key] = {"source": text, "translation": translation,
                    "unknown": unknown,
                    "needsReview": bool(unknown) or translation == text}
    return out


def qa_entry(key: str, source: str, translation: str,
             max_ratio: float = 2.5, min_ratio: float = 0.25) -> list[dict]:
    issues = []
    if not translation.strip():
        return [{"key": key, "kind": "missing"}]
    if Counter(placeholders(source)) != Counter(placeholders(translation)):
        issues.append({"key": key, "kind": "placeholder_mismatch",
                       "source": placeholders(source),
                       "translation": placeholders(translation)})
    src_tags = Counter(_TAG_RE.findall(source))
    tr_tags = Counter(_TAG_RE.findall(translation))
    if src_tags != tr_tags:
        issues.append({"key": key, "kind": "tag_mismatch",
                       "source": dict(src_tags), "translation": dict(tr_tags)})
    if _WORD_RE.search(source) and not _ARABIC_RE.search(translation):
        issues.append({"key": key, "kind": "no_arabic"})
    if translation.strip() == source.strip() and _WORD_RE.search(source):
        issues.append({"key": key, "kind": "untranslated"})
    if len(source) >= 20:
        ratio = len(translation) / len(source)
        if ratio > max_ratio:
            issues.append({"key": key, "kind": "too_long",
                           "ratio": round(ratio, 2)})
        elif ratio < min_ratio:
            issues.append({"key": key, "kind": "too_short",
                           "ratio": round(ratio, 2)})
    return issues


def qa_all(drafts: dict[str, dict]) -> dict:
    issues: list[dict] = []
    for key, d in drafts.items():
        issues.extend(qa_entry(key, d["source"], d["translation"]))
    return {"total": len(drafts),
            "ok": len(drafts) - len({i["key"] for i in issues}),
            "issues": issues,
            "counts": dict(Counter(i["kind"] for i in issues))}


def build_patch(drafts: dict[str, dict], game: str, version: str,
                reviewed: bool = False, shape: bool = True) -> dict:
    """رقعة فرق JSON (مفتاح ← نص عربي مشكّل) ببصمة.

    بلا reviewed=True تخرج الرقعة موسومة draft ولا تُعد قابلة للنشر،
    وأي مشكلة جودة توقف البناء كليًا.
    """
    report = qa_all(drafts)
    if report["issues"]:
        raise PipelineError(
            f"فحص الجودة فشل ({report['counts']}) — لا رقعة قبل الإصلاح")
    entries = {k: (reshape_rtl(d["translation"]) if shape else d["translation"])
               for k, d in sorted(drafts.items())}
    body = json.dumps(entries, ensure_ascii=False, sort_keys=True).encode()
    return {
        "game": game, "version": version,
        "status": "reviewed" if reviewed else "draft-not-for-publishing",
        "publishable": bool(reviewed),
        "entries": entries, "entriesCount": len(entries),
        "sha256": hashlib.sha256(body).hexdigest(),
        "note": "المسودة لا تُنشر بلا مراجعة بشرية واختبار داخل اللعبة.",
    }


def merge_update(old_source: dict[str, str], new_source: dict[str, str],
                 old_translation: dict[str, str]) -> dict:
    """دمج تحديث لعبة بالمفتاح.

    ثابت المصدر: الترجمة القديمة تُحمل. تغيّر المصدر: الترجمة القديمة
    تبقى مسودة موسومة لإعادة الترجمة. جديد: فارغ. محذوف: يُسرد ويُسقط.
    """
    merged: dict[str, dict] = {}
    stats = {"carried": 0, "changed": 0, "new": 0, "removed": 0}
    for key, text in new_source.items():
        if key not in old_source:
            merged[key] = {"source": text, "translation": "",
                           "state": "new"}
            stats["new"] += 1
        elif old_source[key] == text:
            merged[key] = {"source": text,
                           "translation": old_translation.get(key, ""),
                           "state": "carried"}
            stats["carried"] += 1
        else:
            merged[key] = {"source": text,
                           "translation": old_translation.get(key, ""),
                           "state": "changed-needs-retranslation",
                           "oldSource": old_source[key]}
            stats["changed"] += 1
    removed = sorted(set(old_source) - set(new_source))
    stats["removed"] = len(removed)
    return {"entries": merged, "removedKeys": removed, "stats": stats}


def run_demo(example_dir: Path) -> dict:
    """يشغّل الخط كاملًا على مثال وهمي آمن ويكتب النواتج بجانبه."""
    example_dir = Path(example_dir)
    source = json.loads((example_dir / "source.json").read_text("utf-8"))
    glossary = json.loads((example_dir / "glossary.json").read_text("utf-8"))
    dictionary = json.loads((example_dir / "dictionary.json").read_text("utf-8"))
    provider = DictionaryRulesProvider(dictionary.get("phrases", {}),
                                       dictionary.get("words", {}))
    drafts = draft_entries(source, glossary, provider)
    report = qa_all(drafts)
    patch = build_patch(drafts, game="dummy-game", version="0.1-draft",
                        reviewed=False)
    update = json.loads((example_dir / "source-update.json").read_text("utf-8"))
    merged = merge_update(source, update,
                          {k: d["translation"] for k, d in drafts.items()})
    out_dir = example_dir / "output"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "draft.json").write_text(
        json.dumps(drafts, ensure_ascii=False, indent=2) + "\n", "utf-8")
    (out_dir / "qa.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")
    (out_dir / "patch-draft.json").write_text(
        json.dumps(patch, ensure_ascii=False, indent=2) + "\n", "utf-8")
    (out_dir / "merge-update.json").write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return {"entries": len(source), "qa": report["counts"],
            "qaOk": report["ok"], "patchSha256": patch["sha256"],
            "publishable": patch["publishable"],
            "mergeStats": merged["stats"],
            "needsReview": sum(1 for d in drafts.values() if d["needsReview"])}


if __name__ == "__main__":
    demo = Path(__file__).resolve().parent.parent / "examples" / "dummy-game"
    print(json.dumps(run_demo(demo), ensure_ascii=False, indent=2))
