#!/usr/bin/env python3
"""لوحة إدارة عرّبها المحلية — بيانات وهمية فقط، تحقق مالك صارم.

السر يُقرأ من متغير البيئة ARABHA_ADMIN_SECRET فقط، ولا يُحفظ في الكود
ولا يُطبع. إن لم يُضبط المتغير تُرفض كل إجراءات الإدارة (فشل مغلق).
- بلا سر في الطلب: 401
- سر خاطئ: 403
- سر صحيح (ترويسة X-Admin-Secret أو Authorization: Bearer): يصل
يستمع على 127.0.0.1 فقط.
"""
import hmac, json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# بيانات وهمية للتجربة المحلية فقط — ليست بيانات مستخدمين حقيقية
REQUESTS = [
    {"id": 1, "game": "لعبة وهمية أ", "kind": "طلب تعريب", "status": "pending"},
    {"id": 2, "game": "لعبة وهمية ب", "kind": "مساهمة مترجم", "status": "pending"},
    {"id": 3, "game": "لعبة وهمية ج", "kind": "طلب تعريب", "status": "in-review"},
]
STATUSES = {"pending", "in-review", "approved", "rejected", "in-translation", "published"}

PAGE = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<title>عرّبها — لوحة الإدارة</title>
<style>body{margin:0;background:#171310;color:#f0e6d8;font-family:"Noto Kufi Arabic","Noto Sans Arabic",system-ui,sans-serif}
*{box-sizing:border-box}main{max-width:860px;margin:0 auto;padding:36px 22px}h1{color:#e0aa6e}
.card{background:#211a15;border:1px solid #3d2f23;border-radius:16px;padding:22px;margin:18px 0}
input{background:#171310;color:#f0e6d8;border:1px solid #3d2f23;border-radius:10px;padding:10px 14px;font:inherit;width:100%}
button{font:inherit;cursor:pointer;border-radius:10px;padding:9px 18px;border:1px solid #c98a4b;background:#c98a4b;color:#1d1409;font-weight:700}
button.ghost{background:#2a211a;color:#f0e6d8;border-color:#3d2f23;font-weight:400}
table{width:100%;border-collapse:collapse}td,th{padding:10px;border-bottom:1px solid #3d2f23;text-align:right}
.muted{color:#b8a58c}.err{color:#e0a08a}</style></head><body><main>
<h1>لوحة إدارة عرّبها</h1>
<p class="muted">نسخة محلية ببيانات وهمية. لا إجراء إداري دون سر المالك؛ الضيف لا يرى القائمة ولا يعتمد ولا يرفض ولا يغيّر حالة.</p>
<div class="card"><label>سر المالك (يُدخل هنا ولا يُحفظ)<br>
<input type="password" id="secret" autocomplete="off" style="margin:8px 0"></label>
<button id="load">عرض الطلبات</button> <span id="msg" class="err"></span></div>
<div class="card" id="list" hidden><table><thead><tr><th>اللعبة</th><th>النوع</th><th>الحالة</th><th>إجراء</th></tr></thead>
<tbody id="rows"></tbody></table></div>
<script>
const $=id=>document.getElementById(id);
async function call(path,method){
  const r=await fetch(path,{method:method||"GET",headers:{"X-Admin-Secret":$("secret").value}});
  const d=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(r.status+" "+(d.error||""));
  return d;
}
async function load(){
  try{
    const d=await call("/api/requests");$("msg").textContent="";$("list").hidden=false;
    $("rows").innerHTML=d.requests.map(x=>`<tr><td>${x.game}</td><td>${x.kind}</td><td>${x.status}</td>
      <td><button data-a="approve" data-id="${x.id}">اعتماد</button>
      <button class="ghost" data-a="reject" data-id="${x.id}">رفض</button></td></tr>`).join("");
  }catch(e){$("list").hidden=true;$("msg").textContent="رُفض الوصول: "+e.message}
}
$("load").onclick=load;
document.addEventListener("click",async e=>{
  const b=e.target.closest("[data-a]");if(!b)return;
  try{await call(`/api/requests/${b.dataset.id}/${b.dataset.a}`,"POST");load()}
  catch(err){$("msg").textContent="رُفض الإجراء: "+err.message}
});
</script></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # لا نسجّل الترويسات ولا الأسرار
        pass

    def _send(self, code, obj=None, html=None):
        body = html.encode() if html else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8" if html else "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self):
        """يرجع (ok, code). فشل مغلق إن لم يُضبط سر الخادم."""
        expected = os.environ.get("ARABHA_ADMIN_SECRET", "")
        if not expected:
            return False, 503  # الإدارة معطلة حتى يضبط المالك سره
        given = self.headers.get("X-Admin-Secret", "")
        if not given:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                given = auth[7:]
        if not given:
            return False, 401
        if not hmac.compare_digest(given, expected):
            return False, 403
        return True, 200

    def do_GET(self):
        if self.path == "/":
            return self._send(200, html=PAGE)
        if self.path == "/api/requests":
            ok, code = self._authorized()
            if not ok:
                return self._send(code, {"error": "يلزم تحقق المالك"})
            return self._send(200, {"requests": REQUESTS})
        return self._send(404, {"error": "غير موجود"})

    def do_POST(self):
        parts = [p for p in self.path.split("/") if p]
        ok, code = self._authorized()
        if not ok:
            return self._send(code, {"error": "يلزم تحقق المالك"})
        if len(parts) == 4 and parts[:2] == ["api", "requests"]:
            try:
                rid = int(parts[2])
            except ValueError:
                return self._send(404, {"error": "غير موجود"})
            item = next((r for r in REQUESTS if r["id"] == rid), None)
            if item is None:
                return self._send(404, {"error": "غير موجود"})
            action = parts[3]
            if action == "approve":
                item["status"] = "approved"
            elif action == "reject":
                item["status"] = "rejected"
            elif action == "status":
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    new = json.loads(self.rfile.read(length) or b"{}").get("status", "")
                except Exception:
                    new = ""
                if new not in STATUSES:
                    return self._send(400, {"error": "حالة غير معروفة"})
                item["status"] = new
            else:
                return self._send(404, {"error": "غير موجود"})
            return self._send(200, {"request": item})
        return self._send(404, {"error": "غير موجود"})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
    if not os.environ.get("ARABHA_ADMIN_SECRET"):
        print("تنبيه: ARABHA_ADMIN_SECRET غير مضبوط — كل إجراءات الإدارة مرفوضة (503) حتى يضبطه المالك.")
    print(f"لوحة إدارة عرّبها محليًا: http://127.0.0.1:{port}/")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
