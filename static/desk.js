const q = (id) => document.getElementById(id);
const API = '/api';
const zoneColors = ['#bcec72', '#65e5b4', '#ffcc78', '#d8f0dc'];
const faceTools = new Set([
  'rings', 'rim-fit', 'coverage', 'radial', 'clock-track', 'rim-diameters', 'chord', 'sectors',
  'particles', 'scratches', 'surface-halo', 'rim-interruptions', 'support-reasons', 'cleaning', 'wipe-particles', 'pair-support', 'receipt',
]);
const model = {
  index: [], tools: {}, workspace: null, captures: [], list: [], capture: null, receipt: null,
  tool: 'coverage', tab: 'bench', selection: [], pickCenter: false, pixel: null, result: null,
  showingResult: false, reportURL: '', lastQuery: 0, defaultBounds: {}, busy: false,
};

function el(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text !== null && text !== undefined) node.textContent = text;
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) node.setAttribute(key, String(value));
  }
  return node;
}
const append = (node, ...children) => {
  node.append(...children);
  return node;
};
const pretty = (text) => String(text).replaceAll('_', ' ').replace(/^\w/, (c) => c.toUpperCase());
const asPercent = (value) => value === null || value === undefined ? '—' : (value * 100).toFixed(1) + '%';
const formatValue = (value) => {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'number') return Number.isInteger(value) ? value.toLocaleString() : String(+value.toFixed(6));
  if (Array.isArray(value)) return value.join(', ');
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
};
const path = (suffix = '') => API + '/workspaces/' + model.workspace.id + suffix;
const capturePath = (suffix = '') => API + '/captures/' + model.capture.id + suffix;
const resultPath = (suffix = '') => API + '/results/' + model.result.id + suffix;
const myTool = () => model.tools[model.tool];
const activeElementValue = (id) => q(id).value === '' ? null : Number(q(id).value);

function announce(message) {
  q('status').textContent = message;
}
function errorMessage(error, target = 'fatal') {
  q(target).textContent = error instanceof Error ? error.message : String(error);
  q(target).hidden = false;
}
async function request(url, {method = 'GET', data, file = false} = {}) {
  const payload = data === undefined ? undefined : data instanceof FormData ? data : JSON.stringify(data);
  const response = await fetch(url, {
    method, body: payload,
    headers: data === undefined || data instanceof FormData ? undefined : {'Content-Type': 'application/json'},
  });
  if (!response.ok) {
    const type = response.headers.get('Content-Type') || '';
    const message = type.includes('json') ? (await response.json()).error : '';
    throw Error(message || ('The local service returned ' + response.status + '.'));
  }
  if (!file) return response.json();
  const disposition = response.headers.get('Content-Disposition') || '';
  const match = disposition.match(/filename="?([^";]+)/);
  const handle = URL.createObjectURL(await response.blob());
  const link = el('a', null, {href: handle, download: match ? match[1] : 'ferruledesk-download'});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(handle), 2000);
}

const post = (url, data = {}, file = false) => request(url, {method: 'POST', data, file});
function watch(id, listener, event = 'click') {
  q(id).addEventListener(event, async (details) => {
    q('fatal').hidden = true;
    try { await listener(details); }
    catch (error) { errorMessage(error); }
  });
}
async function action(button, work) {
  if (model.busy) return;
  model.busy = true;
  if (button) button.disabled = true;
  try { return await work(); }
  finally {
    model.busy = false;
    if (button && button.isConnected) button.disabled = false;
  }
}
function label(text, child) {
  return append(el('label', text), child);
}
function input(text, name, value = '', options = {}) {
  return label(text, el('input', null, {name, value, ...options}));
}
function dropdown(text, name, items, selected) {
  const select = el('select', null, {name});
  for (const [value, str] of items) select.append(el('option', str, {value}));
  if (selected !== undefined) select.value = selected;
  return label(text, select);
}
function configButton(text, fn, css = '') {
  const node = el('button', text, {type: 'button', class: css});
  node.addEventListener('click', async () => {
    try { await fn(); }
    catch (error) { errorMessage(error, q('dialog').open ? 'dialog-error' : 'fatal'); }
  });
  return node;
}
const link = (text, href) => el('a', text, {href, class: 'text-button'});

let dialogSubmit;
function openDialog(title, contents, submitLabel, onSubmit) {
  q('dialog-title').textContent = title;
  q('dialog-content').replaceChildren(...contents);
  q('dialog-error').hidden = true;
  q('dialog-actions').replaceChildren();
  dialogSubmit = onSubmit;
  q('dialog-actions').append(configButton(submitLabel ? 'Cancel' : 'Done', () => q('dialog').close()));
  if (submitLabel) q('dialog-actions').append(el('button', submitLabel, {type: 'submit', class: 'primary'}));
  if (!q('dialog').open) q('dialog').showModal();
}
q('dialog-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!dialogSubmit) return;
  q('dialog-error').hidden = true;
  try { await action(event.submitter, () => dialogSubmit(new FormData(q('dialog-form')))); }
  catch (error) { errorMessage(error, 'dialog-error'); }
});

function selectTab(name) {
  model.tab = name;
  for (const section of ['bench', 'findings', 'receiving', 'handoff']) q(section).hidden = !model.workspace || section !== name;
  q('welcome').hidden = Boolean(model.workspace);
  for (const button of q('primary-nav').querySelectorAll('button')) {
    if (button.dataset.tab === name) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  if (name === 'findings') renderFindings();
  if (name === 'receiving') refreshReceipts().catch(errorMessage);
  if (name === 'handoff') refreshHandoffs().catch(errorMessage);
}
function updateWorkspaceSelect() {
  const options = model.index.map((row) => el('option', row.title, {value: row.id}));
  q('surveys').replaceChildren(el('option', 'Open survey', {value: ''}), ...options);
  q('surveys').value = model.workspace?.id || '';
}
async function loadIndex() {
  const data = await request(API + '/workspaces');
  model.index = data.workspaces;
  updateWorkspaceSelect();
}
function renderHeader() {
  const item = model.workspace;
  q('workspace-kind').textContent = model.captures.some((capture) => capture.measurement.synthetic)
    ? 'SYNTHETIC PRACTICE SURVEY' : 'FIBER END-FACE MICROSCOPY';
  q('workspace-title').textContent = item.title;
  q('workspace-subtitle').textContent = item.location || 'Microscope captures, supported measurements and receiving evidence.';
  q('demo').textContent = 'Practice survey';
  updateWorkspaceSelect();
}
async function switchWorkspace(id, keep = false) {
  const keepCapture = keep && model.capture?.id;
  const w = await request(API + '/workspaces/' + id);
  model.workspace = w.workspace;
  model.captures = w.captures;
  model.result = null;
  model.showingResult = false;
  model.receipt = null;
  model.list = (await request(path('/results'))).results;
  localStorage.setItem('ferrule.workspace', id);
  const remembered = localStorage.getItem('ferrule.capture.' + id);
  const chosen = model.captures.find((row) => row.id === (keepCapture || remembered)) || model.captures[0] || null;
  renderHeader();
  selectCapture(chosen);
  selectTab(keep ? model.tab : 'bench');
}
function roleName(role) {
  return {arrival: 'Arrival', 'after-cleaning': 'After cleaning', repeat: 'Repeat view', calibration: 'Calibration'}[role]
    || pretty(role);
}
function captureList() {
  const items = model.captures.map((item) => {
    const text = append(el('span'), el('strong', item.measurement.name),
      el('small', roleName(item.measurement.specimen_part) + ' · ' + asPercent(item.valid_fraction)));
    const row = configButton('', () => selectCapture(item), 'capture-card');
    row.setAttribute('aria-pressed', item.id === model.capture?.id ? 'true' : 'false');
    row.append(el('img', null, {
      src: API + '/captures/' + item.id + '/view.png', alt: '', loading: 'lazy',
    }), text);
    return row;
  });
  q('captures').replaceChildren(...(items.length ? items : [el('p', 'No microscope captures yet.', {class: 'empty-copy'})]));
}
function defaultGeometry(capture) {
  const scale = capture.measurement.mm_per_pixel * 1000;
  const max = Math.min(capture.width, capture.height) / 2 * scale;
  const radii = capture.measurement.synthetic && capture.width === 440
    ? [20, 62, 90, 120] : [.14, .53, .77, .94].map((part) => +(part * max).toFixed(4));
  let center = [(capture.width - 1) / 2, (capture.height - 1) / 2];
  if (capture.measurement.synthetic && capture.measurement.name.includes('After cleaning')) center = [222.5, 169.5];
  if (capture.measurement.synthetic && capture.measurement.name.includes('Independent repeat')) center = [217.5, 173.5];
  return [center, radii];
}
function selectCapture(item) {
  model.capture = item;
  model.selection = [];
  model.pickCenter = false;
  model.pixel = null;
  model.showingResult = false;
  model.result = null;
  q('report-panel').hidden = true;
  captureList();
  refillComparison();
  changeDrawing();
  for (const id of ['save-finding', 'preview-finding', 'source-files', 'saved-probes']) q(id).disabled = !item;
  q('pin-pixel').disabled = true;
  q('scope-empty').hidden = Boolean(item);
  q('image-stage').hidden = !item;
  q('geometry-hint').textContent = '';
  if (!item) {
    q('image-title').textContent = 'Original image';
    q('image-meta').textContent = '';
    q('scale-bar').textContent = '';
    return;
  }
  localStorage.setItem('ferrule.capture.' + model.workspace.id, item.id);
  const [center, radii] = defaultGeometry(item);
  q('center-x').value = center[0];
  q('center-y').value = center[1];
  radii.forEach((radius, index) => { q('radius-' + (index + 1)).value = radius; });
  q('image-mode').value = 'original';
  q('pixel-reading').textContent = 'Select the image to read a source pixel.';
  if (item.measurement.synthetic) q('geometry-hint').textContent = 'Practice dimensions';
  showOriginal();
}
function geometry() {
  return {
    center: [activeElementValue('center-x'), activeElementValue('center-y')],
    radii_um: [1, 2, 3, 4].map((i) => activeElementValue('radius-' + i)),
  };
}
function refillComparison() {
  const possible = model.captures.filter((cap) => cap.id !== model.capture?.id);
  q('second-capture').replaceChildren(...possible.map((row) => el('option', row.measurement.name, {value: row.id})));
  if (!possible.length) q('second-capture').append(el('option', 'Add a second capture', {value: ''}));
  shiftDefaults();
}
function shiftDefaults() {
  const comparison = model.captures.find((cap) => cap.id === q('second-capture').value);
  if (model.capture?.measurement.synthetic && comparison?.measurement.synthetic) {
    const firstCenter = defaultGeometry(model.capture)[0];
    const nextCenter = defaultGeometry(comparison)[0];
    q('shift-x').value = firstCenter[0] - nextCenter[0];
    q('shift-y').value = firstCenter[1] - nextCenter[1];
  } else {
    q('shift-x').value = 0;
    q('shift-y').value = 0;
  }
}
function showOriginal() {
  if (!model.capture) return;
  model.showingResult = false;
  q('image-title').textContent = model.capture.measurement.name;
  const {width, height, measurement, valid_fraction: validFraction} = model.capture;
  q('image-meta').textContent = [width + ' × ' + height + ' px', asPercent(validFraction) + ' observed',
    measurement.synthetic ? 'Synthetic' : roleName(measurement.specimen_part)].join(' · ');
  q('scale-bar').textContent = formatValue(1000 * measurement.mm_per_pixel) + ' µm/px';
  q('view-original').hidden = true;
  q('image-mode').disabled = false;
  q('capture-image').src = capturePath('/view.png?view=' + encodeURIComponent(q('image-mode').value));
  redraw();
}
function redraw() {
  const photo = q('capture-image'), overlay = q('view-overlay');
  if (!model.capture || photo.hidden || !photo.naturalWidth) return;
  const sourceWidth = photo.naturalWidth, sourceHeight = photo.naturalHeight;
  if (overlay.width !== sourceWidth) overlay.width = sourceWidth;
  if (overlay.height !== sourceHeight) overlay.height = sourceHeight;
  const paint = overlay.getContext('2d');
  paint.clearRect(0, 0, overlay.width, overlay.height);
  const dims = model.showingResult && model.result?.report.geometry;
  const {center, radii_um: radii} = dims ? {center: dims.center_px, radii_um: dims.radii_um} : geometry();
  const scale = dims?.pitch_um || model.capture.measurement.mm_per_pixel * 1000;
  if (q('show-rings').checked && center.every(Number.isFinite)) {
    paint.lineWidth = 1.0;
    paint.globalAlpha = model.showingResult ? .85 : .91;
    for (const [n, radius] of radii.entries()) {
      if (!Number.isFinite(radius) || radius <= 0) continue;
      paint.beginPath();
      paint.arc(center[0], center[1], radius / scale, 0, Math.PI * 2);
      paint.strokeStyle = zoneColors[n];
      paint.stroke();
    }
    paint.globalAlpha = 1;
    paint.strokeStyle = '#e5f4cf';
    paint.beginPath();
    paint.moveTo(center[0] - 6, center[1]); paint.lineTo(center[0] + 6, center[1]);
    paint.moveTo(center[0], center[1] - 6); paint.lineTo(center[0], center[1] + 6);
    paint.stroke();
  }
  const points = model.showingResult ? model.result?.report.annotation || [] : model.selection;
  if (Array.isArray(points) && points.length) {
    paint.strokeStyle = '#f7b550';
    paint.fillStyle = '#fae0a0';
    paint.lineWidth = 1.2;
    paint.beginPath();
    points.forEach(([x, y], index) => index ? paint.lineTo(x, y) : paint.moveTo(x, y));
    if (points.length > 2 && !model.showingResult && myTool()?.drawing === 'polygon') paint.closePath();
    paint.stroke();
    for (const [x, y] of points) {
      paint.beginPath(); paint.arc(x, y, 2.8, 0, 2 * Math.PI); paint.fill();
    }
  }
  if (model.pixel && !model.showingResult) {
    paint.fillStyle = '#fff0b4';
    paint.fillRect(model.pixel.x - 2, model.pixel.y - 2, 5, 5);
  }
  const bar = 20 / scale;
  if (bar >= 8 && bar <= 95) {
    paint.lineWidth = 2;
    paint.strokeStyle = '#f3f0d6';
    paint.beginPath(); paint.moveTo(12, overlay.height - 13); paint.lineTo(12 + bar, overlay.height - 13); paint.stroke();
    paint.fillStyle = '#f3f0d6';
    paint.font = '9px sans-serif';
    paint.fillText('20 µm', 12, overlay.height - 18);
  }
}
function updateToolList() {
  const groups = new Map();
  for (const [key, item] of Object.entries(model.tools)) {
    if (!groups.has(item.group)) groups.set(item.group, []);
    groups.get(item.group).push([key, item.title]);
  }
  const order = ['End face', 'Surface', 'Image quality', 'Before and after'];
  for (const group of order) {
    const choice = el('optgroup', null, {label: group});
    for (const [key, title] of (groups.get(group) || []).sort((a, b) => a[1].localeCompare(b[1]))) {
      choice.append(el('option', title, {value: key}));
    }
    q('operation').append(choice);
  }
  q('operation').value = model.tool;
  changeTool();
}
function changeTool() {
  model.tool = q('operation').value;
  const tool = myTool();
  if (!tool) return;
  model.selection = [];
  model.pickCenter = false;
  q('pair-options').hidden = tool.minimum < 2;
  q('face-options').hidden = !faceTools.has(model.tool);
  q('extra-options').value = '';
  q('operation-parameters').replaceChildren();
  for (const [name, value] of Object.entries(tool.defaults)) {
    if (['shift_x', 'shift_y'].includes(name)) continue;
    const field = el('input', null, {
      type: typeof value === 'number' ? 'number' : 'text', step: 'any', 'data-option': name, value,
    });
    q('operation-parameters').append(label(pretty(name), field));
  }
  changeDrawing();
  redraw();
}
function changeDrawing() {
  const mode = myTool()?.drawing || 'none';
  const titles = {polygon: 'Inspection polygon', line: 'Line endpoints', pair: 'Target landmarks', point: 'Measurement point'};
  q('drawing-options').hidden = mode === 'none';
  q('draw-title').textContent = titles[mode] || '';
  const choose = mode === 'polygon'
    ? 'Choose at least three corners, or leave empty for the whole image.'
    : 'Pick ' + (mode === 'point' ? 'one point.' : 'two points on the original image.');
  q('draw-hint').textContent = model.selection.length ? model.selection.length + ' selected. ' + choose : choose;
}
function chosenOptions() {
  const spec = myTool();
  const params = faceTools.has(model.tool) ? geometry() : {};
  if (spec.minimum === 2) {
    params.shift_x = activeElementValue('shift-x') ?? 0;
    params.shift_y = activeElementValue('shift-y') ?? 0;
  }
  if (model.selection.length) {
    params.points = model.selection.map((row) => [...row]);
    if (spec.drawing === 'pair') {
      params.markers = params.points;
      delete params.points;
    }
    if (model.tool === 'distance') {
      params.start = params.points[0];
      params.end = params.points[1];
    }
  }
  for (const item of q('operation-parameters').querySelectorAll('input')) {
    if (item.value !== '') params[item.dataset.option] = item.type === 'number' ? Number(item.value) : item.value;
  }
  const extra = q('extra-options').value.trim();
  if (extra) {
    let settings;
    try { settings = JSON.parse(extra); }
    catch { throw Error('Additional parameters must be a JSON object.'); }
    if (!settings || Array.isArray(settings) || typeof settings !== 'object') throw Error('Additional parameters must be a JSON object.');
    Object.assign(params, settings);
  }
  return params;
}
async function runFinding(save) {
  if (!model.capture) throw Error('Choose an original microscope capture.');
  const capIds = [model.capture.id];
  if (myTool().minimum === 2) {
    const second = q('second-capture').value;
    if (!second || second === model.capture.id) throw Error('Choose a different comparison capture.');
    capIds.push(second);
  }
  const param = chosenOptions();
  if (['line', 'pair'].includes(myTool().drawing) && !param.points && !param.markers && !param.intervals) {
    throw Error('Choose two points on the original image.');
  }
  const data = await post(path('/measure'), {operation: model.tool, captures: capIds, params: param, save});
  model.result = save ? await request(API + '/results/' + data.id) : data;
  if (save) {
    model.list = (await request(path('/results'))).results;
    focusFindingImage();
  }
  renderReport();
  announce(save ? 'Finding saved.' : 'Measurement ready to inspect.');
}
function focusFindingImage() {
  if (!model.result?.id) return;
  model.showingResult = true;
  q('image-title').textContent = model.result.report.title;
  q('image-meta').textContent = 'Saved measurement · ' + model.result.report.captures.map((item) => item.name).join(' / ');
  q('view-original').hidden = false;
  q('image-mode').disabled = true;
  q('capture-image').src = resultPath('/view.png');
}
async function openFinding(id) {
  const result = await request(API + '/results/' + id);
  const source = model.captures.find((item) => item.id === result.captures[0]);
  if (source) selectCapture(source);
  model.result = result;
  selectTab('bench');
  focusFindingImage();
  renderReport();
  announce('Opened ' + result.report.title);
}
function statsTable(data) {
  const originalKeys = [...new Set(data.flatMap((row) => Object.keys(row)))];
  const firstColumns = ['zone', 'status', 'component', 'clock_deg', 'angle_start_deg', 'index', 'label', 'channel', 'distance_um'];
  const keys = [...firstColumns.filter((key) => originalKeys.includes(key)),
    ...originalKeys.filter((key) => !firstColumns.includes(key))];
  const header = append(el('tr'), ...keys.map((key) => el('th', pretty(key), {scope: 'col'})));
  const body = data.map((row) => append(el('tr'), ...keys.map((key) => el('td', formatValue(row[key])))));
  const table = append(el('table'), append(el('thead'), header), append(el('tbody'), ...body));
  return append(el('div', null, {class: 'table-viewport'}), table);
}
function renderReport() {
  const finding = model.result;
  if (!finding?.report) return;
  const report = finding.report;
  q('report-panel').hidden = false;
  q('report-title').textContent = report.title;
  q('report-type').textContent = finding.id ? 'SAVED MEASUREMENT' : 'MEASUREMENT PREVIEW';
  q('report-legend').textContent = [report.decision?.reason, report.legend].filter(Boolean).join(' ');
  const cards = Object.entries(report.statistics || {}).map(([name, value]) =>
    append(el('dl', null, {class: 'stat'}), el('dt', pretty(name)), el('dd', formatValue(value)))
  );
  q('report-statistics').replaceChildren(...cards);
  const tables = [];
  for (const [name, items] of Object.entries(report)) {
    if (['captures', 'annotation', 'matrix'].includes(name)) continue;
    if (Array.isArray(items) && items.length && items.every((row) => row && typeof row === 'object' && !Array.isArray(row))) {
      tables.push(append(el('details', null, {class: 'table-block', open: tables.length === 0 ? '' : null}),
        el('summary', pretty(name) + ' (' + items.length + ')'), statsTable(items)));
    }
  }
  q('report-tables').replaceChildren(...tables);
  const buttons = [];
  if (finding.id) {
    buttons.push(link('CSV', resultPath('/table.csv')), link('Evidence image', resultPath('/plate.png')));
    buttons.push(configButton('Reproduce', async () => {
      const status = await post(resultPath('/reproduce'));
      const labelText = status.match ? 'All numerical observations reproduced.' : 'The current readback differs from the saved record.';
      openDialog('Reproduction check', [el('p', labelText), statsTable(status.compared_planes)], null);
    }));
    buttons.push(configButton(finding.review?.decision?.status ? 'Review · ' + finding.review.decision.status : 'Review finding', reviewDialog));
    if (finding.operation === 'calibrate-scale' && report.decision?.usable) {
      buttons.push(configButton('Apply pitch to capture', applyPitch));
    }
  }
  q('report-actions').replaceChildren(...buttons);
}
function reviewDialog() {
  const active = model.result.review;
  const remarks = [el('p', active.eligibility.reason)];
  if (active.decision) remarks.push(el('p', 'Current review · ' + active.decision.status + ' · ' + active.decision.reviewer));
  const available = active.eligibility.eligible ? [['verified', 'Verified']] : [];
  available.push(['retake', 'Needs repeat'], ['note', 'Add note']);
  openDialog('Review finding', [...remarks,
    input('Inspector initials', 'reviewer', '', {required: true, maxlength: 50}),
    dropdown('Review action', 'status', available),
    label('Note', el('textarea', null, {name: 'note', maxlength: 700, rows: 3})),
  ], 'Record review', async (form) => {
    await post(resultPath('/review'), {...Object.fromEntries(form), revision: active.decision?.revision || 0});
    model.result = await request(resultPath());
    model.list = (await request(path('/results'))).results;
    renderReport();
    q('dialog').close();
    announce('Review recorded.');
  });
}
function applyPitch() {
  const options = model.captures.map((item) => [item.id, item.measurement.name]);
  const result = model.result;
  openDialog('Save calibrated capture', [
    el('p', 'Apply ' + formatValue(result.report.statistics.suggested_pitch_um) + ' µm/px to a new record with the original files.'),
    dropdown('Capture to calibrate', 'capture', options, model.capture?.id),
    input('New capture name', 'name', model.capture.measurement.name + ' · Calibrated', {required:true, maxlength:104}),
  ], 'Save calibrated capture', async (form) => {
    const result = await post(API + '/captures/' + form.get('capture') + '/scale-copy',
      {name: form.get('name'), calibration_result: model.result.id});
    q('dialog').close();
    await switchWorkspace(model.workspace.id, true);
    selectCapture(model.captures.find((item) => item.id === result.id));
  });
}
function renderFindings() {
  const phrase = q('search-findings').value.trim().toLowerCase();
  const rows = model.list.filter((item) => [item.title, item.operation, ...(item.report.captures || []).map((c) => c.name)]
    .some((value) => String(value).toLowerCase().includes(phrase)));
  const findings = rows.map((item) => append(el('article', null, {class: 'record-row'}),
    append(el('div'), el('strong', item.title),
      el('p', item.report.captures.map((c) => c.name).join(' / ') + ' · ' + localTime(item.created_at))),
    append(el('div', null, {class: 'actions'}),
      configButton('Open finding', () => openFinding(item.id)), link('CSV', API + '/results/' + item.id + '/table.csv'))));
  q('findings-list').replaceChildren(...(findings.length ? findings : [el('p', 'No saved findings match this view.', {class: 'empty-copy'})]));
}
function localTime(value) {
  const date = new Date(value);
  return Number.isFinite(date.valueOf()) ? date.toLocaleString() : value;
}
async function refreshReceipts() {
  if (!model.workspace) return;
  const workspaceId = model.workspace.id;
  const data = await request(path('/receiving'));
  if (model.workspace.id !== workspaceId) return;
  model.receipt = data;
  const records = data.history.map((row) => {
    const status = el('span', row.disposition, {class: 'label'});
    const subject = append(el('div'), el('strong', row.subject), status, el('p',
      [row.batch_position, row.inspector, localTime(row.created_at)].filter(Boolean).join(' · ')));
    return append(el('article', null, {class: 'record-row'}), subject,
      append(el('div', null, {class: 'actions'}),
        configButton('Open receipt', () => viewReceipt(row)),
        link('Bundle', path('/receiving/' + row.id + '/export'))));
  });
  q('receipt-list').replaceChildren(...(records.length ? records : [el('p', 'No receiving dispositions have been recorded.', {class:'empty-copy'})]));
}
async function viewReceipt(row) {
  const data = await request(path('/receiving/' + row.id));
  const info = [el('p', row.disposition), el('p', row.note || 'No additional note.'), el('p', data.finding.decision.reason)];
  if (data.review_at_signing) info.push(el('p', 'Review at signing · ' + data.review_at_signing.status + ' · ' + data.review_at_signing.reviewer));
  if (data.review_changed) info.push(el('p', 'The source finding has a later review entry.'));
  info.push(link('Download receiving bundle', path('/receiving/' + row.id + '/export')));
  openDialog('Receiving · ' + row.subject, info, null);
}
async function receivingDialog() {
  if (!model.receipt) await refreshReceipts();
  const findings = model.list.filter((row) => row.operation === 'receipt');
  if (!findings.length) throw Error('Save a Receiving evidence check before recording a disposition.');
  openDialog('Record receiving disposition', [
    input('Optical component identifier', 'subject', '', {required:true, maxlength:84}),
    input('Tray or batch position', 'batch_position', '', {maxlength:64}),
    dropdown('Receiving evidence', 'result_id', findings.map((row) => [row.id,
      row.report.captures[0].name + ' · ' + localTime(row.created_at)])),
    dropdown('Disposition', 'disposition', [
      ['suitable for review', 'Suitable for review'], ['hold for reinspection', 'Hold for reinspection'],
      ['returned to supplier', 'Returned to supplier'],
    ]),
    input('Inspector', 'inspector', '', {required:true, maxlength:50}),
    label('Reason or note', el('textarea', null, {name: 'note', maxlength:700, rows:3})),
  ], 'Record disposition', async (form) => {
    await post(path('/receiving'), {...Object.fromEntries(form), revision: model.receipt.revision});
    q('dialog').close();
    await refreshReceipts();
    announce('Receiving disposition recorded.');
  });
}

async function drawOrProbe(event) {
  if (!model.capture) return;
  const img = q('capture-image');
  if (!img.naturalWidth) return;
  const bounds = img.getBoundingClientRect();
  const x = Math.max(0, Math.min(img.naturalWidth - 1, Math.floor((event.clientX - bounds.left) / bounds.width * img.naturalWidth)));
  const y = Math.max(0, Math.min(img.naturalHeight - 1, Math.floor((event.clientY - bounds.top) / bounds.height * img.naturalHeight)));
  if (model.showingResult && model.result?.id) {
    const active = model.result.id;
    const data = await request(resultPath('/read?x=' + x + '&y=' + y));
    if (model.result?.id !== active || !model.showingResult) return;
    const words = data.measured ? formatValue(data.value) + ' ' + data.unit : 'No saved reading';
    q('pixel-reading').textContent = 'X ' + x + ' · Y ' + y + ' · ' + words +
      (data.zone ? ' · ' + data.zone : '');
    q('pin-pixel').disabled = true;
    return;
  }
  if (model.pickCenter) {
    q('center-x').value = x;
    q('center-y').value = y;
    model.pickCenter = false;
    q('set-center').textContent = 'Pick center on image';
  } else if (myTool().drawing !== 'none') {
    const required = {line: 2, pair: 2, point: 1, polygon: 48}[myTool().drawing] ?? 0;
    if (model.selection.length === required && myTool().drawing !== 'polygon') model.selection = [];
    if (model.selection.length < required) model.selection.push([x, y]);
    changeDrawing();
  }
  model.pixel = {x, y};
  q('pin-pixel').disabled = true;
  redraw();
  const serial = ++model.lastQuery;
  const active = model.capture.id;
  const data = await request(capturePath('/read?x=' + x + '&y=' + y + '&radius=0'));
  if (serial !== model.lastQuery || model.capture?.id !== active) return;
  q('pixel-reading').textContent = 'X ' + x + ' · Y ' + y + (data.valid
    ? ' · RGB ' + data.centre_rgb.join(' / ') + ' · L* ' + formatValue(data.median_lab[0])
    : ' · No original support');
  q('pin-pixel').disabled = !data.valid;
}
async function showSourceFiles() {
  const data = await request(capturePath('/source'));
  const original = data.camera;
  const mask = data.supplied_support;
  const content = [el('p', 'Camera support · ' + formatValue(data.observed_pixels) + ' pixels observed · ' +
    formatValue(data.unavailable_pixels) + ' unavailable')];
  if (original) {
    content.push(el('p', original.format + ' · ' + formatValue(original.bytes) + ' bytes · ' + original.sha256),
      link('Download original camera file', capturePath('/original/camera')));
  }
  if (mask) content.push(link('Download supplied support file', capturePath('/original/mask')));
  content.push(link('Download normalized detector image', capturePath('/data/photo.png')),
    link('Download effective support', capturePath('/data/support.png')));
  openDialog('Original source files', content, null);
}
function pinDialog() {
  const reference = model.pixel;
  openDialog('Pin original reading', [
    el('p', 'Original point (' + reference.x + ', ' + reference.y + ')'),
    input('Spot name', 'title', '', {required:true, maxlength:80}),
    label('Notes', el('textarea', null, {name:'notes', maxlength:500, rows:3})),
  ], 'Save reading', async (form) => {
    await post(capturePath('/spots'), {...Object.fromEntries(form), ...reference, radius:0});
    q('dialog').close();
    announce('Original reading pinned.');
  });
}
async function showSavedSpots() {
  const saved = await request(capturePath('/spots'));
  const list = saved.spots.map((row) => ({
    title: row.title, x: row.x, y: row.y,
    rgb: row.observed.centre_rgb, notes: row.notes,
  }));
  openDialog('Saved original readings', list.length ? [
    statsTable(list), link('Spot sheet', capturePath('/spot-sheet.png')),
  ] : [el('p', 'There are no pinned readings for this image.')], null);
}
async function startDemo(button) {
  await action(button, async () => {
    const picked = await post(API + '/workspaces/demo');
    await loadIndex();
    await switchWorkspace(picked.id);
    announce('Synthetic practice survey open.');
  });
}
function createDialog() {
  openDialog('Create an inspection survey', [
    input('Survey name', 'title', '', {required:true, maxlength:100}),
    input('Bench or location', 'location', '', {maxlength:150}),
  ], 'Create survey', async (data) => {
    const created = await post(API + '/workspaces', Object.fromEntries(data));
    q('dialog').close();
    await loadIndex();
    await switchWorkspace(created.id);
  });
}
function uploadDialog() {
  openDialog('Upload microscope capture', [
    input('Capture name', 'name', '', {required:true, maxlength:104}),
    input('Original image', 'photo', '', {required:true, type:'file', accept:'.png,.jpg,.jpeg,.tif,.tiff,.webp'}),
    input('Independent support mask', 'support', '', {type:'file', accept:'.png,.tiff,.tif'}),
    input('Scale (µm per original pixel)', 'pitch_um', '0.8', {type:'number', step:'any', min:.01, max:100, required:true}),
    input('Microscope or objective', 'instrument', '', {maxlength:80}),
    dropdown('Component kind', 'specimen_kind', [['ferrule','Connector ferrule'], ['scale-target','Scale target'], ['optical-reference','Optical reference']]),
    dropdown('Capture role', 'specimen_part', [['arrival','Arrival'], ['after-cleaning','After cleaning'], ['repeat','Repeat'], ['calibration','Calibration']]),
    dropdown('Lighting', 'light_mode', [['reflected','Reflected'], ['transmitted','Transmitted'], ['raking','Raking'], ['unrecorded','Unrecorded']]),
    input('Captured at (ISO time, optional)', 'captured_at', '', {placeholder:'2026-12-01T10:00:00+00:00'}),
  ], 'Import capture', async (data) => {
    data.set('mm_per_pixel', String(Number(data.get('pitch_um')) / 1000));
    data.delete('pitch_um');
    data.set('orientation', 'upright');
    const added = await post(path('/captures'), data);
    q('dialog').close();
    await switchWorkspace(model.workspace.id, true);
    selectCapture(model.captures.find((row) => row.id === added.id));
    announce('Original microscope capture imported.');
  });
}
function exchangeDialog() {
  const packetFile = input('Evidence ZIP', 'bundle', '', {type:'file', accept:'.zip', required:true});
  const destination = dropdown('Transfer action', 'action', [['verify','Verify and inspect'], ['restore','Restore as a new survey']]);
  const controls = [packetFile, destination];
  if (model.workspace && model.list.length) {
    controls.push(configButton('Export selected survey findings', async () => {
      await post(path('/exchange'), {results: model.list.slice(0, 12).map((item) => item.id), include_captures: true}, true);
      announce('Evidence package downloaded.');
    }));
  }
  openDialog('Evidence transfer', controls, 'Read package', async (form) => {
    const mode = form.get('action');
    form.delete('action');
    const response = await post(API + '/exchange/' + mode, form);
    q('dialog').close();
    if (mode === 'restore') {
      await loadIndex();
      await switchWorkspace(response.survey.id);
      announce('Evidence restored as a separate survey.');
    } else {
      openDialog('Evidence verification', [
        el('p', response.verified ? 'Declared evidence verified.' : 'Evidence read back.'),
        el('pre', JSON.stringify(response, null, 2)),
      ], null);
    }
  });
}
function batchDialog() {
  openDialog('Import capture batch', [
    input('Capture bundle', 'bundle', '', {type:'file', accept:'.zip', required:true}),
    link('Download capture-card example', '/api/intake/example.json'),
  ], 'Preview capture bundle', async (form) => {
    const original = form.get('bundle');
    const preview = await post(path('/intake/preview'), form);
    openDialog('Review capture batch', [el('p', preview.count + ' image files ready to import.'), statsTable(preview.captures)],
      'Commit capture batch', async () => {
        const data = new FormData();
        data.set('bundle', original);
        data.set('checksum', preview.checksum);
        await post(path('/intake/commit'), data);
        q('dialog').close();
        await switchWorkspace(model.workspace.id, true);
        announce('Capture batch imported.');
      });
  });
}

async function fieldSheet() {
  if (!model.list.length) throw Error('Save at least one finding to include on the field sheet.');
  await post(path('/field-sheet.pdf'), {title:'Ferrule inspection', results:model.list.slice(0, 10).map((row) => row.id)}, true);
}

/* ---------- Cross-station reset orders ---------- */

const handoffPath = (suffix = '') => path('/handoff' + suffix);
const captureOptions = (selected) => model.captures.map((item) => {
  const option = el('option', item.measurement.name, {value: item.id});
  if (item.id === selected) option.selected = true;
  return option;
});

function registrationChoices() {
  return model.list.filter((item) => item.operation === 'registration' && item.captures.length === 2)
    .map((item) => [item.id, item.captures.map((c) => c.name).join(' / ')]);
}

function pointRowsField(points) {
  const fieldset = el('fieldset', null, {id: 'handoff-points', class: 'handoff-points'});
  const add = el('button', 'Add review point', {type: 'button', class: 'text-button'});
  const draw = (x = '', y = '', keyPoint = false) => {
    const row = el('div', null, {class: 'form-row handoff-point-row'});
    row.append(input('X (original px)', 'point-x', x, {type: 'number', step: 'any', required: true}),
      input('Y (original px)', 'point-y', y, {type: 'number', step: 'any', required: true}));
    const keyLabel = el('label', null);
    const checkbox = el('input', null, {type: 'checkbox', name: 'point-key'});
    checkbox.checked = keyPoint;
    keyLabel.append(checkbox, ' Key point (needs two independent routes)');
    const remove = el('button', 'Remove', {type: 'button', class: 'text-button'});
    remove.addEventListener('click', () => { row.remove(); });
    row.append(keyLabel, remove);
    fieldset.append(row);
  };
  (points || []).forEach((p) => draw(p.x, p.y, p.key));
  add.addEventListener('click', () => draw());
  fieldset.append(add);
  return fieldset;
}

function readPointRows(fieldset) {
  return [...fieldset.querySelectorAll('.handoff-point-row')].map((row) => ({
    x: Number(row.querySelector('[name=point-x]').value),
    y: Number(row.querySelector('[name=point-y]').value),
    key: row.querySelector('[name=point-key]').checked,
  })).filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y));
}

function rectangleField(defaultCorners) {
  const group = el('div', null, {class: 'form-row'});
  const x0 = el('input', null, {name: 'rect-x0', type: 'number', value: defaultCorners[0][0], required: true});
  const y0 = el('input', null, {name: 'rect-y0', type: 'number', value: defaultCorners[0][1], required: true});
  const x1 = el('input', null, {name: 'rect-x1', type: 'number', value: defaultCorners[1][0], required: true});
  const y1 = el('input', null, {name: 'rect-y1', type: 'number', value: defaultCorners[1][1], required: true});
  group.append(label('Rect min X', x0), label('min Y', y0), label('max X', x1), label('max Y', y1));
  return group;
}

function handoffDialog() {
  const choices = registrationChoices();
  if (!choices.length) {
    openDialog('New reset order', [el('p', 'Save at least one two-photo registration finding first.')], null);
    return;
  }
  const startSelect = el('select', null, {name: 'start_capture_id', required: true});
  const destinationSelect = el('select', null, {name: 'destination_capture_id', required: true});
  startSelect.append(...captureOptions(model.captures[0]?.id));
  const afterCapture = model.captures.find((c) => c.measurement.specimen_part?.includes?.('after'));
  destinationSelect.append(...captureOptions(afterCapture?.id));
  const regList = el('div', null, {id: 'handoff-registrations', class: 'handoff-regs'});
  const chosen = new Map();
  const renderRegs = () => {
    regList.replaceChildren();
    for (const [resultId, labelText] of choices) {
      const finding = model.list.find((item) => item.id === resultId);
      const row = el('div', null, {class: 'handoff-reg-row'});
      const toggle = el('input', null, {type: 'checkbox', name: 'reg', value: resultId});
      toggle.checked = chosen.has(resultId);
      const checkLabel = el('label', null);
      checkLabel.append(toggle, el('span', labelText));
      toggle.addEventListener('change', () => {
        if (toggle.checked) chosen.set(resultId, [[100, 80], [330, 270]]);
        else chosen.delete(resultId);
        renderRegs();
      });
      row.append(checkLabel);
      if (chosen.has(resultId)) {
        const rect = rectangleField(chosen.get(resultId));
        rect.addEventListener('change', () => {
          chosen.set(resultId, [
            [Number(rect.querySelector('[name=rect-x0]').value), Number(rect.querySelector('[name=rect-y0]').value)],
            [Number(rect.querySelector('[name=rect-x1]').value), Number(rect.querySelector('[name=rect-y1]').value)],
          ]);
        });
        row.append(rect);
      }
      regList.append(row);
    }
  };
  renderRegs();
  const pointsField = pointRowsField();
  openDialog('New cross-station reset order', [
    label('Start original', startSelect), label('Destination original', destinationSelect),
    el('p', 'Pick the registration reports for this order and give the calibration rectangle actually marked in each reference photo.', {class: 'report-note'}),
    regList, pointsField,
  ], 'Preview order', async () => {
    const payload = {
      start_capture_id: startSelect.value, destination_capture_id: destinationSelect.value,
      registrations: [...chosen.entries()].map(([result_id, rectangle]) => ({result_id, rectangle})),
      points: readPointRows(pointsField),
    };
    if (!payload.registrations.length) throw Error('Choose at least one registration report.');
    if (!payload.points.length) throw Error('Add at least one review point.');
    const preview = await post(handoffPath('/preview'), payload);
    openOrderPreview(preview, payload);
  });
}

function statusBadge(status) {
  const tone = status === 'handed_over' ? 'good' : status === 'held_conflict' ? 'warn' : 'hold';
  return el('span', status.replaceAll('_', ' '), {class: 'label label-' + tone});
}

function openOrderPreview(preview, payload) {
  const report = preview.report;
  const rows = report.point_results.map((entry) => append(el('tr'),
    el('td', 'p' + entry.point_index + (entry.key ? ' ★' : '')),
    el('td', entry.x + ', ' + entry.y),
    el('td', statusBadge(entry.status)),
    el('td', entry.finalized_routes.map((r) => r.edges.join('→') + ' → ' + r.target_xy.join(', ')).join(' | ') || '—'),
    el('td', entry.conflicts.map((c) => c.edges_a.join('→') + ' vs ' + c.edges_b.join('→') + ' (' + c.distance_px + ' px)').join('; ') || '—')));
  const table = append(el('div', null, {class: 'table-viewport'}),
    append(el('table'), append(el('thead'), append(el('tr'),
      el('th', 'Point', {scope: 'col'}), el('th', 'Start xy', {scope: 'col'}),
      el('th', 'Status', {scope: 'col'}), el('th', 'Finalized routes', {scope: 'col'}),
      el('th', 'Conflicts', {scope: 'col'}))), append(el('tbody'), ...rows)));
  const content = [
    el('p', 'Recommended adopted registrations: ' + report.recommendation.adopted_edges.join(', ') +
      ' · handed over ' + report.recommendation.handed + ' points · key points completed ' +
      report.recommendation.key_completed, {class: 'report-note'}),
    table,
  ];
  if (report.missing_evidence.length) {
    const details = el('details', null, {class: 'table-block'});
    details.append(el('summary', 'Missing evidence (' + report.missing_evidence.length + ')'));
    const list = el('ul');
    report.missing_evidence.forEach((item) => list.append(el('li',
      'p' + item.point_index + ' (' + item.x + ', ' + item.y + '): ' + item.reason)));
    details.append(list);
    content.push(details);
  }
  openDialog('Reset order preview', content, 'Save order', async () => {
    await post(handoffPath('/orders'), payload);
    q('dialog').close();
    await refreshHandoffs();
    announce('Reset order saved with registrations ' + report.recommendation.adopted_edges.join(', ') + '.');
  });
}

async function refreshHandoffs() {
  if (!model.workspace) return;
  const data = await request(handoffPath('/orders'));
  const rows = data.orders.map((order) => append(el('article', null, {class: 'record-row'}),
    append(el('div'), el('strong', order.start + ' → ' + order.destination),
      el('p', 'Adopted ' + order.adopted_edges.join(', ') + ' · handed ' + order.handed +
        ' · key double-evidence ' + order.key_completed + ' · ' + localTime(order.created_at))),
    append(el('div', null, {class: 'actions'}),
      configButton('Open order', () => viewOrder(order.id)))));
  q('handoff-list').replaceChildren(...(rows.length ? rows :
    [el('p', 'No cross-station reset orders yet.', {class: 'empty-copy'})]));
}

function routeCheckTable(checks) {
  const body = checks.map((check) => append(el('tr'),
    el('td', check.route), el('td', check.edges.join('→')),
    el('td', String(check.gate_passed) + ' (' + check.drift_px + ' px)'),
    el('td', check.complete ? 'complete' : ('stopped: ' + JSON.stringify(check.stopped_at || ''))),
    el('td', check.reported ? check.reported.nearest_original_px.join(', ') + ' · L ' +
      check.reported.median_linear_luminance : '—')));
  return append(el('div', null, {class: 'table-viewport'}),
    append(el('table'), append(el('thead'), append(el('tr'),
      el('th', 'Route', {scope: 'col'}), el('th', 'Edges', {scope: 'col'}),
      el('th', '0.25 px gate', {scope: 'col'}), el('th', 'Reverse replay', {scope: 'col'}),
      el('th', 'Reported original', {scope: 'col'}))), append(el('tbody'), ...body)));
}

function resetDialog(order, entry) {
  const target = entry.finalized_routes[0]?.target_xy;
  openDialog('Reset point p' + entry.point_index + (entry.key ? ' ★' : ''), [
    el('p', 'Finalized target on ' + order.report.destination_capture.name + ': ' +
      entry.finalized_routes.map((r) => r.target_xy.join(', ')).join(' | '), {class: 'report-note'}),
    input('Actual reset X (sub-pixel)', 'actual_x', target ? target[0] : '', {type: 'number', step: 'any', required: true}),
    input('Actual reset Y (sub-pixel)', 'actual_y', target ? target[1] : '', {type: 'number', step: 'any', required: true}),
    input('Inspector', 'inspector', '', {maxlength: 50, required: true}),
    label('Note', el('textarea', null, {name: 'note', maxlength: 500, rows: 2})),
  ], 'Verify reset', async (form) => {
    const result = await post(handoffPath('/orders/' + order.id + '/reset'), {
      point_index: entry.point_index, actual_x: Number(form.get('actual_x')),
      actual_y: Number(form.get('actual_y')), inspector: form.get('inspector'), note: form.get('note'),
    });
    openDialog('Reset verification', [
      el('p', (result.complete ? 'Whole route holds' : 'Reset not complete') + ' · ' + result.completion_reason),
      routeCheckTable(result.route_checks),
    ], null);
    await refreshHandoffs();
  });
}

async function viewOrder(orderId) {
  const order = await request(handoffPath('/orders/' + orderId));
  const binding = order.binding_check.holds
    ? el('p', 'All ' + order.binding_check.registrations.length + ' adopted registrations still reproduce their original captures and transforms.', {class: 'report-note'})
    : el('p', 'Binding check failed; the order cannot be replayed until the registrations are restored.', {class: 'error'});
  const pointBody = order.report.point_results.map((entry) => {
    const cells = append(el('tr'),
      el('td', 'p' + entry.point_index + (entry.key ? ' ★' : '')),
      el('td', entry.x + ', ' + entry.y), el('td', statusBadge(entry.status)),
      el('td', entry.finalized_routes.map((r) => r.edges.join('→') + ' → ' + r.target_xy.join(', ')).join(' | ') || '—'),
      el('td', entry.conflicts.map((c) => c.edges_a.join('→') + ' vs ' + c.edges_b.join('→')).join('; ') || '—'));
    if (entry.status === 'handed_over') {
      cells.append(append(el('td'), configButton('Reset verify', () => resetDialog(order, entry))));
    } else cells.append(el('td', '—'));
    return cells;
  });
  const table = append(el('div', null, {class: 'table-viewport'}),
    append(el('table'), append(el('thead'), append(el('tr'),
      ...['Point', 'Start xy', 'Status', 'Finalized routes', 'Conflicts', 'Next station'].map((h) => el('th', h, {scope: 'col'})))),
      append(el('tbody'), ...pointBody)));
  const records = order.reset_records.length ? [el('h3', 'Reset records (' + order.reset_records.length + ')'),
    routeCheckTable(order.reset_records.flatMap((r) => r.report.route_checks))] : [];
  openDialog(order.report.start_capture.name + ' → ' + order.report.destination_capture.name,
    [binding, table, ...records], null);
}

q('primary-nav').addEventListener('click', (event) => {
  const target = event.target.closest('button[data-tab]');
  if (target) selectTab(target.dataset.tab);
});
q('capture-image').addEventListener('load', redraw);
q('capture-image').addEventListener('error', () => {
  if (model.capture) errorMessage('The local image could not be opened.');
});
watch('new-survey', createDialog);
watch('demo', (event) => startDemo(event.currentTarget));
watch('welcome-demo', (event) => startDemo(event.currentTarget));
watch('surveys', (event) => event.target.value && switchWorkspace(event.target.value), 'change');
watch('operation', changeTool, 'change');
watch('second-capture', shiftDefaults, 'change');
watch('capture-image', drawOrProbe);
watch('clear-selection', () => {model.selection = []; changeDrawing(); redraw();});
watch('set-center', () => {
  if (model.showingResult) showOriginal();
  model.pickCenter = !model.pickCenter;
  q('set-center').textContent = model.pickCenter ? 'Cancel center selection' : 'Pick center on image';
  announce(model.pickCenter ? 'Choose the end-face center on the original image.' : 'Center selection canceled.');
});
watch('view-original', showOriginal);
watch('image-mode', showOriginal, 'change');
watch('show-rings', redraw, 'change');
for (const id of ['center-x','center-y','radius-1','radius-2','radius-3','radius-4']) watch(id, redraw, 'input');
watch('preview-finding', (evt) => action(evt.currentTarget, () => runFinding(false)));
watch('measure-form', (evt) => {
  evt.preventDefault();
  return action(evt.submitter, () => runFinding(true));
}, 'submit');
watch('open-upload', uploadDialog);
watch('open-exchange', exchangeDialog);
watch('batch-intake', batchDialog);
watch('source-files', showSourceFiles);
watch('pin-pixel', pinDialog);
watch('saved-probes', showSavedSpots);
watch('open-receive', receivingDialog);
watch('open-handoff', handoffDialog);
watch('download-report', fieldSheet);
watch('search-findings', renderFindings, 'input');
watch('close-dialog', () => q('dialog').close());

async function initialize() {
  const data = await request(API + '/tools');
  model.tools = data.tools;
  updateToolList();
  await loadIndex();
  const active = localStorage.getItem('ferrule.workspace');
  if (model.index.some((record) => record.id === active)) await switchWorkspace(active);
  else selectTab('bench');
}
initialize().catch(errorMessage);
