import assert from "node:assert/strict";
import worker, { pickNextStory, runScheduledDeliveries } from "./src/index.js";

function makeMemoryKV() {
  const store = new Map();
  return {
    async get(k) { return store.has(k) ? store.get(k) : null; },
    async put(k, v) { store.set(k, String(v)); },
    async list({ prefix = "" } = {}) {
      return { keys: [...store.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({ name })) };
    },
  };
}

async function main() {
  const env = { STORY_SUBSCRIBERS: makeMemoryKV(), PUBLIC_ORIGIN: "https://stories.babyguard.site" };
  const sent = [];
  globalThis.fetch = async (url, opts) => {
    sent.push({ url, body: JSON.parse(opts.body) });
    return { ok: true, status: 200, async json() { return { ok: true }; } };
  };

  // 1. Health check
  const hRes = await worker.fetch(new Request("https://stories.babyguard.site/health"), env);
  const hData = await hRes.json();
  assert.equal(hData.ok, true);
  assert.equal(hData.stories_vi, 12);
  assert.equal(hData.stories_en, 6);

  // 2. Subscribe immediately saves & sends Story #1 with 1-tap offline button
  const subRes = await worker.fetch(
    new Request("https://stories.babyguard.site/api/subscribe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        bot_token: "123456:FAKE_TOKEN",
        chat_id: "888001",
        baby_name: "Bé Bông",
        lang: "vi",
        bedtime_hour: "20:30",
        tz_offset_hours: 7,
      }),
    }),
    env
  );
  const subData = await subRes.json();
  assert.equal(subData.ok, true);
  assert.equal(subData.first_story.story_code, "vi_01");
  assert.equal(subData.first_story.sent, true);
  assert.equal(sent.length, 1);
  assert.ok(sent[0].body.reply_markup.inline_keyboard[0][0].url.includes("/instant/"));

  // 3. Tapping 1-tap /instant/:token delivers 11 more unique VI stories (12 total, zero repeats!)
  for (let i = 0; i < 11; i++) {
    const r = await worker.fetch(new Request(subData.instant_url), env);
    assert.equal(r.status, 200);
  }
  assert.equal(sent.length, 12);
  const stored = JSON.parse(await env.STORY_SUBSCRIBERS.get("sub:888001"));
  assert.equal(new Set(stored.sent_codes).size, 12);

  // 4. Cron trigger at 20:35 VN (13:35 UTC) fires once & prevents same-day duplicate
  const fakeUtc = new Date("2026-12-16T13:35:00Z");
  const c1 = await runScheduledDeliveries(env, fakeUtc, "https://stories.babyguard.site", globalThis.fetch);
  assert.equal(c1.length, 1);
  assert.equal(c1[0].ok, true);
  const c2 = await runScheduledDeliveries(env, fakeUtc, "https://stories.babyguard.site", globalThis.fetch);
  assert.equal(c2.length, 0);

  console.log("ALL CLOUDFLARE WORKER TESTS PASSED 100%!");
}

main();
