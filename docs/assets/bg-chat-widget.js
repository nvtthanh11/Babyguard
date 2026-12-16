/* BabyGuard AI Global Support Widget (100% English, USD pricing, isolated workspace ws_29d5e2a56c) */
(function () {
  if (document.getElementById('bg-ai-widget')) return;
  const API_URL = 'https://bot.sharethings.top/api/widget/ws_29d5e2a56c/message';
  let vid = localStorage.getItem('bg_ai_vid');
  if (!vid) {
    vid = 'bg_' + Math.random().toString(36).slice(2, 10);
    localStorage.setItem('bg_ai_vid', vid);
  }

  function linkify(text) {
    const esc = String(text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    return esc.replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener" style="color:#2f5d50;font-weight:600;text-decoration:underline;word-break:break-all;">$1</a>');
  }

  const root = document.createElement('div');
  root.id = 'bg-ai-widget';
  root.style.cssText = 'position:fixed;bottom:20px;right:20px;z-index:99999;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;';

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.setAttribute('aria-label', 'Ask BabyGuard AI Support');
  btn.innerHTML = '💬 Ask BabyGuard AI';
  btn.style.cssText = 'background:#2f5d50;color:#fdfbf7;border:none;border-radius:99px;padding:12px 18px;font-weight:700;font-size:14px;cursor:pointer;box-shadow:0 10px 26px rgba(47,93,80,0.35);';

  const box = document.createElement('div');
  box.style.cssText = 'display:none;width:345px;max-width:calc(100vw - 28px);height:460px;background:#fdfbf7;color:#1f2937;border:1px solid #dfd7c8;border-radius:16px;box-shadow:0 18px 42px rgba(31,41,55,0.22);overflow:hidden;flex-direction:column;margin-bottom:10px;';
  box.innerHTML = `
    <div style="background:#2f5d50;color:#fdfbf7;padding:12px 14px;display:flex;justify-content:space-between;align-items:center;">
      <div>
        <strong style="font-size:14px;">BabyGuard AI Assistant</strong>
        <div style="font-size:11.5px;opacity:.9;">100% Local Baby Monitor · Instant Answers</div>
      </div>
      <button type="button" id="bg-ai-close" style="background:none;border:none;color:#fdfbf7;font-size:18px;cursor:pointer;">✕</button>
    </div>
    <div id="bg-ai-msgs" style="flex:1;overflow-y:auto;padding:12px;display:flex;flex-direction:column;gap:8px;font-size:13px;line-height:1.5;">
      <div style="background:#fff;border:1px solid #e6dfd3;padding:9px 12px;border-radius:12px;max-width:88%;">Hi there! 👋 Ask me anything about BabyGuard AI — compatible Wi-Fi cameras, 60-second setup, 100% local privacy, or our Free Forever &amp; Pro plans.</div>
    </div>
    <div style="display:flex;flex-wrap:wrap;gap:6px;padding:6px 12px;background:#f5f0e6;border-top:1px solid #e6dfd3;">
      <button type="button" data-q="How much is BabyGuard AI pricing and free trial?" style="background:#fff;color:#2f5d50;border:1px solid #d5ccb8;border-radius:99px;padding:4px 10px;font-size:11.5px;cursor:pointer;">Pricing &amp; Free Trial?</button>
      <button type="button" data-q="Which Wi-Fi cameras are supported?" style="background:#fff;color:#2f5d50;border:1px solid #d5ccb8;border-radius:99px;padding:4px 10px;font-size:11.5px;cursor:pointer;">Supported cameras?</button>
      <button type="button" data-q="How to install setup guide with screenshots?" style="background:#fff;color:#2f5d50;border:1px solid #d5ccb8;border-radius:99px;padding:4px 10px;font-size:11.5px;cursor:pointer;">Setup guide?</button>
    </div>
    <form id="bg-ai-form" style="display:flex;gap:6px;padding:10px;border-top:1px solid #e6dfd3;background:#fff;">
      <input id="bg-ai-in" type="text" placeholder="Ask about setup, cameras, pricing..." style="flex:1;padding:8px 11px;border:1px solid #d5ccb8;border-radius:8px;font-size:13px;">
      <button type="submit" style="background:#2f5d50;color:#fff;border:none;border-radius:8px;padding:8px 13px;font-weight:700;cursor:pointer;">Send</button>
    </form>
  `;

  root.appendChild(box);
  root.appendChild(btn);
  document.body.appendChild(root);

  btn.addEventListener('click', () => { box.style.display = box.style.display === 'none' ? 'flex' : 'none'; });
  box.querySelector('#bg-ai-close').addEventListener('click', () => { box.style.display = 'none'; });

  const msgs = box.querySelector('#bg-ai-msgs');
  const inp = box.querySelector('#bg-ai-in');

  function addMsg(text, isUser) {
    const d = document.createElement('div');
    if (isUser) {
      d.textContent = text;
      d.style.cssText = 'align-self:flex-end;background:#2f5d50;color:#fff;padding:8px 12px;border-radius:12px;max-width:86%;white-space:pre-wrap;';
    } else {
      d.innerHTML = linkify(text);
      d.style.cssText = 'align-self:flex-start;background:#fff;border:1px solid #e6dfd3;color:#1f2937;padding:9px 12px;border-radius:12px;max-width:90%;white-space:pre-wrap;';
    }
    msgs.appendChild(d);
    msgs.scrollTop = msgs.scrollHeight;
  }

  async function sendQuestion(text) {
    const q = (text || '').trim();
    if (!q) return;
    addMsg(q, true);
    const typing = document.createElement('div');
    typing.textContent = 'Typing...';
    typing.style.cssText = 'align-self:flex-start;font-size:12px;color:#57636c;font-style:italic;';
    msgs.appendChild(typing);
    msgs.scrollTop = msgs.scrollHeight;
    try {
      const r = await fetch(API_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ visitor_id: vid, visitor_name: 'BabyGuard Visitor', text: q }),
      });
      const data = await r.json();
      typing.remove();
      if (data.bubbles && data.bubbles.length) {
        data.bubbles.forEach((b) => addMsg(b, false));
      } else {
        addMsg('Please see our illustrated setup guide at https://babyguard.site/guide.html or email nvtthanh11@gmail.com!', false);
      }
    } catch {
      typing.remove();
      addMsg('Connection temporarily unavailable. Check our setup guide at https://babyguard.site/guide.html or email nvtthanh11@gmail.com.', false);
    }
  }

  box.querySelector('#bg-ai-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const val = inp.value;
    inp.value = '';
    sendQuestion(val);
  });
  box.querySelectorAll('[data-q]').forEach((c) => {
    c.addEventListener('click', () => sendQuestion(c.getAttribute('data-q')));
  });
})();
