#!/usr/bin/env python3
"""عميل مكتبة عرّبها — تنزيل عند الطلب وتثبيت/إزالة بنسخة احتياطية.

مبني على tools/library_client.py في الكتالوج الداخلي ومكمّل له:
- كاش محلي: ملف موجود ببصمة صحيحة لا يُنزَّل ثانية.
- استئناف Range عبر .part، وتحقق حجم وبصمة SHA256 قبل التسليم؛
  عند الاختلاف يُحذف الجزئي ولا يبقى ملف فاسد.
- تثبيت رقعة فرق zstd على ملف اللاعب بعد التحقق من بصمة الأصل،
  بنسخة احتياطية وبيانات جانبية، وتبديل نوع وإزالة تستعيد الأصل.
- تثبيت حزمة طبقة (overlay ZIP) بفحص مسارات ورفض تنفيذيات افتراضيًا،
  ونسخ احتياطي لكل ملف مستبدل، وإزالة تعيد كل شيء.
لا حساب ولا مفتاح API ولا دفع — مجاني كامل. لا يُشغَّل أي ملف منزّل.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

CHUNK = 64 * 1024
EXEC_EXTS = {".exe", ".dll", ".bat", ".cmd", ".ps1", ".sh", ".com",
             ".scr", ".msi", ".so", ".dylib"}


class LibraryError(Exception):
    pass


class IntegrityError(LibraryError):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_url(s: str) -> bool:
    return s.startswith(("http://", "https://"))


def load_catalog(source: str) -> tuple[dict, str]:
    if _is_url(source):
        try:
            with urllib.request.urlopen(source) as resp:
                catalog = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, json.JSONDecodeError) as e:
            raise LibraryError(f"تعذرت قراءة الكتالوج: {e}")
        return catalog, source.rsplit("/", 1)[0] + "/"
    path = Path(source).expanduser()
    if not path.is_file():
        raise LibraryError(f"ملف كتالوج غير موجود: {path}")
    return json.loads(path.read_text(encoding="utf-8")), str(path.resolve().parent)


def resolve(base: str, rel: str) -> str:
    return urllib.parse.urljoin(base, rel) if _is_url(base) else str(Path(base) / rel)


def _verify(path: Path, want_sha: str | None, want_size: int | None) -> None:
    if want_size is not None and path.stat().st_size != want_size:
        raise IntegrityError(f"الحجم مختلف: {path.stat().st_size} != {want_size}")
    if want_sha and sha256(path) != want_sha:
        raise IntegrityError("بصمة SHA256 مختلفة عن الكتالوج")


def download_file(src: str, dest: Path, want_sha: str | None = None,
                  want_size: int | None = None, progress=None) -> dict:
    """ينزّل مع استئناف وكاش. يرجع {path,sizeBytes,sha256,fromCache,resumedFrom}."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        try:
            _verify(dest, want_sha, want_size)
            return {"path": str(dest), "sizeBytes": dest.stat().st_size,
                    "sha256": sha256(dest), "fromCache": True, "resumedFrom": 0}
        except IntegrityError:
            dest.unlink()  # كاش فاسد لا يُستعمل
    part = dest.with_name(dest.name + ".part")
    offset = part.stat().st_size if part.exists() else 0
    if want_size is not None and offset > want_size:
        part.unlink()
        offset = 0
    resumed_from = offset
    try:
        if _is_url(src):
            req = urllib.request.Request(src)
            if offset:
                req.add_header("Range", f"bytes={offset}-")
            with urllib.request.urlopen(req) as resp:
                if offset and resp.status != 206:
                    offset = resumed_from = 0
                done = offset
                with part.open("ab" if offset else "wb") as f:
                    while True:
                        chunk = resp.read(CHUNK)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, want_size)
        else:
            src_path = Path(src)
            if not src_path.is_file():
                raise LibraryError(f"ملف مصدر مفقود: {src_path}")
            with src_path.open("rb") as fin, \
                    part.open("ab" if offset else "wb") as fout:
                fin.seek(offset)
                shutil.copyfileobj(fin, fout, CHUNK)
            if progress:
                progress(part.stat().st_size, want_size)
        _verify(part, want_sha, want_size)
    except IntegrityError:
        part.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, OSError) as e:
        raise LibraryError(f"فشل التنزيل (الجزئي محفوظ للاستئناف): {e}")
    os.replace(part, dest)
    return {"path": str(dest), "sizeBytes": dest.stat().st_size,
            "sha256": sha256(dest), "fromCache": False,
            "resumedFrom": resumed_from}


def fetch_game(catalog: dict, base: str, game_id: str, cache_dir: Path,
               style: str | None = None, progress=None) -> dict:
    game = catalog.get("games", {}).get(game_id)
    if game is None:
        raise LibraryError(f"لعبة غير موجودة في الكتالوج: {game_id}")
    dist = game.get("distribution") or {}
    files = dist.get("files") or []
    if not files:
        raise LibraryError(
            f"{game_id}: لا تنزيل متاح (الحالة {game.get('status')})")
    if style:
        files = [f for f in files if f.get("style") == style]
        if not files:
            raise LibraryError(f"{game_id}: نوع غير متاح: {style}")
    entry = files[0]
    dest = Path(cache_dir) / game_id / Path(entry["url"]).name
    result = download_file(resolve(base, entry["url"]), dest,
                           entry.get("sha256"), entry.get("sizeBytes"),
                           progress=progress)
    result.update({"game": game_id, "style": entry.get("style"),
                   "kind": dist.get("kind"),
                   "outputSha256": entry.get("outputSha256"),
                   "originalFileSha256": dist.get("originalFileSha256")})
    return result


# ---------- رقعة فرق zstd: تثبيت/تبديل/إزالة ----------

def _sidecar(target: Path) -> Path:
    return target.with_name(target.name + ".arabha.json")


def _backup(target: Path) -> Path:
    return target.with_name(target.name + ".arabha-backup")


def patch_status(target: Path) -> dict | None:
    side = _sidecar(Path(target))
    return json.loads(side.read_text(encoding="utf-8")) if side.exists() else None


def install_patch(target: Path, patch: Path, style: str,
                  original_sha256: str, output_sha256: str | None = None,
                  zstd_bin: str = "zstd") -> dict:
    """يثبّت/يبدّل رقعة فرق. يرفض إن لم تطابق بصمة الأصل؛ لا يلمس الملف عند الفشل."""
    target, patch = Path(target), Path(patch)
    if not target.is_file() or not patch.is_file():
        raise LibraryError("الملف الهدف أو الرقعة غير موجود")
    if shutil.which(zstd_bin) is None:
        raise LibraryError("أداة zstd غير موجودة على هذا الجهاز")
    meta = patch_status(target)
    backup = _backup(target)
    if meta is None:
        if sha256(target) != original_sha256:
            raise IntegrityError(
                "بصمة ملف اللعبة لا تطابق الإصدار المدعوم — توقفنا دون لمسه")
        shutil.copyfile(target, backup)
        meta = {"originalSha256": original_sha256, "backup": backup.name}
    else:
        if not backup.is_file() or sha256(backup) != meta["originalSha256"]:
            raise IntegrityError("النسخة الاحتياطية مفقودة أو تالفة — توقفنا")
    tmp = target.with_name(target.name + ".arabha-tmp")
    proc = subprocess.run(
        [zstd_bin, "-dq", "-f", f"--patch-from={backup}", str(patch),
         "-o", str(tmp)], capture_output=True, text=True)
    if proc.returncode != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise LibraryError(f"فشل تطبيق الرقعة: {proc.stderr.strip()[:200]}")
    if output_sha256 and sha256(tmp) != output_sha256:
        tmp.unlink(missing_ok=True)
        raise IntegrityError("بصمة الناتج بعد الرقعة مختلفة — لم يُستبدل الملف")
    os.replace(tmp, target)
    meta.update({"style": style, "installedSha256": sha256(target),
                 "patchSha256": sha256(patch)})
    _sidecar(target).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return meta


def uninstall_patch(target: Path) -> dict:
    target = Path(target)
    meta = patch_status(target)
    if meta is None:
        raise LibraryError("لا تعريب مثبّت على هذا الملف")
    backup = target.with_name(meta["backup"])
    if not backup.is_file() or sha256(backup) != meta["originalSha256"]:
        raise IntegrityError("النسخة الاحتياطية مفقودة أو تالفة — لا نكتب فوق الملف")
    shutil.copyfile(backup, target)
    _sidecar(target).unlink()
    backup.unlink()
    return {"restoredSha256": sha256(target)}


# ---------- حزمة طبقة overlay: تثبيت/إزالة ----------

def install_overlay(game_dir: Path, package_zip: Path,
                    allow_executables: bool = False) -> dict:
    """يفك حزمة طبقة فوق مجلد اللعبة بنسخ احتياطي؛ لا يشغّل شيئًا أبدًا."""
    game_dir, package_zip = Path(game_dir), Path(package_zip)
    if not game_dir.is_dir() or not package_zip.is_file():
        raise LibraryError("مجلد اللعبة أو الحزمة غير موجود")
    state_dir = game_dir / ".arabha"
    manifest_path = state_dir / "overlay-manifest.json"
    if manifest_path.exists():
        raise LibraryError("حزمة طبقة مثبّتة أصلًا — أزلها أولًا")
    with zipfile.ZipFile(package_zip) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        for info in infos:  # فحص كامل قبل كتابة أي بايت
            name = info.filename.replace("\\", "/")
            parts = Path(name).parts
            if name.startswith("/") or ".." in parts:
                raise LibraryError(f"مسار خطير في الحزمة: {info.filename}")
            if not allow_executables and Path(name).suffix.lower() in EXEC_EXTS:
                raise LibraryError(
                    f"ملف تنفيذي في الحزمة مرفوض افتراضيًا: {info.filename}")
        records = []
        for info in infos:
            rel = info.filename.replace("\\", "/")
            dest = game_dir / rel
            existed = dest.is_file()
            if existed:
                bak = state_dir / "backup" / rel
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(dest, bak)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(info))
            records.append({"file": rel, "existed": existed,
                            "sha256": sha256(dest)})
    state_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"package": package_zip.name,
                "packageSha256": sha256(package_zip), "files": records}
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return manifest


def uninstall_overlay(game_dir: Path) -> dict:
    game_dir = Path(game_dir)
    state_dir = game_dir / ".arabha"
    manifest_path = state_dir / "overlay-manifest.json"
    if not manifest_path.exists():
        raise LibraryError("لا حزمة طبقة مثبّتة هنا")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    restored = removed = 0
    for rec in manifest["files"]:
        dest = game_dir / rec["file"]
        if rec["existed"]:
            bak = state_dir / "backup" / rec["file"]
            if not bak.is_file():
                raise IntegrityError(f"نسخة احتياطية مفقودة: {rec['file']}")
            shutil.copyfile(bak, dest)
            restored += 1
        elif dest.is_file():
            dest.unlink()
            removed += 1
    shutil.rmtree(state_dir)
    return {"restored": restored, "removed": removed}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="عميل مكتبة عرّبها")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list"); p.add_argument("--source", required=True)
    p = sub.add_parser("download")
    p.add_argument("--source", required=True); p.add_argument("--game", required=True)
    p.add_argument("--style", choices=["formal", "saudi", "mixed"])
    p.add_argument("--cache", default=".arabha-cache")
    p = sub.add_parser("install-patch")
    p.add_argument("--target", required=True); p.add_argument("--patch", required=True)
    p.add_argument("--style", required=True)
    p.add_argument("--original-sha256", required=True)
    p.add_argument("--output-sha256")
    p = sub.add_parser("uninstall-patch"); p.add_argument("--target", required=True)
    p = sub.add_parser("status"); p.add_argument("--target", required=True)
    p = sub.add_parser("install-overlay")
    p.add_argument("--game-dir", required=True); p.add_argument("--package", required=True)
    p.add_argument("--allow-executables", action="store_true",
                   help="اسمح بفك ملفات تنفيذية (لا تُشغَّل أبدًا)")
    p = sub.add_parser("uninstall-overlay"); p.add_argument("--game-dir", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "list":
            catalog, _ = load_catalog(args.source)
            for gid, g in catalog["games"].items():
                print(f"{gid}: {g['title']} — {g['status']}، "
                      f"{g['testStatus']['note']}")
        elif args.cmd == "download":
            catalog, base = load_catalog(args.source)
            r = fetch_game(catalog, base, args.game, Path(args.cache), args.style)
            print(json.dumps(r, ensure_ascii=False, indent=2))
        elif args.cmd == "install-patch":
            r = install_patch(Path(args.target), Path(args.patch), args.style,
                              args.original_sha256, args.output_sha256)
            print(json.dumps(r, ensure_ascii=False, indent=2))
        elif args.cmd == "uninstall-patch":
            print(json.dumps(uninstall_patch(Path(args.target)),
                             ensure_ascii=False))
        elif args.cmd == "status":
            print(json.dumps(patch_status(Path(args.target)),
                             ensure_ascii=False, indent=2))
        elif args.cmd == "install-overlay":
            r = install_overlay(Path(args.game_dir), Path(args.package),
                                args.allow_executables)
            print(f"ثُبّتت {len(r['files'])} ملفًا من {r['package']}")
        elif args.cmd == "uninstall-overlay":
            print(json.dumps(uninstall_overlay(Path(args.game_dir)),
                             ensure_ascii=False))
    except LibraryError as e:
        print(str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
