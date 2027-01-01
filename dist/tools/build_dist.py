#!/usr/bin/env python3
"""باني حزمة توزيع عرّبها العامة — محلي فقط، لا نشر ولا رفع.

يقرأ الكتالوج الداخلي ~/workspace/arabha-catalog/catalog.json ويبني
~/workspace/arabha-dist/ بكتالوج عام ورقع/حزم جاهزة فقط بحقوق موثقة.

قواعد الاستبعاد الصارمة:
- ألعاب عالية خطر الحظر لا تظهر أصلًا (قائمة الحظر أدناه لا تُكتب في الناتج).
- لا تعريب بلا إذن/رخصة موثقة، ولا ملفات ألعاب، ولا نصوص أصلية مستخرجة:
  الحزم التي تحتوي source.json (نصوص أصلية) تُعاد حزمتها بدونه.
- حزمة تحتوي ملفات بيانات معدّلة من اللعبة نفسها تُحجب عن التوزيع
  حتى مراجعة حقوق وبناء رقعة فرق (تظهر بحالة صادقة بلا تنزيل).
- قيد الترجمة تظهر بحالتها ونسبتها بلا أي ملف تنزيل.
- الأغلفة لا تدخل: مختلطة الحقوق (لوحات هوية وأغلفة رسمية).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path

SRC = Path.home() / "workspace" / "arabha-catalog"
DIST = Path.home() / "workspace" / "arabha-dist"
VERSION = "2027-01-01.1"
GENERATED = "2027-01-01"

# لا تُكتب هذه المعرفات ولا أسماؤها في أي ناتج عام.
# ألعاب محظورة العرض لخطر الحظر — تُفحص بالبصمة حتى لا تظهر أسماؤها أصلًا
BANNED_ID_HASHES = ['4f6c0efa1a0f9935d690952daeb37c167e7732678bd34eca7503833ca53893ea', 'ccd78065ada2d9f79c418c879176266836ecc823e00487216b4bcee255a74ecc']
BANNED_NAME_HASHES = ['4f6c0efa1a0f9935d690952daeb37c167e7732678bd34eca7503833ca53893ea', 'ec42119d7c26df40aeb7820829beaeda4b73b8fab16388d680484bc43e4ae1d7']
# حزم محجوبة عن التوزيع العام مع السبب الصادق.
WITHHELD = {
    "the-duskbloods": (
        "محجوبة عن التوزيع العام: الحزمة الحالية تحتوي ملفات بيانات معدّلة "
        "من اللعبة نفسها (.dcx) وشرط صاحب إطار التعريب غير تجاري؛ "
        "لا تُنشر حتى مراجعة حقوق وبناء رقعة فرق لا تحمل ملفات لعبة."
    ),
}
# حزم تُعاد حزمتها بعد حذف ملفات النصوص الأصلية منها.
SANITIZE_DROP = {"source.json"}
GENERIC_NEEDS = ("نصوص مستخرج من لاعب يملك نسخة رسمية، أو إذن كتابي "
                 "من صاحب ترجمة قائمة")
INTERNAL_FIELDS = {"cover", "coverSource", "nextStep", "permissionStep",
                   "package", "formal", "saudi", "mixed", "libraryStatus"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_source(rel: str, expected_sha: str, expected_size: int) -> Path:
    path = SRC / rel
    if not path.is_file():
        raise SystemExit(f"ملف مصدر مفقود: {rel}")
    if path.stat().st_size != expected_size:
        raise SystemExit(f"حجم مختلف عن الكتالوج الداخلي: {rel}")
    if sha256_file(path) != expected_sha:
        raise SystemExit(f"بصمة مختلفة عن الكتالوج الداخلي: {rel}")
    return path


def rebuild_without_original_texts(src_zip: Path, dest_zip: Path) -> dict:
    """يعيد حزم ZIP حاذفًا ملفات النصوص الأصلية، بترتيب وتاريخ ثابتين."""
    dropped, kept = [], []
    with zipfile.ZipFile(src_zip) as zin:
        for info in zin.infolist():
            name = info.filename
            if Path(name).name in SANITIZE_DROP:
                dropped.append(name)
            else:
                kept.append((name, zin.read(name)))
    if not dropped:
        raise SystemExit(f"لا ملف نصوص أصلية في {src_zip.name} — راجع القاعدة")
    note = (
        "ملاحظة توزيع عرّبها (2027-01-01): أُعيدت حزمة هذا التعريب لحذف "
        "ملف النصوص الأصلية (source.json) — لا نوزّع نصوص اللعبة الأصلية. "
        "نصوص الترجمة العربية والنسبة والرخصة كما هي دون تغيير.\n"
    )
    kept.append(("DISTRIBUTION-NOTE.txt", note.encode("utf-8")))
    with zipfile.ZipFile(dest_zip, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in sorted(kept):
            info = zipfile.ZipInfo(name, date_time=(2027, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zout.writestr(info, data)
    return {"dropped": dropped, "keptEntries": len(kept)}


def main() -> int:
    catalog = json.loads((SRC / "catalog.json").read_text(encoding="utf-8"))
    games_in = catalog["games"]
    for gid, g in games_in.items():
        if hashlib.sha256(gid.encode()).hexdigest() in BANNED_ID_HASHES or \
                hashlib.sha256(str(g.get("title", "")).lower().encode()).hexdigest() \
                in BANNED_NAME_HASHES:
            raise SystemExit("لعبة محظورة العرض داخل الكتالوج الداخلي")

    (DIST / "patches").mkdir(parents=True, exist_ok=True)
    (DIST / "packages").mkdir(parents=True, exist_ok=True)

    games: dict[str, dict] = {}
    counts = {"total": 0, "downloadable": 0, "withheld": 0, "inTranslation": 0}
    manifest_files: list[Path] = []

    for gid, g in games_in.items():
        out = {k: v for k, v in g.items() if k not in INTERNAL_FIELDS}
        out["price"] = "free"
        status = g.get("status")
        if status == "in-translation":
            out["distribution"] = {"kind": "none", "files": []}
            out["needsFromPlayer"] = GENERIC_NEEDS
            out.pop("sourceUrl", None)
            counts["inTranslation"] += 1
        elif gid in WITHHELD:
            out["status"] = "withheld-rights-review"
            out["distribution"] = {"kind": "withheld", "files": [],
                                   "reason": WITHHELD[gid]}
            counts["withheld"] += 1
        elif status == "installable-in-app":  # رقع فرق zstd لكل نوع
            files = []
            for style in ("formal", "saudi", "mixed"):
                entry = g[style]
                src = verify_source(entry["file"], entry["patchSha256"],
                                    entry["sizeBytes"])
                dest = DIST / entry["file"]
                shutil.copyfile(src, dest)
                manifest_files.append(dest)
                files.append({
                    "style": style, "url": entry["file"],
                    "sizeBytes": dest.stat().st_size,
                    "sha256": sha256_file(dest),
                    "outputSha256": entry["outputSha256"],
                })
            out["distribution"] = {
                "kind": "zstd-diff-patch", "files": files,
                "originalFileSha256": g["originalFileSha256"],
                "note": "رقعة فرق تُطبق على ملف نسخة اللاعب الرسمية بعد "
                        "التحقق من بصمته؛ لا نوزّع ملف اللعبة.",
            }
            counts["downloadable"] += 1
        elif status == "package-only":
            entry = g["package"]
            src = verify_source(entry["file"], entry["sha256"],
                                entry["sizeBytes"])
            dest = DIST / entry["file"]
            dist = {"kind": "package"}
            with zipfile.ZipFile(src) as z:
                names = [Path(n).name for n in z.namelist()]
                # source.json الصغير ببيانات مصدر/رخصة فقط يُبقى (نسبة)؛
                # المحذوف هو ملف النصوص الأصلية الفعلي.
                has_original_texts = False
                for n in z.namelist():
                    if Path(n).name in SANITIZE_DROP:
                        raw = z.read(n)
                        try:
                            parsed = json.loads(raw)
                        except (ValueError, UnicodeDecodeError):
                            parsed = None
                        meta_keys = {"source", "commit", "license",
                                     "attribution", "note", "url"}
                        if not (isinstance(parsed, dict)
                                and set(parsed) <= meta_keys
                                and len(raw) < 4096):
                            has_original_texts = True
            if has_original_texts:
                info = rebuild_without_original_texts(src, dest)
                dist["sanitized"] = {
                    "removedOriginalTexts": info["dropped"],
                    "fromPackageSha256": entry["sha256"],
                    "note": "أُعيدت الحزمة دون ملف النصوص الأصلية؛ "
                            "الترجمة والنسبة والرخصة دون تغيير.",
                }
            else:
                shutil.copyfile(src, dest)
            manifest_files.append(dest)
            dist["files"] = [{
                "url": entry["file"], "sizeBytes": dest.stat().st_size,
                "sha256": sha256_file(dest),
            }]
            if gid == "rimworld":
                out.setdefault("warnings", []).append(
                    "الحزمة مود MIT من صاحبها وتحتوي ملف DLL من المصدر؛ "
                    "عميل عرّبها لا يشغّله أبدًا والتثبيت يدوي من اللاعب.")
            out["distribution"] = dist
            counts["downloadable"] += 1
        else:
            raise SystemExit(f"حالة غير معروفة للعبة {gid}: {status}")
        games[gid] = out
        counts["total"] += 1

    public = {
        "schemaVersion": 2,
        "version": VERSION,
        "generatedAt": GENERATED,
        "name": "عرّبها — كتالوج التعريبات العام",
        "policy": {
            "price": "free",
            "statement": ("كل التعريبات مجانية للجميع نهائيًا — لا بيع ولا "
                          "إعلانات ولا عضوية ولا انتظار مصطنع ولا مفتاح API "
                          "ولا حساب إجباري للتنزيل أو التثبيت."),
            "rights": ("لا نوزّع ملفات ألعاب ولا نصوصًا أصلية مستخرجة؛ "
                       "الرقع والحزم تُطبق على نسخة اللاعب الرسمية. "
                       "تعريب غيرنا لا يُوزّع إلا برخصة أو إذن موثق مع "
                       "النسبة لصاحبه. التعريبات غير رسمية وغير مرتبطة "
                       "بمطوّري الألعاب."),
            "banRisk": "ألعاب عالية خطر الحظر لا تظهر في هذا الكتالوج أصلًا.",
            "testHonesty": ("حالة اختبار كل تعريب مكتوبة كما هي؛ "
                            "«غير مختبر داخل اللعبة» تعني ذلك حرفيًا."),
        },
        "counts": counts,
        "games": games,
    }
    text = json.dumps(public, ensure_ascii=False, indent=2) + "\n"
    for gid, g in games.items():
        if hashlib.sha256(gid.encode()).hexdigest() in BANNED_ID_HASHES or \
                hashlib.sha256(str(g.get("title", "")).lower().encode()).hexdigest() \
                in BANNED_NAME_HASHES:
            raise SystemExit("تسربت لعبة محظورة العرض إلى الكتالوج العام")
    (DIST / "catalog.json").write_text(text, encoding="utf-8")
    manifest_files.append(DIST / "catalog.json")

    sums = "\n".join(
        f"{sha256_file(p)}  {p.relative_to(DIST).as_posix()}"
        for p in sorted(manifest_files)) + "\n"
    (DIST / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=False))
    for p in sorted(manifest_files):
        print(p.relative_to(DIST).as_posix(), p.stat().st_size,
              sha256_file(p))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
