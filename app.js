const $ = (s) => document.querySelector(s);
const dialog = $('#server-dialog');
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const revealAnimations = new WeakMap();
const copyFeedbackTimers = new WeakMap();
let toastTimer;
let serverCache = [];
const icon = name => `<svg class="icon" aria-hidden="true"><use href="/vendor/icons/sprite.svg#${name}"></use></svg>`;
const requestJSON = async (path, options) => {
  const response = await fetch(path, options);
  if (response.status === 401 && response.headers.get('X-Remna-Auth-Required') === '1') {
    location.assign('/login');
    throw new Error('Войди в панель');
  }
  const payload = await response.json();
  if (!response.ok) throw Object.assign(new Error(payload.error || payload.message || `HTTP ${response.status}`), {status: response.status});
  return payload;
};
const roleNames = {node: 'Нода', panel: 'Панель', other: 'Другое'};
let serversRequest = null;
let terminalInstance = null;
let terminalFit = null;
let terminalSocket = null;
let terminalRequest = null;
let terminalServerId = null;
let terminalPhase = 'idle';
let terminalSizeSent = '';
let fitFrame = 0;
const terrainCanvas = $('#terrain-background');

function drawContours(context, {x, y, spacing, count, angle, direction}) {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  const samples = 112;
  for (let contour = 0; contour < count; contour++) {
    const radius = (contour + 1.6) * spacing;
    const emphasized = contour % 5 === 0;
    context.globalAlpha = emphasized ? 1 : .53;
    context.lineWidth = emphasized ? 1.05 : .72;
    context.beginPath();
    for (let sample = 0; sample <= samples; sample++) {
      const step = sample / samples * Math.PI * 2;
      const phase = contour * .095 * direction;
      const ripple = 1 + .21 * Math.sin(2 * step + phase) +
        .13 * Math.cos(3 * step - phase * 1.4) + .065 * Math.sin(5 * step + phase);
      const horizontal = radius * Math.cos(step) * ripple * 1.32;
      const vertical = radius * Math.sin(step) * ripple * .77;
      const px = x + horizontal * cos - vertical * sin;
      const py = y + horizontal * sin + vertical * cos;
      if (sample === 0) context.moveTo(px, py);
      else context.lineTo(px, py);
    }
    context.closePath();
    context.stroke();
  }
}

function drawTerrain() {
  const context = terrainCanvas.getContext('2d');
  if (!context) return;
  const {clientWidth: width, clientHeight: height} = terrainCanvas;
  if (!width || !height) return;
  const ratio = Math.min(devicePixelRatio || 1, 2, Math.sqrt(4000000 / (width * height)));
  terrainCanvas.width = Math.round(width * ratio);
  terrainCanvas.height = Math.round(height * ratio);
  context.setTransform(ratio, 0, 0, ratio, 0, 0);

  const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
  const light = document.documentElement.dataset.theme === 'light';
  const tint = opacity => `${accent}${Math.round(opacity * 255).toString(16).padStart(2, '0')}`;

  const grid = context.createLinearGradient(0, height, width, 0);
  grid.addColorStop(0, tint(.015));
  grid.addColorStop(.52, tint(.027));
  grid.addColorStop(1, tint(light ? .10 : .13));
  context.fillStyle = grid;
  const gridSize = width < 600 ? 24 : 34;
  for (let x = gridSize; x < width; x += gridSize) {
    for (let y = gridSize; y < height; y += gridSize) context.fillRect(x, y, 1, 1);
  }

  const right = context.createLinearGradient(0, height * .78, width, 0);
  right.addColorStop(0, tint(0));
  right.addColorStop(.42, tint(.035));
  right.addColorStop(.72, tint(light ? .14 : .18));
  right.addColorStop(1, tint(light ? .34 : .44));
  context.strokeStyle = right;
  const compact = width < 600;
  drawContours(context, {
    x: width * (compact ? 1.12 : .93), y: height * .15, spacing: compact ? 12 : 20,
    count: compact ? 24 : 30, angle: -.65, direction: 1
  });

  const left = context.createRadialGradient(0, height, 0, 0, height, Math.max(260, width * .54));
  left.addColorStop(0, tint(light ? .14 : .17));
  left.addColorStop(1, tint(0));
  context.strokeStyle = left;
  drawContours(context, {
    x: width * -.10, y: height * 1.08, spacing: compact ? 14 : 21,
    count: 18, angle: .48, direction: -1
  });
}

let terrainFrame;
function scheduleTerrain() {
  if (terrainFrame) return;
  terrainFrame = requestAnimationFrame(() => {
    terrainFrame = null;
    drawTerrain();
  });
}

new ResizeObserver(scheduleTerrain).observe(terrainCanvas);

function reveal(element, {offset = 5, delay = 0} = {}) {
  if (reducedMotion.matches || !element?.getClientRects().length) return;
  revealAnimations.get(element)?.cancel();
  const frames = offset
    ? [{opacity: .45, transform: `translateY(${offset}px)`}, {opacity: 1, transform: 'none'}]
    : [{opacity: .55}, {opacity: 1}];
  revealAnimations.set(element, element.animate(frames, {
    duration: 230, delay, easing: 'cubic-bezier(.2, .75, .25, 1)', fill: 'backwards'
  }));
}

function revealResults(container) {
  if (reducedMotion.matches || !container.getClientRects().length) return;
  Array.from(container.children).slice(0, 8).forEach((item, index) => {
    reveal(item, {offset: item.tagName === 'TR' ? 0 : 4, delay: Math.min(index, 4) * 24});
  });
}

function updateMetric(selector, value) {
  const metric = $(selector);
  if (metric.textContent === String(value)) return;
  metric.textContent = value;
  reveal(metric, {offset: 3});
}

function toast(message) {
  const element = $('#toast');
  element.textContent = message;
  element.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove('show'), 3100);
}

function serverMatches(server, query) {
  return [server.name, server.address, server.notes, roleNames[server.role]]
    .some(field => String(field || '').toLocaleLowerCase().includes(query));
}

function renderServers() {
  const query = $('#server-filter').value.trim().toLocaleLowerCase();
  const matches = serverCache.filter(server => serverMatches(server, query));
  $('#server-count').textContent = query ? `Найдено ${matches.length} из ${serverCache.length}` : `Всего ${serverCache.length}`;
  $('#empty').style.display = matches.length ? 'none' : 'flex';
  $('#server-empty-title').textContent = query ? 'Серверы не найдены' : 'Пока серверов нет';
  $('#server-empty-detail').textContent = query ? 'Попробуй другое имя или адрес.' : 'Добавь сервер, чтобы подключиться по SSH.';
  $('#empty-add').classList.toggle('hidden', Boolean(query));
  $('#server-list').innerHTML = matches.map(server => `
    <tr role="row">
      <td role="cell"><b>${esc(server.name)}</b><small class="mono">${esc(server.address)}</small></td>
      ${dataCell('Роль', `<span class="role">${esc(roleNames[server.role] || 'Другое')}</span>`)}
      ${dataCell('SSH', `<span class="mono">${esc(server.ssh_user)}:${esc(server.ssh_port)}</span><small>${server.ssh_auth_method === 'key' ? 'Ключ' : 'Пароль'}</small>`)}
      ${dataCell('Заметки', esc(server.notes || '—'))}
      <td class="data-actions" role="cell"><div class="row-actions">
        <button class="secondary" data-server-action="terminal" data-id="${server.id}">${icon('terminal')} SSH</button>
        <button class="icon-btn" data-server-action="check" data-id="${server.id}" aria-label="Проверить SSH: ${esc(server.name)}" title="Проверить SSH">${icon('activity')}</button>
        <button class="icon-btn" data-server-action="access" data-id="${server.id}" aria-label="Изменить доступ: ${esc(server.name)}" title="Доступ">${icon('key-round')}</button>
        <button class="delete" data-server-action="delete" data-id="${server.id}" aria-label="Удалить: ${esc(server.name)}" title="Удалить">${icon('trash-2')}</button>
      </div></td>
    </tr>`).join('');
}

function loadServers() {
  if (serversRequest) return serversRequest;
  serversRequest = requestJSON('/api/servers').then(servers => {
    serverCache = servers;
    renderServers();
    revealResults($('#server-list'));
    renderTerminalServers();
    return true;
  }).catch(() => {
    toast('Не удалось загрузить список серверов');
    return false;
  }).finally(() => { serversRequest = null; });
  return serversRequest;
}

$('#server-filter').addEventListener('input', renderServers);
$('#server-list').addEventListener('click', event => {
  const button = event.target.closest('button[data-server-action]');
  if (!button) return;
  const {serverAction, id} = button.dataset;
  if (serverAction === 'terminal') openTerminal(id);
  if (serverAction === 'check') checkSsh(id, button);
  if (serverAction === 'access') editAccess(id);
  if (serverAction === 'delete') removeServer(id);
});
function esc(v){return String(v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function dataCell(label, content) {
  return `<td role="cell"><span class="cell-label" aria-hidden="true">${label}</span>${content}</td>`;
}
async function loadStatus() {
  const state = $('#rw-state');
  try {
    const status = await requestJSON('/api/remnawave/status');
    updateMetric('#rw-state', status.configured ? (status.ok ? 'Доступен' : 'Нет связи') : 'Не настроен');
    state.className = `state ${status.ok ? 'healthy-text' : status.configured ? 'error-text' : 'pending-text'}`;
    $('#rw-message').textContent = status.message;
  } catch {
    updateMetric('#rw-state', 'Нет связи');
    state.className = 'state error-text';
    $('#rw-message').textContent = 'Локальный API недоступен';
  }
}

async function removeServer(id) {
  if (!confirm('Удалить сервер из локального каталога?')) return;
  try {
    await requestJSON(`/api/servers/${id}`, {method: 'DELETE'});
    if (terminalServerId === Number(id)) {
      closeTerminal();
      terminalServerId = null;
      $('#terminal-title').textContent = 'SSH-сессия';
      $('#terminal-address').textContent = 'Сервер не выбран';
      $('#terminal-placeholder').classList.remove('hidden');
      $('#terminal-container').classList.add('hidden');
      setTerminalState('idle', 'Отключено');
    }
    await loadServers();
    toast('Сервер удалён');
  } catch (error) {
    toast(error.message);
  }
}

async function checkSsh(id, button) {
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  try {
    let result = await requestJSON(`/api/servers/${id}/ssh/check`);
    if (result.needs_trust) {
      if (!confirm(`${result.message}

${result.fingerprint}

Сверь отпечаток с сервером и подтверди доверие.`)) return;
      await requestJSON(`/api/servers/${id}/ssh/trust`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({fingerprint: result.fingerprint})
      });
      result = await requestJSON(`/api/servers/${id}/ssh/check`);
    }
    toast(result.ok ? `${result.message}: ${result.hostname} (${result.system})` : result.message);
  } catch (error) {
    toast(error.message || 'SSH-проверка не удалась');
  } finally {
    button.disabled = false;
    button.removeAttribute('aria-busy');
  }
}
function toggleAuth(form){const select=form.querySelector('.auth-mode');syncSelect(select);const mode=select.value;const pw=form.querySelector('.password-fields');const key=form.querySelector('.key-fields');pw.classList.toggle('hidden',mode!=='password');key.classList.toggle('hidden',mode!=='key');const password=pw.querySelector('input');const privateKey=key.querySelector('textarea');password.required=mode==='password'&&form.id==='server-form';privateKey.required=mode==='key'&&form.id==='server-form'}
document.querySelectorAll('form').forEach(f=>{const select=f.querySelector('.auth-mode');if(select){select.onchange=()=>toggleAuth(f);toggleAuth(f)}});
async function editAccess(id){const s=serverCache.find(x=>String(x.id)===String(id));if(!s)return;const f=$('#credentials-form');f.reset();f.server_id.value=s.id;f.ssh_user.value=s.ssh_user;f.ssh_auth_method.value=s.ssh_auth_method||'password';toggleAuth(f);$('#credentials-dialog').showModal()}
function terminalBusy() {
  return terminalPhase === 'connecting' || terminalPhase === 'connected';
}

function renderTerminalServers() {
  const query = $('#terminal-filter').value.trim().toLocaleLowerCase();
  const matches = serverCache.filter(server => serverMatches(server, query));
  $('#terminal-servers').innerHTML = matches.map(server => `
    <button class="terminal-server" type="button" data-id="${server.id}" aria-pressed="${server.id === terminalServerId}"
      title="${esc(server.name)}" ${terminalBusy() && server.id !== terminalServerId ? 'disabled' : ''}>
      ${icon('server')}
      <span><strong>${esc(server.name)}</strong><small class="mono">${esc(server.address)}</small></span>
    </button>`).join('') || `<div class="empty">${query ? 'Серверы не найдены' : 'В инвентаре пока нет серверов'}</div>`;
}

function terminalTheme() {
  const styles = getComputedStyle(document.documentElement);
  const color = key => styles.getPropertyValue(key).trim();
  return {
    background: color('--terminal-bg'), foreground: color('--terminal-text'),
    cursor: color('--terminal-accent'), selectionBackground: color('--terminal-line')
  };
}

function ensureTerminal() {
  if (terminalInstance) return;
  terminalInstance = new Terminal({
    cursorBlink: !matchMedia('(prefers-reduced-motion: reduce)').matches, fontSize: 13,
    fontFamily: 'JetBrains Mono, ui-monospace, monospace', theme: terminalTheme(), scrollback: 5000,
    convertEol: true, screenReaderMode: false
  });
  terminalFit = new FitAddon.FitAddon();
  terminalInstance.loadAddon(terminalFit);
  terminalInstance.open($('#terminal-container'));
  terminalInstance.onData(data => {
    if (terminalPhase === 'connected' && terminalSocket?.readyState === WebSocket.OPEN) {
      terminalSocket.send(JSON.stringify({type: 'input', data}));
    }
  });
  new ResizeObserver(scheduleTerminalFit).observe($('#terminal-container'));
}

function fitTerminal() {
  if (!terminalInstance || !$('#terminal-container').getClientRects().length) return;
  const dimensions = terminalFit.proposeDimensions();
  if (!dimensions || dimensions.cols < 2 || dimensions.rows < 2) return;
  terminalFit.fit();
  const {cols, rows} = terminalInstance;
  const size = `${cols} × ${rows}`;
  $('#terminal-size').textContent = size;
  if (terminalPhase === 'connected' && terminalSocket?.readyState === WebSocket.OPEN && terminalSizeSent !== size) {
    terminalSocket.send(JSON.stringify({type: 'resize', cols, rows}));
    terminalSizeSent = size;
  }
}

function scheduleTerminalFit() {
  cancelAnimationFrame(fitFrame);
  fitFrame = requestAnimationFrame(fitTerminal);
}

function setTerminalState(phase, text) {
  terminalPhase = phase;
  const status = $('#terminal-state');
  status.textContent = text;
  status.className = `terminal-state health-pill ${phase === 'connected' ? 'up' : phase === 'error' ? 'down' : ''}`;
  $('#terminal-connect').classList.toggle('hidden', terminalBusy());
  $('#terminal-connect').disabled = terminalServerId === null;
  $('#terminal-close').classList.toggle('hidden', !terminalBusy());
  renderTerminalServers();
}

function selectTerminalServer(server) {
  if (terminalServerId !== server.id) {
    terminalInstance?.reset();
    $('#terminal-container').classList.add('hidden');
    $('#terminal-placeholder').classList.remove('hidden');
    $('#terminal-placeholder b').textContent = server.name;
    $('#terminal-placeholder span').textContent = 'Нажми «Подключить», чтобы открыть SSH-сессию.';
    $('#terminal-size').textContent = '';
  }
  terminalServerId = server.id;
  $('#terminal-title').textContent = server.name;
  $('#terminal-address').textContent = `${server.ssh_user}@${server.address}:${server.ssh_port}`;
  if (!terminalBusy()) setTerminalState('idle', 'Отключено');
}

function openTerminal(id) {
  const server = serverCache.find(item => item.id === Number(id));
  if (!server) return;
  openPage('terminal');
  if (terminalBusy()) {
    if (terminalServerId !== server.id) toast('Сначала отключи текущую SSH-сессию');
    else if (terminalPhase === 'connected') terminalInstance?.focus();
    return;
  }
  selectTerminalServer(server);
  connectTerminal();
}

function terminalError(message) {
  const socket = terminalSocket;
  terminalSocket = null;
  socket?.close();
  setTerminalState('error', 'Ошибка подключения');
  const cleanMessage = String(message).replace(/[\x00-\x1f\x7f-\x9f]/g, ' ');
  terminalInstance?.writeln(`\r\n\x1b[31m${cleanMessage}\x1b[0m`);
  toast(cleanMessage);
}

async function connectTerminal() {
  if (terminalServerId === null || terminalBusy()) return;
  const controller = new AbortController();
  terminalRequest = controller;
  setTerminalState('connecting', 'Подключение…');
  $('#terminal-placeholder').classList.add('hidden');
  $('#terminal-container').classList.remove('hidden');
  try {
    ensureTerminal();
    terminalInstance.reset();
    fitTerminal();
    terminalInstance.writeln('Подключение по SSH…');
    const payload = await requestJSON(`/api/servers/${terminalServerId}/terminal-token`, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, signal: controller.signal,
      body: JSON.stringify({columns: terminalInstance.cols, rows: terminalInstance.rows})
    });
    if (terminalRequest !== controller || controller.signal.aborted) return;
    const url = new URL(location.href);
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    if (payload.port) url.port = String(payload.port);
    url.pathname = '/ssh';
    url.search = new URLSearchParams({token: payload.token});
    url.hash = '';
    const socket = new WebSocket(url);
    terminalSocket = socket;
    terminalSizeSent = '';
    socket.addEventListener('message', event => {
      if (terminalSocket !== socket) return;
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      if (message.type === 'output' && typeof message.data === 'string') terminalInstance.write(message.data);
      if (message.type === 'status') {
        setTerminalState('connected', 'Подключено');
        scheduleTerminalFit();
        if (!$('#page-terminal').classList.contains('hidden')) terminalInstance.focus();
      }
      if (message.type === 'error') terminalError(message.message || 'SSH-сервер вернул ошибку');
    });
    socket.addEventListener('error', () => {
      if (terminalSocket === socket && terminalPhase !== 'error') terminalError('Не удалось открыть WebSocket терминала');
    });
    socket.addEventListener('close', event => {
      if (terminalSocket !== socket) return;
      terminalSocket = null;
      if (terminalPhase === 'connecting') terminalError(event.reason || 'Сервер закрыл подключение');
      else if (terminalPhase === 'connected') setTerminalState('idle', 'Сессия закрыта');
    });
  } catch (error) {
    if (terminalRequest === controller && error.name !== 'AbortError') terminalError(error.message);
  } finally {
    if (terminalRequest === controller) terminalRequest = null;
  }
}

function closeTerminal() {
  terminalRequest?.abort();
  terminalRequest = null;
  const socket = terminalSocket;
  terminalSocket = null;
  socket?.close();
  setTerminalState('idle', 'Отключено');
}

$('#terminal-connect').addEventListener('click', connectTerminal);
$('#terminal-close').addEventListener('click', closeTerminal);
$('#terminal-filter').addEventListener('input', renderTerminalServers);
const terminalWorkspace = $('.terminal-workspace');
const terminalInventoryToggle = $('#terminal-inventory-toggle');
function setTerminalInventory(open, focus = true) {
  terminalWorkspace.classList.toggle('inventory-open', open);
  terminalInventoryToggle.setAttribute('aria-expanded', String(open));
  if (focus) (open ? $('#terminal-filter') : terminalInventoryToggle).focus();
}
terminalInventoryToggle.addEventListener('click', () => setTerminalInventory(!terminalWorkspace.classList.contains('inventory-open')));
$('#terminal-inventory-close').addEventListener('click', () => setTerminalInventory(false));
terminalWorkspace.addEventListener('keydown', event => {
  if (event.key === 'Escape' && terminalWorkspace.classList.contains('inventory-open')) setTerminalInventory(false);
});
terminalWorkspace.addEventListener('pointerdown', event => {
  if (terminalWorkspace.classList.contains('inventory-open') && !event.target.closest('#terminal-inventory, #terminal-inventory-toggle')) {
    setTerminalInventory(false, false);
  }
});
$('#terminal-servers').addEventListener('click', event => {
  const button = event.target.closest('button[data-id]');
  if (!button || terminalBusy()) return;
  const server = serverCache.find(item => item.id === Number(button.dataset.id));
  if (!server) return;
  selectTerminalServer(server);
  setTerminalInventory(false, false);
  $('#terminal-connect').focus();
});
function openDialog(){dialog.showModal()}
$('#add-open').onclick=openDialog;$('#empty-add').onclick=openDialog;$('#close-dialog').onclick=()=>dialog.close();$('#cancel').onclick=()=>dialog.close();
$('#server-form').onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(e.target));data.ssh_port=Number(data.ssh_port);const r=await fetch('/api/servers',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});if(!r.ok){const err=await r.json();toast(err.error||'Ошибка сохранения');return}dialog.close();e.target.reset();e.target.ssh_port.value=22;toggleAuth(e.target);toast('Сервер добавлен');loadServers()};
$('#credentials-close').onclick=()=>$('#credentials-dialog').close();$('#credentials-cancel').onclick=()=>$('#credentials-dialog').close();
$('#credentials-form').onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(e.target));const id=data.server_id;delete data.server_id;const r=await fetch(`/api/servers/${id}/credentials`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const result=await r.json();if(!r.ok){toast(result.error||'Не удалось сохранить доступ');return}$('#credentials-dialog').close();toast('SSH-доступ обновлён');loadServers()};
let rwResource='nodes';
let rwRows=[];
const rwLabels={nodes:'Ноды',hosts:'Хосты','config-profiles':'Профили'};
const rwHints={nodes:'', hosts:'', 'config-profiles':'Профиль можно удалить после того, как он отвязан от нод.'};
function rwArray(value){if(Array.isArray(value))return value;if(!value||typeof value!=='object')return [];for(const key of ['response','data','nodes','hosts','configProfiles','config_profiles','items'])if(value[key]!==undefined){const result=rwArray(value[key]);if(result.length||Array.isArray(value[key]))return result}return []}
function rwTitle(item){return item.name||item.remark||item.internalName||item.address||item.uuid||'Объект'}
function rwSummary(item, resource) {
  if (resource === 'nodes') {
    const status = item.isDisabled ? healthPill('Отключена', 'pending') : item.isConnected
      ? healthPill('Онлайн', 'up') : healthPill('Нет связи', 'down');
    return `${status}<small class="mono">${esc(item.address || '—')} · ${esc(item.usersOnline ?? '—')} онлайн</small>`;
  }
  if (resource === 'hosts') {
    return `${item.isDisabled ? healthPill('Отключён', 'pending') : healthPill('Активен', 'up')}<small class="mono">${esc(item.address || '—')}:${esc(item.port ?? '—')}</small>`;
  }
  return `${item.inbounds?.length || 0} inbound · ${item.nodes?.length || 0} нод`;
}

let remnaRequestSerial = 0;
const rwFilter = $('#rw-filter');
rwFilter.addEventListener('input', () => {
  if (!$('#rw-list').getAttribute('aria-busy') && rwRows.length) renderRemnaResource();
});

function renderRemnaResource() {
  const query = rwFilter.value.trim().toLocaleLowerCase();
  const matches = rwRows.map((item, index) => ({item, index})).filter(({item}) =>
    [rwTitle(item), item.address, item.uuid, item.countryCode]
      .some(value => String(value || '').toLocaleLowerCase().includes(query)));
  const empty = $('#rw-empty');
  empty.style.display = matches.length ? 'none' : 'flex';
  empty.textContent = rwRows.length && query ? 'По этому запросу ничего не найдено.' : 'Здесь пока нет объектов.';
  $('#rw-list').innerHTML = matches.map(({item, index}) => {
    const title = esc(rwTitle(item));
    return `<tr role="row"><td role="cell"><b>${title}</b></td>${dataCell('Параметры', rwSummary(item, rwResource))}${dataCell('UUID', `<code>${esc(item.uuid || '—')}</code>`)}
      <td class="data-actions" role="cell"><div class="row-actions">
        <button class="secondary rw-edit" data-index="${index}">Открыть</button>
        ${rwResource === 'nodes' ? `
          <button class="secondary rw-action" data-index="${index}" data-action="${item.isDisabled ? 'enable' : 'disable'}">${item.isDisabled ? 'Включить' : 'Отключить'}</button>
          <button class="icon-btn rw-action" data-index="${index}" data-action="restart" title="Перезапустить" aria-label="Перезапустить ${title}">${icon('refresh-cw')}</button>` : ''}
        <button class="delete rw-remove" data-index="${index}" title="Удалить" aria-label="Удалить ${title}">${icon('trash-2')}</button>
      </div></td></tr>`;
  }).join('');
}

async function loadRemnaResource() {
  const request = ++remnaRequestSerial;
  const resource = rwResource;
  const list = $('#rw-list'), empty = $('#rw-empty');
  const reload = $('#rw-reload');
  $('#rw-hint').textContent = rwHints[resource];
  $('#rw-hint').classList.toggle('hidden', !rwHints[resource]);
  list.innerHTML = '';
  list.setAttribute('aria-busy', 'true');
  reload.setAttribute('aria-busy', 'true');
  rwRows = [];
  empty.style.display = 'flex';
  empty.textContent = 'Загружаю данные Remnawave…';
  empty.setAttribute('aria-busy', 'true');
  try {
    const data = await requestJSON(`/api/remnawave/${resource}`);
    if (request !== remnaRequestSerial) return;
    rwRows = rwArray(data);
    renderRemnaResource();
    revealResults(list);
  } catch (error) {
    if (request === remnaRequestSerial) empty.textContent = `Не удалось получить данные: ${error.message}`;
  } finally {
    if (request === remnaRequestSerial) {
      list.removeAttribute('aria-busy');
      empty.removeAttribute('aria-busy');
      reload.removeAttribute('aria-busy');
    }
  }
}

$('#rw-list').addEventListener('click', event => {
  const button = event.target.closest('button[data-index]');
  if (!button) return;
  const index = Number(button.dataset.index);
  if (button.classList.contains('rw-edit')) editRemnaObject(index);
  if (button.classList.contains('rw-remove')) deleteRemnaObject(index);
  if (button.classList.contains('rw-action')) runNodeAction(index, button.dataset.action);
});

async function editRemnaObject(index) {
  const row = rwRows[index];
  if (!row) return;
  const resource = rwResource;
  try {
    const data = await requestJSON(`/api/remnawave/${resource}/${encodeURIComponent(row.uuid)}`);
    if (resource !== rwResource || !remnaPages.has(activePage)) return;
    let object = data.response || data.data || data;
    if (resource === 'config-profiles') object = {uuid: object.uuid, name: object.name, config: object.config};
    openRemnaEditor('edit', object);
  } catch (error) {
    toast(`Не удалось загрузить объект: ${error.message}`);
  }
}
function openRemnaEditor(mode,obj){const dlg=$('#rw-editor');$('#rw-editor-title').textContent=mode==='create'?`Новый: ${rwLabels[rwResource]}`:`Изменить: ${rwTitle(obj)}`;$('#rw-editor-hint').textContent=rwResource==='nodes'?'Для создания укажи configProfile.activeConfigProfileUuid и массив UUID активных inbound. Изменение использует PATCH /api/nodes.':rwResource==='hosts'?'Для изменения хоста оставь uuid в JSON. Создание требует inbound.configProfileUuid и inbound.configProfileInboundUuid.':rwResource==='config-profiles'?'Формат профиля: {"name":"имя","config":{...}}. Для изменения нужны uuid, name и config.':'Объект Remnawave';$('#rw-json').value=JSON.stringify(obj,null,2);$('#rw-delete').classList.toggle('hidden',mode==='create');dlg.dataset.mode=mode;dlg.showModal()}
function newRemnaObject(){if(rwResource==='hosts')return {inbound:{configProfileUuid:'',configProfileInboundUuid:''},remark:'',address:'',port:443,path:null,sni:null,host:null,tags:[]};if(rwResource==='nodes')return {name:'',address:'',port:2222,countryCode:'XX',configProfile:{activeConfigProfileUuid:'',activeInbounds:[]},isTrafficTrackingActive:true,consumptionMultiplier:1};return {name:'New-Profile',config:{}}}
async function saveRemnaObject(event){event.preventDefault();let body;try{body=JSON.parse($('#rw-json').value)}catch(e){toast(`JSON с ошибкой: ${e.message}`);return}const mode=$('#rw-editor').dataset.mode;const endpoint=rwResource==='config-profiles'&&mode==='edit'?`/api/remnawave/${rwResource}`:`/api/remnawave/${rwResource}`;const method=mode==='create'?'POST':'PATCH';if(mode==='edit'&&!body.uuid){toast('Для изменения в JSON обязательно поле uuid');return}try{const r=await fetch(endpoint,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const result=await r.json();if(!r.ok)throw Error(result.error||result.message||JSON.stringify(result)||`HTTP ${r.status}`);$('#rw-editor').close();toast('Remnawave сохранён');loadRemnaResource()}catch(e){toast(`Remnawave отклонил запрос: ${e.message}`)}}
async function deleteRemnaObject(index){const row=rwRows[index];if(!row||!confirm(`Удалить «${rwTitle(row)}» из Remnawave?`))return;try{const r=await fetch(`/api/remnawave/${rwResource}/${encodeURIComponent(row.uuid)}`,{method:'DELETE'});const result=await r.json();if(!r.ok)throw Error(result.error||result.message||JSON.stringify(result)||`HTTP ${r.status}`);$('#rw-editor').close();toast('Объект удалён');loadRemnaResource()}catch(e){toast(`Не удалось удалить: ${e.message}`)}}
async function runNodeAction(index,action){const node=rwRows[index];const labels={enable:'включить',disable:'отключить',restart:'перезапустить'};if(action==='restart'&&!confirm(`Перезапустить ноду «${rwTitle(node)}»?`))return;if(action==='disable'&&!confirm(`Отключить ноду «${rwTitle(node)}»?`))return;try{const r=await fetch(`/api/remnawave/nodes/${encodeURIComponent(node.uuid)}/actions/${action}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({})});const result=await r.json();if(!r.ok)throw Error(result.error||result.message||JSON.stringify(result));toast(`Запрос отправлен: ${labels[action]}`);loadRemnaResource()}catch(e){toast(`Не удалось выполнить действие: ${e.message}`)}}
$('#rw-reload').onclick=loadRemnaResource;$('#rw-create').onclick=()=>openRemnaEditor('create',newRemnaObject());$('#rw-editor-form').onsubmit=saveRemnaObject;$('#rw-editor-close').onclick=()=>$('#rw-editor').close();$('#rw-editor-cancel').onclick=()=>$('#rw-editor').close();$('#rw-delete').onclick=()=>{const obj=JSON.parse($('#rw-json').value);const index=rwRows.findIndex(x=>x.uuid===obj.uuid);if(index>=0)deleteRemnaObject(index)};

const pageMeta = {
  dashboard: ['Обзор', 'Доступность серверов, SSH и Remnawave.'],
  servers: ['Серверы', 'Управление инвентарём и учётными данными SSH.'],
  terminal: ['SSH-терминал', 'Интерактивная консоль для серверов из инвентаря.'],
  nodes: ['Ноды Remnawave', 'Подключение, нагрузка и управление нодами.'],
  hosts: ['Хосты Remnawave', 'Адреса, входящие подключения и параметры хостов.'],
  profiles: ['Профили Remnawave', 'Конфигурации Xray и связанные ноды.'],
  tspu: ['Проверка ТСПУ', 'Проверка IP в Cheburcheck и распределённые пробы.'],
  automation: ['Агент', 'Чаты и управление инфраструктурой.'],
  settings: ['Подключения', 'Инфраструктура, провайдеры ИИ и клиенты MCP.']
};
const remnaPages = new Set(['nodes', 'hosts', 'profiles']);
const remnaCreateLabels = {nodes: 'Создать ноду', hosts: 'Создать хост', profiles: 'Создать профиль'};
const themeQuery = matchMedia('(prefers-color-scheme: dark)');
const themeOptions = new Set(['light', 'dark', 'night', 'system']);
let activePage = null;
let automationTimer = null;

function readTheme() {
  try {
    const saved = localStorage.getItem('remna-theme');
    if (themeOptions.has(saved)) return saved;
  } catch {}
  return 'dark';
}

function applyTheme(mode) {
  const resolved = mode === 'system' ? (themeQuery.matches ? 'dark' : 'light') : mode;
  document.documentElement.dataset.theme = resolved;
  scheduleTerrain();
  const themeIcon = {light: 'sun', dark: 'moon', night: 'moon', system: 'monitor'}[mode];
  $('#theme-icon').setAttribute('href', `/vendor/icons/sprite.svg#${themeIcon}`);
  $('#theme-select').value = mode;
  syncSelect($('#theme-select'));
  if (terminalInstance) terminalInstance.options.theme = terminalTheme();
}

$('#theme-select').addEventListener('change', event => {
  const mode = event.target.value;
  applyTheme(mode);
  try { localStorage.setItem('remna-theme', mode); } catch {}
});
themeQuery.addEventListener('change', () => {
  if ($('#theme-select').value === 'system') applyTheme('system');
});
applyTheme(readTheme());

function setMobileNav(open) {
  document.body.classList.toggle('nav-open', open);
  $('#nav-toggle').setAttribute('aria-expanded', String(open));
}
$('#nav-toggle').addEventListener('click', () => setMobileNav(!document.body.classList.contains('nav-open')));
document.addEventListener('pointerdown', event => {
  if (document.body.classList.contains('nav-open') && !event.target.closest('#app-sidebar,#nav-toggle')) setMobileNav(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && document.body.classList.contains('nav-open')) {
    setMobileNav(false);
    $('#nav-toggle').focus();
  }
});

function openPage(page, {history = true, focus = true} = {}) {
  if (!Object.hasOwn(pageMeta, page)) page = 'dashboard';
  setMobileNav(false);
  if (activePage === page) return;
  activePage = page;
  setTerminalInventory(false, false);
  if (history && location.hash !== `#${page}`) window.history.pushState(null, '', `#${page}`);
  const pageId = remnaPages.has(page) ? 'page-remnawave' : `page-${page}`;
  document.querySelectorAll('.page-view').forEach(element => element.classList.toggle('hidden', element.id !== pageId));
  document.querySelectorAll('.nav-item[data-page]').forEach(button => {
    const selected = button.dataset.page === page;
    button.classList.toggle('active', selected);
    if (selected) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  document.querySelectorAll('.section-nav [data-go]').forEach(button => {
    if (button.dataset.go === page) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  const [title, subtitle] = pageMeta[page];
  $('#view-title').textContent = title;
  $('#view-subtitle').textContent = subtitle;
  const nav = $('.nav-item[aria-current="page"]');
  $('#view-group').textContent = nav.closest('.nav-group').querySelector('.nav-label').textContent;
  $('#view-crumb').textContent = nav.querySelector('span').textContent;
  const pageIcon = nav.querySelector('use').getAttribute('href');
  $('#view-crumb-icon').setAttribute('href', pageIcon);
  $('#view-mark-icon').setAttribute('href', pageIcon);
  $('#dashboard-refresh').classList.toggle('hidden', page !== 'dashboard');
  $('#add-open').classList.toggle('hidden', page !== 'servers');
  $('#rw-create').classList.toggle('hidden', !remnaPages.has(page));
  document.title = `${title} · Remna Control`;
  window.scrollTo(0, 0);
  const pageHeading = page === 'automation' ? '#chat-title' : page === 'terminal' ? '#terminal-title' : '#view-title';
  if (focus) $(pageHeading).focus({preventScroll: true});
  reveal($('.page-header'));
  reveal(document.getElementById(pageId), {offset: 0});

  clearInterval(automationTimer);
  if (remnaPages.has(page)) {
    $('#rw-create-label').textContent = remnaCreateLabels[page];
    rwFilter.value = '';
    rwResource = page === 'profiles' ? 'config-profiles' : page;
    loadRemnaResource();
  }
  if (page === 'servers') loadServers();
  if (page === 'dashboard') loadDashboard();
  if (page === 'terminal') {
    renderTerminalServers();
    loadServers();
    scheduleTerminalFit();
  }
  if (page === 'tspu') loadTspuPage();
  if (page === 'settings') loadPanelSettings();
  if (page === 'automation') {
    refreshChat();
    automationTimer = setInterval(() => {
      updateChatClocks();
      refreshChat();
    }, 1100);
  }
}

document.addEventListener('click', event => {
  const target = event.target.closest('[data-page], [data-go]');
  if (target) openPage(target.dataset.page || target.dataset.go);
});
window.addEventListener('hashchange', () => {
  if (location.hash !== '#main-content') openPage(location.hash.slice(1), {history: false});
});
$('.skip-link').addEventListener('click', event => {
  event.preventDefault();
  $('#main-content').focus();
});
$('#dashboard-refresh').addEventListener('click', loadDashboard);

function healthPill(text, state = '') {
  return `<span class="health-pill ${state}">${esc(text)}</span>`;
}

async function loadDashboard() {
  const refresh = $('#dashboard-refresh');
  if (refresh.disabled) return;
  refresh.disabled = true;
  refresh.setAttribute('aria-busy', 'true');
  $('#dashboard-empty').setAttribute('aria-busy', 'true');
  try {
    await Promise.all([loadDashboardServers(), loadDashboardRemna(), loadStatus()]);
  } finally {
    refresh.disabled = false;
    refresh.removeAttribute('aria-busy');
    $('#dashboard-empty').removeAttribute('aria-busy');
  }
}

async function loadDashboardServers() {
  const empty = $('#dashboard-empty');
  if (!$('#dashboard-server-list').children.length) {
    empty.style.display = 'flex';
    empty.textContent = 'Проверяю состояние SSH…';
  }
  if (!await loadServers()) {
    empty.style.display = $('#dashboard-server-list').children.length ? 'none' : 'flex';
    empty.textContent = 'Не удалось загрузить инвентарь.';
    return;
  }
  const servers = serverCache.slice();
  updateMetric('#dash-server-count', servers.length);
  const count = servers.filter(server => server.role === 'node').length;
  $('#dash-server-note').textContent = `С ролью «Нода»: ${count}`;
  const outcomes = await Promise.all(servers.map(async server => {
    try {
      return [server, await requestJSON(`/api/servers/${server.id}/ssh/check`)];
    } catch (error) {
      return [server, {ok: false, message: error.message}];
    }
  }));
  const reachable = outcomes.filter(([, status]) => status.ok).length;
  updateMetric('#dash-ssh-count', `${reachable} / ${servers.length}`);
  $('#dash-ssh-meter').style.setProperty('--coverage', servers.length ? reachable / servers.length : 0);
  $('#dashboard-server-list').innerHTML = outcomes.map(([server, status]) => {
    const sshState = status.ok ? healthPill('Доступен', 'up') : status.needs_trust
      ? healthPill('Подтвердить ключ', 'pending') : healthPill('Нет связи', 'down');
    return `<tr role="row">
      <td role="cell"><button class="table-link" data-terminal-id="${server.id}">${esc(server.name)}</button><small class="mono">${esc(server.address)}:${esc(server.ssh_port)}</small></td>
      ${dataCell('SSH', sshState + (!status.ok && status.message ? `<small>${esc(status.message)}</small>` : ''))}
      ${dataCell('Система', `${esc(status.hostname || '—')}<small>${esc(status.system || '—')}</small>`)}
      ${dataCell('Uptime', `<span class="mono">${esc(status.uptime || '—')}</span>`)}
      ${dataCell('CPU / Load', `${esc(status.cpu_count || '—')} CPU<small class="mono">${esc(status.load || '—')}</small>`)}
      ${dataCell('RAM / Диск', `RAM ${esc(status.memory_used || '—')}<small>Диск ${esc(status.disk_used || '—')}</small>`)}
    </tr>`;
  }).join('');
  revealResults($('#dashboard-server-list'));
  empty.style.display = servers.length ? 'none' : 'flex';
  if (!servers.length) empty.textContent = 'Добавь сервер на странице «Серверы».';
}
$('#dashboard-server-list').addEventListener('click', event => {
  const button = event.target.closest('[data-terminal-id]');
  if (button) openTerminal(button.dataset.terminalId);
});

async function loadDashboardRemna() {
  const request = name => requestJSON(`/api/remnawave/${name}`).then(rwArray).catch(() => null);
  const [runtime, nodes, hosts, profiles] = await Promise.all([
    requestJSON('/api/runtime').catch(() => null), request('nodes'), request('hosts'), request('config-profiles')
  ]);
  const online = nodes?.filter(node => node.isConnected && !node.isDisabled).length;
  updateMetric('#dash-node-count', nodes ? `${online} / ${nodes.length}` : '—');
  $('#dash-node-meter').style.setProperty('--coverage', nodes?.length ? online / nodes.length : 0);
  $('#dash-node-note').textContent = nodes ? 'Подключены / всего' : 'Данные недоступны';
  $('#dash-host-count').textContent = hosts?.length ?? '—';
  $('#dash-profile-count').textContent = profiles?.length ?? '—';
  const vpn = $('#vpn-state');
  vpn.textContent = runtime ? (runtime.vpn_active ? `VPN: ${runtime.vpn_interface}` : 'Системный маршрут') : 'Маршрут неизвестен';
  vpn.classList.toggle('vpn-up', Boolean(runtime?.vpn_active));
  $('#dashboard-nodes').innerHTML = nodes?.length ? nodes.map(node => {
    const state = node.isDisabled ? 'pending' : node.isConnected ? 'up' : 'down';
    const label = {pending: 'Отключена', up: 'Онлайн', down: 'Нет связи'}[state];
    return `<article class="node-card" data-state="${state}">
      <div class="node-card-head"><b>${esc(node.name)}</b>${healthPill(label, state)}</div>
      <small class="mono">${esc(node.address || '—')}:${esc(node.port ?? '—')} · ${esc(node.countryCode || '—')}</small>
      <div class="node-metrics"><span><strong>${esc(node.usersOnline ?? '—')}</strong> онлайн</span><span>Xray <strong>${esc(node.versions?.xray || node.xrayVersion || '—')}</strong></span></div>
    </article>`;
  }).join('') : `<div class="empty">${nodes ? 'Ноды пока не добавлены.' : 'Список нод недоступен.'}</div>`;
  revealResults($('#dashboard-nodes'));
}
function loadTspuPage(){const select=$('#tspu-server');if(!serverCache.length)loadServers().then(fillTspuServers);else fillTspuServers()}
function fillTspuServers(){const select=$('#tspu-server');const previous=select.value;select.innerHTML='<option value="">Выбрать сервер…</option>'+serverCache.map(s=>`<option value="${esc(s.address)}">${esc(s.name)} · ${esc(s.address)}</option>`).join('');if(previous)select.value=previous}
$('#tspu-server').onchange=()=>{if($('#tspu-server').value)$('#tspu-target').value=$('#tspu-server').value};
$('#tspu-form').onsubmit = async event => {
  event.preventDefault();
  const button = $('#tspu-submit');
  const empty = $('#tspu-empty');
  const rows = $('#tspu-results');
  const target = $('#tspu-target').value.trim();
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  button.textContent = 'Проверяю…';
  empty.style.display = 'flex';
  empty.setAttribute('aria-busy', 'true');
  empty.textContent = 'Cheburcheck выполняет проверку. Удалённые пробы могут занять до минуты…';
  rows.innerHTML = '';
  try {
    const result = await requestJSON('/api/tspu/check', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({target})
    });
    $('#tspu-ip').textContent = result.target;
    $('#tspu-geo').textContent = result.geo?.location || result.geo?.country || 'Геолокация не указана';
    $('#tspu-lists').textContent = result.blocked_by_lists ? 'Найден' : 'Не найден';
    $('#tspu-lists').className = 'tspu-value ' + (result.blocked_by_lists ? 'error-text' : 'healthy-text');
    const blocked = result.tspu_block_count || 0;
    const tokenNeeded = result.probe_status === 'token_required';
    const done = result.probe_status === 'done';
    const verdict = $('#tspu-verdict');
    verdict.textContent = tokenNeeded ? 'Нужен токен' : result.probe_status === 'error' ? 'Ошибка'
      : blocked ? 'Блокируют: ' + blocked : done ? 'Не выявлено' : 'Нет результатов';
    verdict.className = 'tspu-value ' + (blocked ? 'error-text' : done ? 'healthy-text' : 'pending-text');
    $('#tspu-probe-detail').textContent = tokenNeeded ? 'Токен задаётся в «Подключениях»'
      : (result.probe_count || 0) + ' ответов от точек проверки';
    const blocks = result.blocked_subnets || [];
    $('#tspu-list-detail').textContent = blocks.length ? 'Совпадения: ' + JSON.stringify(blocks).slice(0, 100)
      : result.rkn_domain ? 'Ресурс отмечен в реестре' : 'По спискам совпадений нет';
    const probes = result.probe_results || [];
    rows.innerHTML = probes.map(probe => `<tr role="row">
      <td role="cell"><b>${esc([probe.region, probe.provider, probe.asn].filter(Boolean).join(' · ') || 'Точка проверки')}</b></td>
      ${dataCell('Вердикты', esc((probe.verdicts || []).join(', ') || '—'))}
      ${dataCell('Хоп ТСПУ', esc(probe.dpi_hop?.router || probe.dpi_hop?.ip || probe.dpi_hop || '—'))}
      ${dataCell('Хоп цели', esc(probe.target_hop?.router || probe.target_hop?.ip || probe.target_hop || '—'))}
      ${dataCell('Кэш', probe.cached ? 'Да' : 'Нет')}
    </tr>`).join('');
    revealResults(rows);
    empty.style.display = probes.length ? 'none' : 'flex';
    if (!probes.length) empty.textContent = tokenNeeded
      ? 'Проверка по спискам завершена. Для удалённых проб сохрани токен Cheburcheck в разделе «Подключения».'
      : 'Точки проверки не вернули результаты.';
    $('#tspu-time').textContent = 'Проверено ' + new Date().toLocaleString();
  } catch (error) {
    empty.textContent = error.message;
    $('#tspu-ip').textContent = target || '—';
    $('#tspu-lists').textContent = 'Ошибка';
    $('#tspu-verdict').textContent = '—';
    toast(error.message);
  } finally {
    button.disabled = false;
    button.removeAttribute('aria-busy');
    empty.removeAttribute('aria-busy');
    button.textContent = 'Проверить IP';
  }
};
const cloudflareForm = $('#cloudflare-connection-form');
const cloudflareInput = $('#cloudflare-token');
const cloudflareCheck = $('#cloudflare-check');
const cloudflareRemove = $('#cloudflare-remove');
const cloudflareStatus = $('#cloudflare-status');
let cloudflareSaved = false;
let cloudflareBusy = false;

function syncCloudflareControls() {
  const hasInput = Boolean(cloudflareInput.value.trim());
  cloudflareCheck.querySelector('span').textContent = cloudflareBusy ? 'Проверяю…' :
    (hasInput || !cloudflareSaved ? 'Подключить' : 'Проверить');
  cloudflareCheck.disabled = cloudflareBusy || (!hasInput && !cloudflareSaved);
  cloudflareRemove.disabled = cloudflareBusy;
  cloudflareRemove.classList.toggle('hidden', !cloudflareSaved);
}

function showCloudflareSettings(saved) {
  cloudflareSaved = saved;
  cloudflareStatus.textContent = cloudflareInput.value.trim() ? 'Токен ещё не сохранён' :
    (saved ? 'Токен сохранён' : 'Cloudflare не подключён');
  syncCloudflareControls();
}

cloudflareInput.addEventListener('input', () => {
  if (!cloudflareBusy) showCloudflareSettings(cloudflareSaved);
});

cloudflareForm.addEventListener('submit', async event => {
  event.preventDefault();
  const token = cloudflareInput.value.trim();
  if (cloudflareBusy || (!token && !cloudflareSaved)) return;
  cloudflareBusy = true;
  cloudflareInput.readOnly = true;
  cloudflareStatus.textContent = 'Проверяю доступ к зонам…';
  syncCloudflareControls();
  try {
    const {zones} = token ? await requestJSON('/api/cloudflare/connect', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({token})
    }) : await requestJSON('/api/cloudflare/zones');
    if (token) {
      cloudflareSaved = true;
      cloudflareInput.value = '';
    }
    const names = zones.filter(zone => zone.name).map(zone => zone.name).join(', ');
    cloudflareStatus.textContent = zones.length ? `Подключено · зон: ${zones.length}${names ? ` · ${names}` : ''}` :
      'Нет доступных зон. Проверь разрешения и Zone Resources.';
    toast(token ? 'Cloudflare подключён' : (zones.length ? 'Доступ к зонам Cloudflare проверен' : 'Нет доступных зон'));
  } catch (error) {
    cloudflareStatus.textContent = error.message;
    toast(error.message);
  } finally {
    cloudflareBusy = false;
    cloudflareInput.readOnly = false;
    syncCloudflareControls();
  }
});

cloudflareRemove.addEventListener('click', async () => {
  if (cloudflareBusy) return;
  cloudflareBusy = true;
  syncCloudflareControls();
  try {
    await requestJSON('/api/settings', {
      method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({clear_cloudflare_api_token:true})
    });
    cloudflareInput.value = '';
    showCloudflareSettings(false);
    toast('Токен Cloudflare удалён');
  } catch (error) {
    toast(error.message);
  } finally {
    cloudflareBusy = false;
    syncCloudflareControls();
  }
});

function renderCdnConnection(form, data = {}) {
  const {configured, ...fields} = data;
  for (const [key, value] of Object.entries(fields)) {
    if (form.elements.namedItem(key)) form.elements.namedItem(key).value = value;
  }
  form.querySelector('.cdn-status').textContent = configured ? 'Подключено' : 'Не подключено';
  form.querySelector('.cdn-disconnect').classList.toggle('hidden', !configured);
  form.querySelector('[type="submit"]').textContent = configured ? 'Заменить подключение' : 'Подключить';
}

for (const form of document.querySelectorAll('[data-cdn-provider]')) {
  const requestConnection = async (action, data) => {
    const buttons = [...form.querySelectorAll('button')];
    const status = form.querySelector('.cdn-status');
    buttons.forEach(button => { button.disabled = true; });
    status.textContent = action === 'connect' ? 'Проверяю доступ к API…' : 'Отключаю…';
    try {
      const state = await requestJSON(`/api/cdn/${form.dataset.cdnProvider}/${action}`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
      });
      form.reset();
      renderCdnConnection(form, state);
    } catch (error) {
      status.textContent = error.message;
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  };
  form.addEventListener('submit', event => {
    event.preventDefault();
    requestConnection('connect', Object.fromEntries(new FormData(form)));
  });
  form.querySelector('.cdn-disconnect').addEventListener('click', () => requestConnection('disconnect', {}));
}

async function loadPanelSettings() {
  try {
    const settings = await requestJSON('/api/settings');
    const form = $('#settings-form');
    form.remnawave_url.value = settings.remnawave_url || '';
    form.vpn_interface.value = settings.vpn_interface || '';
    ['remnawave_token', 'egames_cookie', 'cheburcheck_token'].forEach(key => { form[key].value = ''; });
    $('#settings-remna-state').textContent = settings.remnawave_configured ? 'URL и токен сохранены' : 'Нужно подключить';
    $('#settings-chebur-state').textContent = settings.has_cheburcheck_token ? 'Токен сохранён' : 'Проверка по спискам';
    if (!cloudflareBusy) showCloudflareSettings(Boolean(settings.has_cloudflare_api_token));
    for (const cdnForm of document.querySelectorAll('[data-cdn-provider]')) {
      renderCdnConnection(cdnForm, settings.cdn_connections?.[cdnForm.dataset.cdnProvider]);
    }
    $('#settings-status').textContent = 'Настройки хранятся локально.';
  } catch (error) {
    $('#settings-status').textContent = error.message;
  }
  loadAiConnections();
  loadCodexStatus();
  loadMcpStatus();
}

$('#settings-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = {
    remnawave_url: form.remnawave_url.value, vpn_interface: form.vpn_interface.value,
    clear_remnawave_token: form.clear_remnawave_token.checked, clear_egames_cookie: form.clear_egames_cookie.checked,
    clear_cheburcheck_token: form.clear_cheburcheck_token.checked
  };
  for (const key of ['remnawave_token', 'egames_cookie', 'cheburcheck_token']) {
    if (form[key].value.trim()) values[key] = form[key].value.trim();
  }
  try {
    await requestJSON('/api/settings', {
      method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(values)
    });
    form.reset();
    toast('Настройки сохранены');
    await loadPanelSettings();
    loadStatus();
  } catch (error) {
    toast(error.message);
  }
});
const aiDialog = $('#ai-editor');
const aiForm = $('#ai-form');
const aiDefaults = {
  openai: ['OpenAI', 'https://api.openai.com/v1'],
  anthropic: ['Anthropic', 'https://api.anthropic.com/v1'],
  'openai-compatible': ['Custom API', '']
};
$('#ai-providers').addEventListener('change', () => {
  const [label, url] = aiDefaults[aiForm.provider.value];
  if (!aiForm.elements.id.value) {
    aiForm.label.value = label;
    aiForm.base_url.value = url;
  }
});
function editAiConnection(item) {
  aiForm.reset();
  aiForm.elements.id.value = item?.id || '';
  aiForm.provider.value = item?.provider || 'openai';
  aiForm.label.value = item?.label || aiDefaults[aiForm.provider.value][0];
  aiForm.base_url.value = item?.base_url || aiDefaults[aiForm.provider.value][1];
  $('#ai-editor-title').textContent = item ? 'Изменить подключение' : 'Новое подключение';
  aiDialog.showModal();
}
const providerBrand = {
  openai: ['brand-openai', 'openai-mark', 'OpenAI API'],
  anthropic: ['brand-claude', 'claude-mark', 'Anthropic API'],
  'openai-compatible': ['code-xml', 'mcp-mark', 'OpenAI-compatible']
};

async function loadAiConnections() {
  const empty = $('#ai-connections-empty');
  try {
    const items = (await requestJSON('/api/ai/connections')).filter(item => item.provider !== 'codex');
    const body = $('#ai-connections-list');
    body.innerHTML = items.map(item => {
      const [symbol, tone, name] = providerBrand[item.provider] || ['plug', '', 'API'];
      return `<tr role="row">
        <td role="cell"><div class="service-heading"><span class="service-mark ${tone}">${icon(symbol)}</span><div><b>${esc(item.label)}</b><small>${name}</small></div></div></td>
        ${dataCell('Base URL', `<code>${esc(item.base_url)}</code>`)}
        ${dataCell('Модели', `<span title="${esc(item.models_error || '')}">${item.models?.length || '—'}</span>`)}
        ${dataCell('Статус', item.connected ? healthPill('Ключ сохранён', 'up') : healthPill('Не настроено'))}
        <td class="data-actions" role="cell"><div class="row-actions">
          <button class="secondary ai-test" data-id="${item.id}">Проверить</button>
          <button class="secondary ai-edit" data-id="${item.id}">Изменить</button>
          <button class="delete ai-delete" data-id="${item.id}" aria-label="Удалить ${esc(item.label)}" title="Удалить">${icon('trash-2')}</button>
        </div></td>
      </tr>`;
    }).join('');
    empty.style.display = items.length ? 'none' : 'flex';
    empty.textContent = 'API-подключений пока нет.';
    body.querySelectorAll('.ai-edit').forEach(button => button.onclick = () => editAiConnection(items.find(item => item.id === Number(button.dataset.id))));
    body.querySelectorAll('.ai-delete').forEach(button => button.onclick = () => deleteAiConnection(Number(button.dataset.id)));
    body.querySelectorAll('.ai-test').forEach(button => button.onclick = () => testAiConnection(Number(button.dataset.id)));
  } catch (error) {
    empty.style.display = 'flex';
    empty.textContent = error.message;
  }
}
async function testAiConnection(id){try{const r=await fetch(`/api/ai/connections/${id}/test`,{method:'POST'}),data=await r.json();if(!r.ok)throw Error(data.message||data.error||`HTTP ${r.status}`);toast(`${data.message}${data.models?.length?`: ${data.models.slice(0,6).join(', ')}`:''}`)}catch(e){toast(`Проверка не прошла: ${e.message}`)}}
async function deleteAiConnection(id){if(!confirm('Удалить подключение?'))return;const r=await fetch(`/api/ai/connections/${id}`,{method:'DELETE'});if(!r.ok){toast('Не удалось удалить подключение');return}loadAiConnections()}
$('#ai-add').onclick=()=>editAiConnection();$('#ai-close').onclick=()=>aiDialog.close();$('#ai-cancel').onclick=()=>aiDialog.close();
aiForm.onsubmit = async event => {
  event.preventDefault();
  const id = aiForm.elements.id.value;
  const data = Object.fromEntries(new FormData(aiForm));
  delete data.id;
  const submit = aiForm.querySelector('button.primary');
  submit.disabled = true;
  submit.textContent = 'Загружаю модели…';
  try {
    await requestJSON(id ? `/api/ai/connections/${id}` : '/api/ai/connections', {
      method:id ? 'PUT' : 'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)
    });
    aiDialog.close();
    toast('Подключение и список моделей сохранены');
    loadAiConnections();
  } catch (error) { toast(error.message); }
  finally { submit.disabled = false; submit.textContent = 'Сохранить'; }
};

async function loadCodexStatus() {
  try {
    const [status, connections] = await Promise.all([requestJSON('/api/ai/codex/status'), requestJSON('/api/ai/connections')]);
    const busy = ['pending','processing'].includes(status.auth?.status);
    const current = connections.find(item => item.provider === 'codex');
    $('#codex-status').textContent = status.connected ? `Подключён${status.account ? ` · ${status.account}` : ''}`
      : status.auth?.status === 'error' ? status.auth.message : 'Не подключён';
    $('#codex-connect').textContent = busy ? 'Ожидаю подтверждение…' : status.connected ? 'Переподключить' : 'Подключить Codex';
    $('#codex-connect').disabled = busy;
    $('#codex-disconnect').classList.toggle('hidden', !status.connected);
    $('#codex-models-load').disabled = !status.connected;
    $('#codex-catalog-status').textContent = current?.models?.length ? `Сохранено моделей: ${current.models.length}` :
      current?.models_error || (status.connected ? 'Загружаю каталог моделей…' : 'Каталог моделей появится после входа');
  } catch (error) { $('#codex-status').textContent = error.message; }
}
$('#codex-models-load').onclick = async () => {
  const button = $('#codex-models-load');
  button.disabled = true;
  try {
    const {models} = await requestJSON('/api/ai/codex/models');
    toast(`Сохранено моделей Codex: ${models.length}`);
    loadCodexStatus();
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
};
let codexPoll=null;
$('#codex-connect').onclick=async()=>{const authWindow=window.open('about:blank','_blank');try{const r=await fetch('/api/ai/codex/auth/start',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}),data=await r.json();if(!r.ok)throw Error(data.error||'Не удалось начать вход');if(authWindow)authWindow.location=data.url;else window.location=data.url;loadCodexStatus();clearInterval(codexPoll);codexPoll=setInterval(async()=>{await loadCodexStatus();const s=await fetch('/api/ai/codex/status').then(x=>x.json());if(!['pending','processing'].includes(s.auth?.status)){clearInterval(codexPoll);$('#codex-connect').disabled=false;if(s.connected)loadAiConnections()}},2000)}catch(e){if(authWindow)authWindow.close();toast(e.message)}};
$('#codex-disconnect').onclick=async()=>{await fetch('/api/ai/codex',{method:'DELETE'});toast('Codex отключён');loadCodexStatus();loadAiConnections()};
async function loadMcpStatus(){try{const r=await fetch('/api/mcp/status'),s=await r.json();$('#mcp-endpoint').innerHTML=`${esc(s.endpoint)}<br>Транспорт: Streamable HTTP · Bearer token · ${s.configured?'токен создан':'токен ещё не создан'}`}catch(e){}}
$('#mcp-token-create').onclick=async()=>{if(!confirm('Создать новый MCP токен? Старый токен перестанет работать.'))return;try{const r=await fetch('/api/mcp/token/rotate',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}),s=await r.json();if(!r.ok)throw Error(s.error||'Не удалось создать токен');$('#mcp-token-value').value=s.token;$('#mcp-token-wrap').classList.remove('hidden');loadMcpStatus();toast('Скопируй токен сейчас — повторно он не показывается')}catch(e){toast(e.message)}};
$('#mcp-token-value').onclick=e=>e.target.select();
const providerSelect = $('#agent-provider');
const modelSelect = $('#agent-model');
const effortSelect = $('#agent-effort');
const workModeSelect = $('#agent-work-mode');
const chatPlanJump = $('#chat-plan-jump');
const workModes = {
  confirm: ['Подтверждения', 'Команды SSH и изменения требуют подтверждения.'],
  auto: ['Авто', 'Новые объекты Remnawave и свободные A-записи создаются по плану. SSH и правки существующих объектов требуют подтверждения.'],
  plan: ['План', 'Доступны чтение данных и составление плана.']
};
const chatForm = $('#agent-task-form');
const chatPrompt = $('#chat-prompt');
const chatTranscript = $('#chat-transcript');
const chatDeleteDialog = $('#chat-delete-dialog');
const chatStates = {
  queued:'В очереди', running:'В работе', waiting_approval:'Ждёт подтверждения',
  completed:'Готов', error:'Ошибка', stopping:'Останавливается', stopped:'Остановлен'
};
const chatPhases = {
  starting: 'Запускает агента', connecting_mcp: 'Подключает MCP', mcp_ready: 'MCP подключён',
  mcp_failed: 'Ошибка подключения MCP', waiting_model: 'Ожидает ответ модели',
  reasoning: 'Модель рассуждает', responding: 'Пишет ответ',
  switching: 'Переключает модель', retrying: 'Повторяет запрос',
  tool_started: 'Запущен инструмент', tool_finished: 'Инструмент завершён', tool_failed: 'Ошибка инструмента'
};
const effortNames = {none:'Без рассуждения', minimal:'Минимальный', low:'Низкий', medium:'Средний',
  high:'Высокий', xhigh:'Очень высокий', max:'Максимальный'};
let chatId = null;
let chat = null;
let chats = [];
let catalog = [];
let chatInitial = true;
let loadingChat = null;
let sendingChat = false;
let stoppingTask = null;
let changingModel = false;
let transcriptVersion = '';
let historyVersion = '';
const chatDrafts = new Map();
const chatActiveStates = ['queued', 'running', 'waiting_approval', 'stopping'];

function providerId(connection) {
  return connection.provider === 'codex' ? 'codex' : `connection:${connection.id}`;
}

function chatLast() { return chat?.turns?.at(-1); }
function chatActive() { return chatActiveStates.includes(chatLast()?.status); }

function replaceOptions(select, rows, current) {
  const key = JSON.stringify(rows);
  if (select.dataset.options !== key) {
    select.replaceChildren(...rows.map(([value, name]) => new Option(name, value)));
    select.dataset.options = key;
  }
  if (rows.some(([value]) => value === current) && select.value !== current) select.value = current;
  syncSelect(select);
}

function renderChatControls({preferChat = false, changeProvider = false, changeModel = false} = {}) {
  const last = chatLast();
  const active = chatActive();
  if ((active || preferChat) && last) workModeSelect.value = last.work_mode || 'confirm';
  workModeSelect.disabled = active || sendingChat;
  updateWorkModeHelp();
  const steps = last?.activity?.work_plan?.steps || [];
  chatPlanJump.classList.toggle('hidden', !active || !steps.length);
  const currentStep = steps.find(step => step.status === 'inProgress');
  chatPlanJump.querySelector('span').textContent = steps.length
    ? `План · ${steps.filter(step => step.status === 'completed').length} из ${steps.length}${currentStep ? ` · ${currentStep.step}` : ''}` : '';
  const connections = catalog.filter(item => item.connected);
  const desired = (active || preferChat) && last ? last.provider : providerSelect.value;
  const selectedProvider = connections.find(item => providerId(item) === desired) || connections.find(item => providerId(item) === 'codex') || connections[0];
  replaceOptions(providerSelect, connections.length ? connections.map(item => [providerId(item),item.label]) :
    [['','Нет подключений']], selectedProvider ? providerId(selectedProvider) : '');
  const models = selectedProvider?.models || [];
  const desiredModel = (active || preferChat) && last?.provider === providerIdSafe(selectedProvider) && !changeModel
    ? (last.requested_model || last.model) : changeProvider ? '' : modelSelect.value;
  const selectedModel = models.find(item => item.id === desiredModel) || models.find(item => item.id === selectedProvider?.model) ||
    models.find(item => item.is_default) || models[0];
  replaceOptions(modelSelect, models.length ? models.map(model => [model.id,model.name]) :
    [['','Каталог моделей пока пуст']],selectedModel?.id || '');
  const options = selectedModel?.efforts || [];
  const desiredEffort = changeProvider || changeModel ? '' : (active || preferChat) && last
    ? (last.requested_model ? last.requested_effort : last.effort) : effortSelect.value;
  replaceOptions(effortSelect,[['','Рассуждение: авто'], ...options.map(value => [value,effortNames[value] || value])],
    options.includes(desiredEffort) ? desiredEffort : '');
  providerSelect.disabled = active || sendingChat;
  const stopping = last?.status === 'stopping' || stoppingTask === last?.id;
  modelSelect.disabled = !models.length || sendingChat || changingModel || stopping;
  effortSelect.disabled = !options.length || sendingChat || changingModel || stopping;
  $('#chat-effort-picker').classList.toggle('hidden', !options.length);
  syncChatSend();
  const note = $('#chat-model-note');
  note.classList.toggle('hidden', !last?.requested_model || !active);
  note.textContent = 'Новые параметры применятся после текущего шага.';
  const state = $('#chat-state');
  const status = sendingChat && !active ? 'Отправляю запрос' : stopping ? chatStates.stopping : chatStates[last?.status];
  const showState = sendingChat || active || last?.status === 'error';
  const label = showState ? status : '';
  if (state.textContent !== label) state.textContent = label;
  state.className = `chat-state${showState ? '' : ' hidden'}${last?.status === 'waiting_approval' ? ' waiting' : last?.status === 'error' && !sendingChat ? ' error' : ' active'}`;
}

function updateWorkModeHelp() {
  syncSelect(workModeSelect);
  const [label, help] = workModes[workModeSelect.value] || workModes.confirm;
  $('#chat-mode-picker').title = `${label}. ${help}`;
  const note = $('#chat-mode-help');
  note.textContent = help;
  note.classList.toggle('hidden', workModeSelect.value === 'confirm');
}

workModeSelect.addEventListener('change', updateWorkModeHelp);
chatPlanJump.addEventListener('click', () => {
  const plan = chatTranscript.querySelector(`[data-chat-key="turn:${chatLast()?.id}"] .chat-work-plan`);
  plan?.scrollIntoView({block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
  plan?.focus({preventScroll: true});
});

function providerIdSafe(item) { return item ? providerId(item) : ''; }

function syncChatSend() {
  const button = $('#agent-submit');
  const last = chatLast();
  const active = chatActive();
  const showStop = active && last.provider !== 'mcp';
  const stop = $('#agent-stop');
  stop.classList.toggle('hidden', !showStop);
  stop.disabled = last?.status === 'stopping' || stoppingTask === last?.id;
  button.classList.toggle('hidden', showStop);
  button.disabled = active || sendingChat || !modelSelect.value || !chatPrompt.value.trim() ||
    (chatId !== null && chat?.id !== chatId);
  button.setAttribute('aria-busy', String(sendingChat));
  button.setAttribute('aria-label', sendingChat ? 'Отправляю сообщение' : 'Отправить сообщение');
}

$('#agent-stop').onclick = async () => {
  const task = chatLast();
  if (!task || !chatActive() || task.status === 'stopping' || stoppingTask !== null) return;
  stoppingTask = task.id;
  renderChatControls();
  renderChat();
  try {
    const result = await requestJSON(`/api/agent/tasks/${task.id}/stop`, {method: 'POST'});
    if (chatLast()?.id === task.id) {
      chatLast().status = result.status;
      renderChat();
    }
    await refreshChat({waitForCurrent:true});
  } catch (error) {
    toast(error.message);
  } finally {
    stoppingTask = null;
    renderChatControls();
    renderChat();
    if (chatLast()?.id === task.id && !chatActive()) chatPrompt.focus();
  }
};

function resizeChatPrompt() {
  chatPrompt.style.height = 'auto';
  chatPrompt.style.height = Math.min(180, Math.max(56, chatPrompt.scrollHeight + 1)) + 'px';
  syncChatSend();
}
chatPrompt.addEventListener('input', resizeChatPrompt);

function chatInline(text) {
  const pattern = /`([^`\n]+)`|\*\*([^*\n]+)\*\*|\[([^\]\n]+)\]\((https?:\/\/[^\s<>()]+)\)/g;
  let html = '', start = 0;
  for (const match of text.matchAll(pattern)) {
    html += esc(text.slice(start, match.index));
    if (match[1]) html += `<code>${esc(match[1])}</code>`;
    else if (match[2]) html += `<strong>${esc(match[2])}</strong>`;
    else html += `<a href="${esc(match[4])}" target="_blank" rel="noopener noreferrer">${esc(match[3])}</a>`;
    start = match.index + match[0].length;
  }
  return html + esc(text.slice(start));
}

function chatTableCells(line) {
  const text = line?.trim();
  if (!text?.includes('|')) return null;
  const cells = [];
  let cell = '', start = 0;
  for (const match of text.matchAll(/\\[\\|]|`[^`]*`|\|/g)) {
    cell += text.slice(start, match.index);
    if (match[0] === '|') {
      cells.push(cell.trim());
      cell = '';
    } else {
      cell += match[0].replace(/\\\|/g, '|');
    }
    start = match.index + match[0].length;
  }
  if (!cells.length) return null;
  cells.push((cell + text.slice(start)).trim());
  if (text.startsWith('|')) cells.shift();
  if (text.endsWith('|') && cells.at(-1) === '') cells.pop();
  return cells;
}

function readChatTable(lines, start) {
  const headings = chatTableCells(lines[start]);
  const rules = chatTableCells(lines[start + 1]);
  if (!headings?.length || headings.length !== rules?.length || !rules.every(cell => /^:?-+:?$/.test(cell))) return null;
  const alignment = rules.map(rule => rule.endsWith(':') ? rule.startsWith(':') ? 'center' : 'right' : 'left');
  const renderCells = (cells, tag) => headings.map((_, index) =>
    `<${tag}${tag === 'th' ? ' scope="col"' : ''} class="chat-align-${alignment[index]}">${chatInline(cells[index] || '')}</${tag}>`
  ).join('');
  const rows = [];
  let end = start + 2;
  while (end < lines.length && !/^\s*(?:```|~~~|#{1,6}\s|>|[-*+]\s|\d+[.)]\s)/.test(lines[end])) {
    const cells = chatTableCells(lines[end]);
    if (!cells?.length) break;
    rows.push(`<tr>${renderCells(cells, 'td')}</tr>`);
    end++;
  }
  return {end, html: `<div class="chat-table-wrap" tabindex="0" role="region" aria-label="Таблица в сообщении">
    <table class="chat-table"><thead><tr>${renderCells(headings, 'th')}</tr></thead><tbody>${rows.join('')}</tbody></table>
  </div>`};
}

function renderChatText(text) {
  const lines = String(text).replace(/\r\n?/g, '\n').split('\n');
  const blocks = [];
  let i = 0, paragraph = [];
  const flush = () => {
    if (paragraph.length) blocks.push(`<p>${chatInline(paragraph.join('\n'))}</p>`);
    paragraph = [];
  };
  while (i < lines.length) {
    const row = lines[i++];
    const fence = /^\s*```\s*([\w+.-]*)\s*$/.exec(row);
    const heading = /^#{1,6}\s+(.+)$/.exec(row);
    const quote = /^>\s?(.*)$/.exec(row);
    const list = /^(\s*)([-*+]|\d+\.)\s+(.+)$/.exec(row);
    const table = row.includes('|') && readChatTable(lines, i - 1);
    if (!row.trim()) flush();
    else if (fence) {
      flush();
      const contents = [];
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) contents.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push(`<div class="chat-code"><div class="chat-code-head"><span>${esc(fence[1] || 'Код')}</span><button type="button" class="chat-code-copy" aria-live="polite">Копировать</button></div><pre><code>${esc(contents.join('\n'))}</code></pre></div>`);
    } else if (heading) {
      flush();
      blocks.push(`<h3>${chatInline(heading[1])}</h3>`);
    } else if (quote) {
      flush();
      const contents = [quote[1]];
      while (i < lines.length && /^>/.test(lines[i])) contents.push(lines[i++].replace(/^>\s?/, ''));
      blocks.push(`<blockquote><p>${chatInline(contents.join('\n'))}</p></blockquote>`);
    } else if (list) {
      flush();
      const tag = /\d/.test(list[2]) ? 'ol' : 'ul';
      const contents = [list[3]];
      for (let next; i < lines.length && (next = /^(\s*)([-*+]|\d+\.)\s+(.+)$/.exec(lines[i])); i++) {
        if ((/\d/.test(next[2]) ? 'ol' : 'ul') !== tag) break;
        contents.push(next[3]);
      }
      blocks.push(`<${tag}>${contents.map(item => `<li>${chatInline(item)}</li>`).join('')}</${tag}>`);
    } else if (table) {
      flush();
      blocks.push(table.html);
      i = table.end;
    } else paragraph.push(row);
  }
  flush();
  return blocks.join('');
}

function chatCommand(command) {
  return `<div class="chat-code chat-command"><div class="chat-code-head"><span>SSH</span><button type="button" class="chat-code-copy" aria-live="polite">Копировать</button></div><pre><code>${esc(command)}</code></pre></div>`;
}

function approvalCard(item, execution) {
  const labels = {pending:'Нужно подтверждение',approved:'Подтверждено',auto_approved:'Авто',denied:'Отклонено',expired:'Время истекло',cancelled:'Отменено'};
  const state = item.status === 'pending' ? 'pending' : ['approved','auto_approved'].includes(item.status) ? 'up' : '';
  const domain = String(item.action || item.summary || '').toLowerCase();
  const [service, symbol, tone] = domain.includes('cloudflare') ? ['Cloudflare', 'brand-cloudflare', 'cloudflare'] :
    item.action === 'cdn_change' ? [item.payload?.provider === 'yandex' ? 'Yandex Cloud CDN' : 'VK Cloud CDN', 'cloud', ''] :
    domain.includes('ssh') ? ['SSH', 'terminal', 'ssh'] : domain.includes('remnawave') || domain.includes('provisioning') ?
    ['Remnawave', 'network', 'remna'] : ['Действие', 'shield-check', ''];
  const command = item.action === 'ssh_run' && item.payload?.command;
  const payload = JSON.stringify(item.payload, null, 2);
  const executionLabel = execution?.kind === 'tool_finished' ? 'Выполнено' : execution?.kind === 'tool_failed'
    ? (Number.isInteger(execution.exit_code) ? `Код выхода ${execution.exit_code}` : 'Ошибка выполнения')
    : execution ? 'Выполняется' : '';
  return `<article class="chat-approval" data-status="${esc(item.status)}">
    <div class="chat-action-head"><span class="chat-action-mark ${tone}">${icon(symbol)}</span>
      <div class="chat-action-title"><small>${service}</small><b>${esc(item.summary)}</b></div>
      ${healthPill(executionLabel || labels[item.status] || item.status, execution?.kind === 'tool_failed' ? 'down' : state)}
    </div>
    ${command ? chatCommand(command)
      : `<details data-approval="${item.id}"><summary>Параметры действия</summary><pre>${esc(payload)}</pre></details>`}
    ${item.status === 'pending' ? `<div class="chat-action-controls"><button type="button" class="secondary" data-deny="${item.id}">Отклонить</button>
    <button type="button" class="primary" data-approve="${item.id}">Подтвердить</button></div>` : ''}
  </article>`;
}

function renderWorkPlan(turn) {
  const plan = turn.activity?.work_plan;
  const proposal = turn.activity?.plan_proposal;
  if (!plan && !proposal) return '';
  const steps = plan?.steps || [];
  const complete = steps.filter(step => step.status === 'completed').length;
  const stopped = ['stopped', 'error'].includes(turn.status);
  const statuses = {
    pending: ['Ожидает', 'pending'],
    inProgress: [stopped ? 'Прервано' : 'В работе', stopped ? 'blocked' : 'working'],
    completed: ['Готово', 'done'],
    blocked: ['Заблокировано', 'blocked']
  };
  const heading = turn.work_mode === 'plan' ? 'План действий' : 'План работы';
  return `<div data-chat-key="work-plan"><section class="chat-work-plan" tabindex="-1" aria-label="${heading}">
    <div class="chat-work-plan-head"><h3>${icon('activity')} ${heading}</h3>
      ${steps.length ? `<span>${complete} из ${steps.length}${complete === steps.length ? ' · Завершён' : ''}</span>` : ''}
    </div>
    ${steps.length ? `<progress value="${complete}" max="${steps.length}" aria-label="Завершённые шаги"></progress>
      <ol>${steps.map(step => {
        const [label, state] = statuses[step.status] || statuses.pending;
        const marker = state === 'done' ? icon('check') : state === 'blocked' ? icon('x') : '';
        return `<li class="${state}"><span class="chat-plan-marker">${marker}</span><b>${esc(step.step)}</b><small>${label}</small></li>`;
      }).join('')}</ol>` : ''}
    ${plan?.explanation ? `<p>${esc(plan.explanation)}</p>` : ''}
    ${proposal ? `<div class="chat-text">${renderChatText(proposal)}</div>` : ''}
  </section></div>`;
}

function chatTimestamp(timestamp) {
  if (!timestamp) return 0;
  return Date.parse(String(timestamp).replace(' ', 'T') + (/Z$|[+-]\d\d:\d\d$/.test(timestamp) ? '' : 'Z'));
}

function chatDay(timestamp) {
  const instant = new Date(chatTimestamp(timestamp) || NaN);
  if (!Number.isFinite(instant.getTime())) return '';
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (instant.toDateString() === today.toDateString()) return 'Сегодня';
  if (instant.toDateString() === yesterday.toDateString()) return 'Вчера';
  return 'Ранее';
}

function renderChatHistory() {
  const query = $('#chat-search').value.trim().toLocaleLowerCase();
  const historyKey = JSON.stringify([chats,chatId,query]);
  if (historyKey === historyVersion) return;
  historyVersion = historyKey;
  const matches = chats.filter(entry => String(entry.title).toLocaleLowerCase().includes(query));
  let lastGroup = null;
  $('#chat-history').innerHTML = matches.map(entry => {
    const day = chatDay(entry.updated_at);
    const label = day && day !== lastGroup ? `<div class="chat-history-label">${day}</div>` : '';
    lastGroup = day;
    const busy = chatActiveStates.includes(entry.status);
    return `${label}<div class="chat-history-entry"><button type="button" class="chat-history-item" data-chat="${entry.id}" ${entry.id === chatId ? 'aria-current="true"' : ''}>
      ${icon('terminal')}<strong title="${esc(entry.title)}">${esc(entry.title)}</strong>
      ${busy ? `<span class="chat-dot${entry.status === 'waiting_approval' ? ' waiting' : ''}" aria-label="${esc(chatStates[entry.status])}" title="${esc(chatStates[entry.status])}"></span>` : ''}
    </button>${busy ? '' : `<button type="button" class="chat-history-delete" data-chat-delete="${entry.id}" aria-label="Удалить чат «${esc(entry.title)}»" title="Удалить чат">${icon('trash-2')}</button>`}</div>`;
  }).join('') || `<p class="chat-history-empty">${query ? 'Чаты не найдены.' : 'Чатов пока нет.'}</p>`;
}

function durationLabel(milliseconds) {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000));
  const minutes = Math.floor(seconds / 60);
  return minutes ? `${minutes} мин ${seconds % 60} с` : `${seconds} с`;
}

function updateChatClocks() {
  const now = Date.now();
  for (const clock of chatTranscript.querySelectorAll('[data-chat-clock]')) {
    clock.textContent = durationLabel(now - Number(clock.dataset.chatClock));
  }
  for (const quiet of chatTranscript.querySelectorAll('[data-chat-quiet]')) {
    const elapsed = now - Number(quiet.dataset.chatQuiet);
    quiet.hidden = elapsed < 20000;
    if (!quiet.hidden) quiet.textContent = `Последнее событие ${durationLabel(elapsed)} назад`;
  }
}

function renderChatFeed(turn, approvals) {
  const activity = turn.activity || {};
  const events = activity.events || [];
  const outcomes = new Map(events.filter(event => ['tool_finished', 'tool_failed'].includes(event.kind)).map(event => [event.id, event]));
  const execution = new Map(events.filter(event => event.kind === 'execute').map(event => [event.id, outcomes.get(event.tool_id) || event]));
  const planned = new Map(approvals.map(item => [item.id, item]));
  const sshCommands = new Map(events.filter(event => event.kind === 'ssh_status_command').map(event => [event.id, event.command]));
  const covers = new Set(events.filter(event => event.kind === 'approval' && planned.has(event.id)).map(event => event.tool_id));
  const toolStarts = new Set(events.filter(event => event.kind === 'tool_started').map(event => event.id));
  const message = (id, value) => `<div class="chat-text" data-chat-key="message:${esc(id)}">${renderChatText(value)}</div>`;
  const approval = item => `<div data-chat-key="approval:${item.id}">${approvalCard(item, execution.get(item.id))}</div>`;
  const feed = [renderWorkPlan(turn)];
  let hasMessage = false;
  for (const [index, event] of events.entries()) {
    if (event.kind === 'message' && event.text) {
      feed.push(message(event.id, event.text));
      hasMessage = true;
    } else if (event.kind === 'approval' && planned.has(event.id)) {
      feed.push(approval(planned.get(event.id)));
      planned.delete(event.id);
    } else if (event.kind === 'reasoning' && event.summary) {
      feed.push(`<div data-chat-key="reasoning:${event.at}:${index}"><details class="chat-reasoning" data-activity="${turn.id}:${event.at}:${index}">
        <summary>${icon('activity')} Резюме рассуждения ${icon('chevron-down')}</summary>
        <div class="chat-text">${renderChatText(event.summary)}</div>
      </details></div>`);
    } else if (!covers.has(event.id) && (event.kind === 'tool_started' || (outcomes.has(event.id) && !toolStarts.has(event.id) && outcomes.get(event.id) === event))) {
      const end = outcomes.get(event.id);
      const state = end ? (end.kind === 'tool_failed' ? 'failed' : 'done') : 'working';
      const detail = Number.isInteger(end?.exit_code) ? `Код выхода ${end.exit_code}`
        : state === 'done' ? 'Готово' : state === 'failed' ? 'Ошибка' : 'В работе';
      const elapsed = end ? durationLabel(end.at - event.at) : '';
      feed.push(`<div data-chat-key="tool:${esc(event.id)}"><div class="chat-tool-step ${state}">
        ${icon(state === 'done' ? 'check' : state === 'failed' ? 'x' : 'activity')}<span>${esc(event.label)}</span>
        <small>${detail}${elapsed ? ` · ${elapsed}` : ''}</small>
      </div>${sshCommands.has(event.id) ? chatCommand(sshCommands.get(event.id)) : ''}</div>`);
    }
  }
  for (const item of planned.values()) feed.push(approval(item));
  if (!hasMessage && turn.output) feed.push(message('legacy', turn.output));
  if (activity.summary && !events.some(event => event.summary)) {
    feed.push(`<div data-chat-key="summary"><details class="chat-reasoning" data-activity="${turn.id}:summary">
      <summary>${icon('activity')} Резюме рассуждения ${icon('chevron-down')}</summary>
      <div class="chat-text">${renderChatText(activity.summary)}</div>
    </details></div>`);
  }
  if (chatActiveStates.includes(turn.status)) feed.push(renderChatLive(turn, activity));
  if (turn.status === 'stopped') feed.push('<div class="chat-step-note" data-chat-key="stopped">Ответ остановлен</div>');
  if (turn.error) feed.push(`<p class="error-text" data-chat-key="error">${esc(turn.error)}</p>`);
  return feed.join('');
}

function renderChatLive(turn, activity) {
  const latest = activity.events?.at(-1);
  const tool = Object.values(activity.tools || {}).at(-1);
  const waiting = turn.status === 'waiting_approval';
  const stopping = turn.status === 'stopping' || stoppingTask === turn.id;
  const phase = latest?.kind === 'message' ? 'responding' : latest?.kind;
  const title = stopping
    ? (tool ? `Останавливается · ${tool} ещё выполняется` : chatStates.stopping)
    : waiting ? chatStates.waiting_approval : tool ? `Инструмент · ${tool}` : chatPhases[phase] || (turn.status === 'queued' ? 'Запрос в очереди' : 'Выполняет запрос');
  const start = chatTimestamp(turn.created_at) || activity.events?.[0]?.at;
  return `<div data-chat-key="live"><div class="chat-live ${waiting ? 'waiting' : ''}">
    ${icon(waiting ? 'shield-check' : 'activity')}<span class="chat-activity-label">${esc(title)}</span>
    ${start ? `<small class="chat-elapsed" data-chat-clock="${start}" aria-hidden="true"></small>` : ''}
    ${!waiting && activity.last_event_at ? `<small class="chat-quiet" data-chat-quiet="${Number(activity.last_event_at)}" hidden></small>` : ''}
  </div></div>`;
}

const chatNodeMarkup = new WeakMap();
function patchChatChildren(container, incoming) {
  const previous = new Map([...container.children].map(node => [node.dataset.chatKey, node]));
  let cursor = container.firstElementChild;
  for (const next of [...incoming.children]) {
    const key = next.dataset.chatKey;
    const node = previous.get(key) || next;
    if (node !== cursor) container.insertBefore(node, cursor);
    cursor = node.nextElementSibling;
    previous.delete(key);
    if (node === next) continue;
    if (next.hasAttribute('data-chat-group')) {
      patchChatChildren(node, next);
    } else {
      const html = next.innerHTML;
      if ((chatNodeMarkup.get(node) ?? node.innerHTML) !== html) {
        node.replaceChildren(...next.childNodes);
      }
      chatNodeMarkup.set(node, html);
    }
  }
  for (const node of previous.values()) node.remove();
}

function renderChatTurn(turn, approvals) {
  const feed = renderChatFeed(turn, approvals);
  return `<section class="chat-turn" data-chat-key="turn:${turn.id}" data-chat-group>
    <div class="chat-user" data-chat-key="user">${esc(turn.prompt)}</div>
    ${feed ? `<div class="chat-reply" data-chat-key="reply" data-chat-group>
      <span class="chat-avatar" data-chat-key="avatar">${icon('terminal')}</span>
      <div class="chat-reply-body" data-chat-key="body" data-chat-group>
        <div class="chat-reply-meta" data-chat-key="meta"><b>Агент</b><small>${esc(turn.model || '')}${turn.effort ? ` · ${esc(effortNames[turn.effort] || turn.effort)}` : ''}</small></div>
        <div class="chat-feed" data-chat-key="feed" data-chat-group>${feed}</div>
      </div>
    </div>` : ''}
  </section>`;
}

function renderEmptyChat() {
  if (chatId) return '<div class="empty" data-chat-key="loading">Открываю чат…</div>';
  return `<div class="chat-empty" data-chat-key="empty"><span class="chat-empty-mark">${icon('terminal')}</span><h2>Что нужно сделать?</h2>
    <div class="chat-starters">
      <button type="button" class="chat-starter" data-chat-starter="Проверь состояние моих нод в Remnawave.">${icon('activity')}<span>Проверить ноды</span>${icon('arrow-right')}</button>
      <button type="button" class="chat-starter" data-chat-starter="Разверни ноду на сервере ">${icon('server')}<span>Развернуть ноду</span>${icon('arrow-right')}</button>
    </div>
  </div>`;
}

function renderChat({scroll = false} = {}) {
  renderChatHistory();
  $('#chat-title').textContent = chat?.title || 'Новый чат';
  const version = JSON.stringify([chat, stoppingTask]);
  if (version === transcriptVersion && !scroll) return;
  transcriptVersion = version;
  const atBottom = chatTranscript.scrollHeight - chatTranscript.scrollTop - chatTranscript.clientHeight < 72;
  const detailKey = item => item.dataset.approval ? `approval:${item.dataset.approval}` : `activity:${item.dataset.activity}`;
  const expanded = new Set([...chatTranscript.querySelectorAll('details[open]')].map(detailKey));
  const focusedDetail = document.activeElement?.matches('summary') && chatTranscript.contains(document.activeElement)
    ? detailKey(document.activeElement.parentElement) : null;
  const approvals = chat?.approvals || [];
  const next = document.createElement('template');
  next.innerHTML = chat?.turns.length
    ? chat.turns.map(turn => renderChatTurn(turn, approvals.filter(item => item.task_id === turn.id))).join('')
    : renderEmptyChat();
  patchChatChildren(chatTranscript, next.content);
  chatTranscript.querySelectorAll('details').forEach(item => {
    const key = detailKey(item);
    item.open = expanded.has(key);
    if (key === focusedDetail) item.querySelector('summary').focus({preventScroll: true});
  });
  updateChatClocks();
  if (scroll || atBottom) chatTranscript.scrollTop = chatTranscript.scrollHeight;
}
async function refreshChat(options = {}) {
  if (loadingChat) {
    if (!options.preferChat && !options.scroll && !options.waitForCurrent) return;
    await loadingChat;
    return refreshChat(options);
  }
  loadingChat = loadChatData(options);
  try { await loadingChat; }
  finally { loadingChat = null; }
}

async function loadChatData({preferChat = false, scroll = false} = {}) {
  try {
    const requests = ['/api/agent/chats','/api/ai/connections'];
    const [latest, connections] = await Promise.all(requests.map(path => requestJSON(path)));
    chats = latest;
    catalog = connections;
    if (chatInitial) {
      chatInitial = false;
      const saved = Number(sessionStorage.getItem('remna-chat'));
      if (chats.some(entry => entry.id === saved)) chatId = saved;
      preferChat = !!chatId;
    }
    const requestedChat = chatId;
    if (requestedChat) {
      const result = await requestJSON(`/api/agent/chats/${requestedChat}`).catch(error => {
        if (error.status !== 404) throw error;
        return null;
      });
      if (requestedChat === chatId) {
        chat = result;
        if (!result) {
          chatId = null;
          chatDrafts.delete(requestedChat);
          sessionStorage.removeItem('remna-chat');
        }
      }
    } else chat = null;
    renderChat({scroll});
    renderChatControls({preferChat});
  } catch (error) {
    const status = $('#chat-state');
    status.textContent = error.message;
    status.className = 'chat-state error';
  }
}

function openChat(id) {
  chatDrafts.set(chatId, chatPrompt.value);
  chatInitial = false;
  chatId = id;
  chat = null;
  workModeSelect.value = 'confirm';
  chatPrompt.value = chatDrafts.get(id) || '';
  setChatHistoryOpen(false);
  resizeChatPrompt();
  if (id) sessionStorage.setItem('remna-chat', String(id));
  else sessionStorage.removeItem('remna-chat');
  renderChat({scroll:true});
  renderChatControls();
  refreshChat({preferChat:true, scroll:true});
}
function setChatHistoryOpen(open) {
  $('.chat-layout').classList.toggle('history-open', open);
  const toggle = $('#chat-history-toggle');
  toggle.setAttribute('aria-expanded', String(open));
  toggle.setAttribute('aria-label', open ? 'Закрыть историю чатов' : 'Открыть историю чатов');
}
$('#chat-history-toggle').onclick = () => {
  const open = !$('.chat-layout').classList.contains('history-open');
  setChatHistoryOpen(open);
  if (open) $('#chat-history-close').focus();
};
$('#chat-history-close').onclick = () => { setChatHistoryOpen(false); $('#chat-history-toggle').focus(); };
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !chatDeleteDialog.open && $('.chat-layout').classList.contains('history-open')) {
    setChatHistoryOpen(false);
    $('#chat-history-toggle').focus();
  }
});
$('#chat-new').onclick = () => { openChat(null); chatPrompt.focus(); };
$('#chat-search').addEventListener('input', renderChatHistory);
$('#chat-history').addEventListener('click', event => {
  const deleteButton = event.target.closest('[data-chat-delete]');
  if (deleteButton) {
    const target = chats.find(entry => entry.id === Number(deleteButton.dataset.chatDelete));
    if (!target || chatActiveStates.includes(target.status)) return;
    chatDeleteDialog.dataset.chatId = target.id;
    $('#chat-delete-description').textContent = `Чат «${target.title}» и его сообщения будут удалены.`;
    $('#chat-delete-error').classList.add('hidden');
    chatDeleteDialog.showModal();
    return;
  }
  const button = event.target.closest('[data-chat]');
  if (!button) return;
  if (Number(button.dataset.chat) !== chatId) openChat(Number(button.dataset.chat));
  setChatHistoryOpen(false);
});

const chatDeleteSubmit = $('#chat-delete-submit');
const chatDeleteCancel = $('#chat-delete-cancel');
chatDeleteCancel.onclick = () => chatDeleteDialog.close();
chatDeleteDialog.addEventListener('cancel', event => {
  if (chatDeleteSubmit.disabled) event.preventDefault();
});
$('#chat-delete-form').onsubmit = async event => {
  event.preventDefault();
  if (chatDeleteSubmit.disabled) return;
  const target = Number(chatDeleteDialog.dataset.chatId);
  const errorNote = $('#chat-delete-error');
  errorNote.classList.add('hidden');
  chatDeleteSubmit.disabled = chatDeleteCancel.disabled = true;
  try {
    await requestJSON(`/api/agent/chats/${target}`, {method: 'DELETE'}).catch(error => {
      if (error.status !== 404) throw error;
    });
    chatDeleteDialog.close();
    chats = chats.filter(entry => entry.id !== target);
    if (chatId === target) {
      openChat(null);
      chatPrompt.focus();
    } else {
      renderChatHistory();
      $('#chat-search').focus();
      refreshChat({waitForCurrent:true});
    }
    chatDrafts.delete(target);
    toast('Чат удалён');
  } catch (error) {
    errorNote.textContent = error.message;
    errorNote.classList.remove('hidden');
    refreshChat();
  } finally {
    chatDeleteSubmit.disabled = chatDeleteCancel.disabled = false;
  }
};

providerSelect.onchange = () => renderChatControls({changeProvider:true});
async function setChatModel() {
  const task = chatLast();
  if (!task || !chatActive() || changingModel) return;
  const change = {model:modelSelect.value, effort:effortSelect.value};
  changingModel = true;
  modelSelect.disabled = effortSelect.disabled = true;
  try {
    const result = await requestJSON(`/api/agent/tasks/${task.id}/model`, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(change)
    });
    if (chatLast()?.id === task.id) {
      chatLast().requested_model = result.pending ? result.model : '';
      chatLast().requested_effort = result.pending ? result.effort : '';
    }
    if (result.pending) toast('Смена модели или уровня поставлена в очередь');
  } catch (error) { toast(error.message); }
  finally {
    changingModel = false;
    renderChatControls();
    refreshChat();
  }
}
modelSelect.onchange = () => {
  renderChatControls({changeModel:true});
  setChatModel();
};
effortSelect.onchange = setChatModel;

chatForm.onsubmit = async event => {
  event.preventDefault();
  const prompt = chatPrompt.value.trim();
  if (!prompt || chatActive() || sendingChat) return;
  const payload = {prompt,provider:providerSelect.value,model:modelSelect.value,effort:effortSelect.value,work_mode:workModeSelect.value};
  const sourceChat = chatId;
  sendingChat = true;
  renderChatControls();
  try {
    const url = sourceChat ? `/api/agent/chats/${sourceChat}/messages` : '/api/agent/chats';
    const result = await requestJSON(url,{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
    });
    if (chatId === sourceChat) {
      chatId = result.chat_id;
      sessionStorage.setItem('remna-chat',String(chatId));
      if (chatPrompt.value.trim() === prompt) { chatPrompt.value = ''; resizeChatPrompt(); }
      await refreshChat({preferChat:true,scroll:true});
    }
  } catch (error) { toast(error.message); }
  finally { sendingChat = false; renderChatControls(); }
};
chatPrompt.addEventListener('keydown', event => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) chatForm.requestSubmit();
});
chatTranscript.addEventListener('click', async event => {
  const starter = event.target.closest('[data-chat-starter]');
  if (starter) {
    chatPrompt.value = starter.dataset.chatStarter;
    resizeChatPrompt();
    chatPrompt.focus();
    chatPrompt.setSelectionRange(chatPrompt.value.length, chatPrompt.value.length);
    return;
  }
  const copy = event.target.closest('.chat-code-copy');
  if (copy) {
    try {
      await navigator.clipboard.writeText(copy.closest('.chat-code').querySelector('code').textContent);
      copy.textContent = 'Скопировано';
      copy.classList.add('copied');
      clearTimeout(copyFeedbackTimers.get(copy));
      copyFeedbackTimers.set(copy, setTimeout(() => {
        copy.textContent = 'Копировать';
        copy.classList.remove('copied');
        copyFeedbackTimers.delete(copy);
      }, 1600));
    } catch { toast('Не удалось скопировать код'); }
    return;
  }
  const button = event.target.closest('[data-approve],[data-deny]');
  if (!button) return;
  const id = button.dataset.approve || button.dataset.deny;
  button.disabled = true;
  try {
    await requestJSON(`/api/automation/approvals/${id}`, {
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({approved:!!button.dataset.approve})
    });
    refreshChat();
  } catch (error) { toast(error.message); button.disabled = false; }
});

openPage(location.hash.slice(1), {history:false, focus:false});
