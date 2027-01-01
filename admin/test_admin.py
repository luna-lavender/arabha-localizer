#!/usr/bin/env python3
"""اختبارات آلية للوحة إدارة عرّبها: ضيف/سر خاطئ/مالك/بلا سر خادم.
يولّد سرًا عشوائيًا للاختبار فقط ولا يطبعه ولا يحفظه."""
import json, os, secrets, subprocess, sys, time, urllib.request, urllib.error, pathlib

HERE = pathlib.Path(__file__).parent
PORT = 18766
BASE = f"http://127.0.0.1:{PORT}"


def call(path, method="GET", secret=None, body=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json"})
    if secret is not None:
        req.add_header("X-Admin-Secret", secret)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait_up():
    for _ in range(50):
        try:
            urllib.request.urlopen(BASE + "/", timeout=2)
            return True
        except Exception:
            time.sleep(0.1)
    return False


def run_server(env_extra):
    env = {**os.environ, **env_extra}
    env.pop("ARABHA_ADMIN_SECRET", None)
    env.update(env_extra)
    p = subprocess.Popen([sys.executable, str(HERE / "server.py"), str(PORT)],
                         env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert wait_up(), "الخادم لم يقلع"
    return p


results = []
def check(name, got, want):
    ok = got == want
    results.append((name, got, want, ok))
    print(("PASS" if ok else "FAIL"), name, "->", got, "(متوقع", str(want) + ")")

secret = secrets.token_urlsafe(24)  # سر اختبار مؤقت، لا يُطبع
p = run_server({"ARABHA_ADMIN_SECRET": secret})
try:
    check("ضيف: قائمة الطلبات", call("/api/requests")[0], 401)
    check("ضيف: اعتماد", call("/api/requests/1/approve", "POST")[0], 401)
    check("ضيف: رفض", call("/api/requests/1/reject", "POST")[0], 401)
    check("ضيف: تغيير حالة", call("/api/requests/1/status", "POST", body={"status": "published"})[0], 401)
    check("سر خاطئ: قائمة", call("/api/requests", secret="wrong")[0], 403)
    check("سر خاطئ: اعتماد", call("/api/requests/1/approve", "POST", secret="wrong")[0], 403)
    code, data = call("/api/requests", secret=secret)
    check("مالك: قائمة", code, 200)
    check("مالك: عدد الطلبات الوهمية", len(data.get("requests", [])), 3)
    check("مالك: اعتماد", call("/api/requests/1/approve", "POST", secret=secret)[1]["request"]["status"], "approved")
    check("مالك: رفض", call("/api/requests/2/reject", "POST", secret=secret)[1]["request"]["status"], "rejected")
    check("مالك: تغيير حالة", call("/api/requests/3/status", "POST", secret=secret, body={"status": "in-translation"})[1]["request"]["status"], "in-translation")
    check("مالك: حالة مجهولة تُرفض", call("/api/requests/3/status", "POST", secret=secret, body={"status": "bogus"})[0], 400)
finally:
    p.terminate(); p.wait()

p = run_server({})  # بلا سر خادم: فشل مغلق
try:
    check("بلا سر خادم: قائمة مرفوضة", call("/api/requests", secret="anything")[0], 503)
    check("بلا سر خادم: اعتماد مرفوض", call("/api/requests/1/approve", "POST", secret="anything")[0], 503)
finally:
    p.terminate(); p.wait()

passed = sum(1 for r in results if r[3])
print(f"\n{passed}/{len(results)} اختبارًا ناجحًا")
sys.exit(0 if passed == len(results) else 1)
