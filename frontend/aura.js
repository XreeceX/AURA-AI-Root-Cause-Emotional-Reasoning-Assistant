// AURA HUD. All dynamic text goes through textContent (never innerHTML).
(() => {
  const $ = (id) => document.getElementById(id);
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  // The conversation id survives reloads, so the transcript comes back (see restoreChat below).
  const newId = () => crypto.randomUUID().replace(/-/g, '');
  let session = localStorage.getItem('aura.session') || newId();
  localStorage.setItem('aura.session', session);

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
    const COLORS = { idle: [53, 224, 255], speaking: [53, 224, 255], thinking: [255, 179, 71], paused: [255, 93, 108], listening: [61, 255, 166] };
    const LEVEL = { idle: 0.3, thinking: 1, speaking: 0.65, paused: 0.05, listening: 0.85 };
    let energy = 0.3, target = 0.3, t = 0;
    let cur = COLORS.idle.slice(), curTarget = COLORS.idle;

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
      const col = cur.map(Math.round);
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
      cur = cur.map((v, i) => v + (curTarget[i] - v) * 0.06);
      draw();
      requestAnimationFrame(frame);
    }

    const label = { idle: 'STANDING BY', thinking: 'PROCESSING', speaking: 'RESPONDING', paused: 'PAUSED', listening: 'LISTENING' };
    let state = 'idle', paused = false;
    const api = {
      // The kill switch overrides every other state until it is released.
      set(next) {
        state = next;
        const shown = paused ? 'paused' : state;
        target = LEVEL[shown];
        curTarget = COLORS[shown];
        $('stateLabel').textContent = label[shown];
        $('stateLabel').classList.toggle('thinking', shown === 'thinking');
        $('stateLabel').classList.toggle('paused', shown === 'paused');
        $('stateLabel').classList.toggle('listening', shown === 'listening');
        if (reduce) { energy = target; cur = curTarget.slice(); draw(); }
      },
      setPaused(value) { paused = value; api.set(state); },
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
        el('span', `WEB LOOKUPS ${s.web_lookups ? 'ON' : 'OFF'}`, s.web_lookups ? 'warn' : ''),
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
        // setTimeout, not requestAnimationFrame: browsers pause rAF in background tabs and the reply would stall
        i < text.length ? setTimeout(step, 16) : done();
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

  // ------------------------------------------------------------ voice (all on this machine)
  let recorder = null, chunks = [];

  async function toggleMic() {
    if (recorder) { recorder.stop(); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (e) { addMsg('ai', 'Microphone unavailable: ' + e.message).m.classList.add('err'); return; }
    chunks = [];
    const rec = recorder = new MediaRecorder(stream);
    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());  // release the microphone immediately
      recorder = null;
      $('mic').classList.remove('on');
      const blob = new Blob(chunks, { type: rec.mimeType || 'audio/webm' });
      orb.set('thinking');
      try {
        const r = await fetch('/api/voice/transcribe', { method: 'POST', headers: { 'content-type': blob.type }, body: blob });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || r.statusText);
        if (j.text) { $('msg').value = j.text; $('form').requestSubmit(); }
        else addMsg('ai', 'I did not hear anything.');
      } catch (e) {
        addMsg('ai', 'Voice: ' + e.message).m.classList.add('err');
      }
      orb.set('idle');
    };
    rec.start();
    $('mic').classList.add('on');
    orb.set('listening');
  }
  $('mic').onclick = toggleMic;
  document.addEventListener('keydown', (e) => { if (e.ctrlKey && e.key.toLowerCase() === 'm') { e.preventDefault(); toggleMic(); } });
  if (!navigator.mediaDevices || !window.MediaRecorder) $('mic').disabled = true;

  // Spoken replies use ONLY on-device voices: some browser voices stream your text to an online service.
  const localVoice = () => (window.speechSynthesis ? speechSynthesis.getVoices().find((v) => v.localService) : null);
  function speak(text) {
    const v = localVoice();
    if (!$('speak').checked || !v) return;
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.slice(0, 1200));
    u.voice = v;
    speechSynthesis.speak(u);
  }
  function checkSpeakSupport() {
    const ok = !!localVoice();
    $('speak').disabled = !ok;
    $('speakWrap').title = ok ? 'Read replies aloud using an on-device voice' : 'No on-device voice found; spoken replies are off so your text is never sent to an online voice.';
  }
  if (window.speechSynthesis) { speechSynthesis.onvoiceschanged = checkSpeakSupport; checkSpeakSupport(); } else { $('speak').disabled = true; }

  // Reads /api/chat/stream (server-sent events). Resolves with the final result, rejects on an error event.
  async function streamChat(message, onEvent) {
    const r = await fetch('/api/chat/stream', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ message, session_id: session, local_only: $('local').checked }),
    });
    if (!r.ok || !r.body) throw new Error(r.statusText || 'request failed');
    const reader = r.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '', result = null;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf('\n\n')) >= 0) {
        const line = buffer.slice(0, cut).trim();
        buffer = buffer.slice(cut + 2);
        if (!line.startsWith('data: ')) continue;
        const ev = JSON.parse(line.slice(6));
        if (ev.type === 'error') throw new Error(ev.detail);
        if (ev.type === 'done') result = ev; else onEvent(ev);
      }
    }
    if (!result) throw new Error('connection closed before a reply arrived');
    return result;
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
      const out = await streamChat(text, (ev) => {
        // live progress: which brain, which step, which tool
        const label = ev.type === 'route' ? (ev.route === 'local' ? 'Private: staying on this machine' : 'Using Claude')
          : ev.type === 'tool' ? `Using ${ev.name.replace(/_/g, ' ')}`
          : ev.type === 'step' ? ev.text : null;
        if (label) wait.body.textContent = label + '…';
      });
      const tools = out.tool_calls.map((c) => c.tool).join(', ');
      wait.m.querySelector('.meta')?.remove();
      wait.m.appendChild(el('span', `${out.route === 'local' ? 'LOCAL MODEL' : 'CLAUDE'}${tools ? ' · ' + tools : ''}`, 'meta'));
      orb.set('speaking');
      speak(out.reply);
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

  async function restoreChat() {
    try {
      const rows = await api('/chat/history?session_id=' + encodeURIComponent(session));
      rows.forEach((r) => addMsg(r.role === 'user' ? 'user' : 'ai', r.text, r.role === 'user' ? null : (r.route === 'local' ? 'LOCAL MODEL' : 'CLAUDE')));
    } catch (_) { /* an empty transcript is fine */ }
  }
  $('newChat').onclick = () => {
    session = newId();
    localStorage.setItem('aura.session', session);
    $('log').replaceChildren();
  };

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
      const label = el('span', ev.title);
      label.appendChild(privToggle('event', ev));
      li.append(label, el('span', when, 'when'));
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

  // A small toggle that marks an item private: its text is then never shown to Claude.
  function privToggle(kind, item) {
    const b = el('button', item.private ? 'PRIVATE' : 'PRIV', 'tag ' + (item.private ? 'private' : 'off'));
    b.type = 'button';
    b.title = item.private ? 'Private: never shown to Claude. Click to clear.' : 'Click to mark private (hide from Claude)';
    b.onclick = async () => {
      await api(`/private/${kind}/${item.id}`, { method: 'POST', body: JSON.stringify({ private: !item.private }) });
      refreshAll();
    };
    return b;
  }

  // ------------------------------------------------------------ calendar import
  $('icsImport').onclick = () => $('icsFile').click();
  $('icsFile').onchange = async () => {
    const f = $('icsFile').files[0];
    $('icsFile').value = '';
    if (!f) return;
    try {
      const r = await api('/calendar/import', { method: 'POST', body: JSON.stringify({ ics: await f.text() }) });
      alert(`Imported ${r.added} events (${r.duplicates} already there, ${r.unsupported} with unsupported repeat rules, ${r.unreadable} unreadable).`);
    } catch (e) { alert('Import failed: ' + e.message); }
    loadEvents();
  };

  // ------------------------------------------------------------ briefing + reminders
  async function loadNotes() {
    const items = await api('/notifications');
    const box = $('notes');
    box.replaceChildren();
    if (!items.length) { box.className = 'empty'; box.textContent = 'NOTHING NEW'; return; }
    box.className = '';
    items.forEach((n) => {
      const card = el('div', undefined, 'note ' + n.kind);
      const head = el('div', undefined, 'nt');
      const dismiss = el('button', 'DISMISS');
      dismiss.onclick = async () => { await api(`/notifications/${n.id}/read`, { method: 'POST' }); loadNotes(); };
      head.append(el('span', n.title.toUpperCase()), dismiss);
      card.appendChild(head);
      if (n.body) card.appendChild(el('div', n.body, 'nb'));
      box.appendChild(card);
    });
  }
  $('briefBtn').onclick = async () => {
    $('briefBtn').disabled = true;
    orb.set('thinking');
    try { await api('/brief', { method: 'POST' }); } catch (e) { alert(e.message); }
    $('briefBtn').disabled = false;
    orb.set('idle');
    loadNotes();
  };

  // ------------------------------------------------------------ tasks
  async function loadTasks() {
    const items = await api('/tasks');
    const ul = $('tasks');
    ul.replaceChildren();
    const now = Date.now();
    items.forEach((t) => {
      const li = el('li');
      if (t.due && new Date(t.due).getTime() < now) li.classList.add('due');
      const done = el('button', '○', 'x');
      done.title = 'Mark done';
      done.onclick = async () => { await api(`/tasks/${t.id}/complete`, { method: 'POST' }); loadTasks(); };
      const label = el('span', t.title);
      label.appendChild(privToggle('task', t));
      li.append(done, label);
      if (t.due) li.appendChild(el('span', new Date(t.due).toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }).toUpperCase(), 'when'));
      ul.appendChild(li);
    });
    if (!items.length) ul.appendChild(el('li', 'NOTHING OPEN', 'empty'));
  }
  $('taskForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const t = $('taskText').value.trim();
    if (!t) return;
    $('taskText').value = '';
    await api('/tasks', { method: 'POST', body: JSON.stringify({ title: t }) });
    loadTasks();
  });

  // ------------------------------------------------------------ jobs
  async function loadJobs() {
    const items = (await api('/jobs')).filter((j) => !['rejected', 'withdrawn'].includes(j.status)).slice(0, 8);
    const ul = $('jobs');
    ul.replaceChildren();
    items.forEach((j) => {
      const li = el('li');
      const left = el('span', `${j.role} · ${j.company}`);
      left.appendChild(el('span', `${j.fit_score}%`, 'fit ' + (j.fit_score >= 60 ? '' : j.fit_score >= 30 ? 'mid' : 'low')));
      left.appendChild(privToggle('job', j));
      li.append(left, el('span', j.status, 'st'));
      ul.appendChild(li);
    });
    if (!items.length) ul.appendChild(el('li', 'NO JOBS TRACKED', 'empty'));
  }

  // ------------------------------------------------------------ spend + kill switch
  async function loadUsage() {
    const u = await api('/usage');
    const chip = $('spend');
    chip.textContent = `SPEND $${u.today.toFixed(2)} / $${u.daily_cap.toFixed(2)}`;
    chip.title = `Today. This month: $${u.month.toFixed(2)} of $${u.monthly_cap.toFixed(2)}`;
    chip.classList.toggle('warn', u.today >= u.daily_cap * 0.8 && u.today < u.daily_cap);
    chip.classList.toggle('over', u.today >= u.daily_cap || u.month >= u.monthly_cap);
    document.body.classList.toggle('paused', u.paused);
    $('kill').textContent = u.paused ? 'RESUME' : 'KILL SWITCH';
    orb.setPaused(u.paused);
  }
  $('kill').onclick = async () => {
    const paused = !document.body.classList.contains('paused');
    await api('/pause', { method: 'POST', body: JSON.stringify({ paused }) });
    loadUsage();
  };

  // ------------------------------------------------------------ drafts
  async function loadDrafts() {
    const list = await api('/drafts');
    const box = $('drafts');
    box.replaceChildren();
    $('drCount').textContent = list.length;
    if (!list.length) { box.className = 'empty'; box.textContent = 'NO DRAFTS'; return; }
    box.className = '';
    list.forEach((d) => {
      const card = el('div', undefined, 'draft');
      const to = el('div', `${d.kind.toUpperCase()} → ${d.recipient || '(no recipient)'}`, 'to');
      if (d.body !== d.original_body) to.appendChild(el('span', 'EDITED', 'edited'));
      card.appendChild(to);
      if (d.subject) card.appendChild(el('div', d.subject, 'subj'));
      const body = el('div', d.body, 'body');
      card.appendChild(body);
      const row = el('div', undefined, 'row');
      const edit = el('button', 'EDIT');
      const send = el('button', 'SEND…');
      const del = el('button', 'DISCARD', 'danger');
      send.title = 'Queues the send for your approval';
      edit.onclick = () => {
        const ta = el('textarea');
        ta.value = d.body;
        body.replaceWith(ta);
        row.replaceChildren();
        const save = el('button', 'SAVE');
        const cancel = el('button', 'CANCEL');
        save.onclick = async () => {
          try { await api('/drafts/' + d.id, { method: 'PUT', body: JSON.stringify({ body: ta.value }) }); } catch (e) { alert(e.message); }
          loadDrafts();
        };
        cancel.onclick = loadDrafts;
        row.append(save, cancel);
        ta.focus();
      };
      send.onclick = async () => {
        try { await api(`/drafts/${d.id}/send`, { method: 'POST' }); } catch (e) { alert(e.message); }
        refreshAll();
      };
      del.onclick = async () => { await api(`/drafts/${d.id}/discard`, { method: 'POST' }); loadDrafts(); };
      row.append(edit, send, del);
      card.appendChild(row);
      box.appendChild(card);
    });
  }

  function refreshAll() {
    loadUsage().catch(() => {});
    loadNotes().catch(() => {});
    loadTasks().catch(() => {});
    loadJobs().catch(() => {});
    loadDrafts().catch(() => {});
    loadApprovals().catch(() => {});
    loadMemory().catch(() => {});
    loadEvents().catch(() => {});
    loadAudit().catch(() => {});
  }

  orb.set('idle');
  loadStatus();
  refreshAll();
  restoreChat();
  setInterval(() => { loadNotes().catch(() => {}); loadUsage().catch(() => {}); }, 30000);  // pick up scheduler output
  $('msg').focus();
})();
