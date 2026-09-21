import { parseRich } from './rich.js';

// ---------------------------------------------------------------- helpers
const $ = (selector, root = document) => root.querySelector(selector);

/** Build an element. Text always goes in as text nodes, never as HTML. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'text') el.textContent = value;
    else if (key === 'value') el.value = value;
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return el;
}

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function errorFrom(response) {
  let detail = response.statusText || `Error ${response.status}`;
  try {
    const body = await response.json();
    if (typeof body.detail === 'string') detail = body.detail;
    else if (Array.isArray(body.detail) && body.detail[0]?.msg) detail = body.detail[0].msg;
  } catch { /* keep the status text */ }
  return new ApiError(detail, response.status);
}

async function api(path, { method = 'GET', json, form, signal } = {}) {
  const init = { method, headers: {}, credentials: 'same-origin', signal };
  if (json !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(json);
  }
  if (form) init.body = form;
  const response = await fetch(path, init);
  if (response.status === 401 && !path.startsWith('/api/auth/')) {
    await signedOut();
    throw new ApiError('Please sign in.', 401);
  }
  if (!response.ok) throw await errorFrom(response);
  return response.status === 204 ? null : response.json();
}

const state = {
  user: null, collections: [], documents: [], jobs: new Map(), notices: [],
  scope: new Set(), subject: 'General', streaming: null,
};

function loadPrefs() {
  try {
    const prefs = JSON.parse(localStorage.getItem('studybot.prefs') || '{}');
    if (Array.isArray(prefs.scope)) state.scope = new Set(prefs.scope);
    if (typeof prefs.subject === 'string' && prefs.subject) state.subject = prefs.subject;
  } catch { /* storage may be blocked; the app works without it */ }
}
function savePrefs() {
  try {
    localStorage.setItem('studybot.prefs', JSON.stringify({ scope: [...state.scope], subject: state.subject }));
  } catch { /* ignore */ }
}

// ---------------------------------------------------------------- sign in / up
async function fetchStatus() {
  try { return await (await fetch('/api/auth/status', { credentials: 'same-origin' })).json(); }
  catch { return { has_users: true, registration_open: false, user: null }; }
}

async function signedOut() {
  for (const source of trackers.values()) source.close();
  trackers.clear();
  state.user = null;
  state.jobs.clear();
  state.notices = [];
  renderAuth(await fetchStatus());
}

function renderAuth(status) {
  document.body.dataset.view = '';
  let mode = status.has_users ? 'login' : 'register';
  const root = $('#app');

  const draw = () => {
    const error = h('p', { class: 'error-text', role: 'alert' });
    const username = h('input', { class: 'input', id: 'username', autocomplete: 'username', required: true, maxlength: 32 });
    const password = h('input', {
      class: 'input', id: 'password', type: 'password', required: true, maxlength: 128,
      autocomplete: mode === 'login' ? 'current-password' : 'new-password',
    });
    const submit = h('button', { class: 'btn primary', type: 'submit', text: mode === 'login' ? 'Sign in' : 'Create account' });
    const form = h('form', {
      onsubmit: async (event) => {
        event.preventDefault();
        submit.disabled = true;
        error.textContent = '';
        try {
          state.user = await api(`/api/auth/${mode === 'login' ? 'login' : 'register'}`,
            { method: 'POST', json: { username: username.value, password: password.value } });
          await startApp();
        } catch (err) {
          error.textContent = err.message;
          submit.disabled = false;
        }
      },
    },
      h('div', { class: 'field' }, h('label', { for: 'username', text: 'Username' }), username),
      h('div', { class: 'field' }, h('label', { for: 'password', text: 'Password' }), password,
        mode === 'register' ? h('p', { class: 'hint', text: 'At least 8 characters.' }) : null),
      submit, error);

    const tabs = status.has_users && status.registration_open ? h('div', { class: 'auth-tabs', role: 'group' },
      h('button', { class: 'btn', type: 'button', 'aria-pressed': String(mode === 'login'), text: 'Sign in', onclick: () => { mode = 'login'; draw(); } }),
      h('button', { class: 'btn', type: 'button', 'aria-pressed': String(mode === 'register'), text: 'Create account', onclick: () => { mode = 'register'; draw(); } })) : null;

    root.replaceChildren(h('div', { class: 'auth-wrap' }, h('div', { class: 'auth-card' },
      h('h1', {}, 'Study', h('span', { class: 'muted', text: 'Bot' })),
      h('p', { class: 'lede', text: status.has_users ? 'Ask questions about your own notes, slides and lectures.'
        : 'Welcome! Create the first account. It will be the owner of this StudyBot.' }),
      tabs, form)));
    username.focus();
  };
  draw();
}

// ---------------------------------------------------------------- app shell
async function startApp() {
  renderShell();
  await Promise.all([loadLibrary(), resumeJobs()]);
}

function renderShell() {
  document.body.dataset.view = 'chat';
  const setView = (view) => {
    document.body.dataset.view = view;
    for (const button of document.querySelectorAll('.tabbar button')) {
      button.setAttribute('aria-current', String(button.dataset.view === view));
    }
  };
  $('#app').replaceChildren(h('div', { class: 'app-shell' },
    h('header', { class: 'topbar' },
      h('div', { class: 'brand' }, 'Study', h('span', { text: 'Bot' })),
      h('div', { class: 'who' }, h('span', { class: 'name muted', text: state.user.username }),
        h('button', { class: 'btn small', type: 'button', text: 'Sign out', onclick: async () => {
          try { await api('/api/auth/logout', { method: 'POST' }); } catch { /* already signed out */ }
          await signedOut();
        } }))),
    h('main', { class: 'layout' }, buildLibraryPane(), buildChatPane()),
    h('nav', { class: 'tabbar', 'aria-label': 'Sections' },
      h('button', { type: 'button', dataset: { view: 'library' }, 'aria-current': 'false', text: 'Library', onclick: () => setView('library') }),
      h('button', { type: 'button', dataset: { view: 'chat' }, 'aria-current': 'true', text: 'Ask', onclick: () => setView('chat') }))));
}

// ---------------------------------------------------------------- library pane
const ALLOWED = ['.pdf', '.pptx', '.docx'];

function buildLibraryPane() {
  const fileInput = h('input', { type: 'file', id: 'file-input', class: 'sr-only', multiple: true,
    accept: '.pdf,.pptx,.docx', onchange: (e) => { uploadFiles([...e.target.files]); e.target.value = ''; } });
  const drop = h('div', { class: 'dropzone', id: 'dropzone',
    ondragover: (e) => { e.preventDefault(); drop.classList.add('over'); },
    ondragleave: () => drop.classList.remove('over'),
    ondrop: (e) => { e.preventDefault(); drop.classList.remove('over'); uploadFiles([...e.dataTransfer.files]); } },
    h('p', { text: 'Drop PDF, PowerPoint or Word files here' }),
    h('button', { class: 'btn primary', type: 'button', text: 'Choose files', onclick: () => fileInput.click() }), fileInput);

  const subject = h('input', { class: 'input', id: 'subject', list: 'subject-options', value: state.subject, maxlength: 60,
    'aria-describedby': 'subject-hint', onchange: (e) => { state.subject = e.target.value.trim() || 'General'; e.target.value = state.subject; savePrefs(); } });
  const link = h('input', { class: 'input', id: 'yt-url', type: 'url', placeholder: 'https://www.youtube.com/watch?v=…', 'aria-label': 'YouTube link' });
  const addLink = async () => {
    const url = link.value.trim();
    if (!url) return;
    try {
      const job = await api('/api/documents/youtube', { method: 'POST', json: { url, collection: state.subject } });
      link.value = '';
      trackJob(job, 'YouTube video');
    } catch (err) { notify('error', err.message); }
  };
  link.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); addLink(); } });

  return h('section', { class: 'pane library', 'aria-label': 'Your library' },
    h('div', { class: 'card section stack' },
      h('h2', { text: 'Add study material' }),
      h('div', { class: 'field' }, h('label', { for: 'subject', text: 'Add to subject' }), subject, h('datalist', { id: 'subject-options' }),
        h('p', { class: 'hint', id: 'subject-hint', text: 'Pick an existing subject or type a new name.' })),
      drop,
      h('div', { class: 'field' }, h('label', { for: 'yt-url', text: 'Or add a YouTube video' }),
        h('div', { class: 'row' }, link, h('button', { class: 'btn', type: 'button', text: 'Add', onclick: addLink })),
        h('p', { class: 'hint', text: 'Uses the video’s English captions.' })),
      h('div', { class: 'jobs', id: 'jobs', 'aria-live': 'polite' })),
    h('div', { class: 'card section' }, h('h2', { text: 'Your subjects' }), h('div', { id: 'subjects' })));
}

async function loadLibrary() {
  const [collections, documents] = await Promise.all([api('/api/collections'), api('/api/documents')]);
  state.collections = collections;
  state.documents = documents;
  const names = new Set(collections.map((c) => c.name));
  state.scope = new Set([...state.scope].filter((n) => names.has(n)));
  renderLibrary();
  renderScope();
}

function renderLibrary() {
  const options = $('#subject-options');
  if (options) options.replaceChildren(...state.collections.map((c) => h('option', { value: c.name })));
  const box = $('#subjects');
  if (!box) return;
  if (!state.collections.length) {
    box.replaceChildren(h('div', { class: 'empty', text: 'Nothing here yet. Add a file or a YouTube link above and it will show up here.' }));
    return;
  }
  box.replaceChildren(...state.collections.map((collection) => {
    const docs = state.documents.filter((d) => d.collection_id === collection.id);
    const checkbox = h('input', { type: 'checkbox', checked: state.scope.has(collection.name) ? true : null,
      'aria-label': `Ask only about ${collection.name}`,
      onchange: (e) => { e.target.checked ? state.scope.add(collection.name) : state.scope.delete(collection.name); savePrefs(); renderScope(); } });
    return h('div', { class: 'subject' },
      h('div', { class: 'subject-head' },
        h('label', { title: 'Tick to ask only about this subject' }, checkbox,
          h('span', { class: 'name', text: collection.name }), h('span', { class: 'count', text: `${docs.length}` })),
        h('button', { class: 'btn small ghost danger', type: 'button', text: 'Delete', 'aria-label': `Delete subject ${collection.name}`, onclick: () => deleteCollection(collection) })),
      docs.length ? docs.map(docRow) : h('div', { class: 'empty', text: 'No documents yet.' }));
  }));
}

const TYPE_LABEL = { pdf: 'PDF', pptx: 'PPTX', docx: 'DOCX', youtube: 'YouTube' };

function docRow(doc) {
  return h('div', { class: 'doc' },
    h('div', { class: 'info' },
      h('div', { class: 'doc-title' }, h('span', { class: 'tag', text: TYPE_LABEL[doc.type] || doc.type }), doc.title),
      h('div', { class: 'meta', text: `${doc.chunks} passages` }),
      ...doc.warnings.map((w) => h('div', { class: 'warn', text: w }))),
    h('button', { class: 'btn small ghost', type: 'button', text: 'Re-index', title: 'Read this document again', onclick: () => reindex(doc) }),
    h('button', { class: 'btn small ghost danger', type: 'button', text: 'Delete', 'aria-label': `Delete ${doc.title}`, onclick: () => deleteDocument(doc) }));
}

async function deleteDocument(doc) {
  if (!confirm(`Delete “${doc.title}”? It will no longer be used to answer questions.`)) return;
  try { await api(`/api/documents/${doc.id}`, { method: 'DELETE' }); await loadLibrary(); } catch (err) { notify('error', err.message); }
}
async function deleteCollection(collection) {
  if (!confirm(`Delete the subject “${collection.name}” and all ${collection.documents} document(s) in it?`)) return;
  try { await api(`/api/collections/${collection.id}`, { method: 'DELETE' }); await loadLibrary(); } catch (err) { notify('error', err.message); }
}
async function reindex(doc) {
  try { trackJob(await api(`/api/documents/${doc.id}/reindex`, { method: 'POST' }), doc.title); } catch (err) { notify('error', err.message); }
}

// ---------------------------------------------------------------- uploads and jobs
let noticeSeq = 0;

function notify(kind, text) {
  state.notices.push({ id: ++noticeSeq, kind, text });  // not crypto.randomUUID: it needs HTTPS
  renderJobs();
}

async function uploadFiles(files) {
  for (const file of files) {
    const name = file.name.toLowerCase();
    if (!ALLOWED.some((ext) => name.endsWith(ext))) {
      const old = name.endsWith('.doc') || name.endsWith('.ppt');
      notify('error', old ? `${file.name}: old .doc/.ppt files are not supported. Re-save as .docx/.pptx.`
        : `${file.name}: only PDF, PowerPoint (.pptx) and Word (.docx) files can be added.`);
      continue;
    }
    const form = new FormData();
    form.append('file', file);
    form.append('collection', state.subject);
    try { trackJob(await api('/api/documents', { method: 'POST', form }), file.name); }
    catch (err) { notify('error', `${file.name}: ${err.message}`); }
  }
}

const trackers = new Map();
const STAGE = { starting: 'Starting…', reading: 'Reading the file…', chunking: 'Splitting into passages…',
  embedding: 'Learning the content…', indexing: 'Saving…', 'queued again': 'Waiting…' };

function jobStateText(job) {
  if (job.status === 'pending') return 'Waiting in line…';
  if (job.status === 'running') return job.kind === 'youtube' && job.stage === 'reading' ? 'Fetching captions…' : (STAGE[job.stage] || 'Working…');
  if (job.status === 'done') return `Added ✓  ${job.chunks} passages`;
  return job.error || 'Something went wrong.';
}

function trackJob(job, label) {
  state.jobs.set(job.id, { ...job, label: label || job.title || 'Document' });
  renderJobs();
  const update = (next) => {
    state.jobs.set(next.id, { ...next, label: state.jobs.get(next.id)?.label });
    renderJobs();
    if (next.status === 'done' || next.status === 'failed') {
      trackers.get(next.id)?.close();
      trackers.delete(next.id);
      if (next.status === 'done') { loadLibrary().catch(() => {}); setTimeout(() => { state.jobs.delete(next.id); renderJobs(); }, 9000); }
    }
  };
  const source = new EventSource(`/api/jobs/${job.id}/events`);
  trackers.set(job.id, source);
  source.addEventListener('job', (event) => update(JSON.parse(event.data)));
  source.onerror = () => {  // stream dropped: fall back to polling this one job
    source.close();
    trackers.delete(job.id);
    const poll = async () => {
      try {
        const next = await api(`/api/jobs/${job.id}`);
        update(next);
        if (next.status === 'pending' || next.status === 'running') setTimeout(poll, 1500);
      } catch { /* signed out or gone */ }
    };
    poll();
  };
}

async function resumeJobs() {
  for (const job of (await api('/api/jobs')).reverse()) {
    if (job.status === 'pending' || job.status === 'running') trackJob(job, job.title || (job.kind === 'youtube' ? 'YouTube video' : 'Document'));
  }
}

function renderJobs() {
  const box = $('#jobs');
  if (!box) return;
  const rows = [];
  for (const notice of state.notices) {
    rows.push(h('div', { class: 'job failed', role: 'alert' },
      h('div', { class: 'state', text: notice.text }),
      h('button', { class: 'btn small ghost', type: 'button', text: 'Dismiss', onclick: () => { state.notices = state.notices.filter((n) => n.id !== notice.id); renderJobs(); } })));
  }
  for (const job of state.jobs.values()) {
    const active = job.status === 'pending' || job.status === 'running';
    rows.push(h('div', { class: `job ${job.status === 'done' ? 'done' : job.status === 'failed' ? 'failed' : ''}` },
      h('div', { class: 'title', text: job.label }),
      h('div', { class: 'state', text: jobStateText(job) }),
      active ? h('div', { class: 'bar' }, h('i')) : null,
      ...(job.warnings || []).map((w) => h('div', { class: 'note', text: w })),
      job.status === 'failed' ? h('button', { class: 'btn small ghost', type: 'button', text: 'Dismiss', onclick: () => { state.jobs.delete(job.id); renderJobs(); } }) : null));
  }
  box.replaceChildren(...rows);
}

// ---------------------------------------------------------------- chat pane
function buildChatPane() {
  const input = h('textarea', { id: 'question', rows: 1, placeholder: 'Ask about your notes…', 'aria-label': 'Your question', maxlength: 2000,
    oninput: (e) => { e.target.style.height = 'auto'; e.target.style.height = `${Math.min(e.target.scrollHeight, 160)}px`; },
    onkeydown: (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } } });
  return h('section', { class: 'pane chat', 'aria-label': 'Ask a question' },
    h('div', { class: 'card chat-card' },
      h('div', { class: 'scope', id: 'scope' }),
      h('div', { class: 'messages', id: 'messages', 'aria-live': 'polite' },
        h('div', { class: 'welcome', id: 'welcome' }, h('h2', { text: 'Ask anything about your material' }),
          h('p', { text: 'Answers come only from what you have added, with sources you can check. If it is not in your notes, StudyBot will say so.' }))),
      h('div', { class: 'composer' }, input,
        h('button', { class: 'btn primary', id: 'send', type: 'button', text: 'Ask', onclick: () => (state.streaming ? state.streaming.abort() : send()) }))));
}

function renderScope() {
  const el = $('#scope');
  if (!el) return;
  el.replaceChildren(...(state.scope.size
    ? ['Asking in: ', h('strong', { text: [...state.scope].join(', ') })]
    : ['Asking across ', h('strong', { text: 'all your subjects' }), state.collections.length > 1 ? '. Tick a subject to narrow it.' : '.']));
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && url.hostname === 'www.youtube.com' ? url.href : null;
  } catch { return null; }
}

function citeButton(n) {
  return h('button', { class: 'cite', type: 'button', text: String(n), title: `Show source ${n}`, 'aria-label': `Show source ${n}`,
    onclick: (e) => {
      const row = e.currentTarget.closest('.msg')?.querySelector(`.source[data-n="${n}"]`);
      if (!row) return;
      const details = row.closest('details');
      if (details) details.open = true;
      row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      row.classList.add('flash');
      setTimeout(() => row.classList.remove('flash'), 1600);
    } });
}

function inlineNodes(tokens) {
  return tokens.map((t) => (t.t === 'text' ? document.createTextNode(t.v) : t.t === 'strong' ? h('strong', { text: t.v })
    : t.t === 'code' ? h('code', { text: t.v }) : citeButton(t.n)));
}

function blockNode(block) {
  switch (block.type) {
    case 'h': return h('p', { class: 'answer-heading' }, inlineNodes(block.inline));
    case 'ul': case 'ol': return h(block.type, {}, block.items.map((item) => h('li', {}, inlineNodes(item))));
    case 'pre': return h('pre', {}, h('code', { text: block.text }));
    case 'table': return h('table', {},
      block.head ? h('thead', {}, h('tr', {}, block.head.map((c) => h('th', {}, inlineNodes(c))))) : null,
      h('tbody', {}, block.rows.map((row) => h('tr', {}, row.map((c) => h('td', {}, inlineNodes(c)))))));
    default: return h('p', {}, inlineNodes(block.inline));
  }
}

function renderRich(el, text) { el.replaceChildren(...parseRich(text).map(blockNode)); }

function sourceRow(source) {
  const label = source.location ? `${source.title} · ${source.location}` : source.title;
  const link = safeUrl(source.url);
  return h('div', { class: 'source', dataset: { n: source.n }, title: source.header },
    h('span', { class: 'n', text: `[${source.n}]` }),
    link ? h('a', { href: link, target: '_blank', rel: 'noopener noreferrer', text: label }) : h('span', { text: label }));
}

function renderSources(container, sources, cited) {
  const used = sources.filter((s) => cited.includes(s.n));
  const others = sources.filter((s) => !cited.includes(s.n));
  container.replaceChildren(
    used.length ? h('h3', { text: 'Sources' }) : null, ...used.map(sourceRow),
    others.length ? h('details', { class: 'others' },
      h('summary', { text: `${others.length} other passage${others.length > 1 ? 's' : ''} considered` }),
      ...others.map((s) => h('div', {}, sourceRow(s), h('div', { class: 'snippet', text: s.snippet })))) : null);
}

function nearBottom(el) { return el.scrollHeight - el.scrollTop - el.clientHeight < 80; }

async function send() {
  const input = $('#question');
  const question = input.value.trim();
  if (!question || state.streaming) return;
  $('#welcome')?.remove();
  const messages = $('#messages');
  messages.append(h('div', { class: 'msg user', text: question }));
  input.value = '';
  input.style.height = 'auto';

  const status = h('div', { class: 'status' }, h('span', { class: 'dots' }, h('i'), h('i'), h('i')), h('span', { class: 'phase', text: 'Searching your notes…' }));
  const answer = h('div', { class: 'answer', hidden: true });
  const flags = h('div', { class: 'flags' });
  const sourcesBox = h('div', { class: 'sources' });
  const foot = h('div', { class: 'foot' });
  messages.append(h('div', { class: 'msg bot' }, status, answer, flags, sourcesBox, foot));
  messages.scrollTop = messages.scrollHeight;

  const controller = new AbortController();
  state.streaming = controller;
  const sendButton = $('#send');
  sendButton.textContent = 'Stop';
  const started = Date.now();
  const phase = $('.phase', status);
  let label = 'Searching your notes…';
  const ticker = setInterval(() => { phase.textContent = `${label} ${Math.round((Date.now() - started) / 1000)}s`; }, 1000);

  let raw = '', sources = [], finished = false, frame = 0;
  const paint = () => { frame = 0; const stick = nearBottom(messages); renderRich(answer, raw); if (stick) messages.scrollTop = messages.scrollHeight; };
  const flag = (text, kind = '') => flags.append(h('div', { class: `flag ${kind}`, text }));

  const handlers = {
    sources(list) { sources = list; label = list.length ? `Reading ${list.length} passage${list.length > 1 ? 's' : ''}…` : 'Checking…'; },
    token({ text }) {
      if (answer.hidden) { answer.hidden = false; status.hidden = true; }
      raw += text;
      if (!frame) frame = requestAnimationFrame(paint);
    },
    done(result) {
      finished = true;
      if (frame) cancelAnimationFrame(frame);
      status.hidden = true;
      answer.hidden = false;
      renderRich(answer, result.text);  // the server's cleaned text replaces whatever was streamed
      answer.classList.toggle('refused', result.refused);
      if (result.invalid_citations) flag(`Removed ${result.invalid_citations} reference${result.invalid_citations > 1 ? 's' : ''} to sources that do not exist.`);
      if (result.empty) flag('The model did not write an answer. Try asking again or rephrasing.', 'error');
      else if (!result.refused && !result.cited.length) flag('No source was cited for this answer, so check it against the passages below.');
      if (!result.refused) renderSources(sourcesBox, sources, result.cited);  // nothing was answered from them
      if (!result.gated) foot.textContent = `Answered in ${result.seconds}s`;
    },
    error({ message }) { finished = true; status.hidden = true; flag(message, 'error'); },
  };

  try {
    await streamChat({ question, collections: state.scope.size ? [...state.scope] : null }, handlers, controller.signal);
    if (!finished) { status.hidden = true; flag('The connection ended before the answer was complete.', 'error'); }
  } catch (err) {
    status.hidden = true;
    if (err.name === 'AbortError') { if (raw) { answer.hidden = false; renderRich(answer, raw); } flag('Stopped.'); }
    else flag(err.message, 'error');
  } finally {
    clearInterval(ticker);
    state.streaming = null;
    sendButton.textContent = 'Ask';
    messages.scrollTop = messages.scrollHeight;
    input.focus();
  }
}

async function streamChat(payload, handlers, signal) {
  const response = await fetch('/api/chat', { method: 'POST', credentials: 'same-origin', signal,
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if (response.status === 401) { await signedOut(); throw new ApiError('Please sign in.', 401); }
  if (!response.ok) throw await errorFrom(response);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  const dispatch = (block) => {
    let event = 'message'; let data = '';
    for (const line of block.split('\n')) {
      if (line.startsWith('event: ')) event = line.slice(7);
      else if (line.startsWith('data: ')) data += line.slice(6);
    }
    if (data && handlers[event]) handlers[event](JSON.parse(data));
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end;
    while ((end = buffer.indexOf('\n\n')) >= 0) { dispatch(buffer.slice(0, end)); buffer = buffer.slice(end + 2); }
  }
}

// ---------------------------------------------------------------- start
async function init() {
  loadPrefs();
  const status = await fetchStatus();
  if (!status.user) { renderAuth(status); return; }
  state.user = status.user;
  try { await startApp(); } catch (err) { if (err.status !== 401) console.error(err); }
}

init();
