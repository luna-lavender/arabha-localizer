#!/usr/bin/env python3
"""اختبارات آلية لحزمة توزيع عرّبها — محلية، خادم HTTP على 127.0.0.1 فقط."""
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

DIST = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIST / "tools"))
import community_service as cs  # noqa: E402
import library_client as lc  # noqa: E402
import translation_pipeline as tp  # noqa: E402


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    requests = 0

    def log_message(self, *a):
        pass

    def do_GET(self):
        RangeHandler.requests += 1
        path = Path(self.translate_path(self.path))
        if not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            start = int(rng[6:].split("-")[0])
            body = data[start:]
            self.send_response(206)
            self.send_header("Content-Range",
                             f"bytes {start}-{len(data)-1}/{len(data)}")
        else:
            body = data
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads((DIST / "catalog.json").read_text("utf-8"))

    def test_counts_and_banned_absent(self):
        c = self.catalog
        self.assertEqual(c["counts"], {"total": 46, "downloadable": 7,
                                       "withheld": 1, "inTranslation": 38})
        banned = ['4f6c0efa1a0f9935d690952daeb37c167e7732678bd34eca7503833ca53893ea', '4f6c0efa1a0f9935d690952daeb37c167e7732678bd34eca7503833ca53893ea', 'ccd78065ada2d9f79c418c879176266836ecc823e00487216b4bcee255a74ecc', 'ec42119d7c26df40aeb7820829beaeda4b73b8fab16388d680484bc43e4ae1d7']
        for gid, g in c["games"].items():
            self.assertNotIn(hashlib.sha256(gid.encode()).hexdigest(), banned)
            self.assertNotIn(
                hashlib.sha256(g["title"].lower().encode()).hexdigest(),
                banned)

    def test_free_and_honest(self):
        for g in self.catalog["games"].values():
            self.assertEqual(g["price"], "free")
            self.assertTrue(g["attribution"])
            self.assertTrue(g["license"])
            self.assertTrue(g["testStatus"]["note"])
            if g["status"] == "in-translation":
                self.assertEqual(g["distribution"]["files"], [])

    def test_files_exist_with_hashes(self):
        n = 0
        for g in self.catalog["games"].values():
            for f in g["distribution"]["files"]:
                p = DIST / f["url"]
                self.assertTrue(p.is_file(), f["url"])
                self.assertEqual(p.stat().st_size, f["sizeBytes"])
                self.assertEqual(lc.sha256(p), f["sha256"])
                n += 1
        self.assertEqual(n, 9)  # 3 رقع Moonlighter + 6 حزم

    def test_no_original_texts_or_game_files_in_packages(self):
        for g in self.catalog["games"].values():
            for f in g["distribution"]["files"]:
                if not f["url"].endswith(".zip"):
                    continue
                with zipfile.ZipFile(DIST / f["url"]) as z:
                    for name in z.namelist():
                        if Path(name).name == "source.json":
                            raw = z.read(name)
                            parsed = json.loads(raw)
                            self.assertLess(len(raw), 4096, f["url"])
                            self.assertIn("license", parsed)
                        self.assertNotIn(Path(name).suffix.lower(),
                                         {".pak", ".assets", ".uasset",
                                          ".exe", ".dcx"})

    def test_withheld_has_no_download(self):
        g = self.catalog["games"]["the-duskbloods"]
        self.assertEqual(g["status"], "withheld-rights-review")
        self.assertEqual(g["distribution"]["files"], [])


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        handler = lambda *a, **k: RangeHandler(*a, directory=str(DIST), **k)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.tmp.cleanup()

    def test_download_real_patch_and_cache_and_resume(self):
        catalog, base = lc.load_catalog(self.base + "catalog.json")
        cache = Path(self.tmp.name) / "cache"
        r = lc.fetch_game(catalog, base, "moonlighter", cache, style="formal")
        self.assertFalse(r["fromCache"])
        self.assertEqual(r["sha256"],
                         "124b7479406995ecc548106d39fca8838148fb905bcc58a905917a5f68567ac3")
        before = RangeHandler.requests
        r2 = lc.fetch_game(catalog, base, "moonlighter", cache, style="formal")
        self.assertTrue(r2["fromCache"])
        self.assertEqual(RangeHandler.requests, before)  # كاش: لا شبكة
        # استئناف: جزئي من أول 1000 بايت
        dest = Path(self.tmp.name) / "resume" / "p.zst"
        dest.parent.mkdir(parents=True)
        full = (DIST / "patches/moonlighter-saudi.patch.zst").read_bytes()
        (dest.with_name(dest.name + ".part")).write_bytes(full[:1000])
        r3 = lc.download_file(self.base + "patches/moonlighter-saudi.patch.zst",
                              dest, sha(full), len(full))
        self.assertEqual(r3["resumedFrom"], 1000)
        self.assertEqual(Path(r3["path"]).read_bytes(), full)

    def test_hash_mismatch_rejected(self):
        dest = Path(self.tmp.name) / "bad.bin"
        with self.assertRaises(lc.IntegrityError):
            lc.download_file(self.base + "catalog.json", dest, "0" * 64, None)
        self.assertFalse(dest.exists())
        self.assertFalse(dest.with_name(dest.name + ".part").exists())

    def test_in_translation_not_downloadable(self):
        catalog, base = lc.load_catalog(self.base + "catalog.json")
        with self.assertRaises(lc.LibraryError):
            lc.fetch_game(catalog, base, "hades", Path(self.tmp.name) / "c2")

    def test_patch_install_switch_uninstall_dummy(self):
        d = Path(self.tmp.name) / "game"
        d.mkdir()
        original = b"ORIGINAL dummy game file\n" * 50
        target = d / "data.bin"
        target.write_bytes(original)
        patches = {}
        for style in ("formal", "saudi"):
            modified = d / f"new-{style}.bin"
            modified.write_bytes(original.replace(b"ORIGINAL", style.upper().encode()))
            patch = d / f"{style}.patch.zst"
            subprocess.run(["zstd", "-q", "-f", f"--patch-from={target}",
                            str(modified), "-o", str(patch)], check=True)
            patches[style] = (patch, sha(modified.read_bytes()))
        meta = lc.install_patch(target, patches["formal"][0], "formal",
                                sha(original), patches["formal"][1])
        self.assertEqual(meta["style"], "formal")
        self.assertIn(b"FORMAL", target.read_bytes())
        lc.install_patch(target, patches["saudi"][0], "saudi",
                         sha(original), patches["saudi"][1])
        self.assertIn(b"SAUDI", target.read_bytes())
        out = lc.uninstall_patch(target)
        self.assertEqual(out["restoredSha256"], sha(original))
        self.assertEqual(target.read_bytes(), original)

    def test_patch_refuses_wrong_original(self):
        d = Path(self.tmp.name) / "wrong"
        d.mkdir()
        target = d / "data.bin"
        target.write_bytes(b"not the supported version")
        patch = DIST / "patches/moonlighter-formal.patch.zst"
        catalog = json.loads((DIST / "catalog.json").read_text("utf-8"))
        dist = catalog["games"]["moonlighter"]["distribution"]
        with self.assertRaises(lc.IntegrityError):
            lc.install_patch(target, patch, "formal",
                             dist["originalFileSha256"],
                             dist["files"][0]["outputSha256"])
        self.assertEqual(target.read_bytes(), b"not the supported version")

    def test_overlay_install_uninstall_and_guards(self):
        d = Path(self.tmp.name) / "overlay"
        game = d / "game"
        game.mkdir(parents=True)
        (game / "lang.txt").write_text("english", encoding="utf-8")
        pkg = d / "pkg.zip"
        with zipfile.ZipFile(pkg, "w") as z:
            z.writestr("lang.txt", "عربي")
            z.writestr("extra/ar.json", "{}")
        manifest = lc.install_overlay(game, pkg)
        self.assertEqual(len(manifest["files"]), 2)
        self.assertEqual((game / "lang.txt").read_text("utf-8"), "عربي")
        out = lc.uninstall_overlay(game)
        self.assertEqual(out, {"restored": 1, "removed": 1})
        self.assertEqual((game / "lang.txt").read_text("utf-8"), "english")
        self.assertFalse((game / "extra/ar.json").exists())
        evil = d / "evil.zip"
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../escape.txt", "x")
        with self.assertRaises(lc.LibraryError):
            lc.install_overlay(game, evil)
        exe = d / "exe.zip"
        with zipfile.ZipFile(exe, "w") as z:
            z.writestr("run.exe", b"MZ")
        with self.assertRaises(lc.LibraryError):
            lc.install_overlay(game, exe)


class PipelineTests(unittest.TestCase):
    def test_full_dummy_pipeline(self):
        result = tp.run_demo(DIST / "examples" / "dummy-game")
        self.assertEqual(result["entries"], 10)
        self.assertEqual(result["qaOk"], 10)
        self.assertEqual(result["qa"], {})
        self.assertFalse(result["publishable"])
        self.assertEqual(result["mergeStats"],
                         {"carried": 8, "changed": 1, "new": 1, "removed": 1})

    def test_qa_catches_placeholder_tag_and_length(self):
        self.assertEqual(tp.qa_entry("k", "Hi {name} %s", "مرحبًا")[0]["kind"],
                         "placeholder_mismatch")
        kinds = [i["kind"] for i in tp.qa_entry(
            "k", "<color=red>Danger</color>", "خطر")]
        self.assertIn("tag_mismatch", kinds)
        long_src = "A short line of text here"
        kinds = [i["kind"] for i in tp.qa_entry("k", long_src, "ع" * 200)]
        self.assertIn("too_long", kinds)

    def test_unknown_words_flagged_and_patch_blocked_on_qa(self):
        provider = tp.DictionaryRulesProvider({}, {"play": "العب"})
        drafts = tp.draft_entries({"a": "Play quantum"}, {}, provider)
        self.assertTrue(drafts["a"]["needsReview"])
        self.assertEqual(drafts["a"]["unknown"], ["quantum"])
        bad = {"a": {"source": "Hi {name}", "translation": "مرحبًا"}}
        with self.assertRaises(tp.PipelineError):
            tp.build_patch(bad, "g", "1", reviewed=True)

    def test_glossary_and_reshape_protect_placeholders(self):
        provider = tp.DictionaryRulesProvider({}, {"welcome": "مرحبًا",
                                                   "to": "في"})
        drafts = tp.draft_entries(
            {"a": "Welcome to Emberfall {name}"},
            {"Emberfall": "إمبرفول"}, provider)
        self.assertIn("إمبرفول", drafts["a"]["translation"])
        self.assertIn("{name}", drafts["a"]["translation"])
        patch = tp.build_patch(drafts, "g", "1", reviewed=False)
        self.assertIn("{name}", patch["entries"]["a"])
        self.assertFalse(patch["publishable"])


GOOD_META = {
    "game": "Dummy Game", "version": "1.0", "attribution": "مترجم تجريبي",
    "rightsBasis": "own_work",
    "rightsEvidence": "أقر أن الترجمة عملي وأسمح بتوزيعها مجانًا مع النسبة",
    "testStatus": "untested", "testNote": "لم تُختبر داخل اللعبة بعد",
}


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def _zip(self, name, entries):
        p = Path(self.tmp.name) / name
        with zipfile.ZipFile(p, "w") as z:
            for n, data in entries.items():
                z.writestr(n, data)
        return p

    def test_accept_good_submission_to_quarantine(self):
        pkg = self._zip("good.zip", {"ar.json": "{}", "README.txt": "نسبة"})
        rec = cs.submit_localization(self.data, dict(GOOD_META), pkg)
        self.assertEqual(rec["status"], "pending-review")
        self.assertTrue((self.data / rec["file"]).is_file())
        out = cs.set_review_status(self.data, rec["id"], "approve", "سليم")
        self.assertEqual(out["status"], "approved-pending-publish")

    def test_reject_no_permission_no_attribution(self):
        pkg = self._zip("x.zip", {"ar.json": "{}"})
        for mutate in (
                lambda m: m.update(rightsBasis="found-online"),
                lambda m: m.update(rightsEvidence=""),
                lambda m: m.update(attribution=""),
                lambda m: m.update(testStatus="perfect")):
            meta = dict(GOOD_META)
            mutate(meta)
            with self.assertRaises(cs.CommunityError):
                cs.submit_localization(self.data, meta, pkg)

    def test_reject_game_and_executable_files(self):
        for name, entries in (
                ("exe.zip", {"run.exe": b"MZ"}),
                ("pak.zip", {"game.pak": b"x"}),
                ("nested.zip", {"inner.zip": b"x"}),
                ("slip.zip", {"../x.json": "{}"})):
            with self.assertRaises(cs.CommunityError, msg=name):
                cs.submit_localization(self.data, dict(GOOD_META),
                                       self._zip(name, entries))
        raw = Path(self.tmp.name) / "game.exe"
        raw.write_bytes(b"MZ")
        with self.assertRaises(cs.CommunityError):
            cs.submit_localization(self.data, dict(GOOD_META), raw)

    def test_requests_ranked_and_dedupe_without_account(self):
        cs.add_request(self.data, "Game A", "token-aaaa-1111")
        cs.add_request(self.data, "Game B", "token-bbbb-2222")
        cs.add_request(self.data, "game a", "token-cccc-3333")
        with self.assertRaises(cs.CommunityError):
            cs.add_request(self.data, "Game A", "token-aaaa-1111")
        ranked = cs.list_requests(self.data)
        self.assertEqual([(r["game"], r["votes"]) for r in ranked],
                         [("Game A", 2), ("Game B", 1)])
        raw = (self.data / "requests.json").read_text("utf-8")
        self.assertNotIn("token-aaaa-1111", raw)  # مهشّم فقط


if __name__ == "__main__":
    unittest.main(verbosity=2)
