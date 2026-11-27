/* Nihad SyncCut interface: home → sources → working → (voices) → done. Text comes from i18n/<lang>.json. */
(() => {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const view = $('#view');
  const STAGES = ['scan', 'audio', 'sync', 'edit', 'export'];
  const PICTURE_ROLES = ['wide', 'camera', 'insert', 'ignore'];
  const SOUND_ROLES = ['master', 'mic', 'ignore'];
  const FPS = [['auto', null], ['24000/1001', '23.976'], ['24', '24'], ['25', '25'], ['30000/1001', '29.97'], ['30', '30'],
    ['48', '48'], ['50', '50'], ['60000/1001', '59.94'], ['60', '60']];

  const S = { lang: 'ku', dict: {}, boot: null, setup: null, screen: null, poll: null, cancelling: false };

  // ------------------------------------------------------------------ text
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  // Latin runs (file names, menu paths, "24 ms") inside Badini text are isolated left-to-right,
  // so "01_Master_Sync.xml" never turns into "Master_Sync.xml_01".
  const LATIN = /[A-Za-z0-9](?:[\w.:\/-]*\w)?(?:\s+(?:›\s+)?[A-Za-z0-9](?:[\w.:\/-]*\w)?)*/g;
  const fill = (key, vars) => String(S.dict[key] ?? key).replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? ''));
  // Unicode isolates (LRI…PDI) work in text, attributes and <option>s alike.
  const LRI = String.fromCharCode(0x2066);
  const PDI = String.fromCharCode(0x2069);
  const t = (key, vars = {}) => {
    const text = fill(key, vars);
    return esc(S.lang === 'ku' ? text.replace(LATIN, (run) => LRI + run + PDI) : text);
  };
  const ta = t;

  async function loadLanguage(lang) {
    const response = await fetch(`i18n/${lang}.json`, { cache: 'no-store' });
    S.dict = await response.json();
    S.lang = lang;
    document.documentElement.lang = lang === 'ku' ? 'ckb' : 'en';
    document.documentElement.dir = lang === 'ku' ? 'rtl' : 'ltr';
    $$('[data-i18n]').forEach((el) => { el.innerHTML = t(el.dataset.i18n); });
  }

  function duration(seconds) {
    const s = Math.round(seconds || 0);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    if (h) return `${h} ${t('unit.h')} ${m} ${t('unit.min')}`;
    if (m) return `${m} ${t('unit.min')}`;
    return `${s} ${t('unit.s')}`;
  }
  const clock = (seconds) => {
    const s = Math.max(0, Math.round(seconds || 0));
    const h = Math.floor(s / 3600);
    const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
    const ss = String(s % 60).padStart(2, '0');
    return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  };

  /** Engine notes are English; translate the ones people actually see. */
  function note(text) {
    const rules = [
      [/Clock drift (\d+) ms/, (m) => t('note.drift', { ms: m[1] })],
      [/No sync match/, () => t('note.unsynced')],
      [/Separate recording group/, () => t('note.separate')],
      [/metadata clocks disagree/, () => t('note.clocks')],
      [/Still image/, () => t('note.still')],
      [/Insert review/, () => t('note.insert')],
      [/^Check speaker/, () => t('note.check_speaker')],
      [/^Overlap/, () => t('note.overlap')],
      [/^Angle unavailable · (.+)/, (m) => t('note.angle_missing', { who: m[1] })],
      [/no speech confirmed/, () => t('note.no_speech')],
    ];
    const parts = String(text || '').split(' / ').filter((p) => p && !['Waveform', 'Reference', 'Same media'].includes(p));
    const out = parts.map((part) => {
      for (const [pattern, make] of rules) {
        const m = part.match(pattern);
        if (m) return make(m);
      }
      return esc(part);
    });
    return [...new Set(out)].join(' · ');
  }

  const icons = {
    folder: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
    drop: '<svg class="drop-icon" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 14a4 4 0 0 1 4-4h9l4 4h15a4 4 0 0 1 4 4v18a4 4 0 0 1-4 4H10a4 4 0 0 1-4-4z"/><path d="M24 20v12M18 27l6 6 6-6"/></svg>',
    wave: '<svg class="wave" viewBox="0 0 120 40" fill="currentColor"><rect x="2" y="16" width="4" height="8" rx="2"/><rect x="10" y="10" width="4" height="20" rx="2"/><rect x="18" y="4" width="4" height="32" rx="2"/><rect x="26" y="12" width="4" height="16" rx="2"/><rect x="34" y="7" width="4" height="26" rx="2"/><rect x="42" y="14" width="4" height="12" rx="2"/><rect x="50" y="2" width="4" height="36" rx="2"/><rect x="58" y="9" width="4" height="22" rx="2"/><rect x="66" y="15" width="4" height="10" rx="2"/><rect x="74" y="6" width="4" height="28" rx="2"/><rect x="82" y="12" width="4" height="16" rx="2"/><rect x="90" y="4" width="4" height="32" rx="2"/><rect x="98" y="13" width="4" height="14" rx="2"/><rect x="106" y="9" width="4" height="22" rx="2"/><rect x="114" y="16" width="4" height="8" rx="2"/></svg>',
    check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
    lock: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>',
    alert: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17.5v.5"/></svg>',
  };

  // ------------------------------------------------------------------ server
  async function api(route, body) {
    const options = body === undefined ? { cache: 'no-store' } : {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-SyncCut': '1' }, body: JSON.stringify(body),
    };
    const response = await fetch(route, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || response.statusText);
    return data;
  }

  let toastTimer = null;
  function toast(message, bad = false) {
    const box = $('#toast');
    box.innerHTML = message;
    box.classList.toggle('bad', bad);
    box.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { box.hidden = true; }, bad ? 7000 : 4500);
  }

  function show(screen, render) {
    S.screen = { name: screen, render };
    render();
    view.focus({ preventScroll: true });
  }

  // ------------------------------------------------------------------ home
  function home() {
    stopPolling();
    const recent = (S.boot?.recent || []).filter((r) => r.exists);
    show('home', () => {
      view.innerHTML = `
        <section class="hero">
          <span class="eyebrow">${t('app.tagline')}</span>
          <h1>${t('home.title')}</h1>
          <p class="lede">${t('home.lede')}</p>
        </section>
        <section class="drop" id="drop">
          ${icons.drop}
          <h2>${t('home.drop')}</h2>
          <span class="or">${t('home.or')}</span>
          <button class="btn primary big" type="button" id="choose">${icons.folder}${t('home.choose')}</button>
          <form class="path-row" id="path-form">
            <input class="input path-input" id="path" placeholder="D:\\Footage\\Episode 01" aria-label="${ta('home.path')}" autocomplete="off" spellcheck="false">
            <button class="btn" type="submit">${t('home.open')}</button>
          </form>
        </section>
        <p class="reassure">${icons.lock}${t('home.local')}</p>
        ${recent.length ? `<section class="recent">
          <h2>${t('home.recent')}</h2>
          <div class="recent-list">${recent.map((r, i) => `
            <article class="panel recent-item">
              <div class="row spread"><h3 dir="auto">${esc(r.name || r.root)}</h3><span class="faint">${new Date(r.time * 1000).toLocaleDateString(S.lang === 'ku' ? 'ckb-IQ' : 'en-GB')}</span></div>
              <div class="path" title="${esc(r.root)}">${esc(r.root)}</div>
              <div class="row">
                <button class="btn" type="button" data-again="${i}">${t('home.again')}</button>
                ${r.result_exists ? `<button class="btn ghost" type="button" data-result="${i}">${icons.folder}${t('home.result')}</button>` : ''}
                ${r.clips ? `<span class="faint">${t('home.files', { n: r.clips })}</span>` : ''}
              </div>
            </article>`).join('')}</div>
        </section>` : ''}`;
      $('#choose').onclick = async () => {
        try {
          const { path } = await api('browse', { kind: 'folder' });
          if (path) scan(path);
        } catch (error) { toast(esc(error.message), true); }
      };
      $('#path-form').onsubmit = (event) => {
        event.preventDefault();
        const path = $('#path').value.trim().replace(/^"|"$/g, '');
        if (path) scan(path);
      };
      const drop = $('#drop');
      drop.ondragover = (event) => { event.preventDefault(); drop.classList.add('over'); };
      drop.ondragleave = () => drop.classList.remove('over');
      drop.ondrop = (event) => {
        event.preventDefault();
        drop.classList.remove('over');
        if (!S.boot?.desktop) toast(t('home.drop_browser'));
      };
      $$('[data-again]').forEach((button) => {
        button.onclick = () => { const r = recent[Number(button.dataset.again)]; scan(r.root, r); };
      });
      $$('[data-result]').forEach((button) => {
        button.onclick = () => api('open', { dir: recent[Number(button.dataset.result)].result }).catch((e) => toast(esc(e.message), true));
      });
    });
  }

  async function scan(root, previous = null) {
    show('scanning', () => {
      view.innerHTML = `<div class="center"><div class="spinner"></div><p class="muted">${t('home.scanning')}</p><p class="faint mono" dir="ltr">${esc(root)}</p></div>`;
    });
    try {
      const found = await api('scan', { media_root: root });
      S.setup = {
        root: found.root, name: found.name, mode: previous?.mode || found.mode || 'programme', skipped: found.skipped,
        sources: found.sources.map((s) => {
          const saved = previous?.roles?.[s.name] || {};
          const channels = saved.channels || {};
          return { ...s, role: saved.role || s.role, speaker: saved.speaker ?? s.speaker ?? '', split: Object.keys(channels).length > 0, channelNames: channels };
        }),
        adv: { out: '', fps: 'auto', pre: 5, post: 1, min_gap: 1, min_shot: 2.5, trust_tc: false },
      };
      if (previous?.name) S.setup.name = previous.name;
      sources();
    } catch (error) {
      failed(error.message, home);
    }
  }

  // ------------------------------------------------------------------ sources
  function problems(setup) {
    const used = setup.sources.filter((s) => s.kind === 'picture' && ['wide', 'camera'].includes(s.role));
    const out = { block: '', warn: '', info: '' };
    if (!used.length) out.block = t('warn.no_camera');
    if (setup.mode === 'podcast') {
      const named = used.filter((s) => s.role === 'camera' && s.speaker.trim());
      if (named.length < 2) out.warn = t('warn.podcast_speakers');
      const mics = setup.sources.some((s) => (s.role === 'mic' && s.speaker.trim()) || (s.split && Object.values(s.channelNames).some((v) => v.trim())));
      if (named.length >= 2 && !mics) out.info = t('warn.mixed_audio');
    }
    return out;
  }

  function sourceCard(s, index) {
    const roles = s.kind === 'picture' ? PICTURE_ROLES : SOUND_ROLES;
    const needsName = s.role === 'camera' || s.role === 'mic';
    const fps = s.fps.map((f) => (Number.isInteger(f) ? f : f.toFixed(2))).join('/');
    const canSplit = s.channels >= 2 && ['wide', 'master', 'mic'].includes(s.role);
    return `
      <article class="panel source ${s.role === 'ignore' ? 'off' : ''}" data-index="${index}">
        <div class="thumb">
          ${s.thumb ? `<img src="thumb/${esc(s.thumb)}.jpg" alt="" loading="lazy">` : icons.wave}
          <div class="badges">
            ${s.size ? `<span class="badge" dir="ltr">${esc(s.size)}</span>` : `<span class="badge">${t('src.sound_only')}</span>`}
            ${fps ? `<span class="badge" dir="ltr">${esc(fps)} fps</span>` : ''}
            ${s.channels ? `<span class="badge" dir="auto">${t('src.audio_channels', { n: s.channels })}</span>` : ''}
          </div>
        </div>
        <div class="source-body">
          <div class="source-name">
            <h3 dir="auto" title="${esc(s.name)}">${esc(s.name)}</h3>
            <span class="source-meta">${s.files.length === 1 ? t('src.file') : t('src.files', { n: s.files.length })} · ${duration(s.duration)}</span>
          </div>
          ${s.reference ? `<p class="source-meta">${t('src.music')}</p>` : ''}
          <label class="field"><span>${t('src.role')}</span>
            <select class="input" data-field="role">${roles.map((r) => `<option value="${r}" ${r === s.role ? 'selected' : ''}>${t(`role.${r}`)}</option>`).join('')}</select>
          </label>
          ${needsName ? `<label class="field"><span>${s.role === 'mic' ? t('src.speaker_mic') : t('src.speaker')}</span>
            <input class="input" data-field="speaker" value="${esc(s.speaker)}" placeholder="${ta('src.speaker_ph')}" list="speakers" autocomplete="off"></label>` : ''}
          ${canSplit ? `<div class="channels">
            <label class="check"><input type="checkbox" data-field="split" ${s.split ? 'checked' : ''}><span>${t('src.channels')}</span></label>
            ${s.split ? Array.from({ length: Math.min(s.channels, 4) }, (_, i) => `
              <label class="pair"><span>${t('src.channel', { n: i + 1 })}</span>
              <input class="input" data-channel="${i + 1}" value="${esc(s.channelNames[i + 1] || '')}" placeholder="${ta('src.speaker_ph')}" list="speakers" autocomplete="off"></label>`).join('') : ''}
          </div>` : ''}
        </div>
      </article>`;
  }

  function sources() {
    const setup = S.setup;
    show('sources', () => {
      const scroll = window.scrollY;
      const files = setup.sources.reduce((n, s) => n + s.files.length, 0);
      const total = Math.max(0, ...setup.sources.map((s) => s.duration));
      const names = [...new Set(setup.sources.flatMap((s) => [s.speaker, ...Object.values(s.channelNames)]).map((v) => (v || '').trim()).filter(Boolean))];
      const issue = problems(setup);
      const a = setup.adv;
      view.innerHTML = `
        <div class="stack">
          <div class="title-row">
            <div class="stack" style="gap:6px;flex:1;min-width:280px">
              <span class="eyebrow">${t('src.title')}</span>
              <input class="input name-input" id="name" value="${esc(setup.name)}" aria-label="${ta('src.name')}">
              <span class="faint">${t('src.count', { sources: setup.sources.length, files, duration: duration(total) })} · <span class="mono" dir="ltr">${esc(setup.root)}</span></span>
            </div>
          </div>
          <p class="lede">${t('src.lede')}</p>
          <section class="stack" style="gap:10px">
            <h2>${t('mode.title')}</h2>
            <div class="modes" role="group">${['podcast', 'programme', 'master'].map((m) => `
              <button class="mode" type="button" data-mode="${m}" aria-pressed="${setup.mode === m}">
                <strong>${t(`mode.${m}`)}</strong><small>${t(`mode.${m}.hint`)}</small>
              </button>`).join('')}</div>
          </section>
          ${issue.info ? `<div class="notice warn">${icons.alert}<span>${issue.info}</span></div>` : ''}
          <section class="sources">${setup.sources.map(sourceCard).join('')}</section>
          <datalist id="speakers">${names.map((n) => `<option value="${esc(n)}">`).join('')}</datalist>
          ${setup.skipped.length ? `<details class="fold"><summary>${t('src.skipped', { n: setup.skipped.length })}</summary>
            <div class="fold-body skipped">${setup.skipped.map((s) => `<div><span class="mono" dir="ltr">${esc(s.file)}</span> · ${note(s.reason)}</div>`).join('')}</div></details>` : ''}
          <details class="fold" id="advanced" ${S.advancedOpen ? 'open' : ''}>
            <summary>${t('adv.title')}</summary>
            <div class="fold-body">
              <label class="field"><span>${t('adv.out')}</span>
                <div class="path-row" style="width:100%">
                  <input class="input path-input" id="out" value="${esc(a.out)}" placeholder="${ta('adv.out_default')}" spellcheck="false">
                  <button class="btn" type="button" id="out-pick">${t('adv.choose')}</button>
                </div></label>
              <div class="grid-2">
                <label class="field"><span>${t('adv.fps')}</span><select class="input" data-adv="fps">${FPS.map(([v, l]) => `<option value="${v}" ${a.fps === v ? 'selected' : ''}>${l || t('adv.auto')}</option>`).join('')}</select></label>
                <label class="field"><span>${t('adv.shot')}</span><input class="input" type="number" min="0.5" max="30" step="0.1" data-adv="min_shot" value="${a.min_shot}"></label>
                <label class="field"><span>${t('adv.pre')}</span><input class="input" type="number" min="0" max="30" step="0.1" data-adv="pre" value="${a.pre}"></label>
                <label class="field"><span>${t('adv.post')}</span><input class="input" type="number" min="0" max="20" step="0.1" data-adv="post" value="${a.post}"></label>
                <label class="field"><span>${t('adv.gap')}</span><input class="input" type="number" min="0" max="60" step="0.1" data-adv="min_gap" value="${a.min_gap}"></label>
              </div>
              <label class="check"><input type="checkbox" data-adv="trust_tc" ${a.trust_tc ? 'checked' : ''}><span>${t('adv.tc')}<br><small class="faint">${t('adv.tc_hint')}</small></span></label>
            </div>
          </details>
        </div>
        <div class="actionbar"><div class="inner">
          <button class="btn ghost" type="button" id="back">${t('src.back')}</button>
          <span class="msg">${issue.block || issue.warn}</span>
          <button class="btn primary big" type="button" id="build" ${issue.block ? 'disabled' : ''}>${t('src.build')}</button>
        </div></div>`;
      window.scrollTo(0, scroll);
      bindSources();
    });
  }

  function bindSources() {
    const setup = S.setup;
    $('#name').oninput = $('#name').onchange = (e) => { setup.name = e.target.value; };
    $$('[data-mode]').forEach((b) => { b.onclick = () => { setup.mode = b.dataset.mode; S.screen.render(); }; });
    $$('.source').forEach((card) => {
      const s = setup.sources[Number(card.dataset.index)];
      const role = $('[data-field="role"]', card);
      role.onchange = () => { s.role = role.value; S.screen.render(); };
      const speaker = $('[data-field="speaker"]', card);
      if (speaker) {
        speaker.oninput = () => { s.speaker = speaker.value; };
        speaker.onchange = () => { s.speaker = speaker.value; S.screen.render(); };
      }
      const split = $('[data-field="split"]', card);
      if (split) split.onchange = () => { s.split = split.checked; S.screen.render(); };
      $$('[data-channel]', card).forEach((input) => {
        input.oninput = () => { s.channelNames[input.dataset.channel] = input.value; };
        input.onchange = () => { s.channelNames[input.dataset.channel] = input.value; S.screen.render(); };
      });
    });
    $('#advanced').ontoggle = (e) => { S.advancedOpen = e.target.open; };
    $$('[data-adv]').forEach((input) => {
      input.onchange = () => {
        const key = input.dataset.adv;
        setup.adv[key] = input.type === 'checkbox' ? input.checked : input.type === 'number' ? Number(input.value) : input.value;
      };
    });
    $('#out').oninput = $('#out').onchange = (e) => { setup.adv.out = e.target.value.trim(); };
    $('#out-pick').onclick = async () => {
      try {
        const { path } = await api('browse', { kind: 'folder' });
        if (path) { setup.adv.out = path; S.screen.render(); }
      } catch (error) { toast(esc(error.message), true); }
    };
    $('#back').onclick = home;
    $('#build').onclick = start;
  }

  function config() {
    const setup = S.setup;
    const roles = {};
    for (const s of setup.sources) {
      const entry = { role: s.role, speaker: ['camera', 'mic'].includes(s.role) ? s.speaker.trim() : '' };
      if (s.split && ['wide', 'master', 'mic'].includes(s.role)) {
        entry.channels = Object.fromEntries(Object.entries(s.channelNames).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v));
      }
      roles[s.name] = entry;
    }
    const a = setup.adv;
    return { media_root: setup.root, name: setup.name.trim() || undefined, mode: setup.mode, out: a.out, fps: a.fps,
      pre: a.pre, post: a.post, min_gap: a.min_gap, min_shot: a.min_shot, trust_tc: a.trust_tc, roles };
  }

  async function start() {
    try {
      await api('run', config());
      S.cancelling = false;
      working({ phase: 'running' });
      startPolling();
    } catch (error) { toast(esc(error.message), true); }
  }

  // ------------------------------------------------------------------ working
  function startPolling() {
    stopPolling();
    S.poll = setInterval(async () => {
      let state;
      try { state = await api('state'); } catch { return; }
      if (state.phase === 'running') working(state);
      else if (state.phase === 'voices' && S.screen?.name !== 'voices') voices(state);
      else if (state.phase === 'done') { stopPolling(); done(state.result); }
      else if (state.phase === 'error') { stopPolling(); failed(state.error, sources); }
      else if (state.phase === 'cancelled') { stopPolling(); toast(t('cancelled')); sources(); }
    }, 700);
  }
  function stopPolling() { clearInterval(S.poll); S.poll = null; }

  function working(state) {
    S.state = state;
    const render = () => {
      const p = S.state.progress || {};
      const index = Math.max(0, STAGES.indexOf(p.stage));
      const fraction = p.total ? Math.min(1, p.current / p.total) : 0;
      const overall = Math.round(((index + fraction) / STAGES.length) * 100);
      view.innerHTML = `
        <div class="work">
          <div class="stack" style="gap:6px">
            <span class="eyebrow">Nihad SyncCut</span>
            <h1 style="font-size:1.9rem" dir="auto">${t('run.title', { name: S.setup?.name || '' })}</h1>
            <span class="faint">${t('run.elapsed', { time: clock(p.elapsed) })}</span>
          </div>
          <div class="bar-track"><div class="bar-fill" style="width:${overall}%"></div></div>
          <ol class="stages">${STAGES.map((stage, i) => `
            <li class="stage ${i < index ? 'done' : i === index ? 'active' : ''}"><span class="dot"></span>${t(`run.stage.${stage}`)}
              ${i === index && p.total ? `<span class="count">${p.current} / ${p.total}</span>` : ''}</li>`).join('')}</ol>
          <div class="current"><span class="file">${esc(p.file || '')}</span></div>
          <div class="row spread">
            <details class="fold" style="flex:1"><summary>${t('run.log')}</summary><pre class="log">${esc((S.state.log || []).join('\n'))}</pre></details>
          </div>
          <div class="row" style="justify-content:center">
            <button class="btn danger" type="button" id="cancel" ${S.cancelling ? 'disabled' : ''}>${S.cancelling ? t('run.cancelling') : t('run.cancel')}</button>
          </div>
        </div>`;
      const open = S.logOpen;
      const fold = $('.work details');
      if (open) fold.open = true;
      fold.ontoggle = () => { S.logOpen = fold.open; };
      $('#cancel').onclick = async () => { S.cancelling = true; S.screen.render(); await api('cancel', {}).catch(() => {}); };
    };
    if (S.screen?.name === 'working') { S.screen.render = render; render(); } else show('working', render);
  }

  // ------------------------------------------------------------------ voices
  function voices(state) {
    const choices = {};
    show('voices', () => {
      view.innerHTML = `
        <div class="work" style="max-width:760px">
          <div class="stack" style="gap:8px"><h1 style="font-size:1.9rem">${t('voice.title')}</h1><p class="lede">${t('voice.lede')}</p>
            ${state.voices.length > state.speakers.length ? `<p class="muted">${t('voice.extra')}</p>` : ''}</div>
          <div class="voices">${state.voices.map((v, i) => `
            <div class="panel voice">
              <span class="num">${i + 1}</span>
              <div><strong>${t('voice.sample', { n: i + 1 })}</strong> <span class="faint">${t('voice.from', { file: v.clip, time: clock(v.at) })}</span>
                <audio controls preload="none" src="audio/${encodeURIComponent(v.id)}"></audio></div>
              <label class="field"><span>${t('voice.who')}</span>
                <select class="input" data-voice="${esc(v.id)}"><option value="">${t('voice.unknown')}</option>
                ${state.speakers.map((name) => `<option value="${esc(name)}" ${choices[v.id] === name ? 'selected' : ''}>${esc(name)}</option>`).join('')}</select></label>
            </div>`).join('')}</div>
          <div class="row" style="justify-content:flex-end"><button class="btn primary big" type="button" id="send">${t('voice.continue')}</button></div>
        </div>`;
      $$('[data-voice]').forEach((select) => { select.onchange = () => { choices[select.dataset.voice] = select.value; }; });
      $('#send').onclick = async () => {
        try {
          await api('voices', { mapping: Object.fromEntries(Object.entries(choices).filter(([, v]) => v)) });
          S.screen = null;
        } catch (error) { toast(esc(error.message), true); }
      };
    });
  }

  // ------------------------------------------------------------------ done
  function done(result) {
    show('done', () => {
      const reviews = [
        ...(result.review_items || []).map((r) => ({ where: r.file, what: note(r.note) })),
        ...(result.edit_review || []).map((m) => ({ where: clock(m.frame / (result.fps || 25)), what: note(m.name) })),
      ].filter((r) => r.what);
      view.innerHTML = `
        <div class="stack" style="gap:26px">
          <div class="done-head">
            <span class="done-mark">${icons.check}</span>
            <div class="stack" style="gap:4px"><h1 style="font-size:2rem">${t('done.title')}</h1>
              <p class="muted">${t('done.lede', { files: result.clips, time: duration(result.seconds) })}</p></div>
          </div>
          <div class="stats">
            <div class="panel stat"><b>${result.clips}</b><span>${t('done.stat.files')}</span></div>
            <div class="panel stat"><b>${result.synced ?? result.matches}</b><span>${t('done.stat.synced')}</span></div>
            <div class="panel stat ${reviews.length ? 'warn' : ''}"><b>${reviews.length}</b><span>${t('done.stat.review')}</span></div>
            <div class="panel stat"><b>${result.timelines}</b><span>${t('done.stat.timelines')}</span></div>
          </div>
          <div class="row">
            <button class="btn primary big" type="button" id="open">${icons.folder}${t('done.open')}</button>
            <button class="btn big" type="button" id="resolve">${t('done.resolve')}</button>
            <a class="btn big ghost" href="report" download>${t('done.report')}</a>
          </div>
          <div class="howto">
            <div class="panel pad"><h3>${t('done.premiere.title')}</h3><p>${t('done.premiere.body')}</p></div>
            <div class="panel pad"><h3>${t('done.resolve.title')}</h3><p>${t('done.resolve.body')}</p></div>
          </div>
          <section class="panel pad stack" style="gap:10px">
            <h2>${t('done.review')}</h2>
            ${reviews.length ? `<ul class="reviews">${reviews.map((r) => `<li><span class="file" title="${esc(r.where)}">${esc(r.where)}</span><span class="note">${r.what}</span></li>`).join('')}</ul>`
              : `<p class="muted">${t('done.review_none')}</p>`}
          </section>
          <div><button class="btn ghost" type="button" id="again">${t('done.again')}</button></div>
        </div>`;
      $('#open').onclick = () => api('open', { dir: result.dir }).catch((e) => toast(esc(e.message), true));
      $('#resolve').onclick = async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        button.innerHTML = t('done.resolving');
        try {
          const made = await api('resolve', { dir: result.dir });
          toast(t('done.resolve_ok', { project: made.project, n: made.timelines }));
        } catch (error) { toast(esc(error.message), true); }
        button.disabled = false;
        button.innerHTML = t('done.resolve');
      };
      $('#again').onclick = async () => {
        await api('reset', {}).catch(() => {});
        S.boot = await api('boot');
        home();
      };
    });
  }

  function failed(message, back) {
    stopPolling();
    show('error', () => {
      view.innerHTML = `<div class="work"><div class="stack" style="gap:12px"><h1 style="font-size:1.8rem">${t('err.title')}</h1>
        <div class="notice bad">${icons.alert}<span dir="auto">${esc(message)}</span></div>
        <div><button class="btn" type="button" id="back">${t('err.back')}</button></div></div></div>`;
      $('#back').onclick = back;
    });
  }

  // ------------------------------------------------------------------ chrome
  document.addEventListener('click', async (event) => {
    const action = event.target.closest('[data-action]')?.dataset.action;
    if (!action) return;
    event.preventDefault();
    if (action === 'language') {
      const next = S.lang === 'ku' ? 'en' : 'ku';
      await loadLanguage(next);
      api('settings', { lang: next }).catch(() => {});
      S.screen?.render();
    } else if (action === 'home' && !['working', 'voices'].includes(S.screen?.name)) {
      home();
    }
  });
  // Stop the browser from opening a dropped file instead of the app.
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => e.preventDefault());

  // The desktop window hands over full paths of dropped folders.
  window.syncut = {
    dropped(path) {
      if (['working', 'voices'].includes(S.screen?.name)) return;
      scan(path);
    },
  };

  async function boot() {
    try {
      S.boot = await api('boot');
      await loadLanguage(S.boot.settings?.lang || 'ku');
      const state = await api('state');
      if (state.phase === 'running' || state.phase === 'voices') {
        S.setup = S.setup || { name: '' };
        state.phase === 'voices' ? voices(state) : working(state);
        startPolling();
      } else if (state.phase === 'done' && state.result) {
        done(state.result);
      } else {
        home();
      }
    } catch (error) {
      view.innerHTML = `<div class="center"><p>${esc(error.message)}</p></div>`;
    }
  }
  boot();
})();
