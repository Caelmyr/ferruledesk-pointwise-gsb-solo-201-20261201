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
  card: null, finalize: null, cardSeq: 0,
};

function el(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text !== null && text !== undefined) node.textContent = text;
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) {
      if (key === 'textContent') node.textContent = value;
      else node.setAttribute(key, String(value));
    }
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
  for (const section of ['bench', 'findings', 'receiving']) q(section).hidden = !model.workspace || section !== name;
  q('welcome').hidden = Boolean(model.workspace);
  for (const button of q('primary-nav').querySelectorAll('button')) {
    if (button.dataset.tab === name) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  if (name === 'findings') renderFindings();
  if (name === 'receiving') refreshReceipts().catch(errorMessage);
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
  model.card = null;
  model.finalize = null;
  q('finalize-panel').hidden = true;
  model.list = (await request(path('/results'))).results;
  localStorage.setItem('ferrule.workspace', id);
  const remembered = localStorage.getItem('ferrule.capture.' + id);
  const chosen = model.captures.find((row) => row.id === (keepCapture || remembered)) || model.captures[0] || null;
  renderHeader();
  selectCapture(chosen);
  if (model.tool === 'axial-card') initAxialCard();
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
  model.finalize = null;
  q('finalize-panel').hidden = true;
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
  const cardCanvasContext = model.tool === 'axial-card' || model.finalize ||
    (model.showingResult && model.result?.report?.card_kind === 'axial-card');
  if (q('show-rings').checked && center.every(Number.isFinite) && !cardCanvasContext) {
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
  paintAxialOverlays(paint);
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
  q('axial-card-panel').hidden = model.tool !== 'axial-card';
  q('save-finding').textContent = model.tool === 'axial-card'
    ? 'Save axial card · 保存轴向复量卡' : 'Measure and save';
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
  if (model.tool === 'axial-card') initAxialCard();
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
  if (model.tool === 'axial-card') return runAxialCard(save);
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
  if (report.card_kind === 'axial-card') renderAxialCardSummary(finding);
  const buttons = [];
  if (finding.id) {
    buttons.push(link('CSV', resultPath('/table.csv')), link('Evidence image', resultPath('/plate.png')));
    buttons.push(configButton('Reproduce', async () => {
      const status = await post(resultPath('/reproduce'));
      const labelText = status.match ? 'All numerical observations reproduced.' : 'The current readback differs from the saved record.';
      openDialog('Reproduction check', [el('p', labelText), statsTable(status.compared_planes)], null);
    }));
    buttons.push(configButton(finding.review?.decision?.status ? 'Review · ' + finding.review.decision.status : 'Review finding', reviewDialog));
    if (finding.operation === 'axial-card') {
      buttons.push(configButton('Re-box two locations · 重开定稿', () => startAxialFinalize(finding), 'primary'));
    }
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
const AXIAL_PROOF_SOURCE = 'ferruledesk-axial-focus-proof-v1';
const AXIAL_COLORS = {regular: '#bcec72', key0: '#65e5b4', key1: '#ff8f6b', draft: '#f7b550'};

function ensureCard() {
  if (!model.card) model.card = {z: {}, regular: [], keys: [null, null], drawTarget: null, draft: null};
  return model.card;
}
function boxCoordText(points) {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  return `x ${Math.round(Math.min(...xs))}–${Math.round(Math.max(...xs))} · y ${Math.round(Math.min(...ys))}–${Math.round(Math.max(...ys))}`;
}
function paintRectBox(paint, points, color, label, status) {
  if (!points || points.length < 2) return;
  paint.save();
  paint.strokeStyle = color;
  paint.fillStyle = color;
  paint.lineWidth = 1.7;
  paint.beginPath();
  points.forEach(([x, y], index) => index ? paint.lineTo(x, y) : paint.moveTo(x, y));
  if (points.length >= 3) paint.closePath();
  paint.stroke();
  for (const [x, y] of points) {
    paint.beginPath(); paint.arc(x, y, 2.6, 0, Math.PI * 2); paint.fill();
  }
  if (label) {
    const top = Math.min(...points.map((p) => p[1]));
    const text = status && status !== 'verified' ? `${label} · ${status}` : label;
    paint.font = '600 11px system-ui, sans-serif';
    const width = paint.measureText(text).width;
    const boxY = Math.max(0, top - 18);
    paint.fillStyle = 'rgba(16,26,22,.82)';
    paint.fillRect(points[0][0], boxY, width + 9, 16);
    paint.fillStyle = color;
    paint.fillText(text, points[0][0] + 4, boxY + 12);
  }
  paint.restore();
}
function paintDraftCorner(paint, corner) {
  if (!corner) return;
  paint.save();
  paint.fillStyle = AXIAL_COLORS.draft;
  paint.strokeStyle = '#1a2420';
  paint.lineWidth = 1;
  paint.beginPath(); paint.arc(corner[0], corner[1], 4, 0, Math.PI * 2); paint.fill(); paint.stroke();
  paint.restore();
}
function paintAxialOverlays(paint) {
  if (model.finalize) {
    const f = model.finalize;
    f.boxes.forEach((box, slot) => {
      if (box) paintRectBox(paint, box.points, slot === 0 ? AXIAL_COLORS.key0 : AXIAL_COLORS.key1,
        slot === 0 ? '① 第一处' : '② 第二处');
    });
    if (f.draft) paintDraftCorner(paint, f.draft.corner);
    return;
  }
  if (model.tool === 'axial-card' && !model.showingResult && model.card) {
    const card = model.card;
    card.regular.forEach((box) => paintRectBox(paint, box.points, AXIAL_COLORS.regular, box.label || box.id));
    card.keys.forEach((box, slot) => {
      if (box) paintRectBox(paint, box.points, slot === 0 ? AXIAL_COLORS.key0 : AXIAL_COLORS.key1,
        slot === 0 ? '① K1 重点一' : '② K2 重点二');
    });
    if (card.draft) paintDraftCorner(paint, card.draft.corner);
  }
  if (model.showingResult && model.result?.report?.card_kind === 'axial-card') {
    for (const box of model.result.report.card_overlay || []) {
      const color = box.role === 'regular' ? AXIAL_COLORS.regular
        : box.role === 'key_first' ? AXIAL_COLORS.key0
        : box.role === 'key_second' ? AXIAL_COLORS.key1 : '#ffcc78';
      paintRectBox(paint, box.points, color, box.label || box.id, box.status);
    }
  }
}
function renderAxialLayers() {
  const card = ensureCard();
  const rows = model.captures.map((capture, index) => {
    const row = el('div', null, {class: 'axial-layer-row'});
    row.append(el('span', String(index + 1), {class: 'muted'}));
    const name = el('small', capture.measurement.name);
    name.title = capture.measurement.name;
    const zWrap = el('div', null, {class: 'axial-z'});
    const input = el('input', null, {
      type: 'number', step: 'any', value: card.z[capture.id] ?? '', 'data-cid': capture.id,
      'aria-label': 'Actual Z in micrometres for ' + capture.measurement.name,
    });
    input.addEventListener('input', () => { card.z[capture.id] = input.value; });
    zWrap.append(input, el('span', 'µm'));
    row.append(name, zWrap);
    return row;
  });
  q('axial-layers').replaceChildren(...rows);
}
function axialBoxRow(box, color, onRemove) {
  const row = el('div', null, {class: 'axial-box-row'});
  row.append(el('span', null, {class: 'axial-box-dot', style: `background:${color}`}));
  const text = append(el('div'), el('strong', box.label || box.id),
    el('span', null, {class: 'axial-coords', textContent: boxCoordText(box.points)}));
  row.append(text);
  row.append(configButton('Remove', onRemove, 'text-button'));
  return row;
}
function renderAxialBoxList() {
  const card = ensureCard();
  const host = q('axial-box-list');
  host.replaceChildren();
  card.regular.forEach((box, index) => {
    host.append(axialBoxRow(box, AXIAL_COLORS.regular, () => {
      card.regular.splice(index, 1); renderAxialBoxList(); redraw();
    }));
  });
  card.keys.forEach((box, slot) => {
    if (box) {
      host.append(axialBoxRow(box, slot === 0 ? AXIAL_COLORS.key0 : AXIAL_COLORS.key1, () => {
        card.keys[slot] = null; renderAxialBoxList(); redraw();
      }));
    } else {
      const row = el('div', null, {class: 'axial-box-row'});
      row.append(el('span', null, {class: 'axial-box-dot',
        style: `background:transparent;border:1.5px dashed ${slot === 0 ? AXIAL_COLORS.key0 : AXIAL_COLORS.key1}`}));
      row.append(el('strong', slot === 0 ? 'Key location 1 · 重点框一 (not drawn)' : 'Key location 2 · 重点框二 (not drawn)'));
      host.append(row);
    }
  });
  syncAxialDrawButtons();
}
function syncAxialDrawButtons() {
  const card = model.card;
  const active = card?.drawTarget;
  const states = [
    ['axial-draw-regular', active?.kind === 'regular'],
    ['axial-draw-key0', active?.kind === 'key' && active.slot === 0],
    ['axial-draw-key1', active?.kind === 'key' && active.slot === 1],
  ];
  for (const [id, pressed] of states) q(id).setAttribute('aria-pressed', pressed ? 'true' : 'false');
}
function initAxialCard() {
  const card = ensureCard();
  for (const capture of model.captures) {
    if (card.z[capture.id] === undefined || card.z[capture.id] === '') {
      card.z[capture.id] = capture.measurement.z_um ?? '';
    }
  }
  q('axial-layer-count').textContent = model.captures.length + ' layers · segment ≤ 5';
  renderAxialLayers();
  renderAxialBoxList();
  if (model.workspace?.source === AXIAL_PROOF_SOURCE && !card.regular.length &&
      !card.keys[0] && !card.keys[1]) {
    request(API + '/axial-proof/spec').then(fillCardFromProof).catch(() => {});
  }
}
function setAxialDrawTarget(target) {
  const card = ensureCard();
  const same = card.drawTarget && card.drawTarget.kind === target.kind && card.drawTarget.slot === target.slot;
  card.drawTarget = same ? null : target;
  card.draft = null;
  syncAxialDrawButtons();
  if (card.drawTarget) {
    q('axial-draw-hint').textContent = target.kind === 'regular'
      ? 'Regular box: click the first corner, then the opposite corner on the image.'
      : `Key location ${target.slot + 1}: click two opposite corners on the image.`;
    q('scope').scrollIntoView({block: 'center'});
    announce('Draw mode active — click two corners on the image.');
  } else {
    q('axial-draw-hint').textContent = 'Choose a draw button, then click two opposite corners on the image. The same pixel coordinates apply to every aligned layer.';
  }
  redraw();
}
function commitCardRect(target, x, y) {
  const card = ensureCard();
  if (!card.draft) {
    card.draft = {corner: [x, y]};
    q('axial-draw-hint').textContent = `First corner (${x}, ${y}) recorded — click the opposite corner.`;
    return;
  }
  const [ax, ay] = card.draft.corner;
  const x0 = Math.min(ax, x), y0 = Math.min(ay, y), x1 = Math.max(ax, x), y1 = Math.max(ay, y);
  card.draft = null;
  card.drawTarget = null;
  syncAxialDrawButtons();
  if (x1 - x0 < 5 || y1 - y0 < 5) {
    q('axial-draw-hint').textContent = 'Box too small — click two more separated corners.';
    return;
  }
  const points = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
  model.cardSeq += 1;
  if (target.kind === 'regular') {
    const n = card.regular.length + 1;
    card.regular.push({id: `R${n}-${model.cardSeq}`, label: `Regular box ${n} · 常规框${n}`, points});
  } else {
    const slot = target.slot;
    card.keys[slot] = {
      id: `K${slot + 1}`,
      label: slot === 0 ? 'Key location 1 · 重点框一' : 'Key location 2 · 重点框二',
      points,
    };
  }
  renderAxialBoxList();
  redraw();
  q('axial-draw-hint').textContent = 'Box committed. Draw more boxes, preview, or save the axial card.';
  announce('Check box recorded.');
}
function axialCardClick(x, y) {
  const card = ensureCard();
  if (!card.drawTarget) return;
  commitCardRect(card.drawTarget, x, y);
}
function fillCardFromProof(proof) {
  if (model.tool !== 'axial-card') {
    q('operation').value = 'axial-card';
    changeTool();
  }
  const card = ensureCard();
  card.regular = (proof.regular_boxes || []).map((box) => ({
    id: box.id, label: box.label || box.id, points: box.points.map((p) => [...p]),
  }));
  card.keys = [0, 1].map((slot) => proof.key_boxes?.[slot]
    ? {id: proof.key_boxes[slot].id, label: proof.key_boxes[slot].label || `Key ${slot + 1}`,
       points: proof.key_boxes[slot].points.map((p) => [...p])}
    : null);
  const score = proof.parameters?.regular_score ?? proof.regular_score;
  if (score != null) q('axial-regular-score').value = score;
  const zs = proof.z_values_um || proof.z_values;
  if (Array.isArray(zs) && model.captures.length === zs.length) {
    model.captures.forEach((capture, i) => { card.z[capture.id] = zs[i]; });
  }
  renderAxialLayers();
  renderAxialBoxList();
  redraw();
}
async function loadAxialProof() {
  const data = await post(API + '/workspaces/demo-axial');
  await loadIndex();
  await switchWorkspace(data.workspace.id);
  q('operation').value = 'axial-card';
  changeTool();
  fillCardFromProof(data.proof);
  announce('Coaxial focus proof loaded: 9 Z layers, four regular boxes and two height key blocks.');
}
async function runAxialCard(save) {
  if (!model.captures.length) throw Error('Open a survey containing the axial layer column.');
  const card = ensureCard();
  const zValues = model.captures.map((capture) => {
    const raw = card.z[capture.id];
    const value = raw === '' || raw === undefined || raw === null ? capture.measurement.z_um : Number(raw);
    if (!Number.isFinite(value)) throw Error('Fill the actual Z value (µm) for every layer in the column.');
    return value;
  });
  if (model.captures.length < 3) throw Error('The axial column needs at least three captured layers.');
  if (!card.regular.length) throw Error('Circle at least one regular check box.');
  if (!card.keys[0] || !card.keys[1]) throw Error('Circle both key height-difference locations (① and ②).');
  const params = chosenOptions();
  params.regular_score = Number(q('axial-regular-score').value) || 1.5;
  params.z_values = zValues;
  params.capture_ids = model.captures.map((capture) => capture.id);
  params.regular_boxes = card.regular;
  params.key_boxes = card.keys;
  const capIds = model.captures.map((capture) => capture.id);
  const data = await post(path('/measure'), {
    operation: 'axial-card', captures: capIds, params, save,
  });
  model.result = save ? await request(API + '/results/' + data.id) : data;
  if (save) {
    model.list = (await request(path('/results'))).results;
    focusFindingImage();
  }
  renderReport();
  announce(save ? 'Axial card saved — recommended continuous segment recorded.' : 'Axial card preview ready.');
}
function axialStatusLabel(status) {
  return {
    verified: '✓ Peak verified · 峰唯一', peak_not_unique: '⚠ Height not unique · 高度不唯一',
    no_common_window: '✗ No common 5×5 window · 无公共窗',
    sharpest_at_segment_endpoint: '✗ Sharpest at segment endpoint · 最锐在段端',
    no_qualified_peak: '✗ No qualified peak · 无合格峰',
    insufficient_layers: '✗ Fewer than 3 layers · 层数不足',
  }[status] || status;
}
function renderAxialCardSummary(finding) {
  const report = finding.report;
  const rec = report.recommendation || {};
  const host = q('report-tables');
  const wrap = el('div', null, {class: 'axial-card-summary'});
  const strip = append(el('div', null, {class: 'axial-seg-strip'}),
    ...(rec.layers || []).map((layer) => el('span', null, {
      class: 'axial-seg-chip',
      title: layer.name || '',
      textContent: `层${layer.index + 1} · Z ${formatValue(layer.z_um)} µm`,
    })));
  wrap.append(append(el('p'), el('strong', null, {textContent: `Recommended segment 推荐段：layers ${rec.start_index + 1}–${rec.end_index}（${rec.length} 张连续，≤5）`})), strip);
  if (rec.plan_height_difference?.available) {
    const d = rec.plan_height_difference;
    wrap.append(el('p', null, {class: 'axial-key-msg',
      textContent: `Plan difference on the circled key boxes 计划焦高差（待定稿核准）：Z② ${formatValue(d.second_z_um)} − Z① ${formatValue(d.first_z_um)} = ${formatValue(d.delta_second_minus_first_um)} µm。`}));
  }
  const preserveGrid = el('div', null, {class: 'axial-preserve'});
  for (const box of report.regular_boxes || []) {
    const cardNode = el('div', null, {class: 'axial-preserve-card'});
    const best = (box.layers || []).filter((l) => l.score != null)
      .sort((a, b) => b.score - a.score)[0];
    cardNode.append(
      el('strong', box.box.label || box.box.id),
      el('span', null, {class: box.readable ? 'ok' : 'bad',
        textContent: box.readable
          ? `已保住 · readable (score ≥ ${formatValue(box.read_score)})`
          : `未保住 · no layer ≥ ${formatValue(box.read_score)} in segment`}),
      el('span', null, {class: 'axial-key-msg',
        textContent: best ? `best p60=${formatValue(best.score)} at 层${best.index + 1} (Z=${formatValue(best.z_um)}µm)` : 'no detail score'}),
    );
    preserveGrid.append(cardNode);
  }
  wrap.append(append(el('div'), el('strong', null, {textContent: 'Regular boxes 常规框'}), preserveGrid));
  const keyGrid = el('div', null, {class: 'axial-preserve'});
  for (const key of report.key_boxes || []) {
    const cardNode = el('div', null, {class: 'axial-preserve-card'});
    cardNode.append(el('strong', `${key.box.label || key.box.id} · ${key.role === 'first' ? '第一处 A' : '第二处 B'}`));
    cardNode.append(el('span', null, {class: key.status === 'verified' ? 'ok' : 'bad',
      textContent: axialStatusLabel(key.status)}));
    cardNode.append(el('span', null, {class: 'axial-key-msg', textContent: key.message_zh || key.message_en || ''}));
    if (key.peak) {
      const t = key.peak;
      cardNode.append(el('span', null, {class: 'axial-key-msg',
        textContent: `三层: ${t.layers.map((l) => `层${l.index + 1}(Z=${formatValue(l.z_um)})`).join(' → ')}；p60 ${t.scores.before}/${t.scores.middle}/${t.scores.after}；公共中心 ${t.common_centers}/${t.box_centers}`}));
    }
    keyGrid.append(cardNode);
  }
  wrap.append(append(el('div'), el('strong', null, {textContent: 'Key locations 重点框'}), keyGrid));
  if ((report.warnings || []).length) {
    const warn = el('details', null, {class: 'table-block'});
    warn.append(el('summary', `Warnings / 提示 (${report.warnings.length})`));
    warn.append(statsTable(report.warnings.map((w) => ({code: w.code, location: w.location, message: w.message_zh}))));
    wrap.append(warn);
  }
  host.prepend(wrap);
}
function showFinalizeLayer(captureId) {
  if (!captureId) return;
  model.showingResult = false;
  q('image-mode').value = 'original';
  q('image-mode').disabled = false;
  q('view-original').hidden = true;
  const capture = model.captures.find((row) => row.id === captureId);
  q('image-title').textContent = 'Segment original · ' + (capture?.measurement.name || captureId.slice(0, 8));
  q('image-meta').textContent = 'Adopted segment actual original — draw the two re-boxed locations here';
  q('capture-image').src = API + '/captures/' + captureId + '/view.png?view=original';
}
function startAxialFinalize(finding) {
  const report = finding.report;
  const rec = report.recommendation || {};
  const layers = (rec.layers || []).map((layer, t) => ({
    ...layer,
    capture_id: (report.captures?.[rec.start_index + t] || {}).id || null,
  }));
  model.finalize = {resultId: finding.id, boxes: [null, null], activeSlot: 0, draft: null, verdict: null, layers, layerId: null};
  q('finalize-panel').hidden = false;
  renderFinalizeBody();
  const middle = layers[Math.floor(layers.length / 2)] || layers[0];
  if (middle) showFinalizeLayer(middle.capture_id);
  q('finalize-panel').scrollIntoView({behavior: 'smooth', block: 'start'});
  announce('Finalization started: re-box location 1, then location 2, on the segment originals.');
}
function renderFinalizeBody() {
  const f = model.finalize;
  if (!f) return;
  const body = q('finalize-body');
  body.replaceChildren();
  const layerRow = el('div', null, {class: 'finalize-layer-row'});
  const layerLabel = label('Segment layer shown for re-boxing 定稿所用段内原照', el('select', null, {id: 'finalize-layer'}));
  const select = layerLabel.querySelector('select');
  for (const layer of f.layers) {
    select.append(el('option', `层${layer.index + 1} · Z=${formatValue(layer.z_um)} µm`,
      {value: layer.capture_id, title: layer.name || ''}));
  }
  if (!f.layerId) f.layerId = f.layers[Math.floor(f.layers.length / 2)]?.capture_id || f.layers[0]?.capture_id;
  select.value = f.layerId;
  select.addEventListener('change', () => { f.layerId = select.value; showFinalizeLayer(select.value); });
  layerRow.append(layerLabel);
  body.append(layerRow);
  const slots = el('div', null, {class: 'finalize-slots'});
  [0, 1].forEach((slot) => {
    const cardNode = el('div', null, {class: 'finalize-slot' + (f.activeSlot === slot ? ' active' : '')});
    const title = el('h3', slot === 0 ? '① First key location · 第一处' : '② Second key location · 第二处');
    const state = el('p', null, {class: 'slot-state'});
    state.textContent = f.boxes[slot]
      ? 'Box drawn: ' + boxCoordText(f.boxes[slot].points)
      : 'No box yet — press Draw, then click two corners on the image.';
    const drawBtn = configButton(f.boxes[slot] ? 'Re-draw box' : 'Draw box on image', () => {
      f.activeSlot = slot; f.draft = null; renderFinalizeBody();
      q('scope').scrollIntoView({block: 'center'});
      announce(`Drawing final box for location ${slot + 1}: click two opposite corners.`);
    }, 'compact primary');
    cardNode.append(title, state, drawBtn);
    slots.append(cardNode);
  });
  body.append(slots);
  const actions = el('div', null, {class: 'actions'});
  const runBtn = el('button', 'Run final re-verification · 核准两个峰', {type: 'button', id: 'finalize-run', class: 'primary'});
  runBtn.disabled = !f.boxes[0] || !f.boxes[1];
  runBtn.addEventListener('click', () => action(runBtn, runFinalize));
  actions.append(runBtn);
  body.append(actions);
  const resultHost = el('div', null, {id: 'finalize-result'});
  body.append(resultHost);
  if (f.verdict) renderFinalizeResult(f.verdict);
}
function finalizeClick(x, y) {
  const f = model.finalize;
  if (!f) return;
  const slot = f.activeSlot;
  if (!f.draft) {
    f.draft = {corner: [x, y]};
    announce(`First corner (${x}, ${y}) for location ${slot + 1} — click the opposite corner.`);
    return;
  }
  const [ax, ay] = f.draft.corner;
  const x0 = Math.min(ax, x), y0 = Math.min(ay, y), x1 = Math.max(ax, x), y1 = Math.max(ay, y);
  f.draft = null;
  if (x1 - x0 < 5 || y1 - y0 < 5) { announce('Box too small — try again with separated corners.'); return; }
  f.boxes[slot] = {id: slot === 0 ? 'FINAL-K1' : 'FINAL-K2', points: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]};
  if (!f.boxes[1 - slot]) f.activeSlot = 1 - slot;
  renderFinalizeBody();
  redraw();
  announce(`Location ${slot + 1} box recorded.`);
}
async function runFinalize() {
  const f = model.finalize;
  if (!f?.boxes[0] || !f?.boxes[1]) throw Error('Draw both re-boxed locations.');
  const verdict = await post(API + '/results/' + f.resultId + '/axial-verify', {boxes: f.boxes});
  f.verdict = verdict;
  renderFinalizeResult(verdict);
  announce(verdict.verdict === 'verified'
    ? `Both locations verified. Second minus first focal height = ${verdict.height_difference_um} µm.`
    : 'Final verification could not confirm both locations; see the marked missing evidence.');
}
function cleanLayerName(name) {
  return String(name || '').replace(/\s*[·-]\s*Z\s*[=:]\s*[+-]?[\d.]+\s*µm.*$/i, '').trim();
}
function layerTripletText(triplet) {
  return triplet.layers.map((l) => `层${l.index + 1} ${cleanLayerName(l.name)} · Z=${formatValue(l.z_um)}µm`).join(' ｜ ');
}
function renderFinalizeResult(verdict) {
  const host = q('finalize-result');
  if (!host) return;
  host.replaceChildren();
  const ok = verdict.verdict === 'verified';
  const banner = el('div', null, {class: 'finalize-verdict ' + (ok ? 'ok' : 'bad')});
  if (ok) {
    banner.append(
      el('strong', 'Both locations independently verified · 两处均核准'),
      el('div', null, {class: 'delta', textContent: `ΔZ (第二处 − 第一处) = ${formatValue(verdict.height_difference_um)} µm`}),
      el('p', null, {textContent: `First focal Z = ${formatValue(verdict.first_z_um)} µm；Second focal Z = ${formatValue(verdict.second_z_um)} µm。`}),
    );
    for (const [loc, title] of [['first', '第一处 A 使用的三层'], ['second', '第二处 B 使用的三层']]) {
      const item = verdict[loc];
      const t = item.peak;
      banner.append(el('p', null, {textContent: `${title}: ` + layerTripletText(t)}));
      banner.append(el('p', null, {class: 'axial-key-msg',
        textContent: `p60 scores before/middle/after = ${t.scores.before}/${t.scores.middle}/${t.scores.after}；margins ${t.margins.middle_minus_before}/${t.margins.middle_minus_after}；common centres ${t.common_centers}/${t.box_centers} (${(t.common_fraction * 100).toFixed(1)}%)。`}));
    }
  } else {
    banner.append(el('strong', 'Missing evidence · 缺证，不报告焦高差'));
    for (const [loc, title] of [['first', '第一处'], ['second', '第二处']]) {
      const item = verdict[loc];
      banner.append(el('p', null, {textContent: `${title}: ${axialStatusLabel(item.status)} — ${item.message_zh || item.message_en || ''}`}));
      if (item.triplets) {
        banner.append(statsTable(item.triplets.map((t) => ({
          triplet: `${t.indices.before}-${t.indices.middle}-${t.indices.after}`,
          common: `${t.common_centers}/${t.box_centers}`,
          fraction: t.common_fraction,
          status: t.status,
          peak: t.is_peak ? 'yes' : 'no',
          scores: t.scores ? `${t.scores.before}/${t.scores.middle}/${t.scores.after}` : '—',
        }))));
      }
    }
  }
  host.append(banner);
}
function cancelFinalize() {
  model.finalize = null;
  q('finalize-panel').hidden = true;
  if (model.result?.id) focusFindingImage();
  else showOriginal();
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
  if (model.finalize) {
    finalizeClick(x, y);
    model.pixel = {x, y};
    redraw();
    return;
  }
  if (model.tool === 'axial-card' && model.card?.drawTarget) {
    axialCardClick(x, y);
    model.pixel = {x, y};
    redraw();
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
    input('Actual layer Z position (µm, optional)', 'z_um', '', {type:'number', step:'any'}),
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
watch('welcome-axial', (event) => action(event.currentTarget, loadAxialProof));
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
watch('download-report', fieldSheet);
watch('search-findings', renderFindings, 'input');
watch('close-dialog', () => q('dialog').close());
watch('axial-load-proof', (event) => action(event.currentTarget, loadAxialProof));
watch('axial-fill-proof', () => request(API + '/axial-proof/spec').then(fillCardFromProof));
watch('axial-draw-regular', () => setAxialDrawTarget({kind: 'regular'}));
watch('axial-draw-key0', () => setAxialDrawTarget({kind: 'key', slot: 0}));
watch('axial-draw-key1', () => setAxialDrawTarget({kind: 'key', slot: 1}));
watch('axial-clear-boxes', () => {
  const card = ensureCard();
  card.regular = []; card.keys = [null, null]; card.drawTarget = null; card.draft = null;
  renderAxialBoxList(); redraw(); announce('Card boxes cleared.');
});
watch('finalize-cancel', cancelFinalize);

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
