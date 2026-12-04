const host = location.port === '3000' ? 'http://127.0.0.1:8001' : '';
const app = document.querySelector('#app');
const pages = {
  attendance: { label: 'Overview', title: 'Overview', description: 'Daily activity across your classrooms.' },
  students: { label: 'Students', title: 'Student directory', description: 'Manage student profiles, photos, and class enrollment.' },
  classes: { label: 'Classes', description: 'Create classes and manage their student rosters.' },
  cameras: { label: 'Live cameras', title: 'Live cameras', description: 'Set up a camera and view its live feed.' },
  staff: { label: 'Teachers', description: 'Manage teacher accounts and class assignments.' },
};

const storedToken = localStorage.getItem('signal_token') || '';
let token = storedToken;
let pageVersion = 0;
let disposePage = () => {};

const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));
const fullName = student => `${student.first_name} ${student.last_name}`;
const className = group => [group.name, group.section].filter(Boolean).join(' · ');
const option = (id, label) => `<option value="${escape(id)}">${escape(label)}</option>`;
const empty = message => `<p class="empty">${escape(message)}</p>`;
const notice = '<p class="notice" data-notice role="status"></p>';

function classOptions(groups, showRosterCount = false) {
  const names = groups.map(className);
  const repeated = new Set(names.filter((name, index) => names.indexOf(name) !== index));
  return groups.map(group => {
    const name = className(group);
    const parts = [name];
    if (repeated.has(name)) parts.push(`Class #${group.id}`);
    if (showRosterCount) {
      const count = group.active_student_count;
      parts.push(`${count} student${count === 1 ? '' : 's'}`);
    }
    return option(group.id, parts.join(' · '));
  }).join('');
}

function defaultClass(groups) {
  return groups.reduce((best, group) => group.active_student_count > best.active_student_count ? group : best).id;
}

function today() {
  const now = new Date();
  return [now.getFullYear(), now.getMonth() + 1, now.getDate()]
    .map(part => String(part).padStart(2, '0')).join('-');
}

function dateLabels(value) {
  const date = new Date(`${value}T12:00:00`);
  return {
    weekday: new Intl.DateTimeFormat('en-US', { weekday: 'long' }).format(date).toUpperCase(),
    long: new Intl.DateTimeFormat('en-US', { month: 'long', day: 'numeric' }).format(date).toUpperCase(),
    short: new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' }).format(date).toUpperCase(),
  };
}

function updateOverviewDate(value) {
  if (!value) return;
  const labels = dateLabels(value);
  const eyebrow = app.querySelector('.overview-eyebrow');
  const button = app.querySelector('#overview-date-button span');
  if (eyebrow) eyebrow.textContent = `${labels.weekday}, ${labels.long}`;
  if (button) button.textContent = labels.short;
}

async function api(path, { method = 'GET', body, signal } = {}) {
  const requestToken = token;
  const headers = requestToken ? { Authorization: `Bearer ${requestToken}` } : {};
  const multipart = body instanceof FormData;
  if (body && !multipart) headers['Content-Type'] = 'application/json';
  const response = await fetch(host + '/api/v1' + path, {
    method, headers, signal, body: multipart ? body : body ? JSON.stringify(body) : undefined,
  });
  if (response.ok) {
    if (response.status === 204) return;
    return response.headers.get('content-type')?.startsWith('image/') ? response.blob() : response.json();
  }
  const error = await response.json().catch(() => ({}));
  if (response.status === 401 && path !== '/auth/token' && token === requestToken) signOut();
  throw new Error(typeof error.detail === 'string' ? error.detail : `Request failed (${response.status}).`);
}

async function list(path, filters = {}) {
  const all = [];
  let total;
  do {
    const query = new URLSearchParams({ ...filters, skip: all.length, limit: 100 });
    const result = await api(`${path}?${query}`);
    all.push(...result.items);
    total = result.total;
    if (!result.items.length) break;
  } while (all.length < total);
  return all;
}

const storedTheme = localStorage.getItem('technula_theme') || 'light';
if (storedTheme === 'dark') document.documentElement.dataset.theme = 'dark';

function ensureToastStack() {
  let stack = document.querySelector('#toast-stack');
  if (!stack) {
    stack = document.createElement('div');
    stack.id = 'toast-stack';
    stack.className = 'toast-stack';
    stack.setAttribute('aria-live', 'polite');
    document.body.append(stack);
  }
  return stack;
}

function toast(text, type = 'success') {
  if (!text) return;
  const stack = ensureToastStack();
  const item = document.createElement('div');
  item.className = `toast ${type}`;
  item.innerHTML = `<span>${escape(text)}</span><button type="button" aria-label="Dismiss">×</button>`;
  const close = () => item.remove();
  item.querySelector('button').addEventListener('click', close);
  stack.append(item);
  setTimeout(close, 3600);
}

function skeletonHTML() {
  return `<div class="skeleton-grid" aria-hidden="true">
    <div class="skeleton-row"><div class="skeleton-box"></div><div class="skeleton-box"></div><div class="skeleton-box"></div></div>
    <div class="skeleton-box skeleton-panel"></div>
  </div>`;
}

function message(container, text, failed = false) {
  const target = container.querySelector('[data-notice]');
  if (target) {
    target.textContent = text;
    target.classList.toggle('error', failed);
  }
  if (text) toast(text, failed ? 'error' : 'success');
}

async function busy(button, container, action) {
  button.disabled = true;
  message(container, '');
  try {
    await action();
  } catch (error) {
    message(container, error.message, true);
  } finally {
    button.disabled = false;
  }
}

function bindForm(form, action) {
  form.addEventListener('submit', event => {
    event.preventDefault();
    return busy(event.submitter || form.querySelector('[type=submit]'), form,
      () => action(Object.fromEntries(new FormData(form))));
  });
}

function signOut() {
  token = '';
  localStorage.removeItem('signal_token');
  render();
}

function logo() {
  return '<div class="brand"><img class="brand-logo" src="/assets/classroom-signal-logo-hd.png" alt=""><span class="brand-pill"><span class="brand-wordmark"><img src="/assets/technula-wordmark-hd.png" alt="TECHNULA"></span></span></div>';
}

function poweredBy() {
  return '<div class="powered-by" aria-label="Powered by TECHNULA"><span>POWERED BY</span><img src="/assets/technula-wordmark-hd.png" alt="TECHNULA"></div>';
}

function attendanceOverview(enrolled, statuses) {
  return `<div class="overview register-overview" aria-label="Register totals">
    <div class="metric" data-metric="ENROLLED"><span>Students in this class</span><strong>${enrolled}</strong></div>
    ${Object.entries(statuses).map(([value, label]) =>
      `<div class="metric" data-metric="${value}"><span>${label}</span><strong>0</strong></div>`).join('')}
  </div>`;
}

function downloadAttendance(rows, classLabel, classId, date, statuses) {
  const fields = [
    ['Date', 'Class', 'Student ID', 'Student', 'Status'],
    ...rows.map(student => [date, classLabel, student.student_number, student.name,
      statuses[student.mark] || 'Unmarked']),
  ];
  function csvField(value) {
    const text = String(value);
    const safe = /^[\s\uFEFF]*[=+@-]|^[\t\r\n]/.test(text) ? "'" + text : text;
    return '"' + safe.replaceAll('"', '""') + '"';
  }
  const csv = fields.map(row => row.map(csvField).join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `attendance-class-${classId}-${date}.csv`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function initials(student) {
  return escape([student.first_name, student.last_name].map(name => Array.from(name.trim())[0] || '').join('').toUpperCase());
}

function loadPortrait(avatar, studentId) {
  return api(`/students/${studentId}/photo`).then(blob => {
    if (!avatar.isConnected) return;
    const img = document.createElement('img');
    img.alt = '';
    const url = URL.createObjectURL(blob);
    img.onload = () => {
      URL.revokeObjectURL(url);
      avatar.replaceChildren(img);
    };
    img.onerror = () => URL.revokeObjectURL(url);
    img.src = url;
  }).catch(() => {
    // The initials remain visible when a portrait cannot be loaded.
  });
}

const MAX_SOURCE_PHOTO_BYTES = 16 * 1024 * 1024;
const MAX_UPLOAD_PHOTO_BYTES = 5 * 1024 * 1024;
const MAX_UPLOAD_PHOTO_EDGE = 1600;

async function prepareFacePhoto(file) {
  if (file.size > MAX_SOURCE_PHOTO_BYTES) throw new Error('Choose a photo that is 16 MB or smaller.');
  const image = await createImageBitmap(file).catch(() => {
    throw new Error('Choose a valid JPG, PNG, or WebP photo.');
  });
  try {
    const edge = Math.max(image.width, image.height);
    if (edge <= MAX_UPLOAD_PHOTO_EDGE && file.size <= MAX_UPLOAD_PHOTO_BYTES) return file;

    const scale = Math.min(1, MAX_UPLOAD_PHOTO_EDGE / edge);
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const context = canvas.getContext('2d', { alpha: false });
    context.fillStyle = '#fff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);

    const resized = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.9));
    if (!resized || resized.size > MAX_UPLOAD_PHOTO_BYTES) {
      throw new Error('The photo could not be resized. Try a different photo.');
    }
    return new File([resized], 'face-photo.jpg', { type: 'image/jpeg' });
  } finally {
    image.close();
  }
}

async function testBrowserWebcam() {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error('Browser camera access is unavailable. Open this site over HTTPS.');
  }
  const stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
  try {
    const track = stream.getVideoTracks()[0];
    const settings = track?.getSettings?.() || {};
    const resolution = settings.width && settings.height ? `${settings.width}x${settings.height}` : 'ready';
    return { compatible: true, resolution };
  } finally {
    stream.getTracks().forEach(track => track.stop());
  }
}

async function startBrowserCameraStream(cameraId, onError) {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error('Browser camera access is unavailable. Open this site over HTTPS.');
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { width: { ideal: 640 }, height: { ideal: 480 } },
    audio: false,
  });
  const video = document.createElement('video');
  video.muted = true;
  video.playsInline = true;
  video.srcObject = stream;
  await video.play();
  const canvas = document.createElement('canvas');
  let stopped = false;
  let sending = false;

  const pushOnce = async () => {
    if (stopped || sending || !video.videoWidth || !video.videoHeight) return;
    sending = true;
    try {
      const scale = Math.min(1, 640 / Math.max(video.videoWidth, video.videoHeight));
      canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
      canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
      canvas.getContext('2d', { alpha: false }).drawImage(video, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.82));
      if (!blob || stopped) return;
      const body = new FormData();
      body.append('frame', blob, 'frame.jpg');
      body.append('width', String(canvas.width));
      body.append('height', String(canvas.height));
      await api(`/cameras/${cameraId}/browser-frame`, { method: 'POST', body });
    } catch (error) {
      if (!stopped && onError) onError(error);
    } finally {
      sending = false;
    }
  };

  await pushOnce();
  const timer = setInterval(pushOnce, 250);
  const stop = () => {
    stopped = true;
    clearInterval(timer);
    stream.getTracks().forEach(track => track.stop());
    video.srcObject = null;
  };
  return { stream, stop };
}

function login() {
  app.innerHTML = `<main class="login"><div class="login-card">
    ${logo()}
    <h1>Sign in</h1>
    <form id="login-form">
      <label>Username<input name="username" autocomplete="username" required></label>
      <label>Password<input name="password" type="password" autocomplete="current-password" required></label>
      <button type="submit" class="primary">Sign in</button>
      ${notice}
    </form>
  </div></main>`;
  bindForm(app.querySelector('#login-form'), async body => {
    const result = await api('/auth/token', { method: 'POST', body });
    token = result.access_token;
    localStorage.setItem('signal_token', token);
    render();
  });
}

function currentPage() {
  const aliases = { 'students/enroll': 'students', 'cameras/add': 'cameras', 'attendance/session': 'attendance' };
  const path = (location.hash.slice(1) || location.pathname).replace(/^\/+|\/+$/g, '');
  return Object.prototype.hasOwnProperty.call(pages, path) ? path : aliases[path] || 'attendance';
}

async function render(feedback = '') {
  disposePage();
  disposePage = () => {};
  const version = ++pageVersion;
  if (!token) return login();

  let identity;
  try {
    identity = await api('/auth/me');
  } catch (error) {
    if (version !== pageVersion || !token) return;
    app.innerHTML = `<main class="login"><div class="login-card">
      ${logo()}
      <h1>Connection interrupted</h1>
      <p role="alert">Could not verify your session: ${escape(error.message)}</p>
      <div class="actions">
        <button id="retry-session" type="button" class="primary">Try again</button>
        <button id="sign-out" type="button">Sign out</button>
      </div>
    </div></main>`;
    app.querySelector('#retry-session').addEventListener('click', () => render());
    app.querySelector('#sign-out').addEventListener('click', signOut);
    return;
  }
  if (version !== pageVersion) return;
  if (identity.role === 'teacher_staff' || identity.role === 'teacher') return renderTeacher();
  if (identity.role !== 'admin') {
    app.innerHTML = `<main class="login"><div class="login-card">
      ${logo()}
      <h1>Access restricted</h1>
      <p role="alert">Your account role (${escape(identity.role)}) does not have access to the operations dashboard.</p>
      <div class="actions"><button id="sign-out" type="button" class="primary">Sign out</button></div>
    </div></main>`;
    app.querySelector('#sign-out').addEventListener('click', signOut);
    return;
  }

  const key = currentPage();
  const page = pages[key];
  const overviewDate = dateLabels(selection.day || today());
  const overviewHeader = key === 'attendance'
    ? `<header class="page-title overview-title"><div><span class="overview-eyebrow">${overviewDate.weekday}, ${overviewDate.long}</span><h1><span class="overview-greeting">Hey,</span><span class="overview-wordmark"><img class="overview-technula" src="/assets/technula-wordmark-hd.png" alt="TECHNULA"></span></h1><p>Here’s what’s happening across your classrooms today.</p></div><button id="overview-date-button" class="overview-date" type="button" aria-label="Choose attendance date"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg><span>${overviewDate.short}</span></button></header>`
    : `<header class="page-title"><div><h1>${page.title || page.label}</h1><p>${page.description}</p></div>${key === 'students' ? '<div class="actions"><button type="button" id="header-import-csv">Import CSV</button><button type="button" class="primary" id="header-add-student">+ Add student</button></div>' : ''}</header>`;
  app.innerHTML = `<div class="layout" data-page="${key}">
    <header class="app-bar">
      ${logo()}
      <nav aria-label="Main navigation">${Object.entries(pages).map(([id, item]) =>
        `<a href="#${id}"${key === id ? ' aria-current="page"' : ''}><span class="nav-icon nav-${id}" aria-hidden="true"></span>${item.label}</a>`).join('')}</nav>
      <div class="app-bar-right">
        <div class="app-bar-actions">
          <button type="button" id="quick-search-button" class="top-icon-button" aria-label="Command palette (Ctrl+K)" title="Search (Ctrl+K)"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg></button>
          <button type="button" id="theme-toggle-button" class="top-icon-button" aria-label="Toggle dark mode" title="Toggle theme"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg></button>
          <button type="button" id="system-health-button-top" class="top-icon-button" aria-label="System status" title="System status"><svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg></button>
          <button type="button" id="notifications-button-top" class="top-icon-button" aria-label="System alerts" title="System alerts"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg><span class="notif-dot" aria-hidden="true"></span></button>
        </div>
        <details class="account-menu">
          <summary aria-label="Account menu"><span id="account-initials" aria-hidden="true">••</span><span class="account-copy"><strong id="account-name-summary">Admin</strong><small>Administrator</small></span></summary>
          <div class="account-popover">
            <strong id="account-name">Signed in</strong>
            <button id="sign-out" type="button" class="sign-out">Sign out</button>
          </div>
        </details>
      </div>
    </header>
    <main class="workspace">
      <div class="workspace-topbar">
        <label class="global-search"><span aria-hidden="true">⌕</span><input type="search" placeholder="Jump to students, classes, cameras, or teachers…" aria-label="Jump to dashboard section"><kbd>Ctrl/⌘ K</kbd></label>
        <div class="topbar-actions"><button type="button" id="system-health-button" class="system-status-button">System status</button><div class="topbar-profile"><span id="topbar-initials">AD</span><span><strong id="topbar-name">Administrator</strong><small>Administrator</small></span><b>⌄</b></div></div>
      </div>
      ${overviewHeader}
      <p id="page-feedback" class="notice" role="status">${escape(feedback)}</p>
      <div id="page-content" aria-busy="true">${skeletonHTML()}</div>
    </main>
  </div>`;
  if (feedback) toast(feedback, 'success');
  app.insertAdjacentHTML('beforeend', `<dialog id="system-health-dialog" class="system-health-dialog" aria-labelledby="system-health-title">
    <div class="system-health-heading"><h2 id="system-health-title">System health</h2><button type="button" data-close-health>Close</button></div>
    <div id="system-health-results" role="status" aria-live="polite"><p class="empty">Open this panel to check services.</p></div>
  </dialog>
  <dialog id="alerts-dialog" class="system-health-dialog" aria-labelledby="alerts-title">
    <div class="system-health-heading"><h2 id="alerts-title">Workspace alerts</h2><button type="button" data-close-alerts>Close</button></div>
    <div id="alerts-results" role="status" aria-live="polite"><p class="empty">Checking workspace alerts…</p></div>
  </dialog>
  <dialog id="command-palette" class="command-dialog" aria-label="Command palette">
    <div class="command-search-row">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
      <input type="search" id="command-input" placeholder="Search students, classes, cameras, or pages…" autocomplete="off">
      <button type="button" id="command-close" style="min-height: 28px; padding: .2rem .55rem; font-size: .74rem;">Esc</button>
    </div>
    <ul class="command-results" id="command-results"></ul>
  </dialog>`);
  app.querySelector('#sign-out').addEventListener('click', signOut);
  app.querySelector('#overview-date-button')?.addEventListener('click', () => {
    const dateInput = app.querySelector('#attendance-day');
    if (!dateInput) return;
    dateInput.focus();
    if (typeof dateInput.showPicker === 'function') {
      try { dateInput.showPicker(); } catch { /* The focused date field remains editable. */ }
    }
  });
  const healthDialog = app.querySelector('#system-health-dialog');
  const healthResults = healthDialog.querySelector('#system-health-results');
  healthDialog.querySelector('[data-close-health]').addEventListener('click', () => healthDialog.close());
  const openSystemHealth = async () => {
    healthDialog.showModal();
    healthResults.innerHTML = '<p class="empty">Checking API, database, Redis, and AI status…</p>';
    try {
      const health = await api('/system-health');
      const services = Object.entries(health.services || {});
      healthResults.innerHTML = `<p>Overall status: <strong>${escape(health.status)}</strong></p>
        <ul class="system-health-items">${services.map(([name, service]) =>
          `<li><strong>${escape(name)}</strong><span>${escape(service.status || 'unknown')}</span><small>${escape(service.details || 'No details reported.')}</small></li>`).join('')}</ul>`;
    } catch (error) {
      healthResults.innerHTML = `<p role="alert">${escape(error.message)}</p>`;
    }
  };
  app.querySelectorAll('#system-health-button, #system-health-button-top')
    .forEach(button => button.addEventListener('click', openSystemHealth));
  const alertsDialog = app.querySelector('#alerts-dialog');
  const alertsResults = alertsDialog?.querySelector('#alerts-results');
  alertsDialog?.querySelector('[data-close-alerts]')?.addEventListener('click', () => alertsDialog.close());
  app.querySelector('#notifications-button-top')?.addEventListener('click', async () => {
    alertsDialog.showModal();
    alertsResults.innerHTML = '<p class="empty">Checking workspace alerts…</p>';
    try {
      const summary = await api(`/metrics/overview-summary?days=7&day=${today()}`);
      const items = summary.alerts || [];
      alertsResults.innerHTML = items.length
        ? `<ul class="system-health-items">${items.map(item => `<li><strong>${escape(item.title)}</strong><a href="#${escape(item.target)}" data-alert-jump>Open</a></li>`).join('')}</ul>`
        : '<p class="empty">All caught up! No pending workspace alerts.</p>';
      alertsResults.querySelectorAll('[data-alert-jump]').forEach(link => link.addEventListener('click', () => alertsDialog.close()));
    } catch (error) {
      alertsResults.innerHTML = `<p role="alert">${escape(error.message)}</p>`;
    }
  });
  app.querySelector('#theme-toggle-button')?.addEventListener('click', () => {
    const isDark = document.documentElement.dataset.theme === 'dark';
    if (isDark) delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = 'dark';
    localStorage.setItem('technula_theme', isDark ? 'light' : 'dark');
    toast(`Switched to ${isDark ? 'light' : 'dark'} theme`);
  });
  const commandDialog = app.querySelector('#command-palette');
  const commandInput = app.querySelector('#command-input');
  const commandResults = app.querySelector('#command-results');
  let commandItems = [];
  let commandIndex = 0;
  function renderCommandList(query = '') {
    const q = query.trim().toLowerCase();
    const filtered = (q ? commandItems.filter(item => item.search.includes(q)) : commandItems).slice(0, 12);
    commandIndex = 0;
    commandResults.innerHTML = filtered.length
      ? filtered.map((item, idx) => `<li><button type="button" data-cmd-idx="${idx}" aria-selected="${idx === 0}"><span>${escape(item.title)}</span><span class="command-tag">${escape(item.tag)}</span></button></li>`).join('')
      : '<li class="empty" style="padding: .9rem 1rem;">No matching results.</li>';
    commandResults.querySelectorAll('button[data-cmd-idx]').forEach(btn => {
      btn.addEventListener('click', () => {
        const picked = filtered[Number(btn.dataset.cmdIdx)];
        commandDialog.close();
        picked?.run();
      });
    });
  }
  async function openCommandPalette() {
    commandInput.value = '';
    commandItems = Object.entries(pages).map(([id, item]) => ({
      title: `Go to ${item.label}`, tag: 'Page', search: `${item.label} ${id}`.toLowerCase(),
      run: () => { location.hash = id; },
    }));
    renderCommandList('');
    commandDialog.showModal();
    commandInput.focus();
    try {
      const [studs, grps, cams] = await Promise.all([
        list('/students', { active_only: true }).catch(() => []),
        list('/classes').catch(() => []),
        list('/cameras/').catch(() => []),
      ]);
      commandItems = [
        ...Object.entries(pages).map(([id, item]) => ({
          title: `Go to ${item.label}`, tag: 'Page', search: `${item.label} ${id}`.toLowerCase(),
          run: () => { location.hash = id; },
        })),
        ...studs.map(s => ({
          title: `${fullName(s)} (${s.student_number})`, tag: 'Student',
          search: `${fullName(s)} ${s.student_number}`.toLowerCase(),
          run: () => { location.hash = 'students'; },
        })),
        ...grps.map(g => ({
          title: className(g), tag: 'Class',
          search: className(g).toLowerCase(),
          run: () => { selection.rosterId = String(g.id); selection.classId = String(g.id); location.hash = 'classes'; },
        })),
        ...cams.map(c => ({
          title: c.name, tag: 'Camera',
          search: `${c.name} ${c.camera_type}`.toLowerCase(),
          run: () => { selection.cameraId = String(c.id); location.hash = 'cameras'; },
        })),
      ];
      if (commandDialog.open) renderCommandList(commandInput.value);
    } catch { /* Page items remain available. */ }
  }
  app.querySelector('#command-close')?.addEventListener('click', () => commandDialog.close());
  commandInput?.addEventListener('input', () => renderCommandList(commandInput.value));
  commandInput?.addEventListener('keydown', event => {
    const buttons = [...commandResults.querySelectorAll('button[data-cmd-idx]')];
    if (!buttons.length) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      buttons[commandIndex]?.setAttribute('aria-selected', 'false');
      commandIndex = (commandIndex + 1) % buttons.length;
      buttons[commandIndex]?.setAttribute('aria-selected', 'true');
      buttons[commandIndex]?.scrollIntoView({ block: 'nearest' });
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      buttons[commandIndex]?.setAttribute('aria-selected', 'false');
      commandIndex = (commandIndex - 1 + buttons.length) % buttons.length;
      buttons[commandIndex]?.setAttribute('aria-selected', 'true');
      buttons[commandIndex]?.scrollIntoView({ block: 'nearest' });
    } else if (event.key === 'Enter') {
      event.preventDefault();
      buttons[commandIndex]?.click();
    }
  });
  app.querySelector('#quick-search-button')?.addEventListener('click', openCommandPalette);
  const globalSearch = app.querySelector('.global-search input');
  globalSearch?.addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    const query = globalSearch.value.trim().toLowerCase();
    if (!query) return;
    const destination = query.includes('teacher') || query.includes('staff') ? 'staff'
      : query.includes('class') || query.includes('course') ? 'classes'
        : query.includes('camera') || query.includes('room') ? 'cameras' : 'students';
    location.hash = destination;
  });
  const accountName = app.querySelector('#account-name');
  const accountInitials = app.querySelector('#account-initials');
  const accountMenu = app.querySelector('.account-menu');
  accountMenu.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !accountMenu.open) return;
    accountMenu.open = false;
    accountMenu.querySelector('summary').focus();
  });
  {
    const { subject } = identity;
    accountName.textContent = subject;
    accountInitials.textContent = Array.from(subject).slice(0, 2).join('').toUpperCase();
    const accountSummary = app.querySelector('#account-name-summary');
    if (accountSummary) accountSummary.textContent = subject;
    const topbarName = app.querySelector('#topbar-name');
    const topbarInitials = app.querySelector('#topbar-initials');
    if (topbarName) topbarName.textContent = subject;
    if (topbarInitials) topbarInitials.textContent = Array.from(subject).slice(0, 2).join('').toUpperCase();
  }
  const content = app.querySelector('#page-content');
  try {
    await { attendance, students, classes, cameras, staff }[key](content, version);
  } catch (error) {
    if (version !== pageVersion) return;
    content.innerHTML = `<div class="panel"><p role="alert">${escape(error.message)}</p>
      <button type="button" id="retry">Try again</button></div>`;
    content.querySelector('#retry').addEventListener('click', () => render());
  } finally {
    content.removeAttribute('aria-busy');
  }
}

async function staff(container) {
  const [teachers, groups] = await Promise.all([api('/staff'), list('/classes')]);
  const activeTeachers = teachers.filter(teacher => teacher.is_active).length;
  container.innerHTML = `<div class="overview-strip">
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg></span><span>Teacher accounts</span></div><strong>${teachers.length}</strong><small>registered staff profiles</small></article>
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg></span><span>Active accounts</span></div><strong>${activeTeachers}</strong><small>can sign in to registers</small></article>
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="16" rx="2"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="16" y1="2" x2="16" y2="6"/></svg></span><span>Available classes</span></div><strong>${groups.length}</strong><small>ready for assignment</small></article>
    </div>
    <div class="staff-workspace"><section class="panel staff-create"><div class="section-heading"><div><span class="eyebrow">Access management</span><h2>Add teacher</h2></div><span class="badge online">Admin only</span></div><p>Invite a teacher with a secure temporary password, then assign only the classes they should manage.</p><form id="staff-form">
    <label>Name<input name="display_name" required maxlength="200"></label>
    <label>Username<input name="username" required minlength="3" pattern="[a-zA-Z0-9_.-]+"></label>
    <label>Temporary password<input name="password" type="password" required minlength="12" autocomplete="new-password"></label>
    <button class="primary" type="submit">Create teacher</button>${notice}</form></section>
    <section class="panel staff-directory"><div class="section-heading"><div><span class="eyebrow">People & permissions</span><h2>Teacher accounts</h2></div><span class="badge">${teachers.length} account${teachers.length === 1 ? '' : 's'}</span></div><div id="staff-list"></div></section></div>`;
  bindForm(container.querySelector('#staff-form'), async body => {
    await api('/staff', { method: 'POST', body });
    render('Teacher account created.');
  });
  const target = container.querySelector('#staff-list');
  if (!teachers.length) { target.innerHTML = empty('No teacher accounts yet.'); return; }
  target.className = 'staff-grid';
  for (const [idx, teacher] of teachers.entries()) {
    const section = document.createElement('section');
    section.className = 'staff-card';
    const teacherInitials = escape(teacher.display_name.split(/\s+/).map(part => part[0]).join('').slice(0, 2).toUpperCase());
    section.innerHTML = `<div class="staff-card-head">
        <div class="staff-card-identity">
          <div class="avatar avatar-tint-${idx % 6}">${teacherInitials}</div>
          <div><h3>${escape(teacher.display_name)}</h3><small>@${escape(teacher.username)}</small></div>
        </div>
        <span class="student-table-photo ${teacher.is_active ? 'ready' : ''}">${teacher.is_active ? 'Active' : 'Inactive'}</span>
      </div>
      <form class="assignment-form">
      <fieldset><legend>Assigned classes</legend>${groups.map(group => `<label><input type="checkbox" name="class_id" value="${group.id}" ${teacher.class_ids.includes(group.id) ? 'checked' : ''}> ${escape(className(group))}</label>`).join('') || '<p>No classes yet.</p>'}</fieldset>
      <button type="submit">Save assignments</button>${notice}</form>
      <details class="staff-security">
        <summary>Account security & status</summary>
        <form class="password-form"><label>New password<input name="password" type="password" minlength="12" required autocomplete="new-password"></label>
        <button type="submit">Reset password</button>${notice}</form>
        <button class="account-toggle" type="button">${teacher.is_active ? 'Deactivate account' : 'Reactivate account'}</button>
      </details>`;
    target.append(section);
    const assignments = section.querySelector('.assignment-form');
    assignments.addEventListener('submit', event => {
      event.preventDefault();
      busy(event.submitter, assignments, async () => {
        const class_ids = new FormData(assignments).getAll('class_id').map(Number);
        await api(`/staff/${teacher.id}/classes`, { method: 'PUT', body: { class_ids } });
        message(assignments, 'Assignments saved.');
      });
    });
    bindForm(section.querySelector('.password-form'), async body => {
      await api(`/staff/${teacher.id}`, { method: 'PATCH', body });
      message(section.querySelector('.password-form'), 'Password updated.');
      section.querySelector('.password-form').reset();
    });
    section.querySelector('.account-toggle').addEventListener('click', async event => {
      await busy(event.currentTarget, assignments, async () => {
        await api(`/staff/${teacher.id}`, { method: 'PATCH', body: { is_active: !teacher.is_active } });
        render('Teacher account updated.');
      });
    });
  }
}

async function renderTeacher() {
  app.innerHTML = `<div class="teacher-shell"><header class="teacher-bar">
    ${logo()}<div class="teacher-context"><span class="eyebrow">Teacher workspace</span><strong>Attendance command center</strong></div>
    <div class="teacher-bar-actions"><button type="button" id="teacher-theme-toggle" class="top-icon-button" aria-label="Toggle theme" title="Toggle theme"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg></button><span class="live-pill"><i></i> Secure session</span><button id="teacher-sign-out" type="button" class="ghost-button">Sign out</button></div>
  </header><main class="teacher-main"><header class="teacher-hero"><div><span class="eyebrow">Today’s register</span><h1>Make every student count.</h1><p>Review your assigned classes, record attendance, and keep a clear audit trail.</p></div><div class="hero-orbit" aria-hidden="true"><span>●</span><span>✓</span><span>+</span></div></header><div id="teacher-content" aria-busy="true">${skeletonHTML()}</div></main></div>`;
  app.querySelector('#teacher-sign-out').addEventListener('click', signOut);
  app.querySelector('#teacher-theme-toggle')?.addEventListener('click', () => {
    const isDark = document.documentElement.dataset.theme === 'dark';
    if (isDark) delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = 'dark';
    localStorage.setItem('technula_theme', isDark ? 'light' : 'dark');
    toast(`Switched to ${isDark ? 'light' : 'dark'} theme`);
  });
  const content = app.querySelector('#teacher-content');
  try {
    const data = await api('/teacher/classes');
    if (!content.isConnected) return;
    if (!data.items.length) { content.innerHTML = empty('No classes are assigned yet. Contact your administrator.'); return; }
    content.innerHTML = `<section class="teacher-toolbar">
      <div class="teacher-welcome"><span class="avatar teacher-avatar">${escape(data.display_name.split(/\s+/).map(part => part[0]).join('').slice(0, 2).toUpperCase())}</span><div><strong>Welcome back, ${escape(data.display_name)}</strong><small>${data.items.length} assigned class${data.items.length === 1 ? '' : 'es'} · changes are logged automatically</small></div></div>
      <div class="teacher-filters"><label>Class<select id="teacher-class">${classOptions(data.items)}</select></label><label>Date<input id="teacher-day" type="date" required></label><button id="teacher-refresh" type="button" class="icon-button" title="Refresh register">↻</button></div>
    </section><section class="teacher-summary" id="teacher-summary" aria-label="Attendance summary"></section><section class="panel teacher-register-panel" id="teacher-register"></section>`;
    const group = content.querySelector('#teacher-class');
    const day = content.querySelector('#teacher-day');
    const register = content.querySelector('#teacher-register');
    const summary = content.querySelector('#teacher-summary');
    const refresh = content.querySelector('#teacher-refresh');
    day.value = today();
    let requestId = 0;
    let dirty = false;
    const statuses = { PRESENT: 'Present', ABSENT: 'Absent', LATE: 'Late' };
    const summaryCard = (key, label, count, tone) => `<article class="teacher-stat ${tone}"><span>${label}</span><strong>${count}</strong><small>${key === 'UNMARKED' ? 'Needs review' : 'Recorded today'}</small></article>`;
    function renderSummary(students) {
      const counts = students.reduce((result, student) => { result[student.mark || 'UNMARKED']++; return result; }, { PRESENT: 0, ABSENT: 0, LATE: 0, UNMARKED: 0 });
      summary.innerHTML = summaryCard('TOTAL', 'Class roster', students.length, 'total') + summaryCard('PRESENT', 'Present', counts.PRESENT, 'present') + summaryCard('ABSENT', 'Absent', counts.ABSENT, 'absent') + summaryCard('LATE', 'Late', counts.LATE, 'late') + summaryCard('UNMARKED', 'Unmarked', counts.UNMARKED, 'unmarked');
    }
    const beforeUnload = event => { if (dirty) { event.preventDefault(); event.returnValue = ''; } };
    window.addEventListener('beforeunload', beforeUnload);
    disposePage = () => window.removeEventListener('beforeunload', beforeUnload);
    async function load() {
      const current = ++requestId;
      const classId = group.value, selectedDay = day.value;
      if (!selectedDay) return;
      dirty = false; register.innerHTML = '<div class="teacher-loading"><span class="spinner"></span><p>Loading register…</p></div>';
      try {
        const result = await api(`/teacher/classes/${classId}/attendance/${selectedDay}`);
        if (current !== requestId || !register.isConnected) return;
        renderSummary(result.students);
        register.innerHTML = `<div class="register-title"><div><span class="eyebrow">${escape(group.selectedOptions[0]?.textContent || 'Class register')}</span><h2>Attendance register</h2></div><div class="register-tools"><button type="button" id="teacher-export">Export CSV</button><button type="button" id="teacher-all-present">Mark all present</button><button type="button" id="teacher-all-absent">Mark all absent</button></div></div><div class="teacher-search-row"><label class="teacher-search">Search roster<input type="search" id="teacher-search" placeholder="Name or student ID"></label><span class="register-date">${escape(selectedDay)} <b>·</b> manual register</span></div><form id="teacher-marks"><div class="teacher-table-head"><span>Student</span><span>Attendance status</span></div><ul class="teacher-roster">${result.students.map(student => `<li data-student-row data-search="${escape(`${student.name} ${student.student_number}`.toLowerCase())}"><div class="teacher-student"><span class="avatar">${escape(student.name.split(/\s+/).map(part => part[0]).join('').slice(0, 2).toUpperCase())}</span><span><strong>${escape(student.name)}</strong><small>${escape(student.student_number)}${student.can_mark ? '' : ' · not enrolled'}</small></span></div><select name="${student.id}" data-can-mark="${student.can_mark}" ${student.can_mark ? '' : 'disabled'}><option value="" ${student.mark ? 'disabled' : ''}>Unmarked</option>${Object.entries(statuses).map(([value, label]) => `<option value="${value}" ${student.mark === value ? 'selected' : ''}>${label}</option>`).join('')}</select></li>`).join('') || '<li class="empty">No students enrolled.</li>'}</ul><div class="teacher-savebar"><span data-teacher-status>${notice}</span><button class="primary" type="submit" disabled>Save changes</button></div></form>`;
        const form = register.querySelector('#teacher-marks');
        const submit = form.querySelector('[type=submit]');
        const fields = [...form.querySelectorAll('select:enabled')];
        const initial = Object.fromEntries(result.students.map(student => [student.id, student.mark || '']));
        const changes = values => Object.fromEntries(
          Object.entries(values).filter(([id, value]) => value && value !== initial[id]),
        );
        const updateState = () => {
          const values = Object.fromEntries(new FormData(form));
          dirty = Object.keys(changes(values)).length > 0;
          submit.disabled = !dirty;
          renderSummary(result.students.map(student => ({ ...student, mark: values[student.id] ?? initial[student.id] })));
        };
        const setAll = mark => {
          fields.forEach(field => { field.value = mark; });
          updateState();
        };
        form.addEventListener('change', updateState);
        register.querySelector('#teacher-search').addEventListener('input', event => {
          const query = event.target.value.trim().toLowerCase();
          register.querySelectorAll('[data-student-row]').forEach(row => {
            row.hidden = Boolean(query) && !row.dataset.search.includes(query);
          });
        });
        const markPresent = register.querySelector('#teacher-all-present');
        const markAbsent = register.querySelector('#teacher-all-absent');
        const exportButton = register.querySelector('#teacher-export');
        markPresent.onclick = () => setAll('PRESENT');
        markAbsent.onclick = () => setAll('ABSENT');
        exportButton.onclick = () => downloadAttendance(
          result.students.map(student => ({ ...student, mark: initial[student.id] })),
          group.selectedOptions[0]?.textContent || '', classId, selectedDay, statuses,
        );
        bindForm(form, async body => {
          const marks = changes(body);
          if (!Object.keys(marks).length) return;
          const controls = [...fields, group, day, refresh, markPresent, markAbsent];
          controls.forEach(control => { control.disabled = true; });
          try {
            await api(`/teacher/classes/${classId}/attendance/${selectedDay}`, { method: 'PUT', body: { marks } });
            Object.assign(initial, marks);
            fields.filter(field => initial[field.name]).forEach(field => { field.options[0].disabled = true; });
            message(form, 'Attendance saved and audit logged.');
          } finally {
            controls.forEach(control => { control.disabled = false; });
            setTimeout(() => { if (form.isConnected) updateState(); }, 0);
          }
        });
      } catch (error) { if (current === requestId) register.textContent = error.message; }
    }
    group.addEventListener('change', load);
    day.addEventListener('change', load);
    refresh.addEventListener('click', async () => { refresh.disabled = true; try { await load(); } finally { refresh.disabled = false; } });
    await load();
  } catch (error) { if (content.isConnected) content.textContent = error.message; }
  finally { content.removeAttribute('aria-busy'); }
}

async function students(container) {
  const [directory, groups] = await Promise.all([
    list('/students', { include_photo: true }),
    list('/classes', { include_roster_count: true }),
  ]);
  const rosters = await Promise.all(
    groups.map(group => api(`/classes/${group.id}/roster`).then(res => [group, res.items || []]).catch(() => [group, []])),
  );
  const studentClasses = new Map();
  for (const [group, items] of rosters) {
    const label = className(group);
    for (const item of items) {
      if (!studentClasses.has(item.id)) studentClasses.set(item.id, []);
      studentClasses.get(item.id).push(label);
    }
  }
  const rows = directory.filter(student => student.is_active);
  const deleted = directory.filter(student => !student.is_active);
  if (!container.isConnected) return;
  const enrolledCount = rows.filter(student => student.face_enrolled).length;
  const pendingCount = rows.length - enrolledCount;
  container.innerHTML = `<div class="overview-strip">
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg></span><span>Total students</span></div><strong>${rows.length}</strong><small>in active directory</small></article>
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg></span><span>Face enrolled</span></div><strong>${enrolledCount}</strong><small>ready for camera scan</small></article>
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg></span><span>Pending photo</span></div><strong>${pendingCount}</strong><small>needs photo upload</small></article>
    </div>
    <div class="split student-split">
    <section class="panel"><div class="section-heading"><h2>Students</h2><span id="directory-count" role="status">${rows.length} profile${rows.length === 1 ? '' : 's'}</span></div>
      ${rows.length ? `<div class="directory-toolbar">
        <label class="directory-search"><input type="search" id="student-search" placeholder="Search by name or student ID" aria-label="Search by name or student ID"></label>
        <select id="student-class-filter" class="directory-filter" aria-label="Filter by class">
          <option value="">All classes</option>
          ${groups.map(group => option(className(group), className(group))).join('')}
          <option value="__unassigned__">Unassigned</option>
        </select>
        <select id="student-photo-filter" class="directory-filter" aria-label="Filter by photo enrollment">
          <option value="">All statuses</option>
          <option value="enrolled">Enrolled</option>
          <option value="pending">Pending photo</option>
        </select>
      </div>
      <p id="student-no-results" class="empty" hidden>No students match your search.</p>
      <div class="student-table-head" aria-hidden="true"><span>Student</span><span>Student ID</span><span>Class</span><span>Photo enrollment</span><span>Action</span></div>
      <ul class="rows student-rows">${rows.map((student, idx) => {
        const assigned = studentClasses.get(student.id) || [];
        const classText = assigned.length ? assigned.join(', ') : 'Unassigned';
        return `<li data-enrolled="${student.face_enrolled ? 'enrolled' : 'pending'}" data-classes="${escape(assigned.join('|') || '__unassigned__')}">
        <div class="student-identity">
          <div class="avatar avatar-tint-${idx % 6}"${student.has_photo ? ` data-portrait="${student.id}"` : ''}>${initials(student)}</div>
          <span><strong>${escape(fullName(student))}</strong></span>
        </div>
        <span class="student-table-id">${escape(student.student_number)}</span>
        <span class="student-table-class"><span class="class-pill${assigned.length ? '' : ' muted'}">${escape(classText)}</span></span>
        <span class="student-table-photo ${student.face_enrolled ? 'ready' : ''}">${student.face_enrolled ? 'Enrolled' : 'Pending'}</span>
        <div class="actions">
          <button type="button" data-edit="${student.id}">Manage</button>
          ${student.is_active ? `<button type="button" class="enroll-button" data-enroll="${student.id}">Enroll</button>` : ''}
        </div>
      </li>`;
      }).join('')}</ul>
      <div class="table-footer" id="student-table-footer">${rows.length} of ${rows.length} student${rows.length === 1 ? '' : 's'}</div>` : empty('No active students. Add a student or restore a deleted record.')}
      ${deleted.length ? `<details id="deleted-students" class="deleted-students">
        <summary>Deleted students (${deleted.length})</summary>
        <ul class="rows">${deleted.map(student => `<li>
          <span><strong>${escape(fullName(student))}</strong><small>${escape(student.student_number)}</small></span>
          <div class="actions">
            <button type="button" data-restore="${student.id}">Restore</button>
            <button type="button" class="danger-button" data-permanent-delete="${student.id}">Permanently delete</button>
          </div>
        </li>`).join('')}</ul>
      </details>` : ''}
    </section>
    <div id="student-drawer" class="drawer-backdrop" hidden>
    <section class="panel drawer-panel" id="student-editor" role="dialog" aria-modal="true" aria-labelledby="student-editor-title"><div class="drawer-header"><h2 id="student-editor-title">Add student</h2><button type="button" id="close-student-drawer" aria-label="Close drawer" style="min-height:32px;padding:.2rem .6rem;">×</button></div>
      <form>
        <div class="photo-field">
          <div class="avatar" id="student-photo-preview" aria-hidden="true"></div>
          <div class="photo-control">
            <label>Face photo <span class="optional">optional</span><input name="photo" type="file" accept="image/jpeg,image/png,image/webp" aria-describedby="photo-help"></label>
            <small id="photo-help">One clear, front-facing photo. JPG, PNG, or WebP, up to 16 MB. Large photos resize automatically.</small>
          </div>
        </div>
        <label>Student ID<input name="student_number" maxlength="100" required></label>
        <div class="name-fields">
          <label>First name<input name="first_name" maxlength="120" required></label>
          <label>Last name<input name="last_name" maxlength="120" required></label>
        </div>
        <label class="photo-consent" hidden><input type="checkbox" name="consent"> I have permission to enroll this student's face for attendance.</label>
        <div class="actions"><button type="submit" class="primary">Add student</button>
          <button type="button" data-cancel hidden>Cancel</button></div>
        ${notice}
      </form>
      <div id="student-management" hidden></div>
    </section>
    </div>
  </div>
  <dialog id="delete-student-dialog">
    <h2>Delete student?</h2>
    <p>The student will be removed from all class rosters, and their photo and face template will be deleted. Saved attendance will remain in the register.</p>
    <form><div class="actions">
      <button type="button" data-close>Cancel</button>
      <button type="submit" class="danger-button">Delete student</button>
    </div>${notice}</form>
  </dialog>`;
  container.insertAdjacentHTML('beforeend', `<dialog id="csv-import-dialog" class="system-health-dialog" aria-labelledby="csv-import-title">
    <div class="system-health-heading"><h2 id="csv-import-title">Bulk import students (CSV)</h2><button type="button" data-close-csv>Close</button></div>
    <p class="muted" style="margin:.6rem 0;">Paste rows as <code>student_number,first_name,last_name</code> (one per line) or upload a CSV file.</p>
    <form id="csv-import-form">
      <label>CSV file <span class="optional">optional</span><input type="file" id="csv-file-input" accept=".csv,text/csv"></label>
      <label>Student rows<textarea id="csv-text-input" rows="5" placeholder="IND-201,Aarav,Gupta&#10;IND-202,Saanvi,Kapoor" required style="padding:.6rem;width:100%;"></textarea></label>
      <div class="actions"><button type="submit" class="primary">Import students</button>${notice}</div>
    </form>
  </dialog>
  <dialog id="permanent-delete-student-dialog">
    <h2>Permanently delete student?</h2>
    <p data-permanent-delete-warning>This action cannot be undone. The student profile, face data, enrollment, and saved attendance history will be permanently removed.</p>
    <form>
      <label>Type the student ID to confirm<input name="confirm_student_number" required autocomplete="off"></label>
      <div class="actions">
        <button type="button" data-close>Cancel</button>
        <button type="submit" class="danger-button" data-permanent-confirm disabled>Permanently delete</button>
      </div>${notice}
    </form>
  </dialog>`);
  const drawer = container.querySelector('#student-drawer');
  const editor = container.querySelector('#student-editor');
  const closeDrawer = () => { if (drawer) drawer.hidden = true; };
  container.querySelector('#close-student-drawer')?.addEventListener('click', closeDrawer);
  drawer?.addEventListener('click', event => { if (event.target === drawer) closeDrawer(); });
  const form = editor.querySelector('form');
  const submit = form.querySelector('[type=submit]');
  const cancel = form.querySelector('[data-cancel]');
  const photo = form.elements.namedItem('photo');
  const consent = form.elements.namedItem('consent');
  const preview = form.querySelector('#student-photo-preview');
  const management = editor.querySelector('#student-management');
  const deleteDialog = container.querySelector('#delete-student-dialog');
  const permanentDeleteDialog = container.querySelector('#permanent-delete-student-dialog');
  const permanentDeleteForm = permanentDeleteDialog.querySelector('form');
  const permanentDeleteInput = permanentDeleteForm.elements.namedItem('confirm_student_number');
  const permanentDeleteButton = permanentDeleteForm.querySelector('[data-permanent-confirm]');
  let permanentDeleteTarget;
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      observer.unobserve(entry.target);
      loadPortrait(entry.target, entry.target.dataset.portrait);
    }
  });
  for (const avatar of container.querySelectorAll('[data-portrait]')) observer.observe(avatar);
  disposePage = () => observer.disconnect();
  const search = container.querySelector('#student-search');
  const classFilter = container.querySelector('#student-class-filter');
  const photoFilter = container.querySelector('#student-photo-filter');
  if (search) {
    const entries = Array.from(container.querySelectorAll('.student-rows > li'));
    const labels = rows.map(student => `${fullName(student)} ${student.student_number}`.toLowerCase());
    const count = container.querySelector('#directory-count');
    const footer = container.querySelector('#student-table-footer');
    const emptyResult = container.querySelector('#student-no-results');
    const applyFilter = () => {
      const words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      const classMode = classFilter?.value || '';
      const photoMode = photoFilter?.value || '';
      let visible = 0;
      entries.forEach((entry, index) => {
        const matchesText = words.every(word => labels[index].includes(word));
        const matchesClass = !classMode || (entry.dataset.classes || '').split('|').includes(classMode);
        const matchesPhoto = !photoMode || entry.dataset.enrolled === photoMode;
        entry.hidden = !(matchesText && matchesClass && matchesPhoto);
        if (!entry.hidden) visible++;
      });
      count.textContent = visible === rows.length
        ? `${rows.length} profile${rows.length === 1 ? '' : 's'}`
        : `${visible} of ${rows.length}`;
      if (footer) footer.textContent = `${visible} of ${rows.length} student${rows.length === 1 ? '' : 's'}`;
      emptyResult.hidden = visible !== 0;
    };
    search.addEventListener('input', applyFilter);
    classFilter?.addEventListener('change', applyFilter);
    photoFilter?.addEventListener('change', applyFilter);
  }
  let editing;
  let restoring = false;
  let currentStudent;
  let photoPreviewVersion = 0;
  let photoPreparation;
  function showSavedPortrait() {
    const placeholder = document.createElement('span');
    if (currentStudent) placeholder.innerHTML = initials(currentStudent);
    preview.replaceChildren(placeholder);
    if (currentStudent?.has_photo) loadPortrait(placeholder, currentStudent.id);
  }
  const photoDropZone = form.querySelector('.photo-control');
  if (photoDropZone) {
    ['dragenter', 'dragover'].forEach(ev => photoDropZone.addEventListener(ev, e => { e.preventDefault(); photoDropZone.classList.add('dropzone-active'); }));
    ['dragleave', 'drop'].forEach(ev => photoDropZone.addEventListener(ev, e => { e.preventDefault(); photoDropZone.classList.remove('dropzone-active'); }));
    photoDropZone.addEventListener('drop', e => {
      const dropped = e.dataTransfer?.files?.[0];
      if (!dropped) return;
      const dt = new DataTransfer();
      dt.items.add(dropped);
      photo.files = dt.files;
      photo.dispatchEvent(new Event('change'));
    });
  }
  function edit(student, restore = false) {
    if (drawer) drawer.hidden = false;
    const keepPhoto = restore && !editing &&
      form.elements.student_number.value.trim() === student.student_number && photo.files.length;
    editing = student?.id;
    restoring = restore;
    currentStudent = student;
    editor.querySelector('h2').textContent = restore ? 'Restore student' : student ? 'Manage student' : 'Add student';
    form.elements.student_number.readOnly = Boolean(student);
    form.elements.student_number.value = student?.student_number || '';
    form.elements.first_name.value = student?.first_name || '';
    form.elements.last_name.value = student?.last_name || '';
    submit.textContent = restore ? 'Restore student' : student ? 'Save changes' : 'Add student';
    cancel.hidden = !student && !rows.length;
    if (!keepPhoto) {
      photo.value = '';
      photo.setCustomValidity('');
      photoPreparation = undefined;
      consent.checked = false;
      photoPreviewVersion++;
      showSavedPortrait();
    }
    consent.required = Boolean(photo.files.length);
    consent.closest('label').hidden = !consent.required;
    message(form, '');
    (student ? form.elements.first_name : form.elements.student_number).focus();
    management.hidden = !student || restore;
    if (!management.hidden) loadManagement(student);
  }
  app.querySelector('#header-add-student')?.addEventListener('click', () => edit());
  const csvDialog = container.querySelector('#csv-import-dialog');
  const csvText = container.querySelector('#csv-text-input');
  const csvFile = container.querySelector('#csv-file-input');
  csvDialog?.querySelector('[data-close-csv]')?.addEventListener('click', () => csvDialog.close());
  app.querySelector('#header-import-csv')?.addEventListener('click', () => {
    if (csvText) csvText.value = '';
    csvDialog?.showModal();
  });
  csvFile?.addEventListener('change', async () => {
    const f = csvFile.files?.[0];
    if (f && csvText) csvText.value = await f.text();
  });
  const csvForm = container.querySelector('#csv-import-form');
  if (csvForm) bindForm(csvForm, async () => {
    const lines = (csvText?.value || '').split(/\r?\n/).map(l => l.trim()).filter(Boolean);
    let created = 0;
    for (const line of lines) {
      const parts = line.split(',').map(p => p.trim());
      if (parts.length < 3 || parts[0].toLowerCase() === 'student_number') continue;
      await api('/students', { method: 'POST', body: { student_number: parts[0], first_name: parts[1], last_name: parts[2] } });
      created++;
    }
    csvDialog?.close();
    if (container.isConnected) await render(`Imported ${created} student${created === 1 ? '' : 's'}.`);
  });
  async function loadManagement(student, feedback = '') {
    management.innerHTML = `<div class="section-heading"><h2>Attendance summary</h2></div>
      <div id="student-att-summary" style="margin:.6rem 0 1rem;"><p class="empty">Loading attendance stats…</p></div>
      <div class="section-heading"><h2>Class placement</h2></div>
      <div id="student-placement"><p class="empty">Loading classes…</p></div>
      <div class="management-danger"><button type="button" class="danger-button" data-delete>Delete student</button></div>`;
    api(`/metrics/student/${student.id}/attendance-summary`).then(stat => {
      const target = management.querySelector('#student-att-summary');
      if (!target || !target.isConnected) return;
      target.innerHTML = stat.total
        ? `<div class="overview-strip" style="margin-bottom:.5rem;">
            <article style="min-height:0;padding:.65rem .8rem;"><span>Rate</span><strong style="font-size:1.35rem;">${stat.rate}%</strong></article>
            <article style="min-height:0;padding:.65rem .8rem;"><span>Present</span><strong style="font-size:1.35rem;">${stat.present + stat.late}</strong></article>
            <article style="min-height:0;padding:.65rem .8rem;"><span>Absent</span><strong style="font-size:1.35rem;">${stat.absent}</strong></article>
          </div>`
        : '<p class="muted" style="margin:0;">No attendance marks recorded yet.</p>';
    }).catch(() => {
      const target = management.querySelector('#student-att-summary');
      if (target && target.isConnected) target.innerHTML = '<p class="muted" style="margin:0;">Unable to load attendance summary.</p>';
    });
    management.querySelector('[data-delete]').onclick = () => {
      message(deleteDialog, '');
      deleteDialog.showModal();
    };
    const placement = management.querySelector('#student-placement');
    try {
      const [groups, result] = await Promise.all([list('/classes'), api(`/students/${student.id}/enrollments`)]);
      if (student.id !== editing || !placement.isConnected) return;
      const memberships = groups.filter(group => result.items.some(row => row.class_id === group.id));
      if (!memberships.length) {
        placement.innerHTML = '<p class="muted">This student is not enrolled in a class.</p>';
        return;
      }
      placement.innerHTML = `<form>
        <label>Move from<select name="from_class_id">${classOptions(memberships)}</select></label>
        <label>Move to<select name="to_class_id" required></select></label>
        <button type="submit" class="enroll-button">Move student</button>${notice}
      </form>`;
      const move = placement.querySelector('form');
      const from = move.elements.namedItem('from_class_id');
      const to = move.elements.namedItem('to_class_id');
      const submitMove = move.querySelector('[type=submit]');
      const destinations = () => {
        to.innerHTML = '<option value="">Select a class</option>' + groups
          .filter(group => String(group.id) !== from.value)
          .map(group => option(group.id, `${className(group)} · Class #${group.id}`)).join('');
        submitMove.disabled = groups.length < 2;
      };
      destinations();
      from.addEventListener('change', destinations);
      if (feedback) message(move, feedback);
      else if (groups.length < 2) message(move, 'Create another class before moving this student.');
      bindForm(move, async values => {
        await api(`/students/${student.id}/transfer`, { method: 'POST', body: {
          from_class_id: Number(values.from_class_id), to_class_id: Number(values.to_class_id),
        } });
        if (placement.isConnected && editing === student.id) await loadManagement(student, 'Student moved.');
      });
    } catch (error) {
      if (placement.isConnected) placement.innerHTML = `<p role="alert">${escape(error.message)}</p>`;
    }
  }
  deleteDialog.querySelector('[data-close]').addEventListener('click', () => deleteDialog.close());
  bindForm(deleteDialog.querySelector('form'), async () => {
    await api(`/students/${editing}`, { method: 'DELETE' });
    deleteDialog.close();
    if (container.isConnected) await render('Student deleted. Saved attendance was kept.');
  });
  permanentDeleteDialog.querySelector('[data-close]').addEventListener('click', () => permanentDeleteDialog.close());
  permanentDeleteInput.addEventListener('input', () => {
    permanentDeleteButton.disabled = permanentDeleteInput.value !== permanentDeleteTarget?.student_number;
  });
  for (const button of container.querySelectorAll('[data-permanent-delete]')) {
    button.addEventListener('click', () => {
      permanentDeleteTarget = deleted.find(student => student.id === Number(button.dataset.permanentDelete));
      permanentDeleteInput.value = '';
      permanentDeleteButton.disabled = true;
      message(permanentDeleteDialog, '');
      permanentDeleteDialog.showModal();
      permanentDeleteInput.focus();
    });
  }
  bindForm(permanentDeleteForm, async values => {
    if (values.confirm_student_number !== permanentDeleteTarget?.student_number) {
      throw new Error('Enter the exact student ID to confirm permanent deletion.');
    }
    await api(`/students/${permanentDeleteTarget.id}/permanent`, { method: 'DELETE' });
    permanentDeleteDialog.close();
    if (container.isConnected) await render('Student and saved attendance history permanently deleted.');
  });
  photo.addEventListener('change', async () => {
    const version = ++photoPreviewVersion;
    const file = photo.files[0];
    consent.required = Boolean(file);
    if (!file) consent.checked = false;
    consent.closest('label').hidden = !consent.required;
    photo.setCustomValidity('');
    message(form, '');
    photoPreparation = file ? prepareFacePhoto(file) : undefined;
    if (!photoPreparation) return showSavedPortrait();
    let upload;
    try {
      upload = await photoPreparation;
    } catch (error) {
      if (version === photoPreviewVersion) {
        photo.setCustomValidity(error.message);
        message(form, error.message, true);
        showSavedPortrait();
      }
      return;
    }
    if (version !== photoPreviewVersion || !form.isConnected) return;
    const img = new Image();
    img.alt = '';
    const url = URL.createObjectURL(upload);
    img.onload = () => {
      URL.revokeObjectURL(url);
      if (version === photoPreviewVersion) preview.replaceChildren(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      if (version === photoPreviewVersion) {
        photo.setCustomValidity('Choose a valid JPG, PNG, or WebP photo.');
        photo.reportValidity();
        showSavedPortrait();
      }
    };
    img.src = url;
  });
  cancel.addEventListener('click', () => {
    if (!editing && rows.length) { closeDrawer(); return; }
    edit();
  });
  for (const button of container.querySelectorAll('[data-edit]')) {
    button.addEventListener('click', () => edit(rows.find(student => student.id === Number(button.dataset.edit))));
  }
  for (const button of container.querySelectorAll('[data-restore]')) {
    button.addEventListener('click', () => edit(deleted.find(student => student.id === Number(button.dataset.restore)), true));
  }
  for (const button of container.querySelectorAll('[data-enroll]')) {
    button.addEventListener('click', () => {
      selection.studentId = button.dataset.enroll;
      location.hash = 'classes';
    });
  }
  bindForm(form, async values => {
    const { student_number, first_name, last_name } = values;
    if ((!editing && !student_number.trim()) || !first_name.trim() || !last_name.trim()) {
      throw new Error('Enter a student ID and both names.');
    }
    const body = { first_name: first_name.trim(), last_name: last_name.trim() };
    const studentId = editing;
    const isRestore = restoring;
    if (!studentId && deleted.some(student => student.student_number === student_number.trim())) {
      container.querySelector('#deleted-students').open = true;
      throw new Error('That ID belongs to a deleted student. Choose Restore in Deleted students.');
    }
    if (values.photo.size) {
      if (!values.consent) throw new Error('Confirm permission to enroll this face before uploading a photo.');
      const upload = await (photoPreparation || prepareFacePhoto(values.photo));
      const multipart = new FormData();
      for (const [key, value] of Object.entries({
        ...body, student_number: student_number.trim(), photo: upload, consent_confirmed: 'true',
        restore_deleted: String(isRestore),
      })) {
        multipart.append(key, value);
      }
      await api(studentId ? `/students/${studentId}/profile` : '/students/profile',
        { method: studentId ? 'PUT' : 'POST', body: multipart });
    } else if (studentId) {
      await api(`/students/${studentId}`, { method: 'PATCH', body: isRestore ? { ...body, is_active: true } : body });
    } else {
      await api('/students', { method: 'POST', body: { ...body, student_number: student_number.trim() } });
    }
    if (container.isConnected) await render(isRestore ? (values.photo.size ? 'Student restored and face enrolled.' : 'Student restored.') :
      studentId ? 'Student profile saved.' : 'Student added.');
  });
}

const selection = { classId: '', day: today(), rosterId: '', cameraId: '', studentId: '' };

async function classes(container) {
  const [groups, allStudents] = await Promise.all([
    list('/classes', { include_roster_count: true }), list('/students', { active_only: true }),
  ]);
  selection.rosterId = groups.some(group => String(group.id) === selection.rosterId)
    ? selection.rosterId : groups.length ? String(defaultClass(groups)) : '';
  const totalEnrollments = groups.reduce((sum, group) => sum + (group.active_student_count || 0), 0);
  container.innerHTML = `<div class="overview-strip">
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="16" rx="2"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="16" y1="2" x2="16" y2="6"/></svg></span><span>Total classes</span></div><strong>${groups.length}</strong><small>configured classrooms</small></article>
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg></span><span>Class enrollments</span></div><strong>${totalEnrollments}</strong><small>across all rosters</small></article>
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/></svg></span><span>Active students</span></div><strong>${allStudents.length}</strong><small>available to enroll</small></article>
    </div>
    <div class="classes-workspace">
    <div class="classes-sidebar">
      <section class="panel"><div class="section-heading"><h2>Classrooms</h2><span>${groups.length} class${groups.length === 1 ? '' : 'es'}</span></div>
        ${groups.length ? `<div class="class-cards" id="class-cards">${groups.map(group => {
          const pct = Math.min(100, Math.round(((group.active_student_count || 0) / Math.max(1, allStudents.length)) * 100));
          return `<button type="button" class="class-card" data-class-id="${group.id}" aria-pressed="${String(group.id) === selection.rosterId}">
          <span class="class-card-info" style="flex:1;min-width:0;"><strong>${escape(group.name)}</strong><small>${escape(group.section ? `Section ${group.section}` : 'General section')}</small><span class="class-progress"><i style="width:${pct}%"></i></span></span>
          <span class="class-card-count">${group.active_student_count} student${group.active_student_count === 1 ? '' : 's'}</span>
        </button>`;
        }).join('')}</div>` : empty('Create a class to begin enrolling students.')}
      </section>
      <section class="panel" style="margin-top: 1rem;"><div class="section-heading"><h2>Create class</h2><span>New room</span></div><form id="create-class">
        <label>Class name<input name="name" maxlength="255" placeholder="e.g. Class 10" required></label>
        <label>Section <span class="optional">optional</span><input name="section" maxlength="100" placeholder="e.g. A"></label>
        <button type="submit" class="primary">Create class</button>
        ${notice}
      </form></section>
    </div>
    <section class="panel"><div class="section-heading"><div><span class="eyebrow">Active roster</span><h2 id="roster-title">Class roster</h2></div><select id="roster-class" style="width: auto; min-width: 12rem;">${classOptions(groups, true)}</select></div>
      ${groups.length ? `<div id="roster"></div>` : empty('Select or create a class to manage its students.')}
    </section>
  </div>`;
  bindForm(container.querySelector('#create-class'), async body => {
    if (!body.name.trim()) throw new Error('Enter a class name.');
    const group = await api('/classes', { method: 'POST', body: { name: body.name.trim(), section: body.section.trim() || null } });
    selection.rosterId = String(group.id);
    if (container.isConnected) await render('Class created.');
  });
  if (!groups.length) return;
  const picker = container.querySelector('#roster-class');
  const roster = container.querySelector('#roster');
  const rosterTitle = container.querySelector('#roster-title');
  const classCards = container.querySelectorAll('#class-cards .class-card');
  picker.value = selection.rosterId;
  for (const card of classCards) {
    card.addEventListener('click', () => {
      picker.value = card.dataset.classId;
      loadRoster();
    });
  }
  async function loadRoster(feedback = '') {
    const id = picker.value;
    selection.rosterId = id;
    for (const card of classCards) card.setAttribute('aria-pressed', String(card.dataset.classId === id));
    const activeGroup = groups.find(group => String(group.id) === id);
    if (rosterTitle && activeGroup) rosterTitle.textContent = className(activeGroup);
    roster.innerHTML = empty('Loading roster…');
    try {
      const { items } = await api(`/classes/${id}/roster`);
      if (picker.value !== id || !container.isConnected) return;
      groups.find(group => String(group.id) === id).active_student_count = items.length;
      for (const card of classCards) {
        if (card.dataset.classId === id) {
          card.querySelector('.class-card-count').textContent = `${items.length} student${items.length === 1 ? '' : 's'}`;
        }
      }
      picker.innerHTML = classOptions(groups, true);
      picker.value = id;
      const enrolled = new Set(items.map(student => student.id));
      const candidates = allStudents.filter(student => student.is_active && !enrolled.has(student.id));
      roster.innerHTML = `
        ${items.length ? `<ul class="rows">${items.map((student, idx) =>
          `<li class="roster-row-item"><div class="roster-student-left"><div class="avatar avatar-tint-${idx % 6}">${initials(student)}</div><span><strong>${escape(fullName(student))}</strong><small>${escape(student.student_number)}</small></span></div><span class="student-table-photo ${student.face_enrolled ? 'ready' : ''}">${student.face_enrolled ? 'Enrolled' : 'Pending'}</span></li>`).join('')}</ul>`
          : empty('This class has no students yet.')}
        ${candidates.length ? `<form class="enroll-form">
          <label>Student to enroll<select name="student_id" required>
            <option value="">Select a student</option>
            ${candidates.map(student => option(student.id, `${fullName(student)} · ${student.student_number}`)).join('')}
          </select></label>
          <button type="submit" class="primary">Enroll student</button>${notice}
        </form>` : '<p class="muted">No other active students are available to enroll.</p>'}
        <p class="notice" role="status">${escape(feedback)}</p>
        <div class="actions" style="margin-top:.85rem;">
          <a class="button" data-open-register href="#attendance">Open attendance for this class</a>
          <button type="button" id="export-class-csv">Export today’s CSV</button>
        </div>`;
      roster.querySelector('[data-open-register]').addEventListener('click', () => { selection.classId = id; });
      roster.querySelector('#export-class-csv')?.addEventListener('click', async () => {
        try {
          const { students: marks } = await api(`/classes/${id}/attendance/${today()}`);
          downloadAttendance(marks, className(activeGroup), id, today(), { PRESENT: 'Present', ABSENT: 'Absent', LATE: 'Late' });
          toast('Attendance CSV exported');
        } catch (err) { toast(err.message, 'error'); }
      });
      const form = roster.querySelector('form');
      if (form && candidates.some(student => String(student.id) === selection.studentId)) {
        form.elements.namedItem('student_id').value = selection.studentId;
      }
      if (form) bindForm(form, async values => {
        await api('/enrollments', { method: 'POST', body: { class_id: Number(id), student_id: Number(values.student_id) } });
        if (selection.studentId === values.student_id) selection.studentId = '';
        if (picker.value === id && container.isConnected) await loadRoster('Student enrolled.');
      });
    } catch (error) {
      if (picker.value !== id || !container.isConnected) return;
      roster.innerHTML = `<p role="alert">${escape(error.message)}</p><button type="button">Retry roster</button>`;
      roster.querySelector('button').onclick = () => loadRoster();
    }
  }
  picker.addEventListener('change', () => loadRoster());
  await loadRoster();
}

async function attendance(container) {
  const [groups, directory] = await Promise.all([
    list('/classes', { include_roster_count: true }), api('/students?limit=1&active_only=true'),
  ]);
  if (!groups.length) {
    const starter = directory.total ? 'Create a class and enroll students to start marking attendance.'
      : 'Add a student, then create a class and enroll them to start taking attendance.';
    container.innerHTML = `
      <section class="signal-hero"><div class="signal-copy"><span class="system-live setup"><i></i> WORKSPACE SETUP</span><h2>Every room.<br>One <em>signal.</em></h2><p>Real-time visibility into who’s here, what’s next, and where attention is needed.</p><div class="signal-actions"><a class="button signal-primary" href="#${directory.total ? 'classes' : 'students'}">${directory.total ? 'Create your first class' : 'Add your first student'} <span>↗</span></a><a class="signal-link" href="#students">Open directory <span>→</span></a></div></div><div class="signal-visual" aria-label="Workspace setup required"><div class="signal-ring signal-ring-ready"><strong>—</strong><span>AWAITING SETUP</span></div><div class="signal-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div><small class="signal-caption setup"><i></i> Add a class to begin</small></div></section>
      <div class="overview-strip"><article><span>Active students</span><strong>${directory.total}</strong><small>in the active directory</small></article><article><span>Active classes</span><strong>00</strong><small>create your first class</small></article><article><span>Register status</span><strong>Setup</strong><small>complete the workspace setup</small></article></div>
      <section class="panel setup-panel"><h2>Set up your register</h2><p>${starter}</p>
        <div class="actions">
          <a class="button primary" href="#${directory.total ? 'classes' : 'students'}">${directory.total ? 'Create a class' : 'Add a student'}</a>
          ${directory.total ? '' : '<a class="button" href="#classes">Go to Classes</a>'}
        </div>
      </section>${poweredBy()}`;
    return;
  }
  selection.classId = groups.some(group => String(group.id) === selection.classId)
    ? selection.classId : String(defaultClass(groups));
  container.innerHTML = `<section class="signal-hero"><div class="signal-copy"><span class="system-live" id="dashboard-health-label"><i></i><span>Checking system</span></span><h2>Attendance at a glance</h2><p>Review classroom activity and open a class register.</p><div class="signal-actions"><a class="button signal-primary" href="#cameras">✓ Take attendance</a><a class="button signal-secondary" href="#students">Open directory</a></div></div><div class="signal-visual"><div class="signal-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div><div class="signal-ring" id="dashboard-health-ring" aria-label="System health checking"><svg class="ring-svg" viewBox="0 0 120 120" aria-hidden="true"><circle class="ring-track" cx="60" cy="60" r="52"/><circle class="ring-progress" id="dashboard-health-arc" cx="60" cy="60" r="52" stroke-dasharray="326.73" stroke-dashoffset="326.73"/></svg><strong id="dashboard-health-symbol">…</strong><span>Signal strength</span></div></div></section><div class="overview-strip"><article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg></span><span>Active students</span></div><strong>${directory.total}</strong><small>in the active directory</small></article><article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="16" rx="2"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="16" y1="2" x2="16" y2="6"/></svg></span><span>Classes scheduled</span></div><strong>${groups.length}</strong><small>available today</small></article><article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 7 13.5 15.5 8.5 10.5 2 17"/><polyline points="16 7 22 7 22 13"/></svg></span><span>Attendance rate</span></div><strong id="overview-rate-kpi">—</strong><small>active classroom average</small></article></div>
    <div class="attendance-workspace">
    <section class="panel attendance-filters">
      <div class="filters">
        <label>Class<select id="attendance-class">${classOptions(groups, true)}</select></label>
        <label>Date<input type="date" id="attendance-day" min="2000-01-01" max="9998-12-31" required></label>
      </div>
      <a class="directory-link" href="#students">${directory.total} active student${directory.total === 1 ? '' : 's'} in the directory</a>
    </section>
    <div id="register-totals" hidden></div>
    <div class="attendance-detail">
      <section class="panel" id="register" aria-label="Class register"></section>
      <section id="automatic-controls" class="panel automatic-controls" hidden>
        <div class="section-heading"><h2>Camera health</h2><span id="automatic-badge" class="badge" hidden></span></div>
        <div class="camera-visual">
          <video id="attendance-camera-video" autoplay muted playsinline hidden style="position:absolute;inset:0;width:100%;height:100%;object-fit:cover;z-index:1;"></video>
          <img id="attendance-camera-preview" alt="" hidden>
          <span class="camera-lens" aria-hidden="true"></span>
          <span id="attendance-camera-name"></span>
        </div>
        <p id="automatic-status" role="status"></p>
        <label><span class="camera-select-label">Camera <span id="attendance-camera-health" class="badge" hidden></span></span>
          <select id="attendance-camera"></select></label>
        <div class="actions">
          <button type="button" id="automatic-toggle" class="primary" disabled>Start camera attendance</button>
          <a class="button" href="#cameras">Live Cameras</a>
        </div>
        ${notice}
      </section>
    </div>
    <section class="panel" id="today-classes-panel">
      <div class="section-heading"><div><h2>Today’s classes</h2><small class="muted">Registers for the selected date</small></div><a href="#classes" style="font-size:.8rem;font-weight:650;">Manage classes</a></div>
      <div id="today-classes-table" style="margin-top:.75rem;"><p class="empty">Loading class summary…</p></div>
    </section>
    <div class="overview-analytics">
      <section class="panel"><div class="section-heading"><div><h2>Attendance trend</h2><small class="muted">Daily attendance across classrooms</small></div><select id="trend-range" style="width: auto;"><option value="7">Last 7 days</option><option value="14">Last 14 days</option></select></div>
        <div class="trend-chart-wrap" id="trend-chart-wrap"></div>
        <div class="trend-legend"><span><b style="color:#6846f5;">—</b> Attendance rate</span><span><b>--</b> 90% target</span></div>
      </section>
      <section class="panel"><div class="section-heading"><div><h2>Recent activity</h2><small class="muted">Latest workspace updates</small></div><a href="#classes" style="font-size:.8rem;font-weight:650;">View classes</a></div>
        <ul class="activity-list" id="recent-activity-list">
          <li><span class="activity-dot">✓</span><div><strong>Registers initialized</strong><small>${groups.length} active classrooms ready today</small></div></li>
          <li><span class="activity-dot">★</span><div><strong>${directory.total} active students</strong><small>Synced from local MongoDB directory</small></div></li>
          <li><span class="activity-dot">◉</span><div><strong>Camera gateway standing by</strong><small>Open Live cameras to stream or scan</small></div></li>
        </ul>
      </section>
    </div>
  </div>${poweredBy()}`;
  const group = container.querySelector('#attendance-class');
  const day = container.querySelector('#attendance-day');
  const dashboardHealthLabel = container.querySelector('#dashboard-health-label');
  const dashboardHealthRing = container.querySelector('#dashboard-health-ring');
  const dashboardHealthArc = container.querySelector('#dashboard-health-arc');
  const dashboardHealthSymbol = container.querySelector('#dashboard-health-symbol');
  const trendWrap = container.querySelector('#trend-chart-wrap');
  const trendRange = container.querySelector('#trend-range');
  const activityList = container.querySelector('#recent-activity-list');
  const todayClassesTable = container.querySelector('#today-classes-table');
  const rateKpi = container.querySelector('#overview-rate-kpi');
  function renderTrendChart(points) {
    if (!trendWrap) return;
    const pts = (points && points.length ? points : [{ rate: 0 }, { rate: 0 }])
      .map(p => ({ date: p.date || '', val: p.rate == null ? 0 : Number(p.rate), hasData: p.rate != null }));
    const w = 520;
    const h = 150;
    const padX = 24;
    const padY = 16;
    const minV = 0;
    const maxV = 100;
    const coords = pts.map((p, idx) => {
      const x = padX + (idx * (w - padX * 2)) / Math.max(1, pts.length - 1);
      const y = padY + ((maxV - p.val) / (maxV - minV)) * (h - padY * 2);
      return [x, y, p.val, p.date, p.hasData];
    });
    const poly = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
    const area = `${coords[0][0].toFixed(1)},${h - padY} ${poly} ${coords[coords.length - 1][0].toFixed(1)},${h - padY}`;
    const targetY = padY + ((maxV - 90) / (maxV - minV)) * (h - padY * 2);
    trendWrap.innerHTML = `<svg class="trend-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Attendance trend chart">
      <defs><linearGradient id="trendGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#6846f5" stop-opacity="0.28"/><stop offset="100%" stop-color="#6846f5" stop-opacity="0.01"/></linearGradient></defs>
      <line x1="${padX}" y1="${targetY}" x2="${w - padX}" y2="${targetY}" stroke="#a19cbe" stroke-dasharray="5 4" stroke-width="1.2"/>
      <polygon points="${area}" fill="url(#trendGrad)"/>
      <polyline class="trend-line" points="${poly}"/>
      ${coords.map(([x, y, v, d, has]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.8" fill="${has ? '#fff' : '#d6d1eb'}" stroke="#6846f5" stroke-width="2"><title>${escape(d)}: ${has ? `${v}%` : 'No marks'}</title></circle>`).join('')}
    </svg>`;
  }
  async function loadOverviewSummary() {
    const daysCount = Number(trendRange?.value || 7);
    try {
      const summary = await api(`/metrics/overview-summary?days=${daysCount}&day=${day.value || today()}`);
      if (!container.isConnected) return;
      renderTrendChart(summary.trend || []);
      if (rateKpi) rateKpi.textContent = summary.overall_rate != null ? `${summary.overall_rate}%` : '—';
      if (activityList && summary.recent_activity?.length) {
        activityList.innerHTML = summary.recent_activity.map(item =>
          `<li><span class="activity-dot">✓</span><div><strong>${escape(item.title)}</strong><small>${escape(item.detail)}</small></div></li>`).join('');
      }
      if (todayClassesTable && summary.class_summaries) {
        todayClassesTable.innerHTML = `<ul class="rows">${summary.class_summaries.map(cls => {
          const pillCls = cls.status === 'Completed' ? 'ready' : '';
          return `<li class="roster-row-item">
            <div><strong>${escape(cls.name)}${cls.section ? ` · ${escape(cls.section)}` : ''}</strong><small>${cls.present} / ${cls.enrolled} present</small></div>
            <div class="actions"><span class="student-table-photo ${pillCls}">${escape(cls.status)}</span><button type="button" data-jump-class="${cls.id}" style="min-height:32px;padding:.25rem .65rem;font-size:.78rem;">Register</button></div>
          </li>`;
        }).join('')}</ul>`;
        todayClassesTable.querySelectorAll('[data-jump-class]').forEach(btn => {
          btn.addEventListener('click', () => {
            group.value = btn.dataset.jumpClass;
            changeRegister();
            register.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
          });
        });
      }
    } catch {
      renderTrendChart([]);
      if (rateKpi) rateKpi.textContent = '—';
    }
  }
  loadOverviewSummary();
  trendRange?.addEventListener('change', loadOverviewSummary);
  const register = container.querySelector('#register');
  const totals = container.querySelector('#register-totals');
  const automatic = container.querySelector('#automatic-controls');
  const autoStatus = automatic.querySelector('#automatic-status');
  const autoBadge = automatic.querySelector('#automatic-badge');
  const autoCamera = automatic.querySelector('#attendance-camera');
  const autoCameraName = automatic.querySelector('#attendance-camera-name');
  const autoCameraHealth = automatic.querySelector('#attendance-camera-health');
  const autoCameraVideo = automatic.querySelector('#attendance-camera-video');
  const autoCameraPreview = automatic.querySelector('#attendance-camera-preview');
  const autoCameraVisual = automatic.querySelector('.camera-visual');
  const autoButton = automatic.querySelector('#automatic-toggle');
  group.value = selection.classId;
  day.value = selection.day;
  let requestVersion = 0;
  let registerForm;
  let registerDirty = false;
  let autoState;
  let selectedRun = '';
  let autoBusy = false;
  let autoRefresh = 0;
  let healthRefresh = 0;
  let previewController;
  let previewTimer;
  let previewUrl;
  let previewCameraId = '';

  async function updateDashboardHealth() {
    try {
      const health = await api('/system-health');
      if (!container.isConnected) return;
      const services = health.services || {};
      const healthy = health.status === 'healthy';
      dashboardHealthLabel.querySelector('span').textContent = health.status.toUpperCase();
      dashboardHealthLabel.classList.toggle('degraded', !healthy);
      const pct = healthy ? 94 : 62;
      dashboardHealthSymbol.textContent = `${pct}%`;
      if (dashboardHealthArc) {
        dashboardHealthArc.style.strokeDashoffset = String(326.73 * (1 - pct / 100));
      }
      dashboardHealthRing.setAttribute('aria-label', `Overall system health: ${health.status}`);
    } catch (error) {
      if (!container.isConnected) return;
      dashboardHealthLabel.querySelector('span').textContent = 'UNKNOWN';
      dashboardHealthLabel.classList.add('degraded');
      dashboardHealthSymbol.textContent = '?';
      dashboardHealthRing.setAttribute('aria-label', 'System health unavailable');
    }
  }
  updateDashboardHealth();

  function automaticPath() {
    return `/classes/${group.value}/attendance/${day.value}/automatic`;
  }

  function stopCameraPreview() {
    if (previewController) previewController.abort();
    clearTimeout(previewTimer);
    previewController = undefined;
    previewTimer = undefined;
    previewCameraId = '';
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = undefined;
    if (autoCameraVideo) {
      autoCameraVideo.pause();
      autoCameraVideo.srcObject = null;
      autoCameraVideo.hidden = true;
    }
    autoCameraPreview.removeAttribute('src');
    autoCameraPreview.hidden = true;
    autoCameraVisual.classList.remove('has-frame');
  }

  function startCameraPreview(id) {
    if (browserStreamer?.stream && cameraTypes[id] === 'webcam' && autoCameraVideo) {
      if (previewController) previewController.abort();
      clearTimeout(previewTimer);
      previewController = undefined;
      previewTimer = undefined;
      previewCameraId = id;
      autoCameraPreview.hidden = true;
      if (autoCameraVideo.srcObject !== browserStreamer.stream) {
        autoCameraVideo.srcObject = browserStreamer.stream;
      }
      autoCameraVideo.hidden = false;
      autoCameraVisual.classList.add('has-frame');
      return;
    }
    if (previewCameraId === id && previewController && !previewController.signal.aborted) return;
    stopCameraPreview();
    previewCameraId = id;
    const controller = new AbortController();
    previewController = controller;

    async function poll() {
      try {
        const frame = await api(`/camera-setup/${id}/preview`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (frame) {
          const nextUrl = URL.createObjectURL(frame);
          autoCameraPreview.src = nextUrl;
          autoCameraPreview.alt = `Live preview from ${autoCamera.selectedOptions[0]?.textContent || 'selected camera'}`;
          autoCameraPreview.hidden = false;
          autoCameraVisual.classList.add('has-frame');
          if (previewUrl) URL.revokeObjectURL(previewUrl);
          previewUrl = nextUrl;
        }
      } catch {
        if (controller.signal.aborted) return;
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = undefined;
        autoCameraPreview.removeAttribute('src');
        autoCameraPreview.hidden = true;
        autoCameraVisual.classList.remove('has-frame');
      } finally {
        if (!controller.signal.aborted) previewTimer = setTimeout(poll, 700);
      }
    }

    poll();
  }

  async function showCameraHealth() {
    const id = autoCamera.value;
    const version = ++healthRefresh;
    autoCameraName.textContent = autoCamera.selectedOptions[0]?.textContent || 'Camera';
    autoCameraHealth.hidden = !id;
    if (!id) {
      stopCameraPreview();
      return;
    }
    if (previewCameraId && previewCameraId !== id) stopCameraPreview();
    if (autoCameraHealth.dataset.cameraId !== id) {
      autoCameraHealth.dataset.cameraId = id;
      autoCameraHealth.textContent = 'Checking';
      autoCameraHealth.classList.remove('online');
    }
    try {
      const health = await api(`/cameras/${id}/health`);
      if (version !== healthRefresh || !automatic.isConnected) return;
      autoCameraHealth.textContent = health.connected ? 'Online' : 'Offline';
      autoCameraHealth.classList.toggle('online', Boolean(health.connected));
      if (health.connected) startCameraPreview(id);
      else stopCameraPreview();
    } catch {
      if (version !== healthRefresh || !automatic.isConnected) return;
      autoCameraHealth.textContent = 'Unavailable';
      autoCameraHealth.classList.remove('online');
      stopCameraPreview();
    }
  }
  autoCamera.addEventListener('change', showCameraHealth);

  async function syncAutomatic() {
    if (!container.isConnected || autoBusy) return;
    const version = ++autoRefresh;
    const path = automaticPath();
    automatic.hidden = day.value !== today();
    if (automatic.hidden) return;
    try {
      const current = await api(path);
      if (version !== autoRefresh || !automatic.isConnected) return;
      const changed = selectedRun === path && (autoState?.marked !== current.marked || autoState?.running !== current.running);
      selectedRun = path;
      autoState = current;
      autoButton.textContent = current.running ? 'Stop camera attendance' : 'Start camera attendance';
      autoButton.classList.toggle('danger-button', current.running);
      autoButton.disabled = !current.running && (current.enabled === false || !autoCamera.options.length);
      autoCamera.disabled = current.running;
      if (current.running) autoCamera.value = String(current.camera_id);
      showCameraHealth();
      autoBadge.hidden = false;
      autoBadge.textContent = current.enabled === false ? 'Disabled' : current.error ? 'Stopped' : current.running ? 'Scanning' : 'Idle';
      autoBadge.classList.toggle('online', current.running);
      autoStatus.textContent = current.error || (current.running
        ? `${current.roster_size} enrolled faces · ${current.marked} marked this run`
        : current.enabled === false ? 'Biometric attendance is disabled. Use the manual register below.'
          : 'Connect a camera on Live Cameras, then start scanning this class.');
      if (changed && !registerDirty) await loadRegister();
    } catch (error) {
      if (version === autoRefresh && automatic.isConnected) autoStatus.textContent = error.message;
    }
  }

  let browserStreamer = null;
  const stopBrowserStreamer = () => {
    if (browserStreamer) {
      browserStreamer.stop();
      browserStreamer = null;
    }
  };
  let cameraTypes = {};

  autoButton.addEventListener('click', () => busy(autoButton, automatic, async () => {
    autoBusy = true;
    autoRefresh++;
    group.disabled = day.disabled = true;
    try {
      const method = autoState?.running ? 'DELETE' : 'POST';
      if (method === 'POST' && cameraTypes[autoCamera.value] === 'webcam' && !browserStreamer) {
        browserStreamer = await startBrowserCameraStream(autoCamera.value, err => {
          if (automatic.isConnected) autoStatus.textContent = err.message;
        });
      }
      await api(automaticPath(), {
        method, body: method === 'POST' ? { camera_id: Number(autoCamera.value) } : undefined,
      });
      if (method === 'DELETE') stopBrowserStreamer();
    } catch (error) {
      stopBrowserStreamer();
      throw error;
    } finally {
      autoBusy = false;
      group.disabled = day.disabled = false;
      await syncAutomatic();
      setTimeout(() => { autoButton.disabled = !autoState?.running && (autoState?.enabled === false || !autoCamera.options.length); }, 0);
    }
  }));

  async function loadRegister(feedback = '') {
    const version = ++requestVersion;
    const id = group.value;
    const date = day.value;
    selection.classId = id;
    registerDirty = false;
    totals.hidden = true;
    if (!day.checkValidity()) {
      register.innerHTML = empty('Choose a valid date.');
      return;
    }
    selection.day = date;
    register.innerHTML = empty('Loading register…');
    try {
      const path = `/classes/${id}/attendance/${date}`;
      const { students: roster } = await api(path);
      if (version !== requestVersion || !container.isConnected) return;
      const statuses = { PRESENT: 'Present', ABSENT: 'Absent', LATE: 'Late' };
      totals.innerHTML = attendanceOverview(roster.filter(student => student.can_mark).length, statuses);
      totals.hidden = false;
      if (!roster.length) {
        register.innerHTML = '<div class="empty">No students are enrolled in this class. <a href="#classes">Open Classes</a></div>';
        return;
      }
      register.innerHTML = `<form>
        <div class="register-title"><h2>Today’s classes</h2><div class="mark-progress">
          <p id="mark-count"></p><progress id="register-progress" max="${roster.length}" value="0" aria-label="Attendance marks completed"></progress>
        </div></div>
        <div class="register-head" aria-hidden="true"><span>Student</span><span>Attendance status</span></div>
        <ul class="rows register-rows">${roster.map(student => `<li>
          <label for="mark-${student.id}"><strong>${escape(student.name)}</strong><small>${escape(student.student_number)}</small></label>
          <select id="mark-${student.id}" name="${student.id}" aria-label="Attendance for ${escape(student.name)}"${student.can_mark ? '' : ' disabled'}>
            <option value=""${student.mark ? ' disabled' : ''}>Unmarked</option>
            ${Object.entries(statuses).map(([value, label]) =>
              `<option value="${value}"${student.mark === value ? ' selected' : ''}>${label}</option>`).join('')}
          </select></li>`).join('')}</ul>
        <div class="actions register-actions">
          <button type="submit" class="primary" disabled>Save attendance</button>
          <button type="button" id="export-register">Export CSV</button>
          <button type="button" id="clear-register" class="clear-button" disabled>Clear marks</button>
        </div>
        ${notice}
      </form>
      <dialog id="clear-register-dialog" aria-labelledby="clear-register-title">
        <h2 id="clear-register-title">Clear saved marks?</h2>
        <p id="clear-register-scope"></p>
        <form><div class="actions">
          <button type="button" data-cancel-clear autofocus>Cancel</button>
          <button type="submit" class="danger-button">Clear marks</button>
        </div>${notice}</form>
      </dialog>`;
      const form = register.querySelector('form');
      registerForm = form;
      const initial = Object.fromEntries(roster.map(student => [student.id, student.mark || '']));
      const submit = form.querySelector('[type=submit]');
      const exportButton = form.querySelector('#export-register');
      const clearButton = form.querySelector('#clear-register');
      const clearDialog = register.querySelector('#clear-register-dialog');
      const classLabel = className(groups.find(item => String(item.id) === id));
      exportButton.addEventListener('click', () => busy(exportButton, form, async () => {
        const latest = await api(path);
        downloadAttendance(latest.students, `${classLabel} · Class #${id}`, id, date, statuses);
      }));
      clearButton.addEventListener('click', () => {
        if (selectedRun === automaticPath() && autoState?.running) {
          return message(form, 'Stop camera attendance before clearing marks.', true);
        }
        clearDialog.querySelector('#clear-register-scope').textContent =
          `This clears saved attendance for ${classLabel} (Class #${id}) on ${date}. The roster stays enrolled.` +
          (registerDirty ? ' Unsaved edits in this register will also be discarded.' : '');
        message(clearDialog, '');
        clearDialog.showModal();
      });
      clearDialog.querySelector('[data-cancel-clear]').addEventListener('click', () => clearDialog.close());
      bindForm(clearDialog.querySelector('form'), async () => {
        const result = await api(path, { method: 'DELETE' });
        clearDialog.close();
        if (form.isConnected) {
          await loadRegister(`Cleared ${result.cleared} attendance mark${result.cleared === 1 ? '' : 's'}.`);
        }
      });
      function changes(values) {
        return Object.fromEntries(Object.entries(values).filter(([id, value]) => value && value !== initial[id]));
      }
      function showCount() {
        const values = Object.fromEntries(new FormData(form));
        for (const select of form.querySelectorAll('select')) select.dataset.mark = select.value;
        const marks = Array.from(form.querySelectorAll('select'), select => select.value);
        for (const metric of totals.querySelectorAll('[data-metric]:not([data-metric=ENROLLED])')) {
          metric.querySelector('strong').textContent = marks.filter(mark => mark === metric.dataset.metric).length;
        }
        const count = marks.filter(Boolean).length;
        register.querySelector('#mark-count').textContent = `${count} of ${roster.length} marked`;
        register.querySelector('#register-progress').value = count;
        registerDirty = Boolean(Object.keys(changes(values)).length);
        submit.disabled = !registerDirty;
        clearButton.disabled = !Object.values(initial).some(Boolean);
      }
      form.addEventListener('change', showCount);
      showCount();
      if (feedback) message(form, feedback);
      bindForm(form, async values => {
        const marks = changes(values);
        if (!Object.keys(marks).length) return;
        const controls = [...form.querySelectorAll('select:enabled'), group, day];
        controls.forEach(control => { control.disabled = true; });
        try {
          const result = await api(path, { method: 'PUT', body: { marks } });
          for (const [studentId, mark] of Object.entries(marks)) {
            initial[studentId] = mark;
            form.elements.namedItem(studentId).options[0].disabled = true;
          }
          message(form, `Saved attendance for ${result.saved} student${result.saved === 1 ? '' : 's'}.`);
        } finally {
          controls.forEach(control => { control.disabled = false; });
          setTimeout(() => { if (registerForm === form && form.isConnected) showCount(); }, 0);
        }
      });
    } catch (error) {
      if (version !== requestVersion || !container.isConnected) return;
      register.innerHTML = `<p role="alert">${escape(error.message)}</p><button type="button">Retry register</button>`;
      register.querySelector('button').onclick = () => loadRegister();
    }
  }
  const changeRegister = () => {
    autoButton.disabled = true;
    loadRegister();
    syncAutomatic();
  };
  group.addEventListener('change', changeRegister);
  day.addEventListener('change', () => {
    updateOverviewDate(day.value);
    loadOverviewSummary();
    changeRegister();
  });
  await Promise.all([
    loadRegister(),
    list('/cameras/').then(cameras => {
      const supported = cameras.filter(camera => ['webcam', 'rtsp', 'http_mjpeg', 'onvif', 'nvr', 'dvr'].includes(camera.camera_type));
      cameraTypes = Object.fromEntries(supported.map(camera => [String(camera.id), camera.camera_type]));
      autoCamera.innerHTML = supported.map(camera => option(camera.id, camera.name)).join('');
    }).catch(error => { autoStatus.textContent = error.message; }),
  ]);
  if (!container.isConnected) return;
  await syncAutomatic();
  if (!container.isConnected) return;
  const interval = setInterval(syncAutomatic, 2000);
  disposePage = () => {
    clearInterval(interval);
    stopCameraPreview();
    stopBrowserStreamer();
  };
}

async function cameras(container, version) {
  const cameras = (await list('/cameras/')).filter(camera => ['webcam', 'rtsp', 'http_mjpeg', 'onvif', 'nvr', 'dvr'].includes(camera.camera_type));
  if (version !== pageVersion) return;
  selection.cameraId = cameras.some(camera => String(camera.id) === selection.cameraId)
    ? selection.cameraId : String(cameras[0]?.id ?? '');
  const selectedCamera = cameras.find(camera => String(camera.id) === selection.cameraId) || cameras[0];
  container.innerHTML = `<div class="overview-strip">
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/></svg></span><span>Configured cameras</span></div><strong>${cameras.length}</strong><small>registered video feeds</small></article>
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polygon points="10 8 16 12 10 16 10 8"/></svg></span><span>Active feed</span></div><strong id="camera-kpi-name">${escape(selectedCamera ? selectedCamera.name : 'None')}</strong><small id="camera-kpi-type">${escape(selectedCamera ? selectedCamera.camera_type.toUpperCase() : 'Add a camera')}</small></article>
      <article><div class="kpi-head"><span class="kpi-icon" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg></span><span>Stream status</span></div><strong id="camera-kpi-status">${cameras.length ? 'Checking' : 'Idle'}</strong><small>live connection health</small></article>
    </div>
    <div class="split camera-split">
    <section class="panel camera-stage"><div class="section-heading"><h2>Live preview</h2><div class="actions"><button type="button" id="camera-view-toggle" style="min-height:32px;padding:.25rem .65rem;font-size:.76rem;">Grid view</button><span>${cameras.length} device${cameras.length === 1 ? '' : 's'}</span></div></div>
      ${cameras.length ? `<div id="camera-single-view"><div class="camera-toolbar">
        <label>Camera<select id="camera-picker">${cameras.map(camera => option(camera.id, camera.name)).join('')}</select></label>
        <span id="camera-state" class="badge">Checking</span>
      </div>
      <div class="preview"><div class="camera-hud"><span class="hud-pill" id="camera-hud-status"><i></i> STANDBY</span><span class="hud-pill" id="camera-hud-latency">— ms</span></div><p id="preview-status" role="status">Checking connection…</p><video id="preview-video" autoplay muted playsinline hidden style="width:100%;height:100%;object-fit:cover;"></video><img id="preview-image" alt="Live camera preview" hidden></div>
      <div class="actions camera-controls"><button id="camera-connection" type="button" class="primary" disabled>Connect</button>${notice}</div></div>
      <div id="camera-grid-view" class="camera-grid-2x2" hidden>${cameras.map(camera => `<div class="camera-grid-tile"><strong>${escape(camera.name)}</strong><small class="muted" style="display:block;margin:.2rem 0 .5rem;">${escape(camera.camera_type.toUpperCase())}</small><div class="preview" style="margin:.45rem 0;aspect-ratio:16/9;"><img data-grid-img="${camera.id}" alt="" hidden><p data-grid-msg="${camera.id}" class="muted" style="font-size:.76rem;">Offline</p></div><button type="button" class="button" data-grid-select="${camera.id}" style="min-height:32px;font-size:.76rem;">Focus feed</button></div>`).join('')}</div>
      <div class="camera-feed-list" id="camera-feed-list">${cameras.map(camera => `<button type="button" class="camera-feed-card" data-cam-id="${camera.id}" aria-pressed="${String(camera.id) === selection.cameraId}"><span><strong>${escape(camera.name)}</strong><small>${escape(camera.camera_type.toUpperCase())} · ${escape(camera.stream_url || 'Local device')}</small></span><span class="class-pill">${String(camera.id) === selection.cameraId ? 'Selected' : 'Switch'}</span></button>`).join('')}</div>`
      : empty('Add a webcam or a network camera stream to view its feed.')}
    </section>
    <div>
    <section class="panel"><div class="section-heading"><h2>Add camera</h2><span>Video input</span></div><form id="camera-form">
      <label>Name<input name="name" required maxlength="255"></label>
      <label>Source<select name="camera_type">
        <option value="webcam">Laptop webcam or USB camera</option>
        <option value="rtsp">RTSP network camera</option>
        <option value="onvif">ONVIF camera (RTSP media stream)</option>
        <option value="nvr">NVR channel (RTSP stream)</option>
        <option value="dvr">DVR channel (RTSP stream)</option>
        <option value="http_mjpeg">HTTP/MJPEG network camera</option>
      </select></label>
      <label id="webcam-fields">Webcam index<input name="index" type="number" min="0" step="1" value="0" required>
        <small>Uses your browser camera permission (0 = default device).</small>
      </label>
      <fieldset id="rtsp-fields" hidden disabled>
        <label><span id="stream-url-title">RTSP stream URL</span><input name="url" type="url" maxlength="512" placeholder="rtsp://camera-address/stream" required></label>
        <small id="network-camera-help">Paste the RTSP media stream URL or use an ONVIF media profile.</small>
        <div id="onvif-fields" hidden>
          <label>ONVIF device-service URL<input name="onvif_address" type="url" maxlength="512" placeholder="http://camera-address/onvif/device_service" disabled></label>
          <div class="actions"><button id="onvif-load" type="button">Load ONVIF profiles</button></div>
          <div id="onvif-profiles" hidden>
            <label>Media profile<select id="onvif-profile"></select></label>
            <button id="onvif-stream" type="button">Use selected stream</button>
          </div>
        </div>
        <label>Camera username <span class="optional">optional</span><input name="username" autocomplete="off"></label>
        <label>Camera password <span class="optional">optional</span><input name="password" type="password" autocomplete="new-password"></label>
      </fieldset>
      <div class="actions">
        <button id="test-camera" type="button">Test webcam</button>
        <button type="submit" class="primary">Save camera</button>
      </div>${notice}
    </form></section>
    <section class="panel" style="margin-top:1rem;"><div class="section-heading"><h2>Recent matches</h2><span>Live log</span></div><ul class="activity-list" id="camera-recent-matches"><li class="empty">Loading recent matches…</li></ul></section>
    </div>
  </div>`;
  const form = container.querySelector('#camera-form');
  const source = form.elements.namedItem('camera_type');
  const index = form.elements.namedItem('index');
  const url = form.elements.namedItem('url');
  const test = form.querySelector('#test-camera');
  const save = form.querySelector('[type=submit]');
  const onvifFields = form.querySelector('#onvif-fields');
  const deviceAddress = form.elements.namedItem('onvif_address');
  const profiles = form.querySelector('#onvif-profiles');
  const profile = form.querySelector('#onvif-profile');
  const loadProfiles = form.querySelector('#onvif-load');
  const useStream = form.querySelector('#onvif-stream');
  function updateSource() {
    const onvif = ['onvif', 'nvr', 'dvr'].includes(source.value);
    onvifFields.hidden = !onvif;
    deviceAddress.disabled = !onvif;
    profiles.hidden = true;
    const network = source.value !== 'webcam';
    const mjpeg = source.value === 'http_mjpeg';
    form.querySelector('#webcam-fields').hidden = network;
    index.disabled = network;
    form.querySelector('#rtsp-fields').hidden = !network;
    form.querySelector('#rtsp-fields').disabled = !network;
    form.querySelector('#stream-url-title').textContent = mjpeg ? 'HTTP/MJPEG stream URL' : 'RTSP stream URL';
    form.querySelector('#network-camera-help').hidden = mjpeg;
    url.placeholder = mjpeg ? 'http://camera-address/video.mjpg' : 'rtsp://camera-address/stream';
    test.textContent = network ? `Test ${mjpeg ? 'HTTP/MJPEG' : source.value.toUpperCase()} stream` : 'Test webcam';
    message(form, '');
  }
  source.addEventListener('change', updateSource);
  updateSource();
  deviceAddress.addEventListener('input', () => { profiles.hidden = true; });
  function queryOnvif(button, profileToken, onResult) {
    if (!deviceAddress.value.trim()) {
      deviceAddress.focus();
      message(form, 'Enter the ONVIF device-service URL.', true);
      return;
    }
    if (!deviceAddress.reportValidity()) return;
    return busy(button, form, async () => {
      const body = {
        device_url: deviceAddress.value.trim(),
        username: form.elements.namedItem('username').value.trim() || null,
        password: form.elements.namedItem('password').value || null,
        profile_token: profileToken,
      };
      const controls = [source, deviceAddress, profile, button === loadProfiles ? useStream : loadProfiles, test, save];
      controls.forEach(control => { control.disabled = true; });
      try {
        onResult(await api('/camera-setup/onvif-media', { method: 'POST', body }));
      } finally {
        controls.forEach(control => { control.disabled = false; });
      }
    });
  }
  loadProfiles.addEventListener('click', () => {
    profiles.hidden = true;
    return queryOnvif(loadProfiles, null, result => {
      profile.innerHTML = result.profiles.map(item => option(item.token, item.name)).join('');
      profiles.hidden = !result.profiles.length;
      message(form, result.profiles.length ? 'Select a media profile.' : 'The camera returned no media profiles.');
    });
  });
  useStream.addEventListener('click', () => queryOnvif(useStream, profile.value, result => {
    url.value = result.stream_url;
    message(form, 'Stream URL filled. Test the stream before saving.');
  }));
  function cameraSource() {
    const values = Object.fromEntries(new FormData(form));
    const stream = values.camera_type === 'webcam' ? values.index : values.url.trim();
    const networkSchemes = values.camera_type === 'http_mjpeg'
      ? /^https?:\/\/[^/]+/i : /^rtsps?:\/\/[^/]+/i;
    if (values.camera_type !== 'webcam' && !networkSchemes.test(stream)) {
      throw new Error(values.camera_type === 'http_mjpeg'
        ? 'Enter a URL that starts with http:// or https://.'
        : 'Enter a URL that starts with rtsp:// or rtsps://.');
    }
    return { camera_type: values.camera_type, stream_url: stream,
      username: values.username?.trim() || null, password: values.password || null };
  }
  test.addEventListener('click', () => {
    const input = source.value === 'webcam' ? index : url;
    if (!input.reportValidity()) return;
    return busy(test, form, async () => {
      const body = cameraSource();
      const controls = [...form.querySelectorAll('input:enabled, select:enabled'), save];
      controls.forEach(control => { control.disabled = true; });
      message(form, 'Testing camera…');
      try {
        const result = source.value === 'webcam'
          ? await testBrowserWebcam()
          : await api('/camera-setup/test-stream', { method: 'POST', body });
        message(form, result.compatible ? `Camera test passed (${result.resolution}).`
          : result.error || 'The camera did not return a frame.', !result.compatible);
      } catch (error) {
        message(form, error.message || 'Unable to access camera.', true);
      } finally {
        controls.forEach(control => { control.disabled = false; });
      }
    });
  });
  bindForm(form, async values => {
    if (!values.name.trim()) throw new Error('Enter a camera name.');
    const body = { ...cameraSource(), name: values.name.trim() };
    const saved = await api('/camera-setup/save', { method: 'POST', body });
    selection.cameraId = String(saved.id);
    if (container.isConnected) await render('Camera saved. Select Connect to start the preview.');
  });
  if (!cameras.length) return;

  const panel = container.querySelector('.camera-split > section');
  const picker = panel.querySelector('#camera-picker');
  const badge = panel.querySelector('#camera-state');
  const connection = panel.querySelector('#camera-connection');
  const status = panel.querySelector('#preview-status');
  const previewVideo = panel.querySelector('#preview-video');
  const image = panel.querySelector('#preview-image');
  const kpiName = container.querySelector('#camera-kpi-name');
  const kpiType = container.querySelector('#camera-kpi-type');
  const kpiStatus = container.querySelector('#camera-kpi-status');
  const hudStatus = panel.querySelector('#camera-hud-status');
  const hudLatency = panel.querySelector('#camera-hud-latency');
  const viewToggle = panel.querySelector('#camera-view-toggle');
  const singleView = panel.querySelector('#camera-single-view');
  const gridView = panel.querySelector('#camera-grid-view');
  viewToggle?.addEventListener('click', () => {
    const showGrid = gridView.hidden;
    gridView.hidden = !showGrid;
    singleView.hidden = showGrid;
    viewToggle.textContent = showGrid ? 'Focus view' : 'Grid view';
    if (showGrid) {
      cameras.forEach(async cam => {
        const img = gridView.querySelector(`[data-grid-img="${cam.id}"]`);
        const msg = gridView.querySelector(`[data-grid-msg="${cam.id}"]`);
        try {
          const blob = await api(`/camera-setup/${cam.id}/preview`);
          if (blob && img && gridView.isConnected && !gridView.hidden) {
            const url = URL.createObjectURL(blob);
            img.onload = () => URL.revokeObjectURL(url);
            img.onerror = () => URL.revokeObjectURL(url);
            img.src = url;
            img.hidden = false;
            if (msg) msg.hidden = true;
          }
        } catch { /* Offline tile stays labeled Offline */ }
      });
    }
  });
  api('/metrics/recent-matches').then(res => {
    const listEl = container.querySelector('#camera-recent-matches');
    if (!listEl || !listEl.isConnected) return;
    const items = res.items || [];
    listEl.innerHTML = items.length
      ? items.slice(0, 6).map(m => `<li><span class="activity-dot">✓</span><div><strong>${escape(m.student_name)}</strong><small>${escape(m.class_name)} · ${escape(m.state)} (${escape(m.source)})</small></div></li>`).join('')
      : '<li class="empty">No recent matches recorded yet.</li>';
  }).catch(() => {});
  panel.querySelectorAll('[data-grid-select]').forEach(btn => {
    btn.addEventListener('click', () => {
      gridView.hidden = true;
      singleView.hidden = false;
      if (viewToggle) viewToggle.textContent = 'Grid view';
      picker.value = btn.dataset.gridSelect;
      refreshCamera();
    });
  });
  const feedCards = panel.querySelectorAll('#camera-feed-list .camera-feed-card');
  picker.value = selection.cameraId;
  for (const card of feedCards) {
    card.addEventListener('click', () => {
      picker.value = card.dataset.camId;
      message(panel, '');
      refreshCamera();
    });
  }
  let online = false;
  let healthVersion = 0;

  let browserStream = null;
  let browserStreamCameraId = null;
  const stopBrowserStream = () => {
    if (previewVideo) {
      previewVideo.pause();
      previewVideo.srcObject = null;
      previewVideo.hidden = true;
    }
    if (browserStream) {
      browserStream.stop();
      browserStream = null;
      browserStreamCameraId = null;
    }
  };
  let stopPreviewPoll = () => {};
  disposePage = () => {
    stopPreviewPoll();
    stopBrowserStream();
  };

  function preview(id) {
    const controller = new AbortController();
    let frameUrl;
    let timer;
    stopPreviewPoll = () => {
      controller.abort();
      clearTimeout(timer);
      if (frameUrl) URL.revokeObjectURL(frameUrl);
      stopPreviewPoll = () => {};
    };
    disposePage = () => {
      stopPreviewPoll();
      stopBrowserStream();
    };
    async function poll() {
      const t0 = performance.now();
      try {
        const frame = await api(`/camera-setup/${id}/preview`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        const ms = Math.round(performance.now() - t0);
        if (hudLatency) hudLatency.textContent = `${ms} ms`;
        if (!frame) {
          badge.textContent = 'Waiting for frames';
          badge.classList.remove('online');
          if (hudStatus) { hudStatus.classList.remove('live'); hudStatus.innerHTML = '<i></i> STANDBY'; }
          status.textContent = 'Waiting for a camera frame…';
          status.hidden = false;
          image.hidden = true;
          return;
        }
        const oldUrl = frameUrl;
        frameUrl = URL.createObjectURL(frame);
        image.src = frameUrl;
        image.hidden = false;
        status.hidden = true;
        badge.textContent = 'Online';
        badge.classList.add('online');
        if (hudStatus) { hudStatus.classList.add('live'); hudStatus.innerHTML = '<i></i> LIVE'; }
        if (oldUrl) URL.revokeObjectURL(oldUrl);
      } catch {
        if (controller.signal.aborted) return;
        if (hudStatus) { hudStatus.classList.remove('live'); hudStatus.innerHTML = '<i></i> STANDBY'; }
        status.textContent = 'Waiting for a camera frame…';
        status.hidden = false;
        image.hidden = true;
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, 700);
      }
    }
    return poll();
  }

  async function refreshCamera() {
    const id = picker.value;
    const version = ++healthVersion;
    selection.cameraId = id;
    for (const card of feedCards) {
      const active = card.dataset.camId === id;
      card.setAttribute('aria-pressed', String(active));
      const pill = card.querySelector('.class-pill');
      if (pill) pill.textContent = active ? 'Selected' : 'Switch';
    }
    stopPreviewPoll();
    if (browserStreamCameraId && browserStreamCameraId !== id) {
      stopBrowserStream();
    }
    if (previewVideo) {
      previewVideo.pause();
      previewVideo.srcObject = null;
      previewVideo.hidden = true;
    }
    image.hidden = true;
    image.removeAttribute('src');
    status.hidden = false;
    status.textContent = 'Checking connection…';
    badge.textContent = 'Checking';
    badge.classList.remove('online');
    const activeCam = cameras.find(camera => String(camera.id) === id);
    if (kpiName && activeCam) kpiName.textContent = activeCam.name;
    if (kpiType && activeCam) kpiType.textContent = activeCam.camera_type.toUpperCase();
    if (kpiStatus) kpiStatus.textContent = 'Checking';
    delete connection.dataset.action;
    connection.disabled = true;
    try {
      const health = await api(`/cameras/${id}/health`);
      if (version !== healthVersion || !panel.isConnected) return;
      online = Boolean(health.active_connection || health.connected);
      const label = health.connected ? 'Online' : online ? 'Waiting for frames' : 'Offline';
      badge.textContent = label;
      if (kpiStatus) kpiStatus.textContent = label;
      badge.classList.toggle('online', Boolean(health.connected));
      connection.textContent = online ? 'Disconnect' : 'Connect';
      connection.dataset.action = online ? 'disconnect' : 'connect';
      connection.disabled = false;
      status.textContent = online ? 'Waiting for a camera frame…' : 'Connect to view the live feed.';
      if (online) {
        if (activeCam?.camera_type === 'webcam') {
          if (!browserStream) {
            browserStream = await startBrowserCameraStream(id, err => {
              if (panel.isConnected) message(panel, err.message, true);
            });
            browserStreamCameraId = id;
          }
          if (previewVideo && browserStream?.stream) {
            previewVideo.srcObject = browserStream.stream;
            previewVideo.hidden = false;
            image.hidden = true;
            status.hidden = true;
            badge.textContent = 'Online';
            badge.classList.add('online');
            if (kpiStatus) kpiStatus.textContent = 'Online';
            if (hudStatus) { hudStatus.classList.add('live'); hudStatus.innerHTML = '<i></i> LIVE'; }
            if (hudLatency) hudLatency.textContent = 'Local 60fps';
          }
        } else {
          preview(id);
        }
      }
    } catch (error) {
      if (version !== healthVersion || !panel.isConnected) return;
      badge.textContent = 'Unavailable';
      if (kpiStatus) kpiStatus.textContent = 'Unavailable';
      status.textContent = error.message;
      connection.textContent = 'Retry';
      connection.disabled = false;
    }
  }

  connection.addEventListener('click', () => {
    if (connection.textContent === 'Retry') return refreshCamera();
    return busy(connection, panel, async () => {
      picker.disabled = true;
      const disconnect = online;
      try {
        if (disconnect) {
          stopBrowserStream();
          await api(`/cameras/${picker.value}/disconnect`, { method: 'POST' });
        } else {
          await api(`/cameras/${picker.value}/connect`, { method: 'POST' });
          const activeCam = cameras.find(camera => String(camera.id) === picker.value);
          if (activeCam?.camera_type === 'webcam' && !browserStream) {
            browserStream = await startBrowserCameraStream(picker.value, err => {
              if (panel.isConnected) message(panel, err.message, true);
            });
            browserStreamCameraId = picker.value;
          }
        }
        if (!panel.isConnected) return;
        await refreshCamera();
        message(panel, disconnect ? 'Camera disconnected.' : 'Camera connected.');
      } catch (error) {
        if (!disconnect) stopBrowserStream();
        throw error;
      } finally {
        picker.disabled = false;
      }
    });
  });
  picker.addEventListener('change', () => {
    message(panel, '');
    refreshCamera();
  });
  await refreshCamera();
}

document.addEventListener('keydown', event => {
  if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') return;
  event.preventDefault();
  app.querySelector('#quick-search-button')?.click();
});

window.addEventListener('hashchange', () => {
  window.scrollTo(0, 0);
  render();
});
render();

