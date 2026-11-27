'use strict';

const find = (selector, parent = document) => parent.querySelector(selector);
const findAll = (selector, parent = document) => Array.from(parent.querySelectorAll(selector));
const byId = id => document.getElementById(id);
const stages = findAll('[data-stage]');
const progress = byId('progress');
const modes = {auto: 'دیاریکردنی خۆکار', programme: 'بەرنامە و چاوپێکەوتن', podcast: 'پۆدکاست', master: 'تەنها هاوکاتکردن'};
const roles = {camera: 'کامێرای سەرەکی', wide: 'کامێرای گشتی', insert: 'B-roll / ئینسێرت', master: 'دەنگی سەرەکی', mic: 'مایکی قسەکەر'};
const colors = ['#768fdc','#ffad69','#7ac5b4','#ad91d3','#70a780','#e7c96a','#d196a6','#74b9d8','#d77974','#ae9074','#a9ce70','#ce83c8','#92a78b','#ccb18a','#b9b8aa','#936f69'];
const phases = {idle: 'ئامادەیە', running: 'لە کاردایە', voices: 'هەڵبژاردنی قسەکەر', done: 'تەواو بوو', error: 'کارەکە تەواو نەبوو', cancelled: 'ڕاگیرا'};
const messages = [
  ['The media folder could not be found.', 'فۆڵدەری میدیا نەدۆزرایەوە. ڕێچکەکە بپشکنە.'],
  ['No readable video was found in the selected folder.', 'هیچ ڤیدیۆیەکی خوێندراوە لەم فۆڵدەرەدا نەدۆزرایەوە.'],
  ['Choose an existing output folder.', 'فۆڵدەرێکی بەردەست بۆ ئەنجام هەڵبژێرە.'],
  ['Could not create SyncCut Results.', 'فۆڵدەری SyncCut Results دروست نەبوو. لە ڕێکخستن شوێنێکی تر هەڵبژێرە.'],
  ['The Windows picker could not open.', 'پەنجەرەی هەڵبژاردن نەکرایەوە. ڕێچکەی تەواوی فۆڵدەرەکە بنووسە.'],
  ['FFmpeg / FFprobe could not be found.', 'FFmpeg و FFprobe نەدۆزرانەوە. بەشی دامەزراندن لە ڕێنمایی ببینە.'],
  ['Job cancelled', 'کارەکە ڕاگیرا.']
];

let polling = false;
let launching = false;
let submitting = false;
let running = false;
let jobVersion = 0;
let resultRun = '';
let voicesKey = '';
let savedVoices;

function make(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function notify(box, text) {
  const match = messages.find(([prefix]) => text.startsWith(prefix));
  const localized = match ? match[1] : text;
  box.textContent = localized;
  box.hidden = !localized;
}

async function api(route, data) {
  const options = data === undefined ? {} : {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-SyncCut': '1'},
    body: JSON.stringify(data)
  };
  const response = await fetch(route, options);
  const value = await response.json();
  if (!response.ok) throw Error(value.error || response.statusText);
  return value;
}

function action(callback) {
  return async event => {
    event?.preventDefault();
    const alert = byId('message');
    notify(alert, '');
    try {
      await callback();
    } catch (error) {
      notify(alert, error.message);
      alert.scrollIntoView({block: 'nearest'});
    }
  };
}

function button(text, callback, className) {
  const control = make('button', text, className);
  control.type = 'button';
  control.addEventListener('click', action(callback));
  return control;
}

function input(value = '', className) {
  const element = make('input', undefined, className);
  element.value = value;
  element.dir = className === 'path' ? 'ltr' : 'auto';
  return element;
}

function label(text, control) {
  const wrapper = make('label', text);
  wrapper.append(control);
  return wrapper;
}

function inputMode() {
  return find('input[name="input-mode"]:checked').value;
}

function updateOptions() {
  const manual = inputMode() === 'manual';
  byId('automatic').hidden = manual;
  byId('manual').hidden = !manual;
  const select = byId('mode');
  select.options[0].disabled = manual;
  select.options[0].hidden = manual;
  if (manual && select.value === 'auto') select.value = 'programme';
  byId('out').placeholder = manual ? 'D:\\Projects\\Episode' : 'SyncCut Results';
  byId('name').placeholder = manual ? 'ناوی پڕۆژە' : 'ناوی فۆڵدەری سەرچاوە';
  findAll('.programme-option').forEach(item => { item.hidden = !['auto', 'programme'].includes(select.value); });
  findAll('.podcast-option').forEach(item => { item.hidden = !['auto', 'podcast'].includes(select.value); });
}

function pick(kind) {
  return api('browse', {kind});
}

function addSource(source = {}) {
  const row = make('div', undefined, 'source-entry');
  const name = input(source.name);
  name.className = 'source-name';
  name.placeholder = 'Camera A';
  const role = make('select', undefined, 'source-role');
  for (const [value, text] of Object.entries(roles)) role.add(new Option(text, value));
  role.value = source.role || 'camera';
  const speaker = input(source.speaker);
  speaker.className = 'source-speaker';
  const channel = input(source.channel ?? 0);
  channel.className = 'source-channel';
  channel.type = 'number';
  channel.min = 0;
  channel.title = '٠ = کەناڵەکانی یەکەم ستریمی دەنگ';
  const color = make('select', undefined, 'source-color');
  colors.forEach((swatch, index) => {
    const option = new Option('● ' + (index + 1), index);
    option.style.color = swatch;
    color.add(option);
  });
  color.value = source.color ?? findAll('.source-entry').length % colors.length;
  function updateColor() { color.style.color = colors[color.value]; }
  color.addEventListener('change', updateColor);
  updateColor();
  function updateRole() {
    speaker.disabled = !['camera', 'wide', 'mic'].includes(role.value);
    channel.disabled = role.value === 'insert';
  }
  role.addEventListener('change', updateRole);
  updateRole();

  const caption = make('div', undefined, 'source-caption');
  caption.append(make('h3', 'سەرچاوە'), button('لابردن', () => row.remove(), 'quiet compact'));
  const fields = make('div', undefined, 'source-fields');
  fields.append(label('ناو', name), label('جۆر', role), label('قسەکەر', speaker), label('کەناڵ', channel), label('ڕەنگ', color));
  const path = input(source.path, 'path');
  path.spellcheck = false;
  path.placeholder = 'D:\\Footage\\Camera A';
  path.setAttribute('aria-label', 'ڕێچکەی سەرچاوە');
  async function browse(kind) {
    const selection = await pick(kind);
    if (selection.path) {
      path.value = selection.path;
      if (!name.value) name.value = selection.path.split(/[\\/]/).pop().replace(/\.[^.]+$/, '');
    }
  }
  const paths = make('div', undefined, 'path-row');
  paths.append(path, button('فۆڵدەر', () => browse('folder'), 'compact'), button('فایل', () => browse('file'), 'compact'));
  row.append(caption, fields, paths);
  byId('sources').append(row);
}

function config() {
  const cfg = {};
  for (const key of ['name', 'out', 'mode', 'fps']) cfg[key] = byId(key).value.trim();
  for (const key of ['pre', 'post', 'min_gap', 'min_shot']) {
    const field = byId(key);
    if (!field.validity.valid || !field.value) throw Error('بەهای ڕێکخستنەکانی مۆنتاژ بپشکنە.');
    cfg[key] = Number(field.value);
  }
  cfg.trust_tc = byId('trust_tc').checked;
  if (inputMode() === 'auto') {
    cfg.media_root = byId('media_root').value.trim();
    if (!cfg.media_root) throw Error('فۆڵدەری میدیا هەڵبژێرە یان ڕێچکەکەی بنووسە.');
  } else {
    cfg.sources = findAll('.source-entry').map(row => {
      const value = selector => find(selector, row).value.trim();
      return {
        name: value('.source-name'), path: value('.path'), role: value('.source-role'),
        speaker: value('.source-speaker'), channel: Number(value('.source-channel')), color: Number(value('.source-color'))
      };
    }).filter(source => source.name || source.path);
    if (!cfg.name || !cfg.out || !cfg.sources.length || cfg.sources.some(source => !source.name || !source.path)) {
      throw Error('ناوی پڕۆژە، فۆڵدەری ئەنجام و ناو و ڕێچکەی هەر سەرچاوەیەک پڕ بکەرەوە.');
    }
    if (savedVoices) cfg.voice_assignment = savedVoices;
  }
  return cfg;
}

function populate(cfg) {
  const manual = !cfg.media_root;
  find('input[name="input-mode"][value="' + (manual ? 'manual' : 'auto') + '"]').checked = true;
  const defaults = {name: '', out: '', mode: manual ? 'programme' : 'auto', fps: 'auto', pre: 5, post: 1, min_gap: 1, min_shot: 2.5, media_root: ''};
  for (const [key, fallback] of Object.entries(defaults)) byId(key).value = cfg[key] ?? fallback;
  byId('trust_tc').checked = Boolean(cfg.trust_tc);
  savedVoices = cfg.voice_assignment;
  byId('sources').replaceChildren();
  (cfg.sources?.length ? cfg.sources : [{}]).forEach(addSource);
  byId('settings').open = manual;
  updateOptions();
}

function lockControls() {
  const locked = running || launching || submitting;
  byId('controls').disabled = locked;
  byId('exit').disabled = locked;
}

async function run() {
  if (running || submitting) return;
  const cfg = config();
  submitting = true;
  jobVersion += 1;
  lockControls();
  try {
    await api('run', cfg);
    resultRun = '';
    voicesKey = '';
    byId('result').hidden = true;
    renderStatus({phase: 'running', progress: {stage: 'scan'}});
    if (matchMedia('(max-width: 850px)').matches) byId('status-card').scrollIntoView({block: 'start'});
  } finally {
    submitting = false;
    lockControls();
  }
  await update();
}

async function chooseAndRun() {
  launching = true;
  lockControls();
  try {
    const folder = await pick('folder');
    if (folder.path) {
      byId('media_root').value = folder.path;
      await run();
    }
  } finally {
    launching = false;
    lockControls();
  }
}

function showVoices(state) {
  const container = byId('voices');
  const key = JSON.stringify(state.voices);
  if (voicesKey === key) return;
  voicesKey = key;
  container.replaceChildren(make('p', 'گوێ لە نموونەکان بگرە و کامێرای قسەکەرەکە هەڵبژێرە.'));
  const choices = [];
  for (const voice of state.voices ?? []) {
    const block = make('div', undefined, 'voice-sample');
    const player = make('audio');
    player.controls = true;
    player.preload = 'metadata';
    player.src = 'audio/' + voice.id;
    const select = make('select');
    select.add(new Option('بۆ پێداچوونەوە', ''));
    for (const speaker of state.speakers) select.add(new Option(speaker, speaker));
    choices.push([voice.id, select]);
    block.append(label('دەنگ ' + (Number(voice.id) + 1), select), player);
    container.append(block);
  }
  container.append(button('بەردەوام بە', async () => {
    await api('voices', {mapping: Object.fromEntries(choices.map(([id, control]) => [id, control.value]))});
    await update();
  }, 'primary compact'));
}

function showResult(result) {
  const box = byId('result');
  box.hidden = false;
  if (resultRun === result.run) return;
  resultRun = result.run;

  const heading = make('div', undefined, 'result-heading');
  const title = make('h2', result.name);
  title.id = 'result-title';
  title.dir = 'auto';
  heading.append(title, make('span', modes[result.mode], 'result-mode'));
  const path = make('code', result.dir, 'result-path');
  path.dir = 'ltr';
  const metrics = make('dl', undefined, 'metrics');
  for (const [labelText, count] of [['ڤیدیۆ', result.video], ['دەنگ', result.audio], ['هاوکاتکردنی دەنگ', result.matches], ['تایملاین', result.timelines]]) {
    const metric = make('div', undefined, 'metric');
    metric.append(make('dt', labelText), make('dd', String(count)));
    metrics.append(metric);
  }

  const actions = make('div', undefined, 'row');
  const editorResult = make('p', undefined, 'editor-result');
  editorResult.setAttribute('role', 'status');
  const resolve = button('هاوردەکردن بۆ Resolve', async () => {
    resolve.disabled = true;
    editorResult.textContent = '';
    try {
      const project = await api('resolve', {});
      editorResult.textContent = project.project + ' · ' + project.timelines + ' تایملاین';
      if (project.notes?.length) editorResult.textContent += '\n' + project.notes.join('\n');
    } finally {
      resolve.disabled = false;
    }
  });
  const report = make('a', 'تۆماری هاوکاتکردن');
  report.href = 'report';
  actions.append(button('کردنەوەی فۆڵدەری ئەنجام', () => api('open', {}), 'primary'), resolve, report);
  box.replaceChildren(heading, path, metrics, actions, editorResult,
    make('p', 'لە Premiere، فایلی Premiere_Project.xml هاوردە بکە.', 'result-help'));

  const reviewTotal = result.reviews + result.skipped;
  if (reviewTotal) {
    const review = make('details', undefined, 'review');
    const files = make('ul', undefined, 'review-files');
    for (const item of result.review_items) {
      const entry = make('li');
      entry.append(make('bdi', item.file), make('small', item.note));
      files.append(entry);
    }
    review.append(make('summary', reviewTotal + ' فایل بۆ پێداچوونەوە'), files);
    if (reviewTotal > result.review_items.length) {
      review.append(make('p', 'لیستی تەواو لە تۆماری هاوکاتکردندایە.', 'result-help'));
    }
    box.append(review);
  }
  if (result.edit_checks) {
    const checks = make('details', undefined, 'review');
    const list = make('ul', undefined, 'review-files');
    for (const marker of result.edit_review) {
      const item = make('li');
      item.append(make('bdi', marker.name), make('small', 'فریم ' + marker.frame + ' · ' + marker.note));
      list.append(item);
    }
    checks.append(make('summary', result.edit_checks + ' شوێن لە تایملاینی مۆنتاژ بۆ پێداچوونەوە'), list);
    if (result.edit_checks > result.edit_review.length) {
      checks.append(make('p', 'هەموو مارکەکان لە تایملاینی مۆنتاژدان.', 'result-help'));
    }
    box.append(checks);
  }
}

function renderStatus(state) {
  const status = byId('phase');
  if (status.dataset.phase !== state.phase) {
    status.dataset.phase = state.phase;
    status.textContent = phases[state.phase] ?? state.phase;
  }
  running = ['running', 'voices'].includes(state.phase);
  lockControls();
  byId('cancel').hidden = !running;
  byId('voices').hidden = state.phase !== 'voices';
  const current = stages.findIndex(stage => stage.dataset.stage === state.progress?.stage);
  stages.forEach((stage, index) => {
    stage.classList.toggle('complete', state.phase === 'done' || index < current);
    if (index === current && running) stage.setAttribute('aria-current', 'step');
    else stage.removeAttribute('aria-current');
  });

  byId('progress-area').hidden = !running || current < 0;
  const {file, current: item, total} = state.progress ?? {};
  if (total) {
    progress.max = total;
    progress.value = Math.max(0, item - 1);
    byId('progress-count').textContent = item + ' / ' + total;
  } else {
    progress.removeAttribute('value');
    byId('progress-count').textContent = '';
  }
  byId('progress-file').textContent = file ?? '';
  byId('progress-file').title = file ?? '';
  byId('log').textContent = (state.log ?? []).join('\n');
  byId('log-panel').hidden = !state.log?.length;
  notify(byId('status-error'), state.error ?? '');
  if (state.phase === 'voices') showVoices(state);
  if (state.phase === 'done' && state.result) showResult(state.result);
}

async function update() {
  if (polling || submitting) return;
  polling = true;
  const version = jobVersion;
  try {
    const state = await api('state');
    if (version === jobVersion) renderStatus(state);
  } catch (error) {
    notify(byId('status-error'), error.message);
  } finally {
    polling = false;
  }
}

byId('pick-run').onclick = action(chooseAndRun);
byId('run-path').onclick = action(run);
byId('media_root').addEventListener('keydown', event => { if (event.key === 'Enter') action(run)(event); });
byId('run-manual').onclick = action(run);
byId('cancel').onclick = action(async () => {
  await api('cancel', {});
  await update();
});
byId('out-picker').onclick = action(async () => {
  const folder = await pick('folder');
  if (folder.path) byId('out').value = folder.path;
});
byId('load').onclick = action(async () => {
  const setup = await pick('setup');
  if (setup.config) populate(setup.config);
});
byId('add').onclick = () => addSource();
byId('tree').onclick = action(async () => {
  const tree = await pick('tree');
  if (!tree.path) return;
  if (!tree.folders.length) throw Error('ژێرفۆڵدەر نەدۆزرایەوە. خودی فۆڵدەرەکە وەک سەرچاوە زیاد بکە.');
  findAll('.source-entry').filter(row => !find('.path', row).value && !find('.source-name', row).value).forEach(row => row.remove());
  for (const folder of tree.folders) {
    const name = folder.name.toLowerCase();
    const role = /insert|b[ _-]?roll|cutaway|ئینسێرت/.test(name) ? 'insert'
      : /master|mix|recorder/.test(name) ? 'master'
      : /wide|گشتی/.test(name) ? 'wide'
      : /mic|lav/.test(name) ? 'mic' : 'camera';
    addSource({...folder, role});
  }
});
byId('mode').addEventListener('change', updateOptions);
findAll('input[name="input-mode"]').forEach(control => control.addEventListener('change', updateOptions));
byId('exit').onclick = action(async () => {
  await api('exit', {});
  clearInterval(timer);
  document.body.replaceChildren(make('main', 'Nihad SyncCut داخرا. دەتوانیت ئەم تابە دابخەیت.'));
});

addSource();
updateOptions();
const timer = setInterval(update, 900);
update();
