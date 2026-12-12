// AURA dashboard. All dynamic text goes through textContent (never innerHTML).
(() => {
  const $ = (id) => document.getElementById(id);
  const session = crypto.randomUUID().replace(/-/g, '');

  const api = async (path, opts = {}) => {
    const r = await fetch('/api' + path, {
      headers: { 'content-type': 'application/json' },
      ...opts,
    });
    if (!r.ok) {
      let detail = r.statusText;
      try { detail = (await r.json()).detail || detail; } catch (_) {}
      throw new Error(detail);
    }
    return r.json();
  };

  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };

  function addMsg(role, text, meta) {
    const m = el('div', text, 'msg ' + role);
    if (meta) m.appendChild(el('span', meta, 'meta'));
    $('log').appendChild(m);
    $('log').scrollTop = $('log').scrollHeight;
    return m;
  }

  // ---- chat ----
  $('form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const text = $('msg').value.trim();
    if (!text) return;
    $('msg').value = '';
    addMsg('user', text);
    const wait = addMsg('ai', '…');
    $('send').disabled = true;
    try {
      const out = await api('/chat', {
        method: 'POST',
        body: JSON.stringify({ message: text, session_id: session, local_only: $('local').checked }),
      });
      wait.remove();
      const tools = out.tool_calls.map((c) => c.tool).join(', ');
      addMsg('ai', out.reply, `${out.route === 'local' ? 'local model' : 'Claude'}${tools ? ' · used: ' + tools : ''}`);
    } catch (err) {
      wait.remove();
      addMsg('ai', 'Error: ' + err.message);
    } finally {
      $('send').disabled = false;
      refreshAll();
    }
  });

  // ---- approvals ----
  async function loadApprovals() {
    const list = await api('/approvals');
    const box = $('approvals');
    box.replaceChildren();
    $('apCount').textContent = list.length;
    $('apCount').classList.toggle('on', list.length > 0);
    if (!list.length) { box.textContent = 'Nothing waiting.'; return; }
    list.forEach((a) => {
      const card = el('div', undefined, 'approval');
      card.appendChild(el('div', a.summary));
      const row = el('div', undefined, 'row');
      const yes = el('button', 'Approve');
      const no = el('button', 'Reject', 'ghost');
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

  // ---- memory ----
  async function loadMemory() {
    const items = await api('/memory');
    const ul = $('memory');
    ul.replaceChildren();
    items.forEach((m) => {
      const li = el('li');
      const left = el('span', m.text);
      if (m.sensitivity === 'private') left.appendChild(el('span', 'private', 'tag private'));
      const x = el('button', '✕', 'x');
      x.title = 'Delete';
      x.onclick = async () => { await api('/memory/' + m.id, { method: 'DELETE' }); loadMemory(); };
      li.append(left, x);
      ul.appendChild(li);
    });
    if (!items.length) ul.appendChild(el('li', 'Nothing yet.'));
  }
  $('memForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const t = $('memText').value.trim();
    if (!t) return;
    $('memText').value = '';
    await api('/memory', { method: 'POST', body: JSON.stringify({ text: t }) });
    loadMemory();
  });

  // ---- events ----
  async function loadEvents() {
    const now = new Date();
    const end = new Date(now.getTime() + 7 * 864e5);
    const iso = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 19);
    const items = await api(`/events?start=${iso(now)}&end=${iso(end)}`);
    const ul = $('events');
    ul.replaceChildren();
    items.forEach((ev) => {
      const when = new Date(ev.start).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit', day: 'numeric', month: 'short' });
      ul.appendChild(el('li', `${when} — ${ev.title}`));
    });
    if (!items.length) ul.appendChild(el('li', 'No events.'));
  }

  // ---- audit: what was sent to Claude ----
  async function loadAudit() {
    const rows = (await api('/audit?limit=100')).filter((r) => r.event === 'cloud_request').slice(-5).reverse();
    const ul = $('audit');
    ul.replaceChildren();
    rows.forEach((r) => {
      const msgs = (r.sent_to_cloud && r.sent_to_cloud.messages) || [];
      const last = msgs.filter((m) => m.role === 'user' && typeof m.content === 'string').pop();
      ul.appendChild(el('li', `${r.ts.slice(11, 16)} → ${r.model}: “${last ? last.content.slice(0, 80) : '(tool results)'}”`));
    });
    if (!rows.length) ul.appendChild(el('li', 'Nothing sent yet.'));
  }
  $('auditBtn').onclick = loadAudit;

  async function loadStatus() {
    try {
      const s = await (await fetch('/health')).json();
      const claude = s.claude.credentials !== 'none' ? 'Claude ready' : 'Claude: no key';
      const local = s.local.model_pulled ? 'local model ready' : 'local model missing';
      const box = $('status');
      box.replaceChildren(
        el('span', claude, s.claude.credentials !== 'none' ? 'ok' : 'bad'),
        document.createTextNode(' · '),
        el('span', local, s.local.model_pulled ? 'ok' : 'bad'),
      );
    } catch (_) { $('status').textContent = 'server not reachable'; }
  }

  function refreshAll() {
    loadApprovals().catch(() => {});
    loadMemory().catch(() => {});
    loadEvents().catch(() => {});
    loadAudit().catch(() => {});
  }
  loadStatus();
  refreshAll();
})();
