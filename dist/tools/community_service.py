#!/usr/bin/env python3
"""مساهمات وطلبات عرّبها — نموذج/خدمة محلية فقط، لا خادم عام بعد.

استقبال تعريب جاهز من مترجم: يلزم إثبات أن العمل عمله أو إذن/رخصة
تسمح بالتوزيع، واسم نسبة، وحالة اختبار صادقة. يُرفض قطعًا:
بلا إذن/رخصة، بلا نسبة، ملف لعبة أو تنفيذي، مسارات خطيرة،
أرشيف متداخل، حجم مفرط. المقبول يدخل حجر مراجعة (pending-review)
ولا يُنشر تلقائيًا أبدًا، ولا يُشغَّل أي ملف مستلم.

طلبات لاعبين مرتبة بالأصوات بلا حساب إجباري: رمز مصوّت عشوائي
يولّده العميل ويُخزَّن مهشّمًا فقط، وصوت واحد لكل رمز لكل لعبة.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

MAX_PACKAGE_BYTES = 50 * 1024 * 1024
MAX_ENTRIES = 5000
FORBIDDEN_EXTS = {
    ".exe", ".dll", ".bat", ".cmd", ".ps1", ".sh", ".com", ".scr", ".msi",
    ".pak", ".assets", ".unity3d", ".bundle", ".uasset", ".umap", ".bik",
    ".wem", ".bnk", ".resS", ".resource", ".dcx", ".bin", ".dat",
    ".zip", ".rar", ".7z", ".tar", ".gz",
}
ALLOWED_PACKAGE_EXTS = {".zip", ".json", ".csv", ".txt", ".md", ".po",
                        ".properties", ".xml", ".mo", ".tr", ".ttf", ".otf"}
RIGHTS_BASES = {"own_work", "permission", "open_license"}
TEST_STATES = {"untested", "partially-tested", "tested-in-game"}


class CommunityError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load(path: Path, key: str) -> dict:
    if not path.exists():
        return {key: []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        raise CommunityError(f"ملف بيانات تالف البنية: {path}")
    return data


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def _hash_id(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


# ---------- طلبات وتصويت بلا حساب ----------

def add_request(data_dir: Path, game: str, voter_token: str,
                engine: str | None = None) -> dict:
    if not game or not game.strip():
        raise CommunityError("اسم اللعبة فارغ")
    if not voter_token or len(str(voter_token).strip()) < 8:
        raise CommunityError("رمز المصوّت قصير — ولّد رمزًا عشوائيًا محليًا")
    path = Path(data_dir) / "requests.json"
    data = _load(path, "requests")
    key = re.sub(r"\s+", " ", game.strip().lower())
    vh = _hash_id(voter_token)
    for req in data["requests"]:
        if req["key"] == key:
            if vh in req["voters"]:
                raise CommunityError("صوتك مسجل أصلًا لهذه اللعبة")
            req["voters"].append(vh)
            req["votes"] = len(req["voters"])
            if engine and not req.get("engine"):
                req["engine"] = engine
            req["updatedAt"] = _now()
            _save(path, data)
            return req
    req = {"key": key, "game": game.strip(), "engine": engine, "votes": 1,
           "voters": [vh], "createdAt": _now(), "updatedAt": _now()}
    data["requests"].append(req)
    _save(path, data)
    return req


def list_requests(data_dir: Path, limit: int | None = None) -> list[dict]:
    data = _load(Path(data_dir) / "requests.json", "requests")
    ranked = sorted(data["requests"],
                    key=lambda r: (-r["votes"], r["createdAt"]))
    return ranked[:limit] if limit else ranked


# ---------- استقبال تعريب جاهز ----------

def validate_submission_meta(meta: dict) -> None:
    required = ("game", "version", "attribution", "rightsBasis",
                "rightsEvidence", "testStatus", "testNote")
    for field in required:
        if not str(meta.get(field) or "").strip():
            raise CommunityError(f"حقل إلزامي ناقص: {field}")
    if meta["rightsBasis"] not in RIGHTS_BASES:
        raise CommunityError(
            "أساس الحقوق يجب أن يكون: عمله هو / إذن صريح / رخصة مفتوحة")
    if len(str(meta["rightsEvidence"]).strip()) < 10:
        raise CommunityError(
            "إثبات الحقوق قصير جدًا — اذكر الرخصة أو نص الإذن أو رابطه")
    if meta["testStatus"] not in TEST_STATES:
        raise CommunityError(f"حالة اختبار غير معروفة: {meta['testStatus']}")


def validate_package(path: Path) -> dict:
    """يفحص الحزمة دون تشغيل أو فك أي شيء على القرص."""
    path = Path(path)
    if not path.is_file():
        raise CommunityError(f"ملف مفقود: {path}")
    size = path.stat().st_size
    if size == 0 or size > MAX_PACKAGE_BYTES:
        raise CommunityError(f"حجم الحزمة {size} خارج الحد المسموح")
    ext = path.suffix.lower()
    if (ext in FORBIDDEN_EXTS and ext != ".zip") \
            or ext not in ALLOWED_PACKAGE_EXTS:
        raise CommunityError(f"امتداد مرفوض: {ext}")
    entries = 1
    if ext == ".zip":
        try:
            with zipfile.ZipFile(path) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
        except zipfile.BadZipFile:
            raise CommunityError("ملف ZIP تالف")
        if not infos or len(infos) > MAX_ENTRIES:
            raise CommunityError(f"عدد ملفات الحزمة {len(infos)} غير مقبول")
        total = 0
        for info in infos:
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in Path(name).parts:
                raise CommunityError(f"مسار خطير داخل الحزمة: {info.filename}")
            inner = Path(name).suffix.lower()
            if inner in FORBIDDEN_EXTS:
                raise CommunityError(
                    f"ملف لعبة/تنفيذي/أرشيف متداخل مرفوض: {info.filename}")
            if inner and inner not in ALLOWED_PACKAGE_EXTS:
                raise CommunityError(f"امتداد داخلي غير مسموح: {info.filename}")
            total += info.file_size
        if total > MAX_PACKAGE_BYTES * 4:
            raise CommunityError("الحجم المفكوك مفرط — احتمال قنبلة ضغط")
        entries = len(infos)
    return {"sizeBytes": size, "entries": entries,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def submit_localization(data_dir: Path, meta: dict,
                        package_path: Path) -> dict:
    validate_submission_meta(meta)
    info = validate_package(Path(package_path))
    data_dir = Path(data_dir)
    path = data_dir / "submissions.json"
    data = _load(path, "submissions")
    if any(s["sha256"] == info["sha256"] for s in data["submissions"]):
        raise CommunityError("هذه الحزمة مستلمة أصلًا بنفس البصمة")
    sub_id = f"loc-{len(data['submissions']) + 1:04d}"
    dest_dir = data_dir / "quarantine" / sub_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / Path(package_path).name
    shutil.copyfile(package_path, dest)
    record = {
        "id": sub_id, "game": meta["game"].strip(),
        "gameVersion": meta.get("gameVersion"),
        "version": meta["version"].strip(),
        "attribution": meta["attribution"].strip(),
        "rightsBasis": meta["rightsBasis"],
        "rightsEvidence": meta["rightsEvidence"].strip(),
        "license": meta.get("license"),
        "testStatus": meta["testStatus"],
        "testNote": meta["testNote"].strip(),
        "styles": meta.get("styles") or ["formal"],
        "file": f"quarantine/{sub_id}/{dest.name}",
        "sizeBytes": info["sizeBytes"], "entries": info["entries"],
        "sha256": info["sha256"], "status": "pending-review",
        "submittedAt": _now(), "reviewNote": None,
    }
    data["submissions"].append(record)
    _save(path, data)
    return record


def review_queue(data_dir: Path, status: str = "pending-review") -> list[dict]:
    data = _load(Path(data_dir) / "submissions.json", "submissions")
    return [s for s in data["submissions"] if s["status"] == status]


def set_review_status(data_dir: Path, sub_id: str, decision: str,
                      note: str | None = None) -> dict:
    """اعتماد المراجعة لا ينشر وحده؛ النشر خطوة منفصلة بعد الاختبار."""
    if decision not in ("approve", "reject"):
        raise CommunityError("القرار approve أو reject")
    if decision == "reject" and not (note or "").strip():
        raise CommunityError("الرفض يحتاج سببًا مكتوبًا يصل المترجم")
    path = Path(data_dir) / "submissions.json"
    data = _load(path, "submissions")
    for s in data["submissions"]:
        if s["id"] == sub_id:
            s["status"] = ("approved-pending-publish"
                           if decision == "approve" else "rejected")
            s["reviewNote"] = note
            s["reviewedAt"] = _now()
            _save(path, data)
            return s
    raise CommunityError(f"مساهمة غير موجودة: {sub_id}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="مساهمات وطلبات عرّبها (محلي)")
    ap.add_argument("--data-dir", default="community-data")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("request")
    p.add_argument("--game", required=True); p.add_argument("--voter", required=True)
    p.add_argument("--engine")
    p = sub.add_parser("list-requests"); p.add_argument("--limit", type=int)
    p = sub.add_parser("submit")
    p.add_argument("--meta", required=True, help="ملف JSON ببيانات المساهمة")
    p.add_argument("--package", required=True)
    sub.add_parser("review-queue")
    p = sub.add_parser("review")
    p.add_argument("--id", required=True)
    p.add_argument("--decision", choices=["approve", "reject"], required=True)
    p.add_argument("--note")
    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir)
    try:
        if args.cmd == "request":
            r = add_request(data_dir, args.game, args.voter, args.engine)
            print(f"طلب «{r['game']}»: {r['votes']} صوت")
        elif args.cmd == "list-requests":
            for i, r in enumerate(list_requests(data_dir, args.limit), 1):
                print(f"{i}. {r['game']} — {r['votes']} صوت")
        elif args.cmd == "submit":
            meta = json.loads(Path(args.meta).read_text("utf-8"))
            r = submit_localization(data_dir, meta, Path(args.package))
            print(f"استُلمت {r['id']} بحجر المراجعة: {r['game']}")
        elif args.cmd == "review-queue":
            for s in review_queue(data_dir):
                print(f"{s['id']}: {s['game']} — {s['attribution']}، "
                      f"{s['rightsBasis']}، {s['testStatus']}")
        elif args.cmd == "review":
            r = set_review_status(data_dir, args.id, args.decision, args.note)
            print(f"{r['id']}: صارت {r['status']}")
    except CommunityError as e:
        print(str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
