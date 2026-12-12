// AURA HUD. All dynamic text goes through textContent (never innerHTML).
(() => {
  const $ = (id) => document.getElementById(id);
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const session = crypto.randomUUID().replace(/-/g, '');

  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };

  const api = async (path, opts = {}) => {
    const r = await fetch('/api' + path, { headers: { 'content-type': 'application/json' }, ...opts });
    if (!r.ok) {
      let detail = r.statusText;
      try { detail = (await r.json()).detail || detail; } catch (_) {}
      throw new Error(detail);
    }
    return r.json();
  };

  // ------------------------------------------------------------ orb
  const orb = (() => {
    const c = $('orb'), ctx = c.getContext('2d');
    const COOL = [53, 224, 255], WARM = [255, 179, 71];
    const LEVEL = { idle: 0.3, thinking: 1, speaking: 0.65 };
    let energy = 0.3, target = 0.3, warm = 0, warmTarget = 0, t = 0;

    const mix = (a, b, k) => a.map((v, i) => Math.round(v + (b[i] - v) * k));
    const rgba = (col, a) => `rgba(${col[0]},${col[1]},${col[2]},${a})`;

    function ring(cx, cy, r, width, dash, rot, col, alpha) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(rot);
      ctx.setLineDash(dash);
      ctx.lineWidth = width;
      ctx.strokeStyle = rgba(col, alpha);
      ctx.beginPath();
      ctx.arc(0, 0, r, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    function draw() {
      const w = c.width, cx = w / 2, cy = w / 2;
      const col = mix(COOL, WARM, warm);
      ctx.clearRect(0, 0, w, w);

      // soft glow
      const pulse = 1 + Math.sin(t * 2.2) * 0.05 * (0.4 + energy);
      const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, w * 0.36 * pulse);
      g.addColorStop(0, rgba([255, 255, 255], 0.95));
      g.addColorStop(0.12, rgba(col, 0.85));
      g.addColorStop(0.45, rgba(col, 0.18 + energy * 0.12));
      g.addColorStop(1, rgba(col, 0));
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(cx, cy, w * 0.36 * pulse, 0, Math.PI * 2);
      ctx.fill();

      // tick ring
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(-t * 0.12);
      for (let i = 0; i < 72; i++) {
        const a = (i / 72) * Math.PI * 2, long = i % 6 === 0;
        const r1 = w * 0.455, r2 = r1 - (long ? 14 : 6);
        ctx.strokeStyle = rgba(col, long ? 0.7 : 0.28);
        ctx.lineWidth = long ? 2 : 1;
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.moveTo(Math.cos(a) * r1, Math.sin(a) * r1);
        ctx.lineTo(Math.cos(a) * r2, Math.sin(a) * r2);
        ctx.stroke();
      }
      ctx.restore();

      // rotating segmented rings
      ring(cx, cy, w * 0.40, 2, [90, 40, 8, 40], t * 0.5 * (1 + energy), col, 0.75);
      ring(cx, cy, w * 0.34, 3, [160, 60], -t * 0.8 * (1 + energy), col, 0.55);
      ring(cx, cy, w * 0.27, 1.5, [4, 10], t * 1.4 * (1 + energy), col, 0.6);
      ring(cx, cy, w * 0.20, 2, [50, 30, 12, 30], -t * 1.9 * (1 + energy), col, 0.8);

      // orbiting particles while working
      if (energy > 0.45) {
        const n = 7;
        for (let i = 0; i < n; i++) {
          const a = t * 2.2 + (i / n) * Math.PI * 2, r = w * (0.27 + 0.1 * Math.sin(t * 1.3 + i));
          ctx.fillStyle = rgba(col, 0.9 * Math.min(1, (energy - 0.45) * 2));
          ctx.beginPath();
          ctx.arc(cx + Math.cos(a) * r, cy + Math.sin(a) * r, 3, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }

    function frame() {
      t += 0.016;
      energy += (target - energy) * 0.06;
      warm += (warmTarget - warm) * 0.06;
      draw();
      requestAnimationFrame(frame);
    }

    const label = { idle: 'STANDING BY', thinking: 'PROCESSING', speaking: 'RESPONDING' };
    const api = {
      set(state) {
        target = LEVEL[state];
        warmTarget = state === 'thinking' ? 1 : 0;
        $('stateLabel').textContent = label[state];
        $('stateLabel').classList.toggle('thinking', state === 'thinking');
        if (reduce) { energy = target; warm = warmTarget; draw(); }
      },
    };
    if (reduce) draw(); else requestAnimationFrame(frame);
    return api;
  })();

  // ------------------------------------------------------------ clock + status
  function tick() {
    const d = new Date();
    $('clock').textContent = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
    $('date').textContent = d.toLocaleDateString([], { weekday: 'short', day: '2-digit', month: 'short' }).toUpperCase();
  }
  tick();
  setInterval(tick, 1000);

  async function loadStatus() {
    const box = $('status');
    box.replaceChildren();
    try {
      const s = await (await fetch('/health')).json();
      const claude = s.claude.credentials !== 'none';
      const local = s.local.ollama_running && s.local.model_pulled;
      box.append(
        el('span', `CLAUDE ${claude ? 'ONLINE' : 'NO KEY'}`, claude ? 'ok' : 'bad'),
        el('span', `LOCAL ${local ? 'ONLINE' : 'OFFLINE'}`, local ? 'ok' : 'bad'),
      );
    } catch (_) {
      box.append(el('span', 'SERVER OFFLINE', 'bad'));
    }
  }

  // ------------------------------------------------------------ transcript
  function typeInto(node, text) {
    if (reduce || text.length > 1500) { node.textContent = text; return Promise.resolve(); }
    return new Promise((done) => {
      let i = 0;
      const step = () => {
        i = Math.min(text.length, i + Math.max(2, Math.ceil(text.length / 160)));
        node.textContent = text.slice(0, i);
        $('log').scrollTop = $('log').scrollHeight;
        i < text.length ? requestAnimationFrame(step) : done();
      };
      step();
    });
  }

  function addMsg(role, text, meta) {
    const m = el('div', undefined, 'msg ' + role);
    m.appendChild(el('span', role === 'user' ? 'YOU' : 'AURA', 'who'));
    const body = el('span', text);
    m.appendChild(body);
    if (meta) m.appendChild(el('span', meta, 'meta'));
    $('log').appendChild(m);
    $('log').scrollTop = $('log').scrollHeight;
    return { m, body };
  }

  $('form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const text = $('msg').value.trim();
    if (!text) return;
    $('msg').value = '';
    addMsg('user', text);
    const wait = addMsg('ai', '…');
    $('send').disabled = true;
    orb.set('thinking');
    try {
      const out = await api('/chat', {
        method: 'POST',
        body: JSON.stringify({ message: text, session_id: session, local_only: $('local').checked }),
      });
      const tools = out.tool_calls.map((c) => c.tool).join(', ');
      wait.m.querySelector('.meta')?.remove();
      wait.m.appendChild(el('span', `${out.route === 'local' ? 'LOCAL MODEL' : 'CLAUDE'}${tools ? ' · ' + tools : ''}`, 'meta'));
      orb.set('speaking');
      await typeInto(wait.body, out.reply);
    } catch (err) {
      wait.m.classList.add('err');
      wait.body.textContent = 'Error: ' + err.message;
    } finally {
      $('send').disabled = false;
      orb.set('idle');
      $('msg').focus();
      refreshAll();
    }
  });

  // ------------------------------------------------------------ approvals
  async function loadApprovals() {
    const list = await api('/approvals');
    const box = $('approvals');
    box.replaceChildren();
    $('apCount').textContent = list.length;
    $('apCount').classList.toggle('on', list.length > 0);
    $('apPanel').classList.toggle('hot', list.length > 0);
    if (!list.length) { box.className = 'empty'; box.textContent = 'ALL CLEAR'; return; }
    box.className = '';
    list.forEach((a) => {
      const card = el('div', undefined, 'approval');
      card.appendChild(el('div', a.summary));
      const row = el('div', undefined, 'row');
      const yes = el('button', 'APPROVE', 'yes');
      const no = el('button', 'REJECT', 'no');
      const act = (kind) => async () => {
        yes.disabled = no.disabled = true;
        try { await api(`/approvals/${a.id}/${kind}`, { method: 'POST' }); } catch (e) { alert(e.message); }
        refreshAll();
      };
      yes.onclick = act('approve');
      no.onclick = act('reject');
      row.append(yes, no);
      card.appendChild(row);
      box.appendChild(card);
    });
  }

  // ------------------------------------------------------------ memory
  async function loadMemory() {
    const items = await api('/memory');
    const ul = $('memory');
    ul.replaceChildren();
    items.forEach((m) => {
      const li = el('li');
      const left = el('span', m.text);
      if (m.sensitivity === 'private') left.appendChild(el('span', 'PRIVATE', 'tag'));
      const x = el('button', '✕', 'x');
      x.title = 'Delete';
      x.onclick = async () => { await api('/memory/' + m.id, { method: 'DELETE' }); loadMemory(); };
      li.append(left, x);
      ul.appendChild(li);
    });
    if (!items.length) ul.appendChild(el('li', 'NO MEMORIES STORED', 'empty'));
  }
  $('memForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const t = $('memText').value.trim();
    if (!t) return;
    $('memText').value = '';
    await api('/memory', { method: 'POST', body: JSON.stringify({ text: t }) });
    loadMemory();
  });

  // ------------------------------------------------------------ schedule
  async function loadEvents() {
    const now = new Date();
    const end = new Date(now.getTime() + 7 * 864e5);
    const iso = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 19);
    const items = await api(`/events?start=${iso(now)}&end=${iso(end)}`);
    const ul = $('events');
    ul.replaceChildren();
    items.forEach((ev) => {
      const when = new Date(ev.start).toLocaleString([], { weekday: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).toUpperCase();
      const li = el('li');
      li.append(el('span', ev.title), el('span', when, 'when'));
      ul.appendChild(li);
    });
    if (!items.length) ul.appendChild(el('li', 'NOTHING SCHEDULED', 'empty'));
  }

  // ------------------------------------------------------------ transmissions
  async function loadAudit() {
    const rows = (await api('/audit?limit=100')).filter((r) => r.event === 'cloud_request').slice(-6).reverse();
    const ul = $('audit');
    ul.replaceChildren();
    rows.forEach((r) => {
      const msgs = (r.sent_to_cloud && r.sent_to_cloud.messages) || [];
      const last = msgs.filter((m) => m.role === 'user' && typeof m.content === 'string').pop();
      const li = el('li');
      li.append(el('span', last ? last.content.slice(0, 70) : '(tool results)', 'tx'), el('span', r.ts.slice(11, 16), 'when'));
      ul.appendChild(li);
    });
    if (!rows.length) ul.appendChild(el('li', 'NOTHING TRANSMITTED', 'empty'));
  }
  $('auditBtn').onclick = loadAudit;

  function refreshAll() {
    loadApprovals().catch(() => {});
    loadMemory().catch(() => {});
    loadEvents().catch(() => {});
    loadAudit().catch(() => {});
  }

  orb.set('idle');
  loadStatus();
  refreshAll();
  $('msg').focus();
})();
