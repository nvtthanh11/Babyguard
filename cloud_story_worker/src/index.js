import { STORIES } from "./stories.js";

/**
 * BabyGuard AI / Cam Của Bé — 100% Cloud 24/7 Bedtime Story Worker (Cloudflare Workers + KV + Cron)
 *
 * Works even when BOTH the customer's home PC AND Mac mini are powered OFF!
 * Uses the customer's EXISTING Telegram bot via one-way sendMessage + 1-tap instant trigger links
 * (zero 409 Conflict with local getUpdates polling, zero second bot required).
 */

const JSON_HEADERS = {
  "Content-Type": "application/json; charset=utf-8",
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
};

function randomToken(len = 32) {
  const bytes = new Uint8Array(len);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("").slice(0, len);
}

function escapeHtml(s) {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function pickNextStory(lang = "vi", sentCodes = []) {
  const lcode = String(lang || "vi").toLowerCase().startsWith("en") ? "en" : "vi";
  const pool = STORIES.filter((s) => s.lang === lcode);
  if (!pool.length) return null;

  const counts = Object.fromEntries(pool.map((s) => [s.code, 0]));
  for (const c of sentCodes || []) {
    if (c in counts) counts[c] += 1;
  }
  const minCount = Math.min(...Object.values(counts));
  const candidates = pool.filter((s) => counts[s.code] === minCount);
  const lastCode = sentCodes && sentCodes.length ? sentCodes[sentCodes.length - 1] : "";
  return candidates.find((s) => s.code !== lastCode) || candidates[0];
}

export function formatTelegramStory(story, babyName = "") {
  const isEn = story.lang === "en";
  if (isEn) {
    const cue = story.voice_cue ? `\n🎙 <i>Tip: ${escapeHtml(story.voice_cue)}</i>` : "";
    const gn = story.goodnight_line ? `\n\n✨ <i>${escapeHtml(story.goodnight_line)}</i>` : "";
    return (
      `🌙 <b>${escapeHtml(story.title)}</b>\n` +
      `<i>⏱ ~${story.read_minutes} min · ${escapeHtml(story.age_group)} · ${escapeHtml(story.theme)}</i>` +
      `${cue}\n\n${escapeHtml(story.body)}${gn}\n\n` +
      `☁️ <i>Sent 24/7 from BabyGuard Cloud Story Vault — works even when your home PC is offline.</i>`
    );
  }
  const forBaby = babyName ? ` (dành cho bé ${escapeHtml(babyName)})` : "";
  const cue = story.voice_cue ? `\n🎙 <i>Gợi ý giọng đọc: ${escapeHtml(story.voice_cue)}</i>` : "";
  const gn = story.goodnight_line ? `\n\n✨ <i>${escapeHtml(story.goodnight_line)}</i>` : "";
  return (
    `🌙 <b>${escapeHtml(story.title)}</b>${forBaby}\n` +
    `<i>⏱ ~${story.read_minutes} phút · ${escapeHtml(story.age_group)} · ${escapeHtml(story.theme)}</i>` +
    `${cue}\n\n${escapeHtml(story.body)}${gn}\n\n` +
    `☁️ <i>Gửi 24/7 từ Kho Truyện Đám Mây Cam Của Bé — luôn có truyện kể cả khi máy tính ở nhà tắt hoặc mất mạng.</i>`
  );
}

export async function sendTelegramStory(sub, story, origin, fetchImpl = fetch) {
  const isEn = story.lang === "en";
  const instantUrl = `${origin}/instant/${sub.instant_token}`;
  const settingsUrl = `${origin}/settings/${sub.instant_token}`;

  const replyMarkup = {
    inline_keyboard: [
      [
        {
          text: isEn ? "📖 Get Another Story Now (24/7 Offline)" : "📖 Nhận truyện kể ngay (24/7 cả khi tắt máy)",
          url: instantUrl,
        },
      ],
      [
        {
          text: isEn ? "⏰ Bedtime & Language Settings" : "⏰ Đổi giờ gửi mỗi tối / Ngôn ngữ",
          url: settingsUrl,
        },
      ],
    ],
  };

  const res = await fetchImpl(`https://api.telegram.org/bot${sub.bot_token}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      chat_id: String(sub.chat_id),
      text: formatTelegramStory(story, sub.baby_name),
      parse_mode: "HTML",
      reply_markup: replyMarkup,
    }),
  });
  const ok = res.ok;
  let data = {};
  try {
    data = await res.json();
  } catch (_) {}
  return { ok, status: res.status, data };
}

function renderStoryHtmlPage(story, sub, origin, sentOk) {
  const isEn = story.lang === "en";
  const paragraphs = story.body
    .split("\n\n")
    .map((p) => `<p>${escapeHtml(p)}</p>`)
    .join("");
  const badge = sentOk
    ? (isEn ? "✅ Sent straight to your Telegram!" : "✅ Đã gửi truyện này vào Telegram của bạn!")
    : (isEn ? "📖 Story ready to read right here" : "📖 Truyện sẵn sàng đọc ngay tại đây");
  return `<!doctype html>
<html lang="${isEn ? "en" : "vi"}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>${escapeHtml(story.title)} — ${isEn ? "BabyGuard Cloud Stories" : "Kho Truyện 24/7 Cam Của Bé"}</title>
  <style>
    body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:#0b201a; color:#f7f4ec; padding:20px; line-height:1.7; }
    .card { max-width:620px; margin:0 auto; background:#123128; border:1px solid rgba(230,197,123,0.35); border-radius:20px; padding:24px; box-shadow:0 20px 50px rgba(0,0,0,0.4); }
    .badge { display:inline-block; padding:6px 12px; border-radius:999px; background:rgba(82,183,136,0.18); color:#95e0ba; font-size:13px; font-weight:700; margin-bottom:14px; }
    h1 { margin:0 0 8px; font-size:24px; color:#f6e2b3; }
    .meta { font-size:13px; color:#b8cdc6; margin-bottom:16px; }
    .cue { background:rgba(230,197,123,0.12); border-left:3px solid #e6c57b; padding:10px 14px; border-radius:8px; font-size:14px; color:#f4dc9f; margin-bottom:18px; }
    p { margin:0 0 14px; font-size:16px; color:#f3efe5; }
    .gn { font-style:italic; color:#e6c57b; margin-top:18px; padding-top:14px; border-top:1px solid rgba(255,255,255,0.12); }
    .actions { display:flex; gap:10px; flex-wrap:wrap; margin-top:20px; }
    a.btn { flex:1; text-align:center; text-decoration:none; padding:12px 16px; border-radius:12px; font-weight:700; font-size:15px; }
    .primary { background:#e6c57b; color:#0b201a; }
    .secondary { background:rgba(255,255,255,0.08); color:#f7f4ec; border:1px solid rgba(230,197,123,0.3); }
  </style>
</head>
<body>
  <div class="card">
    <div class="badge">${badge}</div>
    <h1>🌙 ${escapeHtml(story.title)}</h1>
    <div class="meta">⏱ ~${story.read_minutes} ${isEn ? "min" : "phút"} · ${escapeHtml(story.age_group)} · ${escapeHtml(story.theme)}</div>
    ${story.voice_cue ? `<div class="cue">🎙 ${escapeHtml(story.voice_cue)}</div>` : ""}
    ${paragraphs}
    <div class="gn">✨ ${escapeHtml(story.goodnight_line)}</div>
    <div class="actions">
      <a class="btn primary" href="${origin}/instant/${sub.instant_token}">${isEn ? "🎲 Another Story" : "🎲 Đổi truyện khác"}</a>
      <a class="btn secondary" href="${origin}/settings/${sub.instant_token}">${isEn ? "⏰ Settings" : "⏰ Cài đặt giờ gửi"}</a>
    </div>
  </div>
</body></html>`;
}

function renderSettingsHtmlPage(sub, origin, savedMsg = "") {
  const isEn = sub.lang === "en";
  return `<!doctype html>
<html lang="${isEn ? "en" : "vi"}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>${isEn ? "Bedtime Story Settings" : "Cài đặt Kho Truyện 24/7"}</title>
  <style>
    body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:#0b201a; color:#f7f4ec; padding:20px; }
    .card { max-width:520px; margin:0 auto; background:#123128; border:1px solid rgba(230,197,123,0.35); border-radius:20px; padding:24px; }
    h1 { margin:0 0 16px; font-size:21px; color:#f6e2b3; }
    label { display:block; margin-bottom:14px; font-size:14px; font-weight:600; color:#d7e5e0; }
    select, input[type=text] { width:100%; margin-top:6px; padding:11px; border-radius:10px; border:1px solid rgba(230,197,123,0.35); background:#0b201a; color:#fff; font-size:15px; box-sizing:border-box; }
    button { width:100%; padding:13px; border:0; border-radius:12px; background:#e6c57b; color:#0b201a; font-size:16px; font-weight:800; cursor:pointer; }
    .ok { padding:10px 14px; border-radius:10px; background:rgba(82,183,136,0.2); color:#95e0ba; margin-bottom:14px; font-weight:700; }
  </style>
</head>
<body>
  <div class="card">
    <h1>🌙 ${isEn ? "24/7 Cloud Bedtime Stories" : "Cài đặt Truyện Kể 24/7"}</h1>
    ${savedMsg ? `<div class="ok">${escapeHtml(savedMsg)}</div>` : ""}
    <form method="POST" action="${origin}/settings/${sub.instant_token}">
      <label>${isEn ? "Baby's name (optional)" : "Tên gọi thân mật của bé (tùy chọn)"}
        <input type="text" name="baby_name" value="${escapeHtml(sub.baby_name)}" placeholder="${isEn ? "e.g. Mia" : "VD: Bé Bông"}" />
      </label>
      <label>${isEn ? "Language" : "Ngôn ngữ truyện"}
        <select name="lang">
          <option value="vi" ${sub.lang === "vi" ? "selected" : ""}>🇻🇳 Tiếng Việt (Cam Của Bé)</option>
          <option value="en" ${sub.lang === "en" ? "selected" : ""}>🌍 English (BabyGuard AI)</option>
        </select>
      </label>
      <label>${isEn ? "Auto-send every night (even when PC is off)" : "Tự động gửi mỗi tối (kể cả khi tắt máy tính)"}
        <select name="auto_daily">
          <option value="1" ${sub.auto_daily ? "selected" : ""}>${isEn ? "✅ ON — Send 1 fresh story nightly" : "✅ BẬT — Gửi 1 truyện mới mỗi tối"}</option>
          <option value="0" ${!sub.auto_daily ? "selected" : ""}>${isEn ? "⏸ OFF — Only when I tap the button" : "⏸ TẮT — Chỉ gửi khi mình bấm nút"}</option>
        </select>
      </label>
      <label>${isEn ? "Nightly bedtime hour" : "Giờ gửi truyện mỗi tối"}
        <select name="bedtime_hour">
          ${["19:30", "20:00", "20:30", "21:00", "21:30"].map((h) => `<option value="${h}" ${sub.bedtime_hour === h ? "selected" : ""}>${h}</option>`).join("")}
        </select>
      </label>
      <button type="submit">${isEn ? "Save Settings" : "Lưu Cài Đặt"}</button>
    </form>
    <form method="POST" action="${origin}/settings/${sub.instant_token}" style="margin-top:14px;">
      <input type="hidden" name="action" value="delete" />
      <button type="submit" style="background:rgba(220,38,38,0.18);color:#fca5a5;border:1px solid rgba(248,113,113,0.45);font-size:14px;">
        ${isEn ? "🗑️ Permanently Delete My Telegram Data from Cloud" : "🗑️ Xóa vĩnh viễn dữ liệu Telegram khỏi Cloud"}
      </button>
    </form>
  </div>
</body></html>`;
}

export async function runScheduledDeliveries(env, nowDate = new Date(), origin = "https://babyguard-story-cloud.workers.dev", fetchImpl = fetch) {
  const list = await env.STORY_SUBSCRIBERS.list({ prefix: "sub:" });
  const results = [];
  for (const k of list.keys) {
    const raw = await env.STORY_SUBSCRIBERS.get(k.name);
    if (!raw) continue;
    const sub = JSON.parse(raw);
    if (!sub.auto_daily || !sub.bot_token || !sub.chat_id) continue;

    const tzHours = Number.isFinite(Number(sub.tz_offset_hours)) ? Number(sub.tz_offset_hours) : 7;
    const localMs = nowDate.getTime() + tzHours * 3600 * 1000;
    const local = new Date(localMs);
    const todayStr = local.toISOString().slice(0, 10);
    if (sub.last_auto_sent_date === todayStr) continue;

    const [th, tm] = String(sub.bedtime_hour || "20:30").split(":").map((n) => parseInt(n, 10));
    const curMins = local.getUTCHours() * 60 + local.getUTCMinutes();
    const tgtMins = (Number.isFinite(th) ? th : 20) * 60 + (Number.isFinite(tm) ? tm : 30);

    if (curMins >= tgtMins && curMins <= tgtMins + 30) {
      const story = pickNextStory(sub.lang, sub.sent_codes || []);
      if (!story) continue;
      const sendRes = await sendTelegramStory(sub, story, origin, fetchImpl);
      if (sendRes.ok) {
        sub.sent_codes = [...(sub.sent_codes || []), story.code].slice(-100);
        sub.last_auto_sent_date = todayStr;
        sub.total_sent = (sub.total_sent || 0) + 1;
        sub.updated_at = nowDate.toISOString();
        await env.STORY_SUBSCRIBERS.put(k.name, JSON.stringify(sub));
      }
      results.push({ chat_id: sub.chat_id, story_code: story.code, ok: sendRes.ok });
    }
  }
  return results;
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const origin = env.PUBLIC_ORIGIN || url.origin;

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: JSON_HEADERS });
    }

    if (url.pathname === "/health" || url.pathname === "/") {
      const vi = STORIES.filter((s) => s.lang === "vi").length;
      const en = STORIES.filter((s) => s.lang === "en").length;
      return new Response(
        JSON.stringify({ ok: true, service: "BabyGuard Cloud Story Vault (Cloudflare Workers)", stories_vi: vi, stories_en: en }),
        { headers: JSON_HEADERS }
      );
    }

    // 1. Register / sync customer's existing Telegram bot from BabyGuard PC app
    if (url.pathname === "/api/subscribe" && request.method === "POST") {
      const body = await request.json();
      const botToken = String(body.bot_token || "").trim();
      const chatId = String(body.chat_id || "").trim();
      if (!botToken || !chatId) {
        return new Response(JSON.stringify({ ok: false, error: "Missing bot_token or chat_id" }), { status: 400, headers: JSON_HEADERS });
      }

      const subKey = `sub:${chatId}`;
      const existingRaw = await env.STORY_SUBSCRIBERS.get(subKey);
      const existing = existingRaw ? JSON.parse(existingRaw) : null;
      const instantToken = existing?.instant_token || randomToken(32);

      const sub = {
        chat_id: chatId,
        bot_token: botToken,
        instant_token: instantToken,
        baby_name: String(body.baby_name ?? existing?.baby_name ?? "").trim(),
        lang: String(body.lang || existing?.lang || "vi").toLowerCase().startsWith("en") ? "en" : "vi",
        bedtime_hour: String(body.bedtime_hour || existing?.bedtime_hour || "20:30"),
        tz_offset_hours: body.tz_offset_hours !== undefined ? Number(body.tz_offset_hours) : (existing?.tz_offset_hours ?? 7),
        auto_daily: body.auto_daily !== undefined ? Boolean(body.auto_daily) : (existing?.auto_daily ?? true),
        sent_codes: existing?.sent_codes || [],
        last_auto_sent_date: existing?.last_auto_sent_date || "",
        total_sent: existing?.total_sent || 0,
        updated_at: new Date().toISOString(),
      };

      await env.STORY_SUBSCRIBERS.put(subKey, JSON.stringify(sub));
      await env.STORY_SUBSCRIBERS.put(`tok:${instantToken}`, subKey);

      let firstStory = null;
      const sendNow = body.send_story_now !== false;
      if (sendNow) {
        const story = pickNextStory(sub.lang, sub.sent_codes);
        if (story) {
          const sendRes = await sendTelegramStory(sub, story, origin);
          if (sendRes.ok) {
            sub.sent_codes = [...sub.sent_codes, story.code].slice(-100);
            sub.total_sent += 1;
            await env.STORY_SUBSCRIBERS.put(subKey, JSON.stringify(sub));
          }
          firstStory = { story_code: story.code, title: story.title, sent: sendRes.ok };
        }
      }

      return new Response(
        JSON.stringify({
          ok: true,
          instant_url: `${origin}/instant/${instantToken}`,
          settings_url: `${origin}/settings/${instantToken}`,
          first_story: firstStory,
        }),
        { headers: JSON_HEADERS }
      );
    }

    // 2. 1-Tap Instant Story Button (works 24/7 even when home PC AND Mac mini are OFF!)
    if (url.pathname.startsWith("/instant/")) {
      const token = url.pathname.replace("/instant/", "").trim();
      const subKey = await env.STORY_SUBSCRIBERS.get(`tok:${token}`);
      if (!subKey) return new Response("Invalid or expired story link.", { status: 404 });
      const raw = await env.STORY_SUBSCRIBERS.get(subKey);
      if (!raw) return new Response("Subscriber not found.", { status: 404 });
      const sub = JSON.parse(raw);

      const story = pickNextStory(sub.lang, sub.sent_codes);
      const sendRes = await sendTelegramStory(sub, story, origin);
      if (sendRes.ok) {
        sub.sent_codes = [...(sub.sent_codes || []), story.code].slice(-100);
        sub.total_sent = (sub.total_sent || 0) + 1;
        sub.updated_at = new Date().toISOString();
        await env.STORY_SUBSCRIBERS.put(subKey, JSON.stringify(sub));
      }
      return new Response(renderStoryHtmlPage(story, sub, origin, sendRes.ok), {
        headers: { "Content-Type": "text/html; charset=utf-8" },
      });
    }

    // 3. Settings page (change bedtime hour, toggle nightly auto-story, switch VI/EN)
    if (url.pathname.startsWith("/settings/")) {
      const token = url.pathname.replace("/settings/", "").trim();
      const subKey = await env.STORY_SUBSCRIBERS.get(`tok:${token}`);
      if (!subKey) return new Response("Invalid settings link.", { status: 404 });
      const raw = await env.STORY_SUBSCRIBERS.get(subKey);
      if (!raw) return new Response("Subscriber not found.", { status: 404 });
      const sub = JSON.parse(raw);

      let savedMsg = "";
      if (request.method === "POST") {
        const fd = await request.formData();
        if (String(fd.get("action") || "") === "delete") {
          await env.STORY_SUBSCRIBERS.delete(subKey);
          await env.STORY_SUBSCRIBERS.delete(`tok:${token}`);
          const msg = sub.lang === "en"
            ? "✅ Your Telegram token and Chat ID have been permanently deleted from Cloudflare Cloud."
            : "✅ Toàn bộ Telegram Bot Token và Chat ID của bạn đã được xóa vĩnh viễn khỏi Cloud.";
          return new Response(`<!doctype html><meta charset="utf-8"><body style="font-family:sans-serif;background:#0b201a;color:#f7f4ec;padding:32px;text-align:center;"><h2>${msg}</h2></body>`, {
            headers: { "Content-Type": "text/html; charset=utf-8" },
          });
        }
        sub.baby_name = String(fd.get("baby_name") || "").trim();
        sub.lang = String(fd.get("lang") || "vi") === "en" ? "en" : "vi";
        sub.auto_daily = String(fd.get("auto_daily") || "1") === "1";
        sub.bedtime_hour = String(fd.get("bedtime_hour") || "20:30");
        sub.updated_at = new Date().toISOString();
        await env.STORY_SUBSCRIBERS.put(subKey, JSON.stringify(sub));
        savedMsg = sub.lang === "en" ? "✅ Settings saved!" : "✅ Đã lưu cài đặt thành công!";
      }
      return new Response(renderSettingsHtmlPage(sub, origin, savedMsg), {
        headers: { "Content-Type": "text/html; charset=utf-8" },
      });
    }

    return new Response(JSON.stringify({ ok: false, error: "Not found" }), { status: 404, headers: JSON_HEADERS });
  },

  async scheduled(event, env, ctx) {
    const origin = env.PUBLIC_ORIGIN || "https://babyguard-story-cloud.workers.dev";
    ctx.waitUntil(runScheduledDeliveries(env, new Date(event.scheduledTime || Date.now()), origin));
  },
};
