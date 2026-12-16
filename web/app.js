'use strict';
(() => {
  const $ = (id) => document.getElementById(id);
  // Lo script di Telegram arriva quando arriva: non lo si aspetta, perché chi sei e i colori sono già nell'indirizzo.
  let tg = window.Telegram?.WebApp;
  const launch = new URLSearchParams(location.hash.slice(1));
  const initData = () => tg?.initData || launch.get('tgWebAppData') || '';
  const sdkLoaded = tg ? Promise.resolve() : new Promise((done) => { for (const name of ['load', 'error']) $('sdk').addEventListener(name, done); });
  try {
    for (const [name, color] of Object.entries(JSON.parse(launch.get('tgWebAppThemeParams') || '{}'))) {
      if (/^#[0-9a-f]{6}$/i.test(color)) document.documentElement.style.setProperty('--tg-theme-' + name.replace(/_/g, '-'), color);
    }
  } catch { /* senza colori si usano quelli di base */ }
  const POLL_MS = 5000;
  const PRESETS = [60, 120, 300, 600, 900, 1800, 3600];
  let token = '', state = null, offset = 0, openUnit = null, openWord = false, dragging = false, saving = false, confirming = false, touching = false;

  // Sempre textContent, mai HTML: i titoli degli annunci arrivano da internet.
  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      if (k === 'text') node.textContent = v;
      else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? '' : v);
    }
    node.append(...children.filter(c => c != null));
    return node;
  }
  // Testi che cambiano ogni secondo: si aggiorna solo il testo, senza ridisegnare sotto il dito.
  const live = (tag, text, props) => { const node = el(tag, { ...props, text: text() }); node.live = text; node.setAttribute('data-live', ''); return node; };
  const now = () => Date.now() / 1000 + offset;
  const clock = (ts) => {
    const d = new Date(ts * 1000), time = d.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
    return d.toDateString() === new Date().toDateString() ? time : d.toLocaleDateString('it-IT', { day: '2-digit', month: '2-digit' }) + ' ' + time;
  };
  const dur = (s) => s < 120 ? `${s} s` : s % 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s / 60} min`;
  const safeUrl = (u) => { try { const x = new URL(u); return x.protocol === 'https:' ? x.href : null; } catch { return null; } };
  function money(v, cur) {
    if (v == null) return 'n.d.';
    try { return new Intl.NumberFormat('it-IT', { style: 'currency', currency: cur || 'EUR' }).format(v); } catch { return `${v} ${cur || ''}`; }
  }

  let toastTimer;
  function toast(text, bad) {
    $('toast').textContent = text;
    $('toast').className = 'show' + (bad ? ' err' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $('toast').className = ''; }, 3000);
  }
  const ask = (text) => new Promise((done) => {
    if (!tg?.isVersionAtLeast?.('6.2')) { done(window.confirm(text)); return; }
    if (confirming) { done(false); return; }
    confirming = true;
    tg.showConfirm(text, (ok) => { confirming = false; done(ok); });
  });

  // Accesso
  class Locked extends Error {}
  function lock(title, text) {
    token = ''; state = null;
    closeSheet();
    $('app').hidden = true; $('lock').hidden = false;
    $('lock-title').textContent = title; $('lock-text').textContent = text;
  }
  async function login() {
    const res = await fetch('/api/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ init_data: initData() }),
    });
    if (!res.ok) return false;
    const data = await res.json();
    token = data.token;
    return data;
  }
  async function api(method, path, body, retried) {
    const res = await fetch(path, {
      method, cache: 'no-store',
      headers: { Authorization: 'Bearer ' + token, ...(method === 'GET' ? {} : { 'Content-Type': 'application/json' }) },
      body: method === 'GET' ? undefined : JSON.stringify(body || {}),
    });
    if (res.status === 401) {
      // Il bot può essersi riavviato: se l'apertura è recente la firma di Telegram vale ancora.
      if (!retried && await login()) return api(method, path, body, true);
      lock('Accesso scaduto', 'Chiudi questa finestra e riapri la dashboard dal bot.');
      throw new Locked();
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || 'Operazione non riuscita');
    return data;
  }
  async function act(fn, done) {
    if (saving) return;
    saving = true;
    try {
      const result = await fn();
      tg?.HapticFeedback?.notificationOccurred?.('success');
      if (done) toast(typeof done === 'function' ? done(result) : done);
    } catch (e) {
      if (!(e instanceof Locked)) toast(e instanceof TypeError ? 'Il bot non risponde' : e.message, true);
    } finally { saving = false; }
    await refresh();
  }

  // Stato delle fonti
  const market = (id) => state.markets.find(m => m.id === id);
  const group = (id) => state.groups.find(g => g.id === id);
  const isDown = (m) => ['blocked', 'error', 'quota'].includes(m.state);
  function next(g) {
    const on = g.markets.map(market).filter(m => m.enabled);
    if (!on.length) return 'spenta';
    if (state.paused) return 'in pausa';
    if (on.every(m => m.state === 'blocked' || m.state === 'quota')) return 'ferma';
    if (on.every(m => ['blocked', 'quota', 'idle'].includes(m.state))) return 'nessuna parola la usa';
    const left = g.next_cycle_at ? Math.round(g.next_cycle_at - now()) : 0;
    return left > 0 ? `tra ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}` : 'in corso';
  }
  function marketText(m) {
    if (!m.enabled) return 'Spenta';
    if (m.state === 'blocked') return `Bloccata dal sito (${m.blocked_status}). Riprova ${m.retry_at > now() ? 'alle ' + clock(m.retry_at) : 'a breve'}`;
    if (m.state === 'quota') return 'Quota finita' + (m.retry_at ? `, riprende alle ${clock(m.retry_at)}` : '');
    if (m.state === 'error') return `Errore, ${m.failures} tentativi falliti` + (m.next_try ? `. Riprova alle ${clock(m.next_try)}` : '');
    if (m.state === 'idle') return 'Accesa, ma nessuna parola la usa';
    return m.state === 'waiting' ? 'In attesa del primo controllo' : `Risponde, controllata alle ${clock(m.last_ok)}`;
  }
  const marketTone = (m) => !m.enabled ? 'off' : m.state === 'idle' ? 'idle' : isDown(m) ? 'bad' : m.state === 'waiting' ? 'warn' : 'ok';
  function unitInfo(u) {
    const on = u.markets.map(market).filter(m => m.enabled), down = on.filter(isDown);
    if (!on.length) return ['off', 'Spenta'];
    if (down.length === on.length) return ['bad', marketText(down[0])];
    if (down.length) return ['warn', `Rispondono ${on.length - down.length} mercati su ${on.length}`];
    if (on.every(m => m.state === 'idle')) return ['idle', 'Nessuna parola la usa'];
    if (on.every(m => m.state === 'waiting')) return ['warn', 'In attesa del primo controllo'];
    const first = u.groups.map(group).filter(g => g.enabled).sort((a, b) => (a.next_cycle_at || 0) - (b.next_cycle_at || 0))[0];
    return ['ok', state.paused ? 'In pausa' : `Prossimo controllo ${next(first)}`];
  }

  function renderHeader() {
    const infos = state.units.map(u => unitInfo(u)[0]);
    const bad = infos.filter(t => t === 'bad').length, active = infos.filter(t => t === 'ok' || t === 'warn' || t === 'idle').length;
    $('dot').className = 'dot ' + (state.paused ? 'off' : bad ? 'bad' : infos.includes('warn') ? 'warn' : 'ok');
    $('state').textContent = state.paused ? 'In pausa' : 'Monitor attivo';
    $('sub').textContent = `${active} attive, ${bad} non ${bad === 1 ? 'risponde' : 'rispondono'}`;
    $('pause').textContent = state.paused ? 'Riprendi' : 'Pausa';
    $('pause').className = 'btn' + (state.paused ? ' primary' : '');
    $('run').disabled = state.paused;
  }
  function renderSources() {
    const notes = [];
    if (state.missing_credentials) notes.push('Mancano le credenziali eBay nel file .env: eBay è spento.');
    if (!state.keywords.length) notes.push('Nessuna parola da cercare. Aggiungine una dalla scheda Parole.');
    if (state.outbox?.pending) notes.push(`${state.outbox.pending} notifiche in coda: Telegram non le ha ancora accettate.`);
    if (state.windows.high.length) notes.push(`Recupero alto su ${state.windows.high.join(', ')}. Va bene per una prova: quando hai finito, riportalo basso dalla scheda della fonte.`);
    $('notice').replaceChildren(...notes.map(t => el('div', { class: 'alert', text: t })));
    const parts = { bad: [], on: [], off: [] };
    for (const u of state.units) {
      const [tone] = unitInfo(u);
      parts[tone === 'bad' || tone === 'off' ? tone : 'on'].push(el('li', { class: 'tap' },
        el('button', { class: 'row', type: 'button', onclick: () => openSheet(u.id) },
          el('span', { class: 'dot ' + tone }), el('span', { class: 'num', text: u.position || '' }),
          el('span', { class: 'grow' }, el('strong', { text: u.name }), live(tone === 'bad' ? 'span' : 'small', () => unitInfo(state.units.find(x => x.id === u.id) || u)[1], { class: tone === 'bad' ? 'why' : null })))));
    }
    const block = (title, rows, cls) => rows.length ? [
      el('div', { class: 'group-title' }, el('span', { text: title }), el('span', { text: rows.length })),
      el('ul', { class: 'list ' + cls }, ...rows)] : [];
    $('sources').replaceChildren(...block('Non rispondono', parts.bad, 'bad-list'), ...block('Attive, in ordine di priorità', parts.on, ''), ...block('Spente', parts.off, ''));
    $('unavailable').textContent = state.unavailable.length ? `Non disponibili, perché il sito rifiuta il monitor: ${state.unavailable.join(', ')}.` : '';
  }

  // Scheda di una fonte
  const toggle = (name, on, path) => el('button', {
    class: 'switch', type: 'button', role: 'switch', 'aria-checked': String(on), 'aria-label': name,
    onclick: () => act(() => api('POST', path, { enabled: !on }), `${name}: ${on ? 'spenta' : 'accesa'}`),
  });
  function groupCard(g, single) {
    const current = Math.max(g.requested, g.fastest), n = next(g);
    const values = [...new Set([g.fastest, current, ...PRESETS.filter(v => v > g.fastest && v <= g.slowest)])].sort((a, b) => a - b);
    const rows = [el('li', {}, el('div', { class: 'grow' }, el('strong', { text: single ? 'Accesa' : g.name }),
      el('small', { text: single ? marketText(market(g.markets[0])) : `${g.enabled} mercati accesi su ${g.markets.length}` })),
      toggle(g.name, g.enabled > 0, '/api/groups/' + g.id))];
    if (g.enabled) {
      rows.push(el('li', {}, el('div', { class: 'grow' }, el('strong', { text: 'Prossimo controllo' }), live('small', () => next(group(g.id) || g))),
        el('button', { class: 'btn', type: 'button', disabled: !n.startsWith('tra'), text: 'Controlla ora',
          onclick: () => act(() => api('POST', `/api/groups/${g.id}/run`), `${g.name}: controllo avviato`) })));
      rows.push(el('li', {}, el('div', { class: 'grow' }, el('strong', { text: 'Frequenza' }), el('small', { text: g.ebay ? 'Il limite dipende dalla quota eBay' : 'La prima voce è la più veloce ammessa' })),
        el('select', { class: 'field', 'aria-label': 'Frequenza di ' + g.name, onchange: (ev) => {
          const sec = Number(ev.target.value);
          ev.target.blur();
          act(() => api('POST', '/api/groups/' + g.id, { seconds: sec === g.fastest ? 0 : sec }), `${g.name}: ogni ${dur(sec)}`);
        } }, ...values.map(v => el('option', { value: v, selected: v === current, text: 'ogni ' + dur(v) })))));
    }
    if (!single) for (const m of g.markets.map(market)) {
      rows.push(el('li', {}, el('span', { class: 'dot ' + marketTone(m) }),
        el('div', { class: 'grow' }, el('span', { text: m.name }), el('small', { text: marketText(m) })), toggle(m.name, m.enabled, '/api/markets/' + m.id)));
    }
    return el('ul', { class: 'list' }, ...rows);
  }
  // Finestra di recupero: uno slider a scatti. Si salva quando lo si lascia, non mentre si muove.
  function windowCard(u) {
    const { steps, safe, help, warning } = state.windows;
    const high = (i) => !steps[i].seconds || steps[i].seconds > safe;
    const now = Math.max(0, steps.findIndex(s => s.seconds === (u.window ?? u.window_default)));
    const value = el('strong', {}), alert = el('div', { class: 'alert', text: warning });
    const slider = el('input', { class: 'slider', type: 'range', min: 0, max: steps.length - 1, step: 1, 'aria-label': 'Recupero di ' + u.name });
    const show = (i) => {
      value.textContent = steps[i].text + (u.window == null && i === now ? ' (predefinito)' : '');
      slider.setAttribute('aria-valuetext', steps[i].text);
      alert.classList.toggle('strong', high(i));
    };
    const save = (seconds, text) => act(() => api('POST', '/api/windows/' + u.id, { seconds }), `${u.name}: recupero ${text}`);
    slider.value = now; show(now);
    slider.addEventListener('input', () => show(Number(slider.value)));
    slider.addEventListener('change', async () => {
      const i = Number(slider.value);
      if (high(i) && !await ask(`Recupero ${steps[i].text} per ${u.name}? ${warning}`)) { slider.value = now; show(now); slider.blur(); return; }
      slider.blur();
      save(steps[i].seconds, steps[i].text);
    });
    return el('div', { class: 'card window' },
      el('div', { class: 'window-head' }, el('strong', { text: 'Recupero' }), value), slider,
      el('div', { class: 'window-ends' }, el('span', { text: steps[0].text }), el('span', { text: steps[steps.length - 1].text })),
      el('p', { class: 'hint', text: help }), u.window_limits ? el('p', { class: 'hint', text: u.window_limits }) : null,
      live('p', () => state.units.find(x => x.id === u.id)?.window_progress || '', { class: 'progress' }), alert,
      u.window == null ? null : el('button', { class: 'link', type: 'button', text: 'Torna al valore predefinito', onclick: () => save(null, 'predefinito') }));
  }
  function renderSheet() {
    const u = openUnit && state.units.find(x => x.id === openUnit);
    if (!u) { closeSheet(); return; }
    if (document.activeElement?.tagName === 'SELECT' || document.activeElement?.type === 'range') return;  // scelta in corso: non ridisegnare
    const groups = u.groups.map(group), single = u.markets.length === 1;
    $('sheet-title').textContent = u.name;
    const error = single && market(u.markets[0]).state === 'error' ? market(u.markets[0]).last_error : '';
    $('sheet-body').replaceChildren(
      ...groups.flatMap((g, i) => [i ? el('h2', { text: g.name }) : null, groupCard(g, single)]).filter(Boolean),
      ...(u.position ? [windowCard(u)] : []),
      ...(error ? [el('p', { class: 'hint', text: 'Ultimo errore: ' + error })] : []),
      ...(u.position ? [el('button', { class: 'btn wide', type: 'button', text: `Priorità ${u.position}: cambia`, onclick: () => { closeSheet(); go('priority'); } })] : []));
  }
  function openSheet(id) {
    openUnit = id;
    renderSheet();
    showSheet();
  }
  function showSheet() {
    $('sheet').hidden = $('backdrop').hidden = false;
    $('sheet').scrollTop = 0;
    $('sheet-close').focus({ preventScroll: true });
    tg?.BackButton?.show?.();
  }
  function closeSheet() {
    openUnit = null; openWord = false;
    $('sheet').hidden = $('backdrop').hidden = true;
    tg?.BackButton?.hide?.();
  }

  // Priorità
  const saveOrder = (order, text) => act(() => api('POST', '/api/priority', { order }), text);
  function renderPriority() {
    const units = state.units.filter(u => u.position), ids = units.map(u => u.id);
    const move = (i, j) => { const o = [...ids]; o.splice(j, 0, o.splice(i, 1)[0]); saveOrder(o, `${units[i].name}: priorità ${j + 1}`); };
    $('priority').replaceChildren(...units.map((u, i) => el('li', { 'data-id': u.id },
      el('span', { class: 'num', text: i + 1 }), el('span', { class: 'dot ' + unitInfo(u)[0] }), el('strong', { class: 'grow', text: u.name }),
      el('button', { class: 'arrow', type: 'button', disabled: i === 0, 'aria-label': `Sposta ${u.name} più su`, text: '↑', onclick: () => move(i, i - 1) }),
      el('button', { class: 'arrow', type: 'button', disabled: i === units.length - 1, 'aria-label': `Sposta ${u.name} più giù`, text: '↓', onclick: () => move(i, i + 1) }),
      el('span', { class: 'handle', 'aria-hidden': 'true', onpointerdown: startDrag }, el('i'), el('i'), el('i')))));
    $('reset').hidden = !state.custom_priority;
  }
  function startDrag(ev) {
    if (saving || dragging) return;
    ev.preventDefault();
    const handle = ev.currentTarget, row = handle.closest('li'), list = row.parentNode;
    const before = [...list.children].map(n => n.dataset.id).join();
    let last = ev.clientY, startY = ev.clientY;
    dragging = true;
    tg?.disableVerticalSwipes?.();
    handle.setPointerCapture(ev.pointerId);
    row.classList.add('drag');
    const place = () => {
      row.style.transform = '';
      const box = row.getBoundingClientRect();
      const other = [...list.children].find(n => n !== row && last > n.getBoundingClientRect().top && last < n.getBoundingClientRect().bottom);
      if (other) {
        // Si muovono le altre righe, mai questa: staccandola dalla pagina il browser perderebbe il dito.
        const all = [...list.children], from = all.indexOf(row), to = all.indexOf(other);
        if (to < from) row.after(...all.slice(to, from)); else row.before(...all.slice(from + 1, to + 1));
        startY += row.getBoundingClientRect().top - box.top;
        [...list.children].forEach((n, i) => { n.firstChild.textContent = i + 1; });
        tg?.HapticFeedback?.selectionChanged?.();
      }
      row.style.transform = `translateY(${last - startY}px)`;
    };
    const onMove = (e) => { last = e.clientY; place(); };
    const scroller = setInterval(() => {  // vicino ai bordi la pagina scorre da sola
      const step = last < 110 ? -8 : last > innerHeight - 110 ? 8 : 0, y = scrollY;
      if (step) { scrollBy(0, step); startY -= scrollY - y; place(); }
    }, 16);
    const finish = (save) => {
      clearInterval(scroller);
      handle.removeEventListener('pointermove', onMove);
      handle.removeEventListener('pointerup', onUp);
      handle.removeEventListener('pointercancel', onCancel);
      handle.removeEventListener('lostpointercapture', onCancel);
      row.classList.remove('drag'); row.style.transform = '';
      dragging = false;
      tg?.enableVerticalSwipes?.();
      const order = [...list.children].map(n => n.dataset.id);
      if (save && order.join() !== before) saveOrder(order, 'Priorità aggiornata'); else if (state) renderPriority();
    };
    const onUp = () => finish(true), onCancel = () => finish(false);
    handle.addEventListener('pointermove', onMove);
    handle.addEventListener('pointerup', onUp);
    handle.addEventListener('pointercancel', onCancel);
    handle.addEventListener('lostpointercapture', onCancel);
  }

  // Liste semplici
  const empty = (text) => el('li', {}, el('small', { text }));
  const fill = (id, rows, none) => $(id).replaceChildren(...(rows.length ? rows : [empty(none)]));
  const unitNames = (ids) => ids.map(id => state.units.find(u => u.id === id)?.name || id).join(', ');
  const priceText = (k) => [k.min != null ? `da ${k.min}\u00a0€` : '', k.max != null ? `fino a ${k.max}\u00a0€` : ''].filter(Boolean).join(' ');
  let newWhere = null;  // dove cercare la prossima parola aggiunta: null = tutte le fonti

  // Scelta delle fonti: un interruttore per "tutte", oppure l'elenco. chosen() restituisce null per "tutte".
  function wherePicker(current) {
    let all = !current;
    const picked = new Set(current || []), box = el('ul', { class: 'list' });
    const sw = (label, on, flip) => el('button', { class: 'switch', type: 'button', role: 'switch', 'aria-checked': String(on), 'aria-label': label, onclick: () => { flip(); draw(); } });
    const draw = () => box.replaceChildren(
      el('li', {}, el('strong', { class: 'grow', text: 'Tutte le fonti' }), sw('Tutte le fonti', all, () => { all = !all; })),
      ...(all ? [] : state.units.map(u => el('li', {}, el('span', { class: 'grow' }, el('span', { text: u.name }), u.position ? null : el('small', { text: 'adesso è spenta' })),
        sw(u.name, picked.has(u.id), () => { if (!picked.delete(u.id)) picked.add(u.id); })))));
    draw();
    return { box, chosen: () => all ? null : state.units.map(u => u.id).filter(id => picked.has(id)) };
  }
  function openWordSheet(title, ...content) {
    closeSheet();
    openWord = true;
    $('sheet-title').textContent = title;
    $('sheet-body').replaceChildren(...content);
    showSheet();
  }
  const noneChosen = (where) => { if (where && !where.length) { toast('Scegli almeno una fonte', true); return true; } return false; };
  function editWord(k) {
    const picker = wherePicker(k.sources);
    const price = (label, value) => el('input', { type: 'number', inputmode: 'decimal', min: 0, step: 'any', placeholder: 'nessuno', 'aria-label': label, value });
    const low = price('Prezzo minimo in euro', k.min), high = price('Prezzo massimo in euro', k.max);
    const number = (input) => input.value.trim() ? Number(input.value) : null;
    openWordSheet(k.term,
      el('h2', { text: 'Dove cercarla' }), picker.box,
      el('details', { open: k.min != null || k.max != null }, el('summary', {}, el('span', { text: 'Limite di prezzo' }), el('small', { text: priceText(k) || 'facoltativo' })),
        el('div', { class: 'filters' }, el('label', { text: 'Minimo (€)' }, low), el('label', { text: 'Massimo (€)' }, high)),
        el('p', { class: 'hint', text: 'Fuori da questi prezzi non ti avviso. Gli annunci senza prezzo arrivano comunque.' })),
      el('button', { class: 'btn primary wide', type: 'button', text: 'Salva', onclick: () => {
        const sources = picker.chosen();
        if (noneChosen(sources)) return;
        if (!low.checkValidity() || !high.checkValidity()) { toast('Scrivi il prezzo solo con numeri', true); return; }
        act(async () => { await api('POST', '/api/keywords/' + k.id, { sources, min: number(low), max: number(high) }); closeSheet(); }, `${k.term}: salvato`);
      } }),
      el('button', { class: 'link wide', type: 'button', text: 'Togli questa parola', onclick: async () => {
        if (await ask(`Togliere "${k.term}"? Non la cercherò più.`)) act(async () => { await api('DELETE', '/api/keywords/' + k.id); closeSheet(); }, `Tolta: ${k.term}`);
      } }));
  }
  function pickNewWhere() {
    const picker = wherePicker(newWhere);
    openWordSheet('Dove cercare le nuove parole', picker.box, el('button', { class: 'btn primary wide', type: 'button', text: 'Fatto', onclick: () => {
      const where = picker.chosen();
      if (noneChosen(where)) return;
      newWhere = where;
      closeSheet(); renderWords();
    } }));
  }
  // Dove cercare anche con le parole perenni. Qui "nessuna" è una scelta valida: spegne le ricerche in più.
  function pickAlwaysWhere() {
    const picker = wherePicker(state.always_sources);
    openWordSheet('Dove cercare con le parole perenni',
      el('p', { class: 'hint', text: 'I forum e FerrariChat Ads li leggo già per intero: lì non serve nessuna ricerca in più. Nessuna fonte scelta: ricerche in più spente.' }),
      picker.box, el('button', { class: 'btn primary wide', type: 'button', text: 'Salva', onclick: () =>
        act(async () => { await api('POST', '/api/always/where', { sources: picker.chosen() }); closeSheet(); }, 'Salvato') }));
  }
  function renderWords() {
    $('kw-where').textContent = `Cerca in: ${newWhere ? unitNames(newWhere) : 'tutte le fonti'}. Cambia`;
    const row = (name, sub, path) => el('li', {}, el('div', { class: 'grow' }, el('strong', { text: name }), sub ? el('small', { text: sub }) : null),
      el('button', { class: 'link', type: 'button', 'aria-label': 'Togli ' + name, text: 'Togli', onclick: () => act(() => api('DELETE', path), `Tolta: ${name}`) }));
    fill('keywords', state.keywords.map(k => el('li', { class: 'tap' }, el('button', { class: 'row', type: 'button', onclick: () => editWord(k) },
      el('span', { class: 'grow' }, el('strong', { text: k.term }), el('small', { text: [`${k.notified} ${k.notified === 1 ? 'annuncio' : 'annunci'}`,
        k.sources ? `solo ${unitNames(k.sources)}` : 'tutte le fonti', priceText(k)].filter(Boolean).join(', ') }))))), 'Nessuna parola. Aggiungine una per iniziare.');
    $('al-where').textContent = `Cerca in: ${!state.always_sources ? 'tutte le fonti' : state.always_sources.length ? unitNames(state.always_sources) : 'nessuna fonte'}. Cambia`;
    $('al-text').textContent = state.always_text;
    $('al-count').textContent = `${state.always.length} ${state.always.length === 1 ? 'parola' : 'parole'}`;
    fill('always', state.always.map(x => row(x.term, '', '/api/always/' + x.id)), 'Nessuna parola perenne.');
    fill('excludes', state.excludes.map(x => row(x.term, '', '/api/excludes/' + x.id)), 'Nessuna parola esclusa.');
  }
  function openAd(ev, url) {
    if (!tg?.openLink) return;
    ev.preventDefault();
    tg.openLink(url);
  }
  // Annunci e filtri: la ricerca la fa il bot su tutto lo storico, qui si mostra solo il risultato.
  const PAGE = 50, FILTERS = { keyword: 'f-keyword', source: 'f-source', min: 'f-min', max: 'f-max' };
  let onlySaved = false, ads = null, adsKey = '', adsLimit = PAGE, adsAsk = 0, optionsKey = '';
  const filters = () => Object.entries(FILTERS).map(([name, id]) => [name, $(id).value.trim()]).filter(([, v]) => v);
  async function loadAds() {
    const mine = ++adsAsk, bad = ['f-min', 'f-max'].some(id => !$(id).checkValidity());
    for (const id of Object.values(FILTERS)) $(id).classList.toggle('on', !!$(id).value);
    $('f-clear').hidden = !filters().length && !bad;
    if (bad) { $('ads-count').textContent = 'Scrivi il prezzo solo con numeri, da 0 in su.'; return; }
    try {
      const data = await api('GET', '/api/listings?' + new URLSearchParams([...filters(), ...(onlySaved ? [['saved', 1]] : []), ['limit', adsLimit]]));
      if (mine !== adsAsk) return;  // nel frattempo i filtri sono cambiati
      ads = data;
      renderAds();
    } catch (e) {
      if (mine === adsAsk && !(e instanceof Locked)) $('ads-count').textContent = e instanceof TypeError ? 'Il bot non risponde' : e.message;
    }
  }
  function renderFilters() {
    const key = JSON.stringify([ads.keywords, ads.sources]);
    if (key === optionsKey || document.activeElement?.tagName === 'SELECT') return;  // non chiudere un elenco aperto
    optionsKey = key;
    const options = (id, all, items) => {
      const chosen = $(id).value;
      $(id).replaceChildren(el('option', { value: '', text: all }), ...items.map(([value, text]) => el('option', { value, text })));
      if (chosen && !items.some(([v]) => v === chosen)) $(id).append(el('option', { value: chosen, text: chosen }));
      $(id).value = chosen;
    };
    options('f-keyword', 'Tutte', ads.keywords.map(k => [k, k]));
    options('f-source', 'Tutte', ads.sources.map(s => [s.id, (s.part ? '\u00a0\u00a0' : '') + s.name]));
  }
  function renderAds() {
    renderFilters();
    const set = filters(), priced = set.some(([name]) => name === 'min' || name === 'max');
    $('ads-count').textContent = `${ads.total} ${ads.total === 1 ? 'annuncio' : 'annunci'} ${onlySaved ? (ads.total === 1 ? 'salvato' : 'salvati') : `negli ultimi ${ads.days} giorni`}`
      + (priced ? '. Altre valute convertite con cambio indicativo; senza prezzo esclusi.' : '');
    $('ads-more').hidden = ads.listings.length >= ads.total || ads.listings.length >= ads.max;
    const key = JSON.stringify(ads.listings.map(r => [r.code, r.first_seen, r.price, r.saved, r.keyword]));
    if (key === adsKey && ads.total) return;  // niente di nuovo: non ricaricare le foto
    adsKey = key;
    fill('ads', ads.listings.map(r => {
      const url = safeUrl(r.url), img = r.image && safeUrl(r.image);
      const price = money(r.price, r.currency) + (r.euro != null && r.currency && r.currency !== 'EUR' ? ` (circa ${money(Math.round(r.euro), 'EUR').replace(',00', '')})` : '');
      return el('li', {},
        img ? el('img', { class: 'thumb', src: img, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer', onerror: (e) => e.target.removeAttribute('src') }) : el('span', { class: 'thumb' }),
        el('div', { class: 'grow' }, url ? el('a', { class: 'ad', href: url, rel: 'noopener noreferrer', target: '_blank', text: r.title, onclick: (e) => openAd(e, url) }) : el('strong', { text: r.title }),
          el('small', { text: `${price} - ${r.source_name} - ${clock(r.first_seen)}` }),
          el('small', { class: 'words', text: r.keyword })),
        el('button', { class: 'star', type: 'button', 'aria-pressed': String(r.saved), 'aria-label': `${r.saved ? 'Togli dai salvati' : 'Salva'}: ${r.title}`, text: r.saved ? '★' : '☆',
          onclick: () => act(() => api('POST', '/api/saved', { code: r.code, saved: !r.saved }), r.saved ? 'Tolto dai salvati' : 'Salvato') }));
    }), onlySaved && !set.length ? 'Nessun annuncio salvato. Tocca la stella accanto a un annuncio per tenerlo qui.' : set.length ? 'Nessun annuncio con questi filtri.' : 'Ancora nessun annuncio. Arrivano solo quelli pubblicati dopo che hai aggiunto la parola.');
  }
  function showSaved(only) {
    onlySaved = only; adsLimit = PAGE; adsKey = '';
    $('ads-all').setAttribute('aria-pressed', String(!only)); $('ads-saved').setAttribute('aria-pressed', String(only));
    loadAds();
  }
  const adsOpen = () => !document.querySelector('section[data-tab="ads"]').hidden;
  function renderMore() {
    const stat = (name, value) => el('li', {}, el('span', { class: 'grow', text: name }), el('strong', { class: 'end', text: value }));
    const q = state.quota;
    fill('stats', [stat('Annunci inviati', state.stats.notified_today), stat('Doppioni scartati', state.stats.duplicates_today),
      stat('Annunci nello storico', state.stats.seen_total), stat('Spazio del database', `${(state.stats.db_bytes / 1e6).toFixed(1).replace('.', ',')} MB`), stat('Chiamate eBay rimaste', `${q.remaining} su ${q.limit}`),
      stat('Chiamate eBay previste', `${state.interval.daily_forecast} al giorno`)], '');
    fill('events', state.events.map(e => el('li', {}, el('div', { class: 'grow' }, el('small', { text: clock(e.ts) }), el('span', { text: e.msg })))), 'Nessun avviso. Tutto regolare.');
    $('people-box').hidden = $('clear-box').hidden = !state.owner;
    $('clear').disabled = !state.stats.clearable;
    if (state.owner) fill('people', state.people.map(p => el('li', {}, el('strong', { class: 'grow', text: p.name }),
      el('button', { class: 'link', type: 'button', text: 'Rimuovi', onclick: async () => {
        if (await ask(`Togliere l'accesso a ${p.name}?`)) act(() => api('DELETE', '/api/people/' + p.chat_id), `${p.name}: accesso tolto`);
      } }))), 'Solo tu.');
  }

  function render() {
    renderHeader();
    if (dragging || touching) return;
    renderSources(); renderPriority(); renderWords(); renderMore();
    if (openUnit) renderSheet();
  }
  let asked = 0, shown = 0;  // su una rete lenta una risposta vecchia può arrivare dopo una nuova: si scarta
  async function refresh(first) {
    if (!token) return;
    const turn = ++asked;
    try {
      const s = first || await api('GET', '/api/status');
      if (turn < shown) return;
      shown = turn;
      offset = s.now - Date.now() / 1000;
      state = s;
      $('lock').hidden = true; $('app').hidden = false;
      render();
      if (adsOpen() && !touching) loadAds();
    } catch (e) {
      if (e instanceof Locked || !state) return;
      $('dot').className = 'dot bad';
      $('state').textContent = 'Il bot non risponde';
      $('sub').textContent = 'Riprovo da solo. I dati qui sotto sono vecchi.';
    }
  }
  function go(tab) {
    for (const s of document.querySelectorAll('section')) s.hidden = s.dataset.tab !== tab;
    for (const b of document.querySelectorAll('nav button')) {
      if (b.dataset.go === tab) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    }
    scrollTo(0, 0);
    if (tab === 'ads' && token) loadAds();
  }

  for (const b of document.querySelectorAll('nav button')) b.addEventListener('click', () => go(b.dataset.go));
  $('pause').addEventListener('click', () => act(() => api('POST', '/api/pause', { paused: !state.paused }), state.paused ? 'Monitoraggio ripreso' : 'Monitoraggio in pausa'));
  $('run').addEventListener('click', () => act(() => api('POST', '/api/run'), 'Controllo avviato'));
  $('sheet-close').addEventListener('click', closeSheet);
  $('backdrop').addEventListener('click', closeSheet);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSheet(); });
  $('reset').addEventListener('click', async () => {
    if (await ask("Tornare all'ordine iniziale? Il tuo ordine va perso.")) act(() => api('POST', '/api/priority', { reset: true }), 'Ordine iniziale ripristinato');
  });
  for (const [form, input, path, word] of [['kw-form', 'kw', '/api/keywords', 'Aggiunte'], ['ex-form', 'ex', '/api/excludes', 'Escluse'], ['al-form', 'al', '/api/always', 'Aggiunte']]) {
    $(form).addEventListener('submit', (ev) => {
      ev.preventDefault();
      const terms = $(input).value.trim();
      if (terms) act(() => api('POST', path, form === 'kw-form' ? { terms, sources: newWhere } : { terms }), (r) => { $(input).value = ''; return r.added.length ? `${word}: ${r.added.join(', ')}` : 'Già presente'; });
    });
  }
  $('kw-where').addEventListener('click', pickNewWhere);
  $('al-where').addEventListener('click', pickAlwaysWhere);
  $('ads-all').addEventListener('click', () => showSaved(false));
  $('ads-saved').addEventListener('click', () => showSaved(true));
  let typing;
  const changed = (wait) => { clearTimeout(typing); adsLimit = PAGE; typing = setTimeout(loadAds, wait); };
  for (const id of ['f-keyword', 'f-source']) $(id).addEventListener('change', () => { $(id).blur(); changed(0); });
  for (const id of ['f-min', 'f-max']) $(id).addEventListener('input', () => changed(400));
  $('filters').addEventListener('submit', (ev) => { ev.preventDefault(); document.activeElement?.blur(); changed(0); });
  $('f-clear').addEventListener('click', () => { $('filters').reset(); changed(0); });
  $('ads-more').addEventListener('click', () => { adsLimit += PAGE; loadAds(); });
  $('clear').addEventListener('click', async () => {
    const n = state.stats.clearable;
    if (!await ask(`Cancello lo storico: ${n} annunci. Parole, salvati e impostazioni restano. Ai prossimi controlli ti arrivano di nuovo gli annunci recenti, anche già visti. Prima faccio una copia di sicurezza. Continuo?`)) return;
    if (await ask(`Ultima conferma: cancello ${n} annunci?`)) act(() => api('POST', '/api/clear', { confirm: true }), (r) => `Tolti ${r.removed} annunci. I recenti arriveranno di nuovo`);
  });
  $('invite').addEventListener('click', () => act(() => api('POST', '/api/people/invite'), (r) => {
    $('invite-text').textContent = `Vale ${r.hours} ore e per una sola persona. Mandalo solo a chi vuoi far entrare.`;
    $('invite-link').value = r.link;
    $('invite-box').hidden = false;
    return 'Link pronto';
  }));
  $('invite-copy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('invite-link').value); toast('Link copiato'); } catch { $('invite-link').select(); toast('Tieni premuto sul link per copiarlo'); }
  });

  async function start() {
    sdkLoaded.then(() => {
      tg = window.Telegram?.WebApp;
      tg?.ready?.(); tg?.expand?.();
      tg?.BackButton?.onClick?.(closeSheet);
      if (!$('sheet').hidden) tg?.BackButton?.show?.();
    });
    go('sources');
    if (!initData()) await sdkLoaded;
    if (!initData()) { lock('Apri la dashboard da Telegram', 'Questa pagina funziona solo dentro il bot.'); return; }
    let first;
    try {
      first = await login();
      if (!first) { lock('Accesso rifiutato', 'Chiudi e riapri la dashboard dal bot. Se succede ancora, non sei tra le persone autorizzate.'); return; }
    } catch { lock('Il bot non risponde', 'Controlla che sia acceso, poi chiudi e riapri.'); return; }
    await refresh(first.status);
    let polling = false;
    setInterval(async () => {
      if (document.hidden || saving || polling) return;
      polling = true;
      await refresh();
      polling = false;
    }, POLL_MS);
    setInterval(() => { if (state && !document.hidden) for (const n of document.querySelectorAll('[data-live]')) n.textContent = n.live(); }, 1000);
    for (const [name, down] of [['pointerdown', true], ['pointerup', false], ['pointercancel', false]]) {
      document.addEventListener(name, () => { if (down) touching = true; else setTimeout(() => { touching = false; }, 60); }, true);
    }
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  }
  start();
})();
