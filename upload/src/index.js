// خدمة رفع نصوص عرّبها — Cloudflare Worker
// المخزن: R2 خاص لحزم النصوص + D1 للطابور والحالات. لا GitHub، لا نشر عام للنصوص.
// ديسكورد تنبيه إداري اختياري فقط (بيانات وصفية)، وليس مخزنًا.

export const STATUSES = [
  "received", "quarantined", "validated", "queued",
  "translating", "testing", "published", "rejected", "needs-info",
];
const PENDING = ["received", "quarantined", "validated", "needs-info"];
const DEFAULT_MAX_COMPRESSED = 10 * 1024 * 1024;   // حد الحزمة المضغوطة
const DEFAULT_MAX_UNCOMPRESSED = 32 * 1024 * 1024; // حد بعد فك الضغط (ضد قنابل ZIP)
const MAX_FILES = 600;
const MAX_FILE_BYTES = 20 * 1024 * 1024;
const RATE_LIMIT_PER_HOUR = 10;

const ALLOWED_EXACT = new Set([
  "manifest.json", "texts.json", "texts.csv",
  "_arabha-report.txt", "_arabha-report.json", "report.txt", "report.json",
]);
const ALLOWED_SURFACE_EXT = new Set([
  ".txt", ".json", ".xml", ".csv", ".po", ".pot", ".properties",
  ".yaml", ".yml", ".toml", ".lng", ".lang", ".strings", ".ini", ".cfg",
]);
const FORBIDDEN_EXT = [
  ".exe", ".dll", ".com", ".bat", ".cmd", ".ps1", ".sh", ".msi", ".jar",
  ".assets", ".ress", ".resource", ".bundle", ".unity3d", ".pak", ".utoc",
  ".ucas", ".uasset", ".uexp", ".umap", ".locres", ".locmeta", ".zip",
  ".7z", ".rar", ".tar", ".gz", ".chunk001", ".bin", ".dat", ".bank",
  ".fsb", ".png", ".jpg", ".jpeg", ".dds", ".tga", ".wav", ".mp3", ".ogg",
  ".mp4", ".bk2", ".pck", ".rpa", ".rvdata2",
];

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}
function err(status, code, messageAr) {
  return json({ ok: false, error: { code, message: messageAr } }, status);
}
const nowIso = () => new Date().toISOString();

async function sha256Hex(data) {
  const buf = typeof data === "string" ? new TextEncoder().encode(data) : data;
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
function randomToken(bytes = 32) {
  const a = new Uint8Array(bytes);
  crypto.getRandomValues(a);
  return [...a].map((b) => b.toString(16).padStart(2, "0")).join("");
}
async function timingSafeEqual(a, b) {
  if (!a || !b) return false;
  const [ha, hb] = await Promise.all([sha256Hex(a), sha256Hex(b)]);
  let diff = ha.length ^ hb.length;
  for (let i = 0; i < Math.min(ha.length, hb.length); i++) diff |= ha.charCodeAt(i) ^ hb.charCodeAt(i);
  return diff === 0;
}

export function validateEntryPath(path) {
  if (!path || typeof path !== "string") return "مسار فارغ";
  if (path.length > 300) return "مسار طويل جدًا";
  if (path.includes("\\") || path.includes("\0")) return "مسار غير مسموح";
  if (path.startsWith("/") || /^[a-zA-Z]:/.test(path)) return "مسار مطلق غير مسموح";
  const parts = path.split("/");
  if (parts.some((p) => p === ".." || p === "." || p === "")) return "مسار خطير غير مسموح";
  const lower = path.toLowerCase();
  for (const ext of FORBIDDEN_EXT) if (lower.endsWith(ext)) return `امتداد ممنوع: ${ext}`;
  if (/\.chunk\d+$/.test(lower)) return "قطع ملفات خام ممنوعة";
  if (ALLOWED_EXACT.has(lower)) return null;
  if (/^textassets\/[^/]+\.txt$/.test(lower)) return null;
  if (lower.startsWith("surface/")) {
    const dot = lower.lastIndexOf(".");
    if (dot > 0 && ALLOWED_SURFACE_EXT.has(lower.slice(dot))) return null;
    return "ملف سطحي بامتداد غير مسموح";
  }
  return "ملف غير مسموح في حزمة النصوص";
}

function sniffForbidden(bytes) {
  if (bytes.length >= 2 && bytes[0] === 0x4d && bytes[1] === 0x5a) return "ملف تنفيذي ويندوز";
  if (bytes.length >= 4 && bytes[0] === 0x7f && bytes[1] === 0x45 && bytes[2] === 0x4c && bytes[3] === 0x46) return "ملف تنفيذي";
  const head = new TextDecoder().decode(bytes.slice(0, 8));
  if (head.startsWith("UnityFS")) return "حزمة Unity خام";
  if (head.startsWith("PK\u0003\u0004")) return "أرشيف متداخل";
  return null;
}

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();
function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

// فك ZIP بلا اعتماديات: قراءة الدليل المركزي + DecompressionStream
export async function unzipPackage(buffer, maxUncompressed) {
  const view = new DataView(buffer);
  const bytes = new Uint8Array(buffer);
  let eocd = -1;
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 22 - 65536); i--) {
    if (view.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error("ليست حزمة ZIP صالحة");
  const count = view.getUint16(eocd + 10, true);
  const cdOffset = view.getUint32(eocd + 16, true);
  if (count > MAX_FILES) throw new Error("عدد ملفات الحزمة أكبر من الحد");
  const files = [];
  let pos = cdOffset;
  let total = 0;
  for (let i = 0; i < count; i++) {
    if (pos + 46 > bytes.length || view.getUint32(pos, true) !== 0x02014b50) throw new Error("دليل ZIP تالف");
    const method = view.getUint16(pos + 10, true);
    const expectedCrc = view.getUint32(pos + 16, true);
    const csize = view.getUint32(pos + 20, true);
    const usize = view.getUint32(pos + 24, true);
    const nameLen = view.getUint16(pos + 28, true);
    const extraLen = view.getUint16(pos + 30, true);
    const commentLen = view.getUint16(pos + 32, true);
    const localOffset = view.getUint32(pos + 42, true);
    const name = new TextDecoder().decode(bytes.slice(pos + 46, pos + 46 + nameLen));
    pos += 46 + nameLen + extraLen + commentLen;
    if (usize > MAX_FILE_BYTES) throw new Error(`ملف أكبر من الحد: ${name}`);
    total += usize;
    if (total > maxUncompressed) throw new Error("حجم الحزمة بعد فك الضغط أكبر من الحد");
    if (localOffset + 30 > bytes.length || view.getUint32(localOffset, true) !== 0x04034b50) throw new Error("ترويسة ZIP محلية تالفة");
    const lNameLen = view.getUint16(localOffset + 26, true);
    const lExtraLen = view.getUint16(localOffset + 28, true);
    const dataStart = localOffset + 30 + lNameLen + lExtraLen;
    const comp = bytes.slice(dataStart, dataStart + csize);
    let data;
    if (method === 0) data = comp;
    else if (method === 8) {
      const stream = new Blob([comp]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
      data = new Uint8Array(await new Response(stream).arrayBuffer());
    } else throw new Error(`طريقة ضغط غير مدعومة: ${method}`);
    if (data.length !== usize) throw new Error(`حجم ملف غير مطابق: ${name}`);
    if (crc32(data) !== expectedCrc) throw new Error(`CRC غير مطابق: ${name}`);
    files.push({ path: name, data });
  }
  return files;
}

async function validatePackage(files) {
  const seen = new Set();
  for (const f of files) {
    const problem = validateEntryPath(f.path);
    if (problem) return problem;
    if (seen.has(f.path)) return `ملف مكرر داخل الحزمة: ${f.path}`;
    seen.add(f.path);
    const sniff = sniffForbidden(f.data);
    if (sniff) return `${sniff}: ${f.path}`;
  }
  const manifestFile = files.find((f) => f.path === "manifest.json");
  if (!manifestFile) return "الحزمة بلا manifest.json";
  if (!files.some((f) => f.path === "texts.json" || f.path === "texts.csv")) {
    return "الحزمة بلا texts.json أو texts.csv";
  }
  let manifest;
  try { manifest = JSON.parse(new TextDecoder().decode(manifestFile.data)); }
  catch { return "manifest.json غير صالح"; }
  for (const key of ["game", "engine", "extractor", "mode", "files"]) {
    if (manifest[key] === undefined || manifest[key] === "") return `manifest ينقصه: ${key}`;
  }
  if (!Array.isArray(manifest.files)) return "manifest.files ليست قائمة";
  const manifestText = JSON.stringify(manifest);
  if (/[a-zA-Z]:\\|\\Users\\|\/Users\/|\/home\//.test(manifestText)) return "manifest يحتوي مسارًا شخصيًا";
  // مطابقة قائمة manifest مع الملفات الفعلية (عدا manifest نفسه) وبصماتها
  const listed = new Map(manifest.files.map((f) => [f.path, f]));
  const actual = files.filter((f) => f.path !== "manifest.json");
  if (listed.size !== actual.length) return "قائمة ملفات manifest لا تطابق الحزمة";
  const hashed = [];
  for (const f of actual) {
    const entry = listed.get(f.path);
    if (!entry) return `ملف غير مذكور في manifest: ${f.path}`;
    if (entry.size !== f.data.length) return `حجم غير مطابق في manifest: ${f.path}`;
    const sha = await sha256Hex(f.data);
    if (entry.sha256 !== sha) return `بصمة غير مطابقة: ${f.path}`;
    hashed.push({ path: f.path, size: f.data.length, sha256: sha, data: f.data });
  }
  const textsJson = files.find((f) => f.path === "texts.json");
  if (textsJson) {
    try { JSON.parse(new TextDecoder().decode(textsJson.data)); }
    catch { return "texts.json غير صالح"; }
  }
  const textsCsv = files.find((f) => f.path === "texts.csv");
  if (textsCsv) {
    const head = new TextDecoder().decode(textsCsv.data.slice(0, 200)).toLowerCase();
    if (!head.includes("key") || !head.includes("text")) return "texts.csv بلا ترويسة key/text";
  }
  hashed.sort((a, b) => a.path.localeCompare(b.path));
  const payloadSha = await sha256Hex(hashed.map((f) => `${f.path}\0${f.sha256}\n`).join(""));
  return { manifest, hashed, payloadSha };
}

async function rateLimit(env, request) {
  const ip = request.headers.get("cf-connecting-ip") || request.headers.get("x-forwarded-for") || "unknown";
  const windowStart = Math.floor(Date.now() / 3600000);
  const key = await sha256Hex(`${env.RATE_SALT || "arabha"}:${ip}:${windowStart}`);
  const row = await env.DB.prepare("SELECT count FROM rate_limits WHERE key = ? AND window_start = ?")
    .bind(key, windowStart).first();
  if (row && row.count >= RATE_LIMIT_PER_HOUR) return false;
  await env.DB.prepare(
    "INSERT INTO rate_limits (key, window_start, count) VALUES (?, ?, 1) " +
    "ON CONFLICT(key, window_start) DO UPDATE SET count = count + 1"
  ).bind(key, windowStart).run();
  return true;
}

async function notifyDiscord(env, ctx, sub) {
  if (!env.DISCORD_WEBHOOK_URL) return;
  const doFetch = env.__fetch || fetch;
  const payload = {
    content: "طلب تعريب جديد في عرّبها",
    embeds: [{
      title: "حزمة نصوص جديدة بانتظار المراجعة",
      fields: [
        { name: "اللعبة", value: String(sub.game_name).slice(0, 100), inline: true },
        { name: "المحرك", value: String(sub.engine).slice(0, 60), inline: true },
        { name: "النصوص", value: String(sub.text_count), inline: true },
        { name: "حجم الحزمة المضغوطة", value: `${(sub.compressed_bytes / 1024).toFixed(1)} KB`, inline: true },
        { name: "رقم الطلب", value: sub.id, inline: true },
        { name: "الحالة", value: sub.status, inline: true },
      ],
    }],
    allowed_mentions: { parse: [] },
  };
  const p = doFetch(env.DISCORD_WEBHOOK_URL, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  }).catch(() => {});
  if (ctx && ctx.waitUntil) ctx.waitUntil(p); else await p;
}

async function createSubmission(request, env, ctx) {
  if (!(await rateLimit(env, request))) return err(429, "rate_limited", "رفعت كثيرًا في وقت قصير. جرّب بعد ساعة.");
  let form;
  try { form = await request.formData(); }
  catch { return err(400, "bad_multipart", "طلب الرفع غير مفهوم."); }
  if (form.get("consent") !== "yes") return err(400, "no_consent", "الرفع يحتاج موافقة صريحة.");
  const pkg = form.get("package");
  if (!pkg || typeof pkg === "string") return err(400, "no_package", "لا توجد حزمة مرفوعة.");
  const maxCompressed = Number(env.MAX_PACKAGE_BYTES || DEFAULT_MAX_COMPRESSED);
  const maxUncompressed = Number(env.MAX_UNCOMPRESSED_BYTES || DEFAULT_MAX_UNCOMPRESSED);
  const buffer = await pkg.arrayBuffer();
  if (buffer.byteLength === 0) return err(400, "empty", "الحزمة فارغة.");
  if (buffer.byteLength > maxCompressed) {
    return err(413, "too_large", `الحزمة المضغوطة أكبر من الحد (${Math.floor(maxCompressed / 1048576)}MB).`);
  }
  let files;
  try { files = await unzipPackage(buffer, maxUncompressed); }
  catch (e) { return err(400, "bad_package", `حزمة غير صالحة: ${e.message}`); }
  const checked = await validatePackage(files);
  if (typeof checked === "string") return err(422, "invalid_package", checked);
  const { manifest, hashed, payloadSha } = checked;
  const receiptToken = randomToken(32);
  const receiptHash = await sha256Hex(receiptToken);

  const existing = await env.DB.prepare("SELECT * FROM submissions WHERE payload_sha256 = ?")
    .bind(payloadSha).first();
  if (existing) {
    await env.DB.prepare("INSERT INTO receipts (submission_id, receipt_hash, created_at) VALUES (?, ?, ?)")
      .bind(existing.id, receiptHash, nowIso()).run();
    await env.DB.prepare("INSERT INTO audit_log (submission_id, action, detail, created_at) VALUES (?, ?, ?, ?)")
      .bind(existing.id, "duplicate-upload", "رفع مكرر رُبط بالطلب القائم دون تخزين نسخة ثانية", nowIso()).run();
    return json({
      ok: true, id: existing.id, receipt_token: receiptToken,
      status: existing.status, duplicate: true,
      message: "هذه الحزمة موجودة عندنا من قبل، ربطنا رفعك بالطلب نفسه دون تخزين نسخة ثانية.",
    });
  }

  const id = "sub_" + randomToken(8);
  const totalBytes = hashed.reduce((s, f) => s + f.size, 0);
  const sub = {
    id,
    game_name: String(manifest.game).slice(0, 200),
    engine: String(manifest.engine).slice(0, 80),
    mode: String(manifest.mode).slice(0, 20),
    text_count: Number(manifest.text_count || 0),
    compressed_bytes: buffer.byteLength,
    status: "quarantined",
  };
  // التخزين الخاص أولًا، ثم قاعدة البيانات؛ عند فشل القاعدة تبقى ملفات يتيمة
  // بلا سجل ولا تصلها أي نقطة، وتُنظّف دوريًا من R2.
  for (const f of hashed) {
    await env.BUCKET.put(`submissions/${id}/${f.path}`, f.data, {
      httpMetadata: { contentType: "application/octet-stream" },
      customMetadata: { sha256: f.sha256 },
    });
  }
  const manifestData = files.find((f) => f.path === "manifest.json").data;
  await env.BUCKET.put(`submissions/${id}/manifest.json`, manifestData);
  await env.DB.prepare(
    "INSERT INTO submissions (id, payload_sha256, game_name, engine, mode, text_count, file_count, total_bytes, compressed_bytes, status, note, created_at, updated_at) " +
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
  ).bind(id, payloadSha, sub.game_name, sub.engine, sub.mode, sub.text_count,
    hashed.length, totalBytes, buffer.byteLength, sub.status,
    "فحص آلي ناجح، بانتظار مراجعة بشرية", nowIso(), nowIso()).run();
  await env.DB.prepare("INSERT INTO receipts (submission_id, receipt_hash, created_at) VALUES (?, ?, ?)")
    .bind(id, receiptHash, nowIso()).run();
  for (const f of hashed) {
    await env.DB.prepare(
      "INSERT INTO submission_files (submission_id, path, size, sha256, r2_key) VALUES (?, ?, ?, ?, ?)"
    ).bind(id, f.path, f.size, f.sha256, `submissions/${id}/${f.path}`).run();
  }
  await env.DB.prepare("INSERT INTO audit_log (submission_id, action, detail, created_at) VALUES (?, ?, ?, ?)")
    .bind(id, "created", "وصلت الحزمة ودخلت الحجر بانتظار المراجعة", nowIso()).run();
  await notifyDiscord(env, ctx, sub);
  return json({
    ok: true, id, receipt_token: receiptToken, status: sub.status, duplicate: false,
    message: "وصلت نصوص لعبتك ودخلت طابور المراجعة. احفظ رقم الطلب ورمز الإيصال لمتابعة الحالة.",
  }, 201);
}

async function submissionStatus(request, env, id) {
  // رمز الإيصال في الترويسة فقط، لا في الرابط حتى لا يدخل سجلات الوصول
  const token = request.headers.get("x-receipt-token") || "";
  if (!token) return err(401, "no_receipt", "رمز الإيصال مطلوب لمتابعة الحالة.");
  const receiptHash = await sha256Hex(token);
  const row = await env.DB.prepare(
    "SELECT s.* FROM submissions s JOIN receipts r ON r.submission_id = s.id WHERE s.id = ? AND r.receipt_hash = ?"
  ).bind(id, receiptHash).first();
  if (!row) return err(404, "not_found", "لا يوجد طلب بهذا الرقم والرمز.");
  return json({
    ok: true, id: row.id, game: row.game_name, engine: row.engine,
    status: row.status, text_count: row.text_count,
    created_at: row.created_at, updated_at: row.updated_at,
  });
}

async function requireAdmin(request, env) {
  const auth = request.headers.get("authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7) : "";
  return timingSafeEqual(token, env.ADMIN_TOKEN || "");
}

async function adminList(request, env) {
  const url = new URL(request.url);
  const status = url.searchParams.get("status") || "pending";
  let rows;
  if (status === "all") {
    rows = await env.DB.prepare("SELECT * FROM submissions ORDER BY created_at DESC LIMIT ?").bind(100).all();
  } else if (status === "pending") {
    const list = PENDING.map((s) => `'${s}'`).join(",");
    rows = await env.DB.prepare(`SELECT * FROM submissions WHERE status IN (${list}) ORDER BY created_at ASC LIMIT ?`).bind(100).all();
  } else if (STATUSES.includes(status)) {
    rows = await env.DB.prepare("SELECT * FROM submissions WHERE status = ? ORDER BY created_at ASC LIMIT ?").bind(status, 100).all();
  } else return err(400, "bad_status", "حالة غير معروفة.");
  return json({ ok: true, submissions: rows.results || [] });
}

async function adminDetail(env, id) {
  const row = await env.DB.prepare("SELECT * FROM submissions WHERE id = ?").bind(id).first();
  if (!row) return err(404, "not_found", "الطلب غير موجود.");
  const files = await env.DB.prepare("SELECT * FROM submission_files WHERE submission_id = ? ORDER BY path").bind(id).all();
  return json({ ok: true, submission: row, files: files.results || [] });
}

async function adminPatch(request, env, id) {
  let body;
  try { body = await request.json(); } catch { return err(400, "bad_json", "جسم الطلب غير صالح."); }
  if (!STATUSES.includes(body.status)) return err(400, "bad_status", "حالة غير معروفة.");
  const row = await env.DB.prepare("SELECT * FROM submissions WHERE id = ?").bind(id).first();
  if (!row) return err(404, "not_found", "الطلب غير موجود.");
  await env.DB.prepare("UPDATE submissions SET status = ?, note = ?, updated_at = ? WHERE id = ?")
    .bind(body.status, String(body.note || row.note || "").slice(0, 500), nowIso(), id).run();
  await env.DB.prepare("INSERT INTO audit_log (submission_id, action, detail, created_at) VALUES (?, ?, ?, ?)")
    .bind(id, "status", `${row.status} -> ${body.status}`, nowIso()).run();
  return json({ ok: true, id, status: body.status });
}

async function adminDownload(request, env, id) {
  if (!/^sub_[0-9a-f]+$/.test(id)) return err(404, "not_found", "الطلب غير موجود.");
  const url = new URL(request.url);
  const path = url.searchParams.get("path") || "";
  const problem = validateEntryPath(path);
  if (problem && path !== "manifest.json") return err(400, "bad_path", problem);
  const obj = await env.BUCKET.get(`submissions/${id}/${path}`);
  if (!obj) return err(404, "not_found", "الملف غير موجود.");
  const data = await obj.arrayBuffer();
  return new Response(data, {
    headers: {
      "content-type": "application/octet-stream",
      "content-disposition": `attachment; filename="${path.split("/").pop()}"`,
      "cache-control": "no-store",
    },
  });
}

export async function handleRequest(request, env, ctx) {
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, "") || "/";
  try {
    if (path === "/health" && request.method === "GET") {
      return json({ ok: true, service: "arabha-upload", version: 1, statuses: STATUSES });
    }

    if (path === "/v1/extractor/version" && request.method === "GET") {
      const obj = await env.BUCKET.get("extractor/version.json");
      if (!obj) return err(404, "not_found", "لا إصدار منشور بعد.");
      return new Response(await obj.text(), { headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
    }
    if (path === "/v1/extractor/download" && request.method === "GET") {
      const obj = await env.BUCKET.get("extractor/ArabhaExtractor.exe");
      if (!obj) return err(404, "not_found", "لا إصدار منشور بعد.");
      return new Response(obj.body, { headers: { "content-type": "application/octet-stream", "content-disposition": "attachment; filename=ArabhaExtractor.exe", "cache-control": "no-store" } });
    }
    if (path === "/v1/submissions" && request.method === "POST") {
      return createSubmission(request, env, ctx);
    }
    let m = path.match(/^\/v1\/submissions\/([^/]+)\/status$/);
    if (m && request.method === "GET") return submissionStatus(request, env, m[1]);
    if (path.startsWith("/v1/admin/")) {
      if (!(await requireAdmin(request, env))) return err(401, "unauthorized", "سر الإدارة مطلوب.");

      if (path === "/v1/admin/extractor" && request.method === "PUT") {
        const version = request.headers.get("x-extractor-version") || "";
        const sha = request.headers.get("x-extractor-sha256") || "";
        if (!/^\d+\.\d+$/.test(version) || !/^[0-9a-f]{64}$/.test(sha)) return err(400, "bad_request", "إصدار أو بصمة غير صالحة.");
        const body = await request.arrayBuffer();
        if (body.byteLength < 10000 || body.byteLength > 5 * 1024 * 1024) return err(400, "bad_request", "حجم غير صالح.");
        const digest = await crypto.subtle.digest("SHA-256", body);
        const hex = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
        if (hex !== sha) return err(422, "hash_mismatch", "بصمة الملف لا تطابق.");
        await env.BUCKET.put("extractor/ArabhaExtractor.exe", body);
        await env.BUCKET.put("extractor/version.json", JSON.stringify({ version, sha256: sha, size: body.byteLength, download: "/v1/extractor/download" }));
        return json({ ok: true, version, size: body.byteLength });
      }
      if (path === "/v1/admin/submissions" && request.method === "GET") return adminList(request, env);
      m = path.match(/^\/v1\/admin\/submissions\/([^/]+)$/);
      if (m && request.method === "GET") return adminDetail(env, m[1]);
      if (m && request.method === "PATCH") return adminPatch(request, env, m[1]);
      m = path.match(/^\/v1\/admin\/submissions\/([^/]+)\/download$/);
      if (m && request.method === "GET") return adminDownload(request, env, m[1]);
    }
    return err(404, "not_found", "المسار غير موجود.");
  } catch (e) {
    return err(500, "internal", "خطأ داخلي في الخدمة. جرّب لاحقًا.");
  }
}

export default {
  fetch(request, env, ctx) { return handleRequest(request, env, ctx); },
};
