// Parts Manager single-page UI. All data comes from /api/state and the other
// /api/* endpoints in app.py; every change is a POST to /api/action via save().
//
// The part and BOM views are pages in the main window (see page()), built in layers,
// each wrapping the previous one and adding sections to the page:
//   part details: baseShowPart -> lifecycleShowPart -> inventoryShowPart -> cadShowPart
//                 -> cemShowPart (CEMs and exports) -> showPart (change history)
//   BOM details:  baseShowBom -> lifecycleShowBom -> showBom
//   list views:   baseRender -> render;  part form: baseEditPart -> editPart
// Call the outermost function (showPart, showBom, render, editPart).
'use strict';
const $ = (s) => document.querySelector(s),
  esc = (v) =>
    String(v ?? '').replace(
      /[&<>"']/g,
      (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]
    );
let state = { parts: [], boms: [], prefixes: [], users: [], me: {} },
  view = 'parts',
  partDetail, // The /api/part response behind the open part details.
  toastTimer;
// What the signed-in user may do to a part, as worked out by the server
// (permissions.py) and sent with every part. Used only to hide controls that would fail.
const can = (p, what) => !!p?.allowed?.[what];
const isSuper = () => state.me.role === 'superadmin';
const isAdmin = () => isSuper() || state.me.role === 'admin';
const isStaff = () => isAdmin() || state.me.role === 'editor';
// Yes/no settings, shown as Yes or No in the change history.
const FLAGS = [
  'exclude_from_bom',
  'agent_edit',
  'preferred',
  'enabled',
  'is_default',
  'exclude_from_sim',
];
// A word-level diff of two values as HTML: removed text struck through in red (<del>), added
// text in green (<ins>). Short values, and long ones too different to compare, are shown whole.
function diffHtml(key, a, b) {
  const show = (v) =>
    FLAGS.includes(key) ? (Number(v) ? 'Yes' : 'No') : key === 'kind' ? (KINDS[v] ?? v) : v;
  const [x, y] = [a, b].map((v) => (v === null || v === undefined ? '' : String(show(v))));
  const del = (t) => (t ? `<del>${esc(t)}</del>` : ''),
    ins = (t) => (t ? `<ins>${esc(t)}</ins>` : '');
  const p = x.split(/(\s+)/),
    q = y.split(/(\s+)/);
  if (!x || !y || p.length < 4 || q.length < 4 || p.length * q.length > 250000)
    return [del(x), ins(y)].filter(Boolean).join(' ');
  // Longest common subsequence of words, then walk it, grouping runs of changes.
  const L = Array.from({ length: p.length + 1 }, () => new Uint16Array(q.length + 1));
  for (let i = p.length - 1; i >= 0; i--)
    for (let j = q.length - 1; j >= 0; j--)
      L[i][j] = p[i] === q[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  let html = '',
    gone = '',
    added = '';
  const flush = () => {
    html += del(gone) + ins(added);
    gone = added = '';
  };
  let i = 0,
    j = 0;
  while (i < p.length || j < q.length) {
    if (i < p.length && j < q.length && p[i] === q[j]) {
      flush();
      html += esc(p[i]);
      i++;
      j++;
    } else if (j < q.length && (i === p.length || L[i][j + 1] >= L[i + 1][j])) added += q[j++];
    else gone += p[i++];
  }
  flush();
  return html;
}
// A change-log entry as HTML: what happened, then each changed field as a diff
// (see history.py for the events).
function describeChange(e) {
  const d = e.details;
  const text = {
    created: d.revision_of
      ? 'New revision of ' + d.revision_of
      : d.duplicated_from
        ? 'Duplicated from ' + d.duplicated_from
        : 'Created',
    edited: 'Edited',
    lifecycle: 'Lifecycle',
    deleted:
      'Draft deleted' + (d.attachments?.length ? ' with files ' + d.attachments.join(', ') : ''),
    supplier_added: `Supplier added: ${d.supplier} ${d.sku || ''}`,
    supplier_removed: `Supplier removed: ${d.supplier} ${d.sku || ''}`,
    supplier_changed: `Supplier ${d.supplier} ${d.sku || ''}`,
    cem_linked: 'CEM added: ' + d.cem,
    cem_unlinked: 'CEM removed: ' + d.cem,
    exported: `Exported for ${d.cem} (script version ${d.version}): ${(d.files || []).map((f) => f.path).join(', ')}`,
    attachment_kind: `File ${d.name}`,
    bom_created: 'BOM created',
    bom_cleared: 'BOM lines cleared (' + d.reason + ')',
    bom_line_added: `BOM line added: ${d.part} × ${d.quantity}${d.refs ? ' (' + d.refs + ')' : ''}`,
    bom_line_changed: `BOM line ${d.part}`,
    bom_line_removed: `BOM line removed: ${d.part} × ${d.quantity}`,
    cad_added: 'CAD mapping added: ' + d.label,
    cad_changed: `CAD mapping ${d.label}`,
    cad_removed: 'CAD mapping removed: ' + d.label,
    attachment_added: 'File added: ' + d.name,
    attachment_deleted: 'File deleted: ' + d.name,
    attachment_restored: 'File restored: ' + d.name,
    image_added: 'Image added: ' + d.name,
    image_deleted: 'Image deleted: ' + d.name,
    image_main: 'Main image: ' + d.name,
  }[e.event];
  const changes = Object.entries(d.changes || {}).map(
    ([k, [a, b]]) =>
      `<div class="change"><span class="change-field">${esc(k.replaceAll('_', ' '))}:</span> ${diffHtml(k, a, b)}</div>`
  );
  return esc(text || e.event) + changes.join('');
}
function toast(s) {
  $('#toast').textContent = s;
  $('#toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($('#toast').hidden = true), 5000);
}
async function api(url, options = {}) {
  let r = await fetch(url, options),
    d;
  if (r.status === 401) {
    location.replace('/login');
    throw Error('Please sign in.');
  }
  try {
    d = await r.json();
  } catch {
    throw Error('Unable to connect. Reload the page and check your login.');
  }
  if (!r.ok) throw Error(d.error || 'Request failed');
  return d;
}
// POST to the app: files as their raw bytes, anything else as JSON. The custom header
// is the app's protection against cross-site requests (see app.py).
const post = (url, body) =>
  body instanceof Blob
    ? api(url, { method: 'POST', headers: { 'X-Parts-Request': '1' }, body })
    : api(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Parts-Request': '1' },
        body: JSON.stringify(body),
      });
const save = (d) => post('/api/action', d);
// A stored UTC timestamp as "2026-12-16 18:37:43".
const when = (t) => t.replace('T', ' ').replace('Z', '');
function table(headers, body) {
  return `<div class="table-wrap"><table><thead><tr>${headers.map((x) => `<th>${x}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function field(label, name, value = '', type = 'text', required = false) {
  return `<label class="field">${label}<input name="${name}" type="${type}" value="${esc(value)}" ${required ? 'required' : ''} ${type === 'number' ? 'step="1"' : ''}></label>`;
}
function decimal(label, name, value = 0) {
  return `<label class="field">${label}<input name="${name}" type="number" step="any" value="${esc(value)}"></label>`;
}
// Attachment types (cems.ATTACHMENT_KINDS); CEM exports read the position file and Gerbers.
const KINDS = {
  '': 'Other',
  datasheet: 'Datasheet',
  schematic: 'Schematic',
  gerbers: 'Gerbers',
  position: 'Position file',
  drawing: 'Drawing',
  model: '3D model',
  fabrication: 'Fabrication file',
};
function kindOptions(kind) {
  return Object.entries(KINDS)
    .map(([k, l]) => `<option value="${k}" ${k === (kind || '') ? 'selected' : ''}>${l}</option>`)
    .join('');
}
// The CEM column of a supplier entry: its CEM and placement corrections.
function offerCem(o) {
  if (!o.cem_id) return '—';
  const cem = state.cems.find((c) => c.id === o.cem_id),
    corrections = [
      o.rot_offset ? `rotation ${o.rot_offset}°` : '',
      o.x_offset ? `X ${o.x_offset} mm` : '',
      o.y_offset ? `Y ${o.y_offset} mm` : '',
    ].filter(Boolean);
  return `${esc(cem?.name || 'CEM ' + o.cem_id)}${o.preferred ? ' <span class="badge">Preferred</span>' : ''}<div class="muted">${corrections.length ? esc(corrections.join(' · ')) : 'No corrections'}</div>${o.notes ? `<div class="muted">${esc(o.notes)}</div>` : ''}`;
}
function area(label, name, value = '') {
  return `<label class="field wide">${label}<textarea name="${name}">${esc(value)}</textarea></label>`;
}
// The hidden 0 is sent when the box is unticked; a ticked box overrides it.
function check(label, name, checked) {
  return `<input type="hidden" name="${name}" value="0"><label class="check wide"><input type="checkbox" name="${name}" value="1" ${checked ? 'checked' : ''}> ${label}</label>`;
}
function open(title, html) {
  $('#dialog').className = '';
  $('#dialog').onkeydown = null;
  $('#dialog-title').textContent = title;
  $('#dialog-body').innerHTML = html;
  if (!$('#dialog').open) $('#dialog').showModal();
}
// Parts and BOMs open as pages in the main window, each with its own address
// (#part/<part number> or #bom/<id>), so the browser's Back button returns to
// wherever you came from. Redrawing the same page does not add a history entry.
function page(title, html, hash) {
  if ($('#dialog').open) $('#dialog').close();
  const fresh = location.hash !== hash;
  if (fresh)
    history.pushState(
      { from: $('#page').hidden ? $('#title').textContent : $('#page-title').textContent },
      '',
      hash
    );
  $('#page-title').textContent = title;
  $('#page-badge').innerHTML = '';
  $('#page-body').innerHTML = html;
  $('#back').textContent = '← ' + (history.state?.from || 'Parts catalogue');
  setPage(true);
  if (fresh) scrollTo(0, 0);
}
function setPage(shown) {
  $('#page').hidden = !shown;
  $('#list-view').hidden = shown;
}
// Back to the list views from a page, as a new history entry.
function showList() {
  if ($('#page').hidden) return;
  setPage(false);
  history.pushState(null, '', location.pathname);
}
// Show whatever the address names: after Back/Forward, or on loading a bookmarked page.
function route() {
  const [kind, key] = decodeURIComponent(location.hash.slice(1)).split('/');
  const p = kind === 'part' && state.parts.find((x) => x.ipn === key);
  if (p) return guard(() => showPart(p.id));
  if (kind === 'bom' && state.boms.some((b) => b.id === Number(key)))
    return guard(() => showBom(Number(key)));
  setPage(false);
}
window.onpopstate = route;
$('#back').onclick = () => (history.state?.from ? history.back() : showList());
// Real links, so a part or BOM can also be opened in a new tab (middle-click,
// Ctrl/Cmd-click or the browser's context menu). A plain click is handled by follow().
const partLink = (id, ipn, mono = true) =>
  `<a class="part-link${mono ? ' mono' : ''}" href="#part/${encodeURIComponent(ipn)}" data-part="${id}">${esc(ipn)}</a>`;
const bomLink = (id, text, cls = 'part-link') =>
  `<a class="${cls}" href="#bom/${id}" data-bom="${id}">${text}</a>`;
function follow(e) {
  const a = e.target.closest('[data-part],[data-bom]');
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  guard(() => (a.dataset.part ? showPart(Number(a.dataset.part)) : showBom(Number(a.dataset.bom))));
}
function bindForm(selector, action, after) {
  $(selector).onsubmit = async (e) => {
    e.preventDefault();
    const b = e.target.querySelector('button[type="submit"]');
    if (b) b.disabled = true;
    try {
      const data = Object.fromEntries(new FormData(e.target));
      const result = await save({ ...data, ...action });
      await refresh();
      await after(result);
      toast('Saved');
    } catch (err) {
      toast(err.message);
    } finally {
      if (b) b.disabled = false;
    }
  };
}
async function refresh() {
  state = await api('/api/state');
  applyTheme(state.me.theme);
  render();
}
// The account's colour theme: system, light or dark (see theme.js and style.css). Kept in
// this browser too, so the next page load starts in the right colours.
function applyTheme(theme = 'system') {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem('parts-theme', theme);
  } catch {
    // Private browsing: the account setting still applies once the page has loaded.
  }
}
function baseRender() {
  // Category filter values are "<prefix id>|<category name>".
  const code = Object.fromEntries(state.prefixes.map((x) => [x.id, x.code])),
    cats = state.categories
      .map((x) => [`${x.prefix_id}|${x.name}`, `${code[x.prefix_id]} · ${x.name}`])
      .sort((a, b) => a[1].localeCompare(b[1]));
  const cat = $('#category').value;
  $('#category').innerHTML =
    '<option value="">All categories</option>' +
    cats
      .map(
        ([v, l]) => `<option value="${esc(v)}" ${cat === v ? 'selected' : ''}>${esc(l)}</option>`
      )
      .join('');
  $('#signed-in-user').textContent = state.me.username + ' · ' + state.me.role;
  $('#nav-users').hidden = !isAdmin();
  $('#nav-prefixes').hidden = !isAdmin();
  $('#section-label').textContent = 'PARTS';
  $('#title').textContent = 'Parts catalogue';
  $('#create').textContent = '+ Add part';
  $('#nav-parts').classList.toggle('active', view === 'parts');
  $('#nav-boms').classList.toggle('active', view === 'boms');
  $('.toolbar').hidden = view !== 'parts';
  $('#stats').innerHTML = [
    ['Unique parts', state.parts.length],
    ['Components in stock', state.parts.reduce((s, p) => s + p.quantity, 0).toLocaleString()],
    ['Below minimum', state.parts.filter((p) => p.quantity < p.minimum).length],
  ]
    .map(([label, n]) => `<div class="stat"><span>${label}</span><strong>${n}</strong></div>`)
    .join('');
  $('#nav-prefixes').classList.toggle('active', view === 'prefixes');
  $('#nav-users').classList.toggle('active', view === 'users');
  $('#nav-cems').hidden = !isAdmin();
  $('#nav-cems').classList.toggle('active', view === 'cems');
  if (view === 'cems') {
    renderCems();
    return;
  }
  if (view === 'users' || view === 'prefixes') {
    renderAdmin();
    return;
  }
  $('#create').hidden = state.me.role === 'viewer';
  if (view === 'boms') return; // Drawn by render().
  const q = $('#search').value.toLowerCase(),
    filtered = state.parts.filter(
      (p) =>
        matchesLifecycle(p) &&
        (!cat || `${p.prefix_id}|${p.category}` === cat) &&
        (!$('#low').checked || p.quantity < p.minimum) &&
        [p.ipn, p.mpn, p.manufacturer, p.description, p.category, p.package, p.parameters, p.notes]
          .join(' ')
          .toLowerCase()
          .includes(q)
    );
  $('#content').innerHTML = filtered.length
    ? table(
        ['Part / manufacturer', 'Description', 'Category', 'Package', 'In stock', ''],
        filtered
          .map(
            (p) =>
              `<tr><td>${partLink(p.id, p.ipn)} <span class="badge lifecycle-${esc(p.lifecycle)}">${esc(p.lifecycle)}</span><div class="muted">${esc(p.mpn)}${p.manufacturer ? ' · ' + esc(p.manufacturer) : ''}</div></td><td>${esc(p.description)}</td><td>${p.category ? `<span class="badge">${esc(p.category)}</span>` : '—'}</td><td class="mono">${esc(p.package) || '—'}</td><td><strong>${p.quantity}</strong><div class="muted">min. ${p.minimum}</div></td><td>${p.quantity < p.minimum ? '<span class="badge warn">Low stock</span>' : ''}</td></tr>`
          )
          .join('')
      )
    : `<div class="empty"><h2>${state.parts.length ? 'No matching parts' : 'A place for every component'}</h2><p>${state.parts.length ? 'Try a different search or category.' : 'Add your first part, then record its quantity and storage location.'}</p></div>`;
}
// A part's category choices: the active categories of its prefix (see Part prefixes), and
// the part's current category even if it has since been deactivated.
function categoryOptions(prefixId, current = '') {
  const names = state.categories
    .filter((x) => x.prefix_id === Number(prefixId) && (x.active || x.name === current))
    .map((x) => x.name);
  if (current && !names.includes(current)) names.push(current);
  return [['', prefixId ? 'None' : 'Choose a prefix first'], ...names.map((n) => [n, n])]
    .map(
      ([v, l]) => `<option value="${esc(v)}" ${v === current ? 'selected' : ''}>${esc(l)}</option>`
    )
    .join('');
}
function baseEditPart(id) {
  const p = state.parts.find((x) => x.id === id) || {};
  open(
    id ? 'Edit part' : 'Add part',
    `<form id="part-form"><div class="grid">${
      id
        ? `<label class="field">Internal part number<input value="${esc(p.ipn)}" readonly></label>`
        : `<label class="field">Part prefix<select name="prefix_id" required><option value="">Select prefix</option>${state.prefixes
            .filter((x) => x.active)
            .map((x) => `<option value="${x.id}">${esc(x.code)} — ${esc(x.description)}</option>`)
            .join(
              ''
            )}</select><span class="muted">Number assigned on save; revision starts at 00.</span></label>`
    }${field('Manufacturer part number', 'mpn', p.mpn)}${field('Manufacturer', 'manufacturer', p.manufacturer)}<label class="field">Category<select name="category">${categoryOptions(p.prefix_id, p.category)}</select></label>${field('Package / footprint', 'package', p.package)}${field('Minimum stock', 'minimum', p.minimum ?? 0, 'number')}${area('Description', 'description', p.description)}${area('Parameters (for example: 10 kΩ · 1% · 100 mW)', 'parameters', p.parameters)}${area('Notes', 'notes', p.notes)}${check('Exclude from BOM (for example mounting holes, fiducials and logos)', 'exclude_from_bom', p.exclude_from_bom)}</div><div class="actions"><button class="primary" type="submit">Save part</button></div></form>`
  );
  // A new part starts with its prefix's default.
  if (!id)
    $('#part-form [name="prefix_id"]').onchange = (e) => {
      $('#part-form [name="category"]').innerHTML = categoryOptions(e.target.value);
      const prefix = state.prefixes.find((x) => x.id === Number(e.target.value));
      $('#part-form [name="exclude_from_bom"][type="checkbox"]').checked =
        !!prefix?.exclude_from_bom;
    };
  bindForm('#part-form', { action: 'part', ...(id ? { id } : {}) }, (r) => showPart(Number(r.id)));
}
// Files the browser can show itself (the server checks the content, not the name).
const VIEWABLE = /\.(pdf|png|jpe?g|webp)$/i;
// Preview images: the main one large, the others small beside it. Click one to view it.
function gallery(p, images) {
  if (!images.length && !can(p, 'images')) return '';
  const thumb = (im, i, cls) =>
    `<button type="button" class="${cls}" data-view-image="${i}" title="${esc(im.name)}"><img src="${im.url}" alt="${esc(im.name)}"></button>`;
  return `<div class="gallery">${images[0] ? thumb(images[0], 0, 'gallery-main') : ''}<div class="gallery-row">${images
    .slice(1)
    .map((im, i) => thumb(im, i + 1, 'gallery-thumb'))
    .join(
      ''
    )}${can(p, 'images') ? `<label class="button gallery-add" title="PNG, JPEG or WebP, up to 10 MB each">+ Add image<input type="file" id="image-file" accept="image/png,image/jpeg,image/webp" multiple hidden></label>` : ''}</div></div>`;
}
function viewImage(p, images, i) {
  const im = images[i],
    n = images.length,
    step = (by) => viewImage(p, images, (i + n + by) % n);
  open(
    im.name,
    `<div class="viewer"><img src="${im.url}" alt="${esc(im.name)}"><div class="actions">${n > 1 ? `<button type="button" data-step="-1" aria-label="Previous image">←</button><span class="muted">${i + 1} of ${n}</span><button type="button" data-step="1" aria-label="Next image">→</button>` : ''}${im.main ? '<span class="badge">Main image</span>' : can(p, 'images') ? '<button type="button" id="image-main">Make main</button>' : ''}<a class="button" href="${im.url}" target="_blank" rel="noopener">Open full size</a>${can(p, 'images') ? '<button type="button" id="image-delete" class="danger">Delete</button>' : ''}</div></div>`
  );
  $('#dialog').className = 'wide';
  $('#dialog').onkeydown = (e) => {
    if (n > 1 && (e.key === 'ArrowLeft' || e.key === 'ArrowRight'))
      step(e.key === 'ArrowLeft' ? -1 : 1);
  };
  document
    .querySelectorAll('#dialog-body [data-step]')
    .forEach((b) => (b.onclick = () => step(Number(b.dataset.step))));
  const act = (selector, action, done, question) => {
    const b = $(selector);
    if (b)
      b.onclick = () =>
        guard(async () => {
          if (question && !confirm(question)) return;
          await save({ action, id: im.id });
          await showPart(p.id);
          toast(done);
        });
  };
  act('#image-main', 'image_main', 'Main image set');
  act('#image-delete', 'image_delete', 'Image deleted', `Delete ${im.name} from this part?`);
}
async function baseShowPart(id) {
  const p = state.parts.find((x) => x.id === id),
    d = await api('/api/part?id=' + id);
  partDetail = d;
  if (!p) return;
  page(
    p.ipn,
    `<section id="sec-overview"><div class="detail-title"><div><h3>${esc(p.description) || esc(p.mpn) || 'Part details'}</h3><div class="muted">${[p.manufacturer, p.mpn, p.package, p.category].filter(Boolean).map(esc).join(' · ')}${p.exclude_from_bom ? ' <span class="badge">Excluded from BOM</span>' : ''}</div>${d.offers.length ? `<div class="muted">${d.offers.map((o) => esc(o.supplier) + ': ' + esc(o.sku || 'No stock code')).join(' · ')}</div>` : ''}</div><div><button id="edit-part">Edit part</button><button id="duplicate-part">Duplicate part</button><button id="new-revision">New revision</button></div></div><div class="overview-body"><div>${p.parameters ? `<p class="notes">${esc(p.parameters)}</p>` : ''}${p.notes ? `<p class="notes">${esc(p.notes)}</p>` : ''}</div>${gallery(p, d.images)}</div></section><section id="sec-stock"><h3>Stock by location · ${p.quantity} total</h3>${d.stock.length ? table(['Location', 'Quantity'], d.stock.map((s) => `<tr><td>${esc(s.location)}</td><td>${s.quantity}</td></tr>`).join('')) : '<p class="muted">No stock recorded yet.</p>'}<form id="stock-form" class="inline">${field('Location', 'location', '', 'text', true)}${field('Adjustment (+ / −)', 'delta', '', 'number', true)}${field('Reason', 'reason', '', 'text', true)}<button type="submit" class="primary">Adjust stock</button></form></section><section id="sec-suppliers"><h3>Suppliers</h3>${d.offers.length ? table(['Supplier / SKU', 'Unit price', 'CEM', ''], d.offers.map((o) => `<tr><td>${o.url ? `<a href="${esc(o.url)}" target="_blank" rel="noopener noreferrer">${esc(o.supplier)}</a>` : esc(o.supplier)}<div class="muted">${esc(o.sku)}</div></td><td>${esc(o.price) || '—'} ${esc(o.currency)}</td><td>${offerCem(o)}</td><td><button data-edit-offer="${o.id}">Edit</button> <button data-remove-offer="${o.id}">Remove</button></td></tr>`).join('')) : '<p class="muted">No suppliers added.</p>'}<form id="offer-form"><input type="hidden" name="id" value=""><div class="grid">${field('Supplier', 'supplier', '', 'text', true)}${field('Supplier part number', 'sku')}${field('Unit price', 'price')}${field('Currency', 'currency', 'GBP', 'text', true)}<label class="field wide">Supplier / order URL<input name="url" type="url" placeholder="https://…"></label>${selectField('CEM (the part number is this CEM’s, e.g. JLCPCB)', 'cem_id', [['', 'None'], ...state.cems.map((c) => [c.id, esc(c.name) + (c.active ? '' : ' (inactive)')])], '')}${decimal('Rotation offset (degrees, counter-clockwise)', 'rot_offset')}${decimal('X offset (mm)', 'x_offset')}${decimal('Y offset (mm)', 'y_offset')}${check('Preferred entry for this CEM', 'preferred', false)}${field('Notes (e.g. how the correction was found)', 'notes')}</div><p class="muted">Offsets correct the CEM’s placement of this part, measured on the part as drawn in KiCad’s footprint editor (unrotated, viewed from the top). They only apply to entries linked to a CEM.</p><div class="actions"><button type="button" id="cancel-offer" hidden>Cancel edit</button><button type="submit">Add supplier</button></div></form></section><section id="sec-files"><h3>Datasheets & attachments</h3><div class="files">${d.attachments.map((a) => `<span class="file">${VIEWABLE.test(a.name) ? `<a class="button" href="/attachment/${a.id}/view" target="_blank" rel="noopener" title="Open in a new tab">${esc(a.name)}</a><a class="button" href="/attachment/${a.id}" title="Download ${esc(a.name)}" aria-label="Download ${esc(a.name)}">↓</a>` : `<a class="button" href="/attachment/${a.id}">${esc(a.name)} ↓</a>`}${can(p, 'attach') ? `<select data-kind-file="${a.id}" title="File type">${kindOptions(a.kind)}</select>` : a.kind ? `<span class="badge">${KINDS[a.kind]}</span>` : ''}${can(p, 'delete_attachments') ? `<button data-delete-file="${a.id}" title="Delete ${esc(a.name)}">✕</button>` : ''}</span>`).join('') || '<p class="muted">No files attached.</p>'}</div>${d.deleted_attachments?.length ? `<details><summary class="muted">Deleted files (${d.deleted_attachments.length})</summary>${table(['File', 'Deleted (UTC)', 'By', ''], d.deleted_attachments.map((a) => `<tr><td><a href="/attachment/${a.id}">${esc(a.name)}</a></td><td>${esc(when(a.deleted))}</td><td>${esc(a.deleted_by_name) || '—'}</td><td>${can(p, 'restore_attachments') ? `<button data-restore-file="${a.id}">Restore</button>` : ''}</td></tr>`).join(''))}</details>` : ''}<form id="upload-form" class="inline"><label class="field">Attach a file (up to 50 MB)<input type="file" name="file" required></label><label class="field">File type<select name="kind">${kindOptions('')}</select></label><button type="submit">Upload</button></form></section><section id="sec-stock-history"><h3>Stock history <span class="muted">Latest 100 adjustments</span></h3>${d.movements.length ? table(['Time (UTC)', 'Location', 'Change', 'Reason', 'User'], d.movements.map((m) => `<tr><td>${esc(when(m.created))}</td><td>${esc(m.location)}</td><td>${m.delta > 0 ? '+' : ''}${m.delta}</td><td>${esc(m.reason)}</td><td>${esc(m.username)}</td></tr>`).join('')) : '<p class="muted">Adjustments will appear here.</p>'}</section>`,
    '#part/' + encodeURIComponent(p.ipn)
  );
  $('#page-badge').innerHTML =
    `<span class="badge lifecycle-${esc(p.lifecycle)}">${esc(p.lifecycle)}</span>`;
  $('#new-revision').onclick = () =>
    guard(async () => {
      if (
        !confirm(
          'Create a new revision? The new revision starts in Draft with zero stock and a copy of this BOM, its CAD mappings, supplier entries and files. Existing BOM references remain unchanged.'
        )
      )
        return;
      const r = await save({ action: 'revision', id });
      await refresh();
      await showPart(r.id);
    });
  $('#duplicate-part').onclick = () => duplicatePart(id);
  $('#edit-part').onclick = () => editPart(id);
  bindForm('#stock-form', { action: 'stock', part_id: id }, () => showPart(id));
  bindForm('#offer-form', { action: 'offer', part_id: id }, () => showPart(id));
  document.querySelectorAll('[data-edit-offer]').forEach(
    (b) =>
      (b.onclick = () => {
        const o = d.offers.find((x) => x.id === Number(b.dataset.editOffer)),
          form = $('#offer-form');
        for (const k of ['id', 'supplier', 'sku', 'price', 'currency', 'url', 'notes'])
          form.elements[k].value = o[k] ?? '';
        form.elements.cem_id.value = o.cem_id ?? '';
        for (const k of ['rot_offset', 'x_offset', 'y_offset']) form.elements[k].value = o[k];
        form.querySelector('[name="preferred"][type="checkbox"]').checked = !!o.preferred;
        form.querySelector('button[type="submit"]').textContent = 'Save supplier';
        $('#cancel-offer').hidden = false;
        form.hidden = false;
        if ($('#offer-form-toggle')) $('#offer-form-toggle').hidden = true;
        form.scrollIntoView({ behavior: 'smooth' });
      })
  );
  $('#cancel-offer').onclick = () => showPart(id);
  // Choosing a CEM fills in a blank supplier name with the CEM's name.
  $('#offer-form').elements.cem_id.onchange = (e) => {
    const cem = state.cems.find((c) => c.id === Number(e.target.value)),
      supplier = $('#offer-form').elements.supplier;
    if (cem && !supplier.value.trim()) supplier.value = cem.name;
  };
  document.querySelectorAll('[data-kind-file]').forEach(
    (s) =>
      (s.onchange = () =>
        guard(async () => {
          await save({ action: 'attachment_kind', id: Number(s.dataset.kindFile), kind: s.value });
          toast('File type saved');
        }))
  );
  document.querySelectorAll('[data-remove-offer]').forEach(
    (b) =>
      (b.onclick = () =>
        guard(async () => {
          if (!confirm('Remove this supplier entry?')) return;
          await save({ action: 'remove_offer', id: b.dataset.removeOffer });
          await showPart(id);
        }))
  );
  const hide = { '#edit-part': 'notes', '#duplicate-part': 'revise', '#new-revision': 'revise' };
  Object.assign(hide, {
    '#stock-form': 'stock',
    '#offer-form': 'suppliers',
    '#upload-form': 'attach',
  });
  for (const [selector, what] of Object.entries(hide))
    if ($(selector) && !can(p, what)) $(selector).hidden = true;
  if (!can(p, 'suppliers'))
    document
      .querySelectorAll('[data-remove-offer],[data-edit-offer]')
      .forEach((x) => (x.hidden = true));
  const fileAction = (action, question) => (b) =>
    (b.onclick = () =>
      guard(async () => {
        if (question && !confirm(question)) return;
        await save({ action, id: b.dataset.deleteFile || b.dataset.restoreFile });
        await showPart(id);
      }));
  document
    .querySelectorAll('[data-delete-file]')
    .forEach(
      fileAction(
        'delete_attachment',
        'Delete this file from the part? The deletion is recorded, and an administrator can restore it.'
      )
    );
  document.querySelectorAll('[data-restore-file]').forEach(fileAction('restore_attachment'));
  document
    .querySelectorAll('[data-view-image]')
    .forEach((b) => (b.onclick = () => viewImage(p, d.images, Number(b.dataset.viewImage))));
  if ($('#image-file'))
    $('#image-file').onchange = (e) =>
      guard(async () => {
        const files = [...e.target.files];
        for (const f of files) {
          if (f.size > 10 * 1024 * 1024) throw Error(f.name + ': images must be 10 MB or smaller.');
          await post(`/api/image?part_id=${id}&name=${encodeURIComponent(f.name)}`, f);
        }
        await showPart(id);
        toast(files.length > 1 ? files.length + ' images added' : 'Image added');
      });
  $('#upload-form').onsubmit = (e) =>
    guard(async () => {
      e.preventDefault();
      const f = e.target.file.files[0],
        b = e.target.querySelector('button');
      if (f.size > 50 * 1024 * 1024) throw Error('Files must be 50 MB or smaller.');
      if (f.size === 0) throw Error('This file is empty.');
      b.disabled = true;
      try {
        const kind = encodeURIComponent(e.target.kind.value);
        await post(`/api/upload?part_id=${id}&kind=${kind}&name=${encodeURIComponent(f.name)}`, f);
        await showPart(id);
        toast('File uploaded');
      } finally {
        b.disabled = false;
      }
    });
}
async function baseShowBom(id) {
  const b = state.boms.find((x) => x.id === Number(id)),
    lines = await api('/api/bom?id=' + id);
  page(
    b.name,
    `<p class="muted">${esc(b.notes)}</p><label class="field">Build quantity<input id="build-count" type="number" min="1" step="1" value="1"></label><div id="bom-lines"></div><h3>Add or update a component</h3>${
      state.parts.length
        ? `<form id="line-form"><div class="grid"><label class="field wide">Part<select name="part_id">${state.parts
            .filter((p) => p.lifecycle !== 'obsolete' || lines.some((l) => l.part_id === p.id))
            .map(
              (p) =>
                `<option value="${p.id}">${esc(p.ipn)} — ${esc(p.description || p.mpn)}</option>`
            )
            .join(
              ''
            )}</select></label>${field('Quantity per assembly', 'quantity', 1, 'number', true)}${field('References (R1, R2…)', 'refs')}</div><p class="muted">Adding an existing part replaces its quantity and references.</p><div class="actions"><button type="submit" class="primary">Save BOM line</button></div></form>`
        : '<p class="muted">Add parts to the catalogue first.</p>'
    }<p class="footnote">Availability uses total stock across all locations. BOMs do not reserve or deduct stock.</p>`,
    '#bom/' + id
  );
  const draw = () => {
    const n = Number($('#build-count').value);
    if (!Number.isSafeInteger(n) || n < 1) {
      $('#bom-lines').innerHTML = '<p class="error">Enter a positive whole build quantity.</p>';
      return;
    }
    $('#bom-lines').innerHTML = lines.length
      ? table(
          ['Part / references', 'Per assembly', 'Required', 'Available', 'Shortage', ''],
          lines
            .map((l) => {
              const p = state.parts.find((p) => p.id === l.part_id),
                need = l.quantity * n,
                short = Math.max(0, need - p.quantity);
              return `<tr><td>${partLink(p.id, p.ipn)}<div class="muted refs">${esc(l.refs)}</div></td><td>${l.quantity}</td><td>${need}</td><td>${p.quantity}</td><td><span class="badge ${short ? 'warn' : 'good'}">${short}</span></td><td><button data-remove-line="${l.id}">Remove</button></td></tr>`;
            })
            .join('')
        )
      : '<p class="empty">Add components to this BOM to see stock availability.</p>';
    document.querySelectorAll('[data-remove-line]').forEach(
      (btn) =>
        (btn.onclick = () =>
          guard(async () => {
            if (!confirm('Remove this BOM line?')) return;
            await save({ action: 'remove_line', id: btn.dataset.removeLine });
            await showBom(id);
          }))
    );
  };
  const owner = state.parts.find(
    (x) => x.id === state.boms.find((b) => b.id === Number(id))?.assembly_id
  );
  $('#build-count').oninput = () => {
    draw();
    if (!can(owner, 'edit'))
      document.querySelectorAll('[data-remove-line]').forEach((x) => (x.hidden = true));
  };
  draw();
  if (!can(owner, 'edit')) {
    if ($('#line-form')) $('#line-form').hidden = true;
    document.querySelectorAll('[data-remove-line]').forEach((x) => (x.hidden = true));
  }
  if ($('#line-form')) bindForm('#line-form', { action: 'line', bom_id: id }, () => showBom(id));
}
async function guard(fn) {
  try {
    await fn();
  } catch (e) {
    toast(e.message);
  }
}
$('#close').onclick = () => $('#dialog').close();
$('#create').onclick = () =>
  view === 'parts'
    ? editPart()
    : view === 'users'
      ? editUser()
      : view === 'prefixes'
        ? editPrefix()
        : editCem();
$('#nav-parts').onclick = () => {
  view = 'parts';
  render();
};
$('#nav-boms').onclick = () => {
  view = 'boms';
  render();
};
['#search', '#category', '#low'].forEach((s) => $(s).addEventListener('input', render));
$('#content').onclick = (e) => {
  const u = e.target.closest('[data-user]'),
    f = e.target.closest('[data-prefix]');
  if (u) editUser(Number(u.dataset.user));
  if (f) editPrefix(Number(f.dataset.prefix));
  follow(e);
};
$('#page-body').addEventListener('click', follow);
for (const nav of ['#nav-parts', '#nav-boms', '#nav-users', '#nav-prefixes', '#nav-cems'])
  $(nav).addEventListener('click', showList);
guard(async () => {
  await refresh();
  route();
});

function selectField(label, name, options, value) {
  return `<label class="field">${label}<select name="${name}">${options.map(([v, l]) => `<option value="${v}" ${String(v) === String(value) ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`;
}
function renderAdmin() {
  const users = view === 'users';
  $('#title').textContent = users ? 'Users' : 'Part prefixes';
  $('#section-label').textContent = 'ADMINISTRATION';
  $('#create').hidden = false;
  $('#create').textContent = users ? '+ Add user' : '+ Add prefix';
  const data = users ? state.users : state.prefixes;
  $('#content').innerHTML = data.length
    ? table(
        users
          ? ['Username', 'Role', 'Status']
          : ['Prefix', 'Description', 'Categories', 'New parts', 'Status'],
        data
          .map(
            (x) =>
              `<tr><td><button class="part-link" data-${users ? 'user' : 'prefix'}="${x.id}">${esc(users ? x.username : x.code)}</button></td><td>${esc(users ? x.role : x.description)}</td>${users ? '' : `<td>${esc(prefixCategories(x.id)) || '—'}</td><td>${x.exclude_from_bom ? 'Excluded from BOM' : 'In BOM'}</td>`}<td>${x.active ? 'Active' : 'Inactive'}</td></tr>`
          )
          .join('')
      )
    : `<div class="empty"><h2>No prefixes yet</h2><p>Create a three-letter prefix and description before adding parts.</p></div>`;
}
function editUser(id) {
  const u = state.users.find((x) => x.id === id) || { role: 'editor', active: 1 };
  open(
    id ? 'Edit user' : 'Add user',
    `<form id="user-form"><div class="grid">${field('Username', 'username', u.username, 'text', true)}${field(id ? 'New password (leave blank to keep)' : passwordLabel('Password'), 'password', '', 'password', !id && !state.password_policy.allow_empty)}${id ? emptyPasswordControl() : ''}${selectField(
      'Role',
      'role',
      [
        // Only super administrators can grant the role.
        ...(isSuper() || u.role === 'superadmin'
          ? [['superadmin', 'Super administrator (can change released parts)']]
          : []),
        ['admin', 'Administrator'],
        ['editor', 'Editor'],
        ['drafter', 'Drafter (own draft parts only)'],
        ['viewer', 'Read only'],
      ],
      u.role
    )}${selectField(
      'Status',
      'active',
      [
        [1, 'Active'],
        [0, 'Inactive'],
      ],
      u.active
    )}</div><p class="muted">Administrators manage accounts and prefixes. Editors manage inventory and BOMs. Read-only users can view and export.</p><div class="actions"><button type="submit" class="primary">Save user</button></div></form>`
  );
  bindForm('#user-form', { action: 'user', ...(id ? { id } : {}) }, () => $('#dialog').close());
}
function prefixCategories(prefixId) {
  return state.categories
    .filter((x) => x.prefix_id === prefixId && x.active)
    .map((x) => x.name)
    .join(', ');
}
function editPrefix(id) {
  const p = state.prefixes.find((x) => x.id === id) || { active: 1 };
  open(
    id ? 'Edit prefix' : 'Add prefix',
    `<form id="prefix-form"><div class="grid">${field('Prefix (three uppercase letters)', 'code', p.code, 'text', true)}${field('Description', 'description', p.description, 'text', true)}${selectField(
      'Status',
      'active',
      [
        [1, 'Active'],
        [0, 'Inactive'],
      ],
      p.active
    )}${check('Exclude new parts from the BOM by default', 'exclude_from_bom', p.exclude_from_bom)}</div><p class="muted">Used prefixes cannot be renamed or deleted. Deactivate one to stop new parts and revisions using it.</p><div class="actions">${id ? '<button type="button" id="delete-prefix">Delete unused prefix</button>' : ''}<button type="submit" class="primary">Save prefix</button></div></form>`
  );
  bindForm('#prefix-form', { action: 'prefix', ...(id ? { id } : {}) }, () => $('#dialog').close());
  if (id)
    $('#delete-prefix').onclick = () =>
      guard(async () => {
        if (!confirm('Delete this unused prefix?')) return;
        await save({ action: 'remove_prefix', id });
        await refresh();
        $('#dialog').close();
      });
  if (!id) return;
  // The prefix's categories: what its parts can choose from.
  const cats = state.categories.filter((x) => x.prefix_id === id);
  $('#dialog-body').insertAdjacentHTML(
    'beforeend',
    `<h3>Categories</h3><p class="muted">Parts with this prefix choose one of these, or none. A category in use cannot be renamed or deleted; deactivate it to stop offering it.</p>${
      cats.length
        ? table(
            ['Category', 'Status', ''],
            cats
              .map(
                (x) =>
                  `<tr><td>${esc(x.name)}</td><td>${x.active ? 'Active' : 'Inactive'}</td><td><button type="button" data-edit-category="${x.id}">Edit</button></td></tr>`
              )
              .join('')
          )
        : '<p class="muted">No categories yet.</p>'
    }<form id="category-form" class="inline">${field('New category', 'name', '', 'text', true)}<button type="submit">Add category</button></form>`
  );
  bindForm('#category-form', { action: 'category', prefix_id: id }, () => editPrefix(id));
  document
    .querySelectorAll('[data-edit-category]')
    .forEach((b) => (b.onclick = () => editCategory(Number(b.dataset.editCategory))));
}
function editCategory(id) {
  const x = state.categories.find((c) => c.id === id),
    prefix = state.prefixes.find((p) => p.id === x.prefix_id);
  open(
    `Edit category · ${prefix.code}`,
    `<form id="category-edit-form"><div class="grid">${field('Name', 'name', x.name, 'text', true)}${selectField(
      'Status',
      'active',
      [
        [1, 'Active'],
        [0, 'Inactive'],
      ],
      x.active
    )}</div><p class="muted">Deactivating a category stops it being offered; parts that have it keep it.</p><div class="actions"><button type="button" id="back-prefix">Back to ${esc(prefix.code)}</button><button type="button" id="delete-category">Delete unused category</button><button type="submit" class="primary">Save category</button></div></form>`
  );
  bindForm('#category-edit-form', { action: 'category', id, prefix_id: x.prefix_id }, () =>
    editPrefix(x.prefix_id)
  );
  $('#back-prefix').onclick = () => editPrefix(x.prefix_id);
  $('#delete-category').onclick = () =>
    guard(async () => {
      if (!confirm('Delete this unused category?')) return;
      await save({ action: 'remove_category', id });
      await refresh();
      editPrefix(x.prefix_id);
    });
}
$('#nav-users').onclick = () => {
  view = 'users';
  render();
};
$('#nav-prefixes').onclick = () => {
  view = 'prefixes';
  render();
};
async function showAccount() {
  const tokens = await api('/api/tokens?scope=api'),
    date = (t) => (t ? new Date(t * 1000).toLocaleString() : '—');
  open(
    'My account',
    `<p>Signed in as <strong>${esc(state.me.username)}</strong> · ${esc(state.me.role)}</p><h3>Appearance</h3>${selectField(
      'Colour theme',
      'theme',
      [
        ['system', 'Match system (light or dark, as set on this device)'],
        ['light', 'Light'],
        ['dark', 'Dark'],
      ],
      state.me.theme
    )}<h3>Password</h3><form id="password-form"><div class="grid">${field('Current password (leave blank if already empty)', 'current_password', '', 'password', false)}${field(passwordLabel('New password'), 'password', '', 'password', !state.password_policy.allow_empty)}${emptyPasswordControl()}</div><p class="muted">After changing your password, sign in again. Use Switch user in the sidebar to change accounts.</p><div class="actions"><button type="submit" class="primary">Change password</button></div></form>` +
      `<h3>API tokens</h3><p class="muted">For scripts and AI agents. A token acts as you, with your role (${esc(state.me.role)}), through the HTTP API described in docs/api.md. Send it as <code>Authorization: Bearer &lt;token&gt;</code>. Anyone holding it can do what you can, so keep it private and revoke it when no longer needed.</p>${
        tokens.length
          ? table(
              ['Name', 'Created', 'Expires', 'Last used', 'Status', ''],
              tokens
                .map((t) => {
                  const live = !t.revoked && (t.expires === 0 || t.expires > Date.now() / 1000);
                  return `<tr><td>${esc(t.name)}</td><td>${esc(date(t.created))}</td><td>${t.expires === 0 ? 'Never' : esc(date(t.expires))}</td><td>${esc(date(t.last_used))}</td><td>${t.revoked ? 'Revoked' : live ? 'Active' : 'Expired'}</td><td>${live ? `<button data-revoke-api-token="${t.id}">Revoke</button>` : ''}</td></tr>`;
                })
                .join('')
            )
          : '<p>No API tokens yet.</p>'
      }<form id="api-token-form"><div class="grid">${field('Token name (e.g. Parts agent)', 'name', '', 'text', true)}${field('Expires after (days, 0 = never; max 3650)', 'days', 90, 'number', true)}</div><div class="actions"><button type="submit">Create API token</button></div></form><div id="api-token-result"></div>`
  );
  $('#dialog-body [name="theme"]').onchange = (e) =>
    guard(async () => {
      await save({ action: 'theme', theme: e.target.value });
      state.me.theme = e.target.value;
      applyTheme(e.target.value);
      toast('Theme saved');
    });
  $('#password-form').onsubmit = (e) =>
    guard(async () => {
      e.preventDefault();
      await save({ action: 'password', ...Object.fromEntries(new FormData(e.target)) });
      $('#dialog').close();
      location.reload();
    });
  document.querySelectorAll('[data-revoke-api-token]').forEach(
    (b) =>
      (b.onclick = () =>
        guard(async () => {
          if (!confirm('Revoke this API token? Anything using it will stop working.')) return;
          await save({ action: 'token_revoke', id: Number(b.dataset.revokeApiToken) });
          await showAccount();
        }))
  );
  $('#api-token-form').onsubmit = (e) =>
    guard(async () => {
      e.preventDefault();
      const f = e.target;
      const r = await save({
        action: 'token_create',
        scope: 'api',
        name: f.elements.name.value,
        days: f.elements.days.value,
      });
      f.hidden = true;
      $('#api-token-result').innerHTML =
        `<p><strong>Copy this token now; it is shown only once.</strong></p><label class="field">API token<input readonly value="${esc(r.token)}"></label><p class="muted">API address: <code>${esc(location.origin)}/api/</code></p><div class="actions"><button id="api-token-done">Done</button></div>`;
      $('#api-token-done').onclick = () => guard(showAccount);
    });
}
$('#nav-account').onclick = () => guard(showAccount);

function matchesLifecycle(p) {
  const f = $('#lifecycle-filter').value;
  return f === 'all' || (f === 'current' ? p.lifecycle !== 'obsolete' : p.lifecycle === f);
}
function isAssembly(p) {
  return state.boms.some((b) => b.assembly_id === p.id);
}
function render() {
  baseRender();
  applyBranding();
  $('#import-parts').hidden = state.me.role === 'viewer';
  if (view !== 'boms') return;
  $('#title').textContent = 'Parts with BOMs';
  $('#create').hidden = true;
  const assemblies = state.parts.filter(isAssembly);
  $('#content').innerHTML = assemblies.length
    ? table(
        ['Assembly revision', 'Description', 'Lifecycle', 'BOM'],
        assemblies
          .map((p) => {
            const b = state.boms.find((x) => x.assembly_id === p.id);
            return `<tr><td>${partLink(p.id, p.ipn, false)}</td><td>${esc(p.description)}</td><td>${esc(p.lifecycle)}</td><td>${b ? bomLink(b.id, 'Open BOM', 'button') : 'Create from part details'}</td></tr>`;
          })
          .join('')
      )
    : '<div class="empty"><h2>No BOMs yet</h2><p>Open any draft part to add a BOM. Parts without BOM lines are terminal items.</p></div>';
}
async function lifecycleShowPart(id) {
  await baseShowPart(id);
  const p = state.parts.find((x) => x.id === Number(id));
  if (!p) return;
  const writable = can(p, 'edit');
  if (!writable && p.lifecycle !== 'draft') $('#edit-part').hidden = true;
  const panel = document.createElement('section');
  panel.id = 'sec-lifecycle';
  panel.innerHTML = `<h3>Lifecycle: ${esc(p.lifecycle)}</h3>${p.created_by_name ? `<p class="muted">Created by ${esc(p.created_by_name)}${p.lifecycle === 'draft' && p.agent_edit ? ' · <span class="badge">Open to drafters</span>' : ''}</p>` : ''}${(can(p, 'lifecycle') && p.lifecycle !== 'obsolete') || can(p, 'delete') || isSuper() ? `<div class="actions">${can(p, 'lifecycle') && p.lifecycle !== 'active' && (p.lifecycle === 'draft' || isSuper()) ? `<button id="release-part" class="primary">${p.lifecycle === 'draft' ? 'Release as Active' : 'Make Active again'}</button>` : ''}${can(p, 'lifecycle') && p.lifecycle !== 'obsolete' ? '<button id="obsolete-part">Mark Obsolete</button>' : ''}${isSuper() && p.lifecycle !== 'draft' ? '<button id="draft-part">Move back to Draft</button>' : ''}${can(p, 'delete') ? `<button id="delete-part" class="danger">Delete ${p.lifecycle === 'draft' ? 'draft' : 'part'}</button>` : ''}</div>` : ''}${isSuper() && p.lifecycle !== 'draft' ? `<p class="callout">As a super administrator you can change everything on this ${esc(p.lifecycle)} part. Every change is recorded in its change history.</p>` : ''}${isSuper() ? '' : '<p class="muted">Released specifications and BOMs are locked. Create a new revision for changes. Part numbers are never reused, even when a draft is deleted.</p>'}`;
  $('#page-body').prepend(panel);
  const transition = (target) =>
    guard(async () => {
      if (
        !confirm(
          target === 'active'
            ? 'Release this revision? Its specification, BOM and CAD mappings will be locked.'
            : target === 'draft'
              ? 'Move this revision back to Draft? Anyone who may edit drafts can then change it, and KiCad stops offering it unless a token includes drafts.'
              : 'Mark this revision obsolete? Its number, stock and references remain retained.'
        )
      )
        return;
      await save({ action: 'lifecycle', id, lifecycle: target });
      await refresh();
      await showPart(id);
    });
  if ($('#release-part')) $('#release-part').onclick = () => transition('active');
  if ($('#obsolete-part')) $('#obsolete-part').onclick = () => transition('obsolete');
  if ($('#draft-part')) $('#draft-part').onclick = () => transition('draft');
  if ($('#delete-part'))
    $('#delete-part').onclick = () =>
      guard(async () => {
        if (
          !confirm(
            `Delete ${p.ipn}? Its BOM, CAD mappings, suppliers and files are deleted with it. This cannot be undone, and ${p.ipn} will never be used again.`
          )
        )
          return;
        await save({ action: 'delete_part', id });
        showList();
        await refresh();
        toast(p.ipn + ' deleted');
      });
  if (p) {
    const b = state.boms.find((x) => x.assembly_id === p.id);
    const section = document.createElement('section');
    section.id = 'sec-bom';
    section.innerHTML = `<h3>BOM</h3>${b ? bomLink(b.id, 'Open BOM', 'button primary') : writable ? '<button id="create-assembly-bom">Create BOM</button>' : '<p class="muted">No BOM. Create a draft revision to add one.</p>'}`;
    panel.after(section);
    if ($('#create-assembly-bom'))
      $('#create-assembly-bom').onclick = () =>
        guard(async () => {
          const r = await save({ action: 'assembly_bom', id });
          await refresh();
          await showBom(r.id);
        });
  }
}
async function lifecycleShowBom(id) {
  await baseShowBom(id);
  const b = state.boms.find((x) => x.id === Number(id)),
    p = state.parts.find((x) => x.id === b.assembly_id);
  $('#page-title').textContent = `${p.ipn} · BOM · ${p.lifecycle}`;
  const locked = !can(p, 'edit');
  const lock = () => {
    if (locked) {
      if ($('#line-form')) $('#line-form').hidden = true;
      document.querySelectorAll('[data-remove-line]').forEach((x) => (x.hidden = true));
    }
  };
  lock();
  const previous = $('#build-count').oninput;
  $('#build-count').oninput = () => {
    previous();
    lock();
  };
  const note = document.createElement('p');
  note.className = 'muted';
  note.textContent = locked
    ? 'This BOM is read only. Editing requires a draft part revision.'
    : 'This draft BOM references exact part revisions. All components must be active before release.';
  $('#page-body').prepend(note);
}
$('#lifecycle-filter').oninput = render;

function applyBranding() {
  const config = state.settings || {},
    name = config.company_name || 'Parts Manager';
  document.title = config.company_name ? name + ' · Parts Manager' : 'Parts Manager';
  $('.brand').innerHTML =
    `${config.logo_file ? `<img class="company-logo" src="/branding/logo?v=${encodeURIComponent(config.logo_file)}" alt="">` : '▦'}<span>${esc(name)}</span>`;
  $('#nav-company').hidden = !isAdmin();
}
function editPart(id) {
  baseEditPart(id);
  const p = state.parts.find((x) => x.id === id);
  if (isStaff() && (!p || p.lifecycle === 'draft')) {
    // The hidden 0 is sent when the box is unticked; a ticked box overrides it.
    $('#part-form .grid').insertAdjacentHTML(
      'beforeend',
      `<input type="hidden" name="agent_edit" value="0"><label class="check wide"><input type="checkbox" name="agent_edit" value="1" ${p?.agent_edit ? 'checked' : ''}> Allow drafters to edit this part while it is in Draft</label>`
    );
  }
  if (!id) {
    const mpn = $('#part-form [name="mpn"]').closest('label');
    mpn.insertAdjacentHTML(
      'afterend',
      field('Supplier (optional, e.g. JLCPCB)', 'supplier') + field('Supplier stock code', 'sku')
    );
  }
  // On a released part only the notes can change: grey out and label everything else.
  if (id && !can(p, 'edit')) {
    const form = $('#part-form');
    for (const input of form.querySelectorAll('input:not([type="hidden"]),textarea,select')) {
      if (input.name === 'notes') continue;
      if (input.type === 'checkbox' || input.tagName === 'SELECT') input.disabled = true;
      else input.readOnly = true;
      input.title = 'Locked on release. Create a new revision to change it.';
      const label = input.type === 'checkbox' ? input.nextSibling : input.previousSibling;
      if (label?.nodeType === Node.TEXT_NODE) label.textContent += ' — locked';
    }
    form.querySelector('button[type="submit"]').textContent = 'Save notes';
    form
      .querySelector('.actions')
      .insertAdjacentHTML(
        'beforebegin',
        '<p class="muted">This part is released: only its notes can change. Create a new revision to change the rest.</p>'
      );
    bindForm('#part-form', { action: 'notes', id }, () => showPart(id));
  }
}
async function inventoryShowPart(id) {
  await lifecycleShowPart(id);
  const p = state.parts.find((x) => x.id === Number(id));
  if (!p) return;
  const section = document.createElement('section');
  section.id = 'sec-where';
  section.innerHTML =
    '<h3>Where used</h3><div class="inline"><label class="check"><input type="checkbox" id="where-indirect"> Include higher-level assemblies</label><label class="check"><input type="checkbox" id="where-all"> All revisions of this part</label></div><div id="where-results">Loading…</div>';
  $('#page-body').append(section);
  const target = section.querySelector('#where-results');
  let generation = 0;
  const draw = async () => {
    const run = ++generation;
    try {
      const d = await api(
        '/api/where-used?id=' +
          id +
          '&all=' +
          (section.querySelector('#where-all').checked ? '1' : '0')
      );
      if (run !== generation) return;
      const rows = d.uses.filter(
        (x) => section.querySelector('#where-indirect').checked || x.depth === 1
      );
      target.innerHTML = rows.length
        ? table(
            ['Assembly', 'Lifecycle', 'Quantity per assembly', 'Path'],
            rows
              .map(
                (x) =>
                  `<tr><td>${partLink(x.assembly_id, x.ipn, false)}</td><td>${esc(x.lifecycle)}</td><td>${esc(x.quantity)}</td><td>${x.path.map((n) => esc(n.ipn)).join(' → ')}</td></tr>`
              )
              .join('')
          )
        : '<p class="muted">No matching assembly uses.</p>';
    } catch (e) {
      if (run === generation) target.textContent = e.message;
    }
  };
  section.querySelector('#where-all').onchange = draw;
  section.querySelector('#where-indirect').onchange = draw;
  await draw();
}
async function showBom(id) {
  await lifecycleShowBom(id);
  const b = state.boms.find((x) => x.id === Number(id));
  if (!b?.assembly_id) return;
  const section = document.createElement('section');
  section.innerHTML =
    '<h3>Nested BOM & component totals</h3><p class="muted">Expands every subassembly. Totals assume building all subassemblies from components; existing subassembly stock is not deducted.</p><div id="structure-result">Loading…</div>';
  $('#page-body').append(section);
  let generation = 0;
  const target = section.querySelector('#structure-result');
  const tree = (nodes) =>
    `<ul class="bom-tree">${nodes.map((n) => `<li>${n.has_bom ? `<details><summary>${esc(n.ipn)} · ${n.quantity} per parent · ${esc(n.required)} required</summary>${tree(n.children)}</details>` : `<span>${esc(n.ipn)} · ${n.quantity} per parent · ${esc(n.required)} required</span>`}<small>${esc(n.refs)} · ${esc(n.lifecycle)}</small></li>`).join('')}</ul>`;
  const draw = async () => {
    const run = ++generation,
      build = $('#build-count').value;
    try {
      const d = await api(
        '/api/structure?id=' + b.assembly_id + '&build=' + encodeURIComponent(build)
      );
      if (run !== generation) return;
      target.innerHTML =
        d.warnings.map((w) => `<p class="error">${esc(w)}</p>`).join('') +
        tree(d.tree) +
        '<h3>Flattened component requirements</h3>' +
        table(
          ['Component', 'Description', 'Required', 'In stock', 'Shortage'],
          d.flat
            .map(
              (x) =>
                `<tr><td>${partLink(x.id, x.ipn)}</td><td>${esc(x.description)}</td><td>${esc(x.required)}</td><td>${x.available}</td><td>${esc(x.shortage)}</td></tr>`
            )
            .join('')
        );
    } catch (e) {
      if (run === generation) target.textContent = e.message;
    }
  };
  if (
    can(
      state.parts.find((p) => p.id === b.assembly_id),
      'edit'
    )
  ) {
    const btn = document.createElement('button');
    btn.textContent = 'Import BOM CSV';
    btn.onclick = () => importCSV('bom', b.assembly_id);
    section.prepend(btn);
  }
  const prior = $('#build-count').oninput;
  $('#build-count').oninput = () => {
    prior();
    draw();
  };
  await draw();
}
$('#nav-company').onclick = () => {
  const s = state.settings || {};
  open(
    'Company settings',
    `<form id="company-form">${field('Company name', 'company_name', s.company_name)}<p class="muted">Leave blank to display Parts Manager. Saved with this database.</p><div class="actions"><button type="submit" class="primary">Save name</button></div></form><h3>Company logo</h3>${s.logo_file ? `<img class="logo-preview" src="/branding/logo?v=${encodeURIComponent(s.logo_file)}" alt="Current logo"><button id="remove-logo">Remove logo</button>` : ''}<form id="logo-form"><label class="field">PNG, JPEG, GIF or WebP · maximum 2 MB<input name="logo" type="file" accept="image/png,image/jpeg,image/gif,image/webp" required></label><div class="actions"><button type="submit">Upload logo</button></div></form><h3>Backup snapshot</h3><p class="muted">Downloads a zip of everything Parts Manager stores: the database, attachments, images and logo, as they are now. It is safe to take while people are working. To restore, stop the container, replace the data folder with the <code>data</code> folder from the zip, and start the container again. The snapshot holds password hashes and API token records, so keep it somewhere private.</p><div class="actions"><a class="button primary" href="/snapshot.zip" download>Download snapshot ↓</a></div>`
  );
  bindForm('#company-form', { action: 'settings' }, () => toast('Company name saved'));
  if ($('#remove-logo'))
    $('#remove-logo').onclick = () =>
      guard(async () => {
        await save({
          action: 'settings',
          company_name: state.settings.company_name,
          remove_logo: true,
        });
        await refresh();
        $('#nav-company').click();
      });
  $('#logo-form').onsubmit = (e) =>
    guard(async () => {
      e.preventDefault();
      const file = e.target.logo.files[0];
      if (!file || file.size > 2 * 1024 * 1024) throw Error('Choose an image up to 2 MB.');
      await post('/api/logo', file);
      await refresh();
      $('#nav-company').click();
      toast('Logo saved');
    });
};

function passwordLabel(label) {
  const p = state.password_policy;
  return `${label} (${p.minimum_length} characters minimum${p.allow_empty ? '; blank permitted' : ''})`;
}
function emptyPasswordControl() {
  return state.password_policy.allow_empty
    ? '<label class="check wide"><input name="clear_password" type="checkbox" value="1"> Use an empty password (leave new password field blank)</label>'
    : '';
}

async function endSession() {
  await post('/api/logout', {});
  location.replace('/login');
}
$('#logout').onclick = () => guard(endSession);
$('#switch-user').onclick = () => guard(endSession);
window.addEventListener('pageshow', (e) => {
  if (e.persisted) location.reload();
});

function importCSV(kind, partId) {
  open(
    kind === 'parts' ? 'Import draft parts' : 'Import BOM',
    `<p><a href="/templates/${kind}.csv">Download example CSV template</a></p><p class="muted">Edit the example rows before uploading. UTF-8 CSV, up to 500 rows / 1 MB.</p><form id="csv-form"><label class="field">CSV file<input type="file" name="csvfile" accept=".csv,text/csv" required></label>${
      kind === 'bom'
        ? selectField(
            'Import mode',
            'mode',
            [
              ['merge', 'Merge: replace matching lines, keep other lines'],
              ['replace', 'Replace: remove all current lines'],
            ],
            'merge'
          )
        : ''
    }<div class="actions"><button type="submit">Preview import</button></div></form><div id="csv-preview"></div>`
  );
  const form = $('#csv-form'),
    target = $('#csv-preview');
  let pending = null;
  form.onchange = () => {
    pending = null;
    target.innerHTML = '';
  };
  form.onsubmit = (e) =>
    guard(async () => {
      e.preventDefault();
      pending = null;
      target.innerHTML = '';
      const f = form.csvfile.files[0];
      if (!f || f.size > 1024 * 1024) throw Error('Choose a CSV up to 1 MB.');
      const csv = new TextDecoder('utf-8', { fatal: true }).decode(await f.arrayBuffer());
      const request = {
        kind,
        csv,
        ...(kind === 'bom' ? { part_id: partId, mode: form.mode.value } : {}),
      };
      const result = await post('/api/import', request);
      pending = { ...request, preview_digest: result.preview_digest, confirm: true };
      target.innerHTML =
        result.errors.map((x) => `<p class="error">Row ${x.row}: ${esc(x.error)}</p>`).join('') +
        result.warnings.map((x) => `<p class="notes">${esc(x)}</p>`).join('') +
        '<h3>' +
        (kind === 'parts' ? 'Draft parts to create' : 'Resulting complete BOM') +
        '</h3>' +
        table(
          kind === 'parts'
            ? ['Row', 'Provisional part number', 'Description', 'Lifecycle']
            : ['Part revision', 'Quantity', 'References'],
          result.preview
            .map((x) =>
              kind === 'parts'
                ? `<tr><td>${x.row}</td><td>${esc(x.ipn)}</td><td>${esc(x.description)}</td><td>${esc(x.lifecycle)}</td></tr>`
                : `<tr><td>${esc(x.ipn)}</td><td>${x.quantity}</td><td>${esc(x.refs)}</td></tr>`
            )
            .join('')
        ) +
        `<p class="muted">${result.errors.length ? 'Correct the file and preview again. No changes have been saved.' : 'Nothing saved yet. Confirmation revalidates and saves the entire import atomically.'}</p>` +
        (!result.errors.length
          ? '<div class="actions"><button id="confirm-import" class="primary">Confirm import</button></div>'
          : '');
      if ($('#confirm-import'))
        $('#confirm-import').onclick = () =>
          guard(async () => {
            const button = $('#confirm-import');
            button.disabled = true;
            try {
              const saved = await post('/api/import', pending);
              pending = null;
              await refresh();
              if (kind === 'bom') await showBom(saved.bom_id);
              else $('#dialog').close();
              toast('Import saved');
            } finally {
              button.disabled = false;
            }
          });
    });
}
$('#import-parts').onclick = () => importCSV('parts');

// Arrange the part page: the summary across the top, the specification-side sections
// and the stock-side sections in two columns, CAD mappings below them, then the long
// lists folded away. Forms for
// adding stock, suppliers and files open from a + button.
function layOutPart(changes) {
  const body = $('#page-body'),
    get = (s) => body.querySelector(s),
    column = (ids) => {
      const div = document.createElement('div');
      div.append(...ids.map(get).filter(Boolean));
      return div;
    },
    columns = document.createElement('div');
  columns.className = 'part-columns';
  columns.append(
    column(['#sec-lifecycle', '#sec-bom', '#sec-cem']),
    column(['#sec-stock', '#sec-suppliers', '#sec-files'])
  );
  get('#sec-overview').after(columns);
  // CAD mappings have the widest table, so they get the full width.
  columns.after(get('#cad-section'));
  for (const [id, label] of [
    ['#sec-where', 'Where used'],
    ['#sec-stock-history', `Stock history (${partDetail.movements.length})`],
    ['#sec-history', `Change history (${changes})`],
  ]) {
    const section = get(id),
      fold = document.createElement('details');
    fold.className = 'fold';
    fold.innerHTML = `<summary>${esc(label)}</summary>`;
    section.querySelector('h3').remove();
    section.remove();
    fold.append(section);
    body.append(fold);
  }
  for (const [id, label] of [
    ['#stock-form', '+ Adjust stock'],
    ['#offer-form', '+ Add supplier'],
    ['#upload-form', '+ Attach a file'],
  ]) {
    const form = get(id);
    if (form.hidden) continue; // Not allowed for this user.
    const button = document.createElement('button');
    button.type = 'button';
    button.id = id.slice(1) + '-toggle'; // Not form.id: the supplier form has an input named id.
    button.textContent = label;
    button.onclick = () => {
      button.hidden = true;
      form.hidden = false;
      form.querySelector('input:not([type="hidden"])')?.focus();
    };
    form.hidden = true;
    form.before(button);
  }
}

// CAD records belong to the exact revision, just as BOM contents do.
async function showPart(id) {
  await cemShowPart(id);
  const { history } = partDetail;
  const section = document.createElement('section');
  section.id = 'sec-history';
  section.innerHTML =
    '<h3>Change history <span class="muted">Latest 100 changes; stock adjustments are listed above</span></h3>' +
    (history.length
      ? table(
          ['Time (UTC)', 'User', 'Change', ''],
          history
            .map(
              (e) =>
                `<tr><td>${esc(when(e.created))}</td><td>${esc(e.username) || '—'}</td><td>${e.details.undo_of ? '<span class="muted">Undo:</span> ' : ''}${describeChange(e)}${e.undone_by ? `<div class="muted">Undone by ${esc(e.undone_by)}</div>` : ''}</td><td>${e.can_undo ? `<button data-undo="${e.id}">Undo</button>` : ''}</td></tr>`
            )
            .join('')
        )
      : '<p class="muted">No changes recorded since the change log was added.</p>');
  $('#page-body').append(section);
  layOutPart(history.length);
  section.querySelectorAll('[data-undo]').forEach(
    (b) =>
      (b.onclick = () =>
        guard(async () => {
          if (!confirm('Undo this change? The undo is recorded in the change history.')) return;
          await save({ action: 'undo', id: Number(b.dataset.undo) });
          await refresh();
          await showPart(id);
          toast('Change undone');
        }))
  );
}
async function cadShowPart(id) {
  await inventoryShowPart(id);
  const p = state.parts.find((x) => x.id === Number(id));
  if (!p) return;
  const items = await api('/api/cad?part_id=' + id),
    editable = can(p, 'edit'),
    // Released parts: editors and administrators may still change display settings.
    detailsOnly = !editable && can(p, 'cad_details');
  const section = document.createElement('section');
  section.id = 'cad-section';
  section.innerHTML =
    '<h3>CAD mappings</h3><p class="muted">Symbol and footprint library references for KiCad. Each mapping appears as a separate choice. Libraries must be installed in KiCad.</p>' +
    (detailsOnly
      ? '<p class="callout">This part is released, but you can still change each mapping’s value, datasheet, simulation, preferred and enabled settings: use <strong>Edit settings</strong>. Its name, symbol, footprint and reference are locked; create a new revision to change those or to add or remove mappings.</p>'
      : '') +
    (items.length
      ? table(
          ['Mapping', 'Symbol', 'Footprint', 'Value', ''],
          items
            .map(
              (m) =>
                `<tr><td>${esc(m.label)} ${m.is_default ? '<span class="badge">Default</span>' : ''}${!m.enabled ? '<span class="badge">Disabled</span>' : ''}${m.exclude_from_sim ? '<span class="badge">Excluded from simulation</span>' : ''}</td><td>${esc(m.symbol)}</td><td>${esc(m.footprint) || '—'}</td><td>${esc(m.value) || '—'}</td><td>${editable ? `<button data-edit-cad="${m.id}">Edit</button> <button data-remove-cad="${m.id}">Remove</button>` : detailsOnly ? `<button data-edit-cad="${m.id}">Edit settings</button>` : ''}</td></tr>`
            )
            .join('')
        )
      : '<p>No CAD mappings yet.</p>') +
    (editable
      ? '<button id="add-cad">+ Add CAD mapping</button>'
      : detailsOnly
        ? ''
        : '<p class="muted">' +
          (p.lifecycle !== 'draft'
            ? 'Create a new revision to change CAD mappings.'
            : 'You cannot edit this draft.') +
          '</p>');
  $('#page-body').append(section);
  if (editable || detailsOnly)
    section.querySelectorAll('[data-edit-cad]').forEach(
      (b) =>
        (b.onclick = () =>
          editCad(
            id,
            items.find((m) => m.id === Number(b.dataset.editCad)),
            detailsOnly
          ))
    );
  if (editable) {
    section.querySelector('#add-cad').onclick = () => editCad(id, {});
    section.querySelectorAll('[data-remove-cad]').forEach(
      (b) =>
        (b.onclick = () =>
          guard(async () => {
            if (!confirm('Remove this draft CAD mapping?')) return;
            await save({ action: 'cad_remove', part_id: id, id: Number(b.dataset.removeCad) });
            await showPart(id);
          }))
    );
  }
}
function editCad(partId, m, detailsOnly = false) {
  open(
    detailsOnly ? 'Edit CAD mapping settings' : m.id ? 'Edit CAD mapping' : 'Add CAD mapping',
    `<form id="cad-form"><div class="grid">${field('Mapping name (e.g. Standard)', 'label', m.label, 'text', true)}${field('Symbol (e.g. Device:R)', 'symbol', m.symbol, 'text', true)}${field('Footprint (e.g. Resistor_SMD:R_0603_1608Metric)', 'footprint', m.footprint)}${field('Schematic value (blank uses internal part number)', 'value', m.value)}${field('Reference prefix (e.g. R, C or U)', 'reference', m.reference || 'U', 'text', true)}${field('Datasheet URL', 'datasheet', m.datasheet, 'url')}<label class="check"><input name="enabled" type="checkbox" ${m.enabled !== 0 ? 'checked' : ''}> Enable in KiCad</label><label class="check"><input name="exclude_from_sim" type="checkbox" ${m.exclude_from_sim ? 'checked' : ''}> Exclude from simulation</label><label class="check"><input name="is_default" type="checkbox" ${m.is_default ? 'checked' : ''}> Preferred mapping</label></div><p class="muted">Preferred mappings are listed first in Parts Manager. KiCad can select any enabled mapping; it does not automatically choose the preferred one. ${detailsOnly ? 'This part is released: its name, symbol, footprint and reference are locked.' : 'Release locks the name, symbol, footprint and reference of every mapping.'}</p><div class="actions"><button type="button" id="cancel-cad">Back to part</button><button type="submit" class="primary">Save mapping</button></div></form>`
  );
  if (detailsOnly)
    for (const name of ['label', 'symbol', 'footprint', 'reference']) {
      const input = $('#cad-form').elements[name];
      input.readOnly = true;
      input.title = 'Locked on release. Create a new revision to change it.';
      input.previousSibling.textContent += ' — locked';
    }
  $('#cancel-cad').onclick = () => guard(() => showPart(partId));
  $('#cad-form').onsubmit = (e) =>
    guard(async () => {
      e.preventDefault();
      const f = e.target,
        b = f.querySelector('[type="submit"]');
      b.disabled = true;
      try {
        await save({
          ...Object.fromEntries(new FormData(f)),
          action: 'cad_save',
          part_id: partId,
          id: m.id,
          enabled: f.elements.enabled.checked,
          exclude_from_sim: f.elements.exclude_from_sim.checked,
          is_default: f.elements.is_default.checked,
        });
        await showPart(partId);
        toast('CAD mapping saved');
      } finally {
        b.disabled = false;
      }
    });
}
function downloadKiCad(token, root) {
  const config = {
    meta: { version: 1.0 },
    name: state.settings.company_name || 'Parts Manager',
    description: 'Parts Manager CAD library',
    source: {
      type: 'REST_API',
      api_version: 'v1',
      root_url: root,
      token,
      timeout_parts_seconds: 60,
      timeout_categories_seconds: 600,
    },
  };
  const url = URL.createObjectURL(
      new Blob([JSON.stringify(config, null, 2) + '\n'], { type: 'application/json' })
    ),
    a = document.createElement('a');
  a.href = url;
  a.download = 'parts-manager.kicad_httplib';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function showKiCad() {
  const tokens = await api('/api/tokens'),
    date = (t) => new Date(t * 1000).toLocaleDateString();
  open(
    'KiCad integration',
    `<p>Add CAD mappings to draft parts, then release the parts to make them available in KiCad. Tokens can optionally include drafts.</p><p>After downloading your connection file, add it under KiCad’s <strong>Preferences → Manage Symbol Libraries</strong>. Install the referenced symbol and footprint libraries on each workstation.</p><h3>Your read-only tokens</h3>${
      tokens.length
        ? table(
            ['Name', 'Drafts', 'Expires', 'Status', ''],
            tokens
              .map((t) => {
                const live = !t.revoked && (t.expires === 0 || t.expires > Date.now() / 1000);
                return `<tr><td>${esc(t.name)}</td><td>${t.include_drafts ? 'Included' : 'Hidden'}</td><td>${t.expires === 0 ? 'Never' : esc(date(t.expires))}</td><td>${t.revoked ? 'Revoked' : live ? 'Active' : 'Expired'}</td><td>${live ? `<button data-revoke-token="${t.id}">Revoke</button>` : ''}</td></tr>`;
              })
              .join('')
          )
        : '<p>No tokens yet.</p>'
    }<h3>Create a connection</h3><form id="token-form"><div class="grid">${field('Token name (e.g. Workstation)', 'name', '', 'text', true)}${field('Expires after (days, 0 = never; max 3650)', 'days', 365, 'number', true)}${field('Library root URL', 'root_url', location.origin + '/kicad-api', 'url', true)}<label class="check"><input name="include_drafts" type="checkbox"> Include draft parts</label></div><p class="muted">Use the NAS URL reachable from your KiCad workstation. The connection file contains the token: keep it private. Use HTTPS if accessing the service over an untrusted network.</p><div class="actions"><button type="submit" class="primary">Create token</button></div></form><div id="token-result"></div>`
  );
  $('#dialog-body')
    .querySelectorAll('[data-revoke-token]')
    .forEach(
      (b) =>
        (b.onclick = () =>
          guard(async () => {
            if (!confirm('Revoke this token? KiCad connections using it will stop working.'))
              return;
            await save({ action: 'token_revoke', id: Number(b.dataset.revokeToken) });
            await showKiCad();
          }))
    );
  $('#token-form').onsubmit = (e) =>
    guard(async () => {
      e.preventDefault();
      const f = e.target,
        b = f.querySelector('button');
      const root = f.elements.root_url.value.trim().replace(/\/+$/, '');
      const u = new URL(root);
      if (
        !['http:', 'https:'].includes(u.protocol) ||
        u.username ||
        u.password ||
        u.search ||
        u.hash
      )
        throw Error(
          'Enter an http or https library root URL without credentials, query or fragment.'
        );
      b.disabled = true;
      try {
        const r = await save({
          action: 'token_create',
          name: f.elements.name.value,
          days: f.elements.days.value,
          include_drafts: f.elements.include_drafts.checked,
        });
        f.hidden = true;
        $('#token-result').innerHTML =
          `<h3>Connection ready</h3><p>This token is shown only once. Download the connection file before closing this window.</p><label class="field">Token<input readonly value="${esc(r.token)}"></label><div class="actions"><button id="download-kicad" class="primary">Download .kicad_httplib</button><button id="back-tokens">Back to tokens</button></div>`;
        $('#download-kicad').onclick = () => downloadKiCad(r.token, root);
        $('#back-tokens').onclick = () => guard(showKiCad);
      } finally {
        b.disabled = false;
      }
    });
}
$('#nav-kicad').onclick = () => guard(showKiCad);

function duplicatePart(sourceId) {
  const p = state.parts.find((x) => x.id === sourceId);
  if (!p) return;
  baseEditPart();
  $('#dialog-title').textContent = 'Duplicate ' + p.ipn;
  const form = $('#part-form');
  for (const key of [
    'mpn',
    'manufacturer',
    'description',
    'package',
    'parameters',
    'notes',
    'minimum',
  ])
    form.elements[key].value = p[key] ?? '';
  form.querySelector('[name="exclude_from_bom"][type="checkbox"]').checked = !!p.exclude_from_bom;
  form.elements.prefix_id.value = state.prefixes.some((x) => x.id === p.prefix_id && x.active)
    ? String(p.prefix_id)
    : '';
  form.elements.category.innerHTML = categoryOptions(
    form.elements.prefix_id.value,
    form.elements.prefix_id.value ? p.category : ''
  );
  form.insertAdjacentHTML(
    'afterbegin',
    '<p>A new part number will be allocated when you save, starting in Draft at revision 00. CAD mappings and BOM contents are copied from the source at save time. Review copied CAD values and BOM lines on the new part after saving. Stock, history, supplier entries and attachments start empty.</p>'
  );
  form.querySelector('[type="submit"]').textContent = 'Create duplicate';
  bindForm('#part-form', { action: 'duplicate', source_id: sourceId }, (r) =>
    showPart(Number(r.id))
  );
}

// Contract electronic manufacturers (CEMs) an assembly may be built by, each with an
// Export button that runs the CEM's script (exports.py) on the assembly's BOM and
// position file. Shown for parts with a BOM or with CEMs already listed.
async function cemShowPart(id) {
  await cadShowPart(id);
  const p = state.parts.find((x) => x.id === Number(id));
  if (!p || (!isAssembly(p) && !partDetail.cems.length)) return;
  const linked = partDetail.cems,
    available = state.cems.filter((c) => c.active && !linked.some((l) => l.id === c.id)),
    editable = can(p, 'suppliers');
  const section = document.createElement('section');
  section.id = 'sec-cem';
  section.innerHTML =
    '<h3>Assembly exports</h3><p class="muted">The CEMs (contract manufacturers) that can build this assembly. Export checks the BOM against the file marked as the position file, then produces the files in that CEM’s format.</p>' +
    (linked.length
      ? table(
          ['CEM', 'Script', ''],
          linked
            .map((l) => {
              const c = state.cems.find((x) => x.id === l.id);
              return `<tr><td>${esc(l.name)}${l.active ? '' : ' <span class="badge">Inactive</span>'}</td><td>${c?.version ? 'Version ' + c.version : '<span class="muted">No script yet</span>'}</td><td><button class="primary" data-export-cem="${l.id}">Export…</button>${editable ? ` <button data-unlink-cem="${l.id}">Remove</button>` : ''}</td></tr>`;
            })
            .join('')
        )
      : '<p class="muted">No CEMs listed yet.</p>') +
    (editable && available.length
      ? `<div class="inline"><label class="field">Add a CEM<select id="cem-choice">${available.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join('')}</select></label><button id="link-cem">Add CEM</button></div>`
      : '');
  $('#page-body').append(section);
  section
    .querySelectorAll('[data-export-cem]')
    .forEach((b) => (b.onclick = () => guard(() => exportFor(p, Number(b.dataset.exportCem)))));
  section.querySelectorAll('[data-unlink-cem]').forEach(
    (b) =>
      (b.onclick = () =>
        guard(async () => {
          await save({ action: 'cem_unlink', part_id: p.id, cem_id: Number(b.dataset.unlinkCem) });
          await showPart(id);
        }))
  );
  if ($('#link-cem'))
    $('#link-cem').onclick = () =>
      guard(async () => {
        await save({ action: 'cem_link', part_id: p.id, cem_id: Number($('#cem-choice').value) });
        await showPart(id);
      });
}
function postExport(body) {
  return fetch('/api/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Parts-Request': '1' },
    body: JSON.stringify(body),
  });
}
// The result of a preview: problems that stop the export, or the report and the files
// with the start of each text file.
function exportResult(r) {
  if (r.problems)
    return `<p class="callout warn">The export cannot run yet. Fix these, then try again:</p><ul>${r.problems.map((x) => `<li><pre class="code">${esc(x)}</pre></li>`).join('')}</ul>`;
  return `${r.report.length ? `<h3>Report</h3><ul>${r.report.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}<h3>Files in ${esc(r.name)}</h3>${r.files.map((f) => `<details><summary><span class="mono">${esc(f.path)}</span> <span class="muted">${f.size.toLocaleString()} bytes</span></summary>${f.preview === null ? '<p class="muted">Not text, or a zip: download to see it.</p>' : `<pre class="code">${esc(f.preview)}</pre>`}</details>`).join('')}`;
}
async function preview(body) {
  const r = await postExport({ ...body, preview: true });
  if (r.status === 401) location.replace('/login');
  const d = await r.json();
  if (!r.ok && !d.problems) throw Error(d.error || 'Export failed');
  return d;
}
async function exportFor(p, cemId) {
  const cem = state.cems.find((c) => c.id === cemId),
    body = { part: p.ipn, cem_id: cemId },
    result = await preview(body);
  open(
    `Export ${p.ipn} for ${cem.name}`,
    `${exportResult(result)}<div class="actions"><button type="button" id="back-to-part">Back to part</button>${result.problems ? '' : '<button type="button" class="primary" id="download-export">Download zip</button>'}</div><p class="muted">Downloads are recorded in the part’s change history, with the script version and a checksum of each file.</p>`
  );
  $('#back-to-part').onclick = () => guard(() => showPart(p.id));
  if ($('#download-export'))
    $('#download-export').onclick = () =>
      guard(async () => {
        const r = await postExport(body);
        if (!r.ok) throw Error((await r.json()).error || 'Export failed');
        const url = URL.createObjectURL(await r.blob()),
          a = document.createElement('a');
        a.href = url;
        a.download = result.name;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        toast('Export downloaded');
      });
}

// Administration: CEMs and their export scripts.
function renderCems() {
  $('#title').textContent = 'CEMs';
  $('#section-label').textContent = 'ADMINISTRATION';
  $('#create').hidden = false;
  $('#create').textContent = '+ Add CEM';
  $('#content').innerHTML = state.cems.length
    ? table(
        ['CEM', 'Export script', 'Notes', 'Status'],
        state.cems
          .map(
            (c) =>
              `<tr><td><button class="part-link" data-cem="${c.id}">${esc(c.name)}</button></td><td>${c.version ? 'Version ' + c.version : '<span class="muted">None yet</span>'}</td><td>${esc(c.notes)}</td><td>${c.active ? 'Active' : 'Inactive'}</td></tr>`
          )
          .join('')
      )
    : '<div class="empty"><h2>No CEMs yet</h2><p>Add the contract manufacturers that assemble your boards, such as JLCPCB, with a script for each one’s BOM and placement files.</p></div>';
  $('#content')
    .querySelectorAll('[data-cem]')
    .forEach((b) => (b.onclick = () => guard(() => editCem(Number(b.dataset.cem)))));
}
async function editCem(id) {
  const c = id ? await api('/api/cem?id=' + id) : { active: 1, versions: [], source: '' },
    assemblies = state.parts.filter(isAssembly);
  open(
    id ? 'CEM: ' + c.name : 'Add CEM',
    `<form id="cem-form"><div class="grid">${field('Name (e.g. JLCPCB)', 'name', c.name, 'text', true)}${selectField(
      'Status',
      'active',
      [
        [1, 'Active'],
        [0, 'Inactive'],
      ],
      c.active
    )}${area('Notes', 'notes', c.notes)}</div><div class="actions"><button type="submit" class="primary">Save CEM</button></div></form>` +
      (id
        ? `<h3>Export script</h3><p class="muted">A Starlark script (a small, Python-like language that can only compute: it cannot read files or reach the network) defining <code>export(data)</code>. See docs/exports.md. Saving keeps every earlier version.</p><textarea id="cem-source" class="code-editor" spellcheck="false">${esc(c.source)}</textarea><div class="inline"><label class="field">Load from a file<input type="file" id="cem-file" accept=".star,.py,.txt"></label></div><div class="inline"><label class="field">Test on an assembly<select id="cem-test-part">${assemblies.map((p) => `<option value="${esc(p.ipn)}">${esc(p.ipn)} — ${esc(p.description)}</option>`).join('')}</select></label><button type="button" id="cem-test">Test script</button><button type="button" class="primary" id="cem-save-script">Save as version ${(c.versions[0]?.version || 0) + 1}</button></div><div id="cem-test-result"></div><h3>Versions</h3>${c.versions.length ? table(['Version', 'Saved (UTC)', 'By'], c.versions.map((v) => `<tr><td>${v.version}</td><td>${esc(when(v.created))}</td><td>${esc(v.username) || '—'}</td></tr>`).join('')) : '<p class="muted">No script saved yet.</p>'}`
        : '')
  );
  bindForm('#cem-form', { action: 'cem', ...(id ? { id } : {}) }, (r) => editCem(r.id));
  if (!id) return;
  $('#cem-file').onchange = async (e) => {
    const f = e.target.files[0];
    if (f) $('#cem-source').value = await f.text();
  };
  $('#cem-test').onclick = () =>
    guard(async () => {
      if (!$('#cem-test-part').value) throw Error('Add a BOM to an assembly first.');
      $('#cem-test-result').innerHTML = '<p class="muted">Running…</p>';
      const r = await preview({
        part: $('#cem-test-part').value,
        cem_id: id,
        source: $('#cem-source').value,
      });
      $('#cem-test-result').innerHTML = exportResult(r);
    });
  $('#cem-save-script').onclick = () =>
    guard(async () => {
      await save({ action: 'cem_script', cem_id: id, source: $('#cem-source').value });
      await refresh();
      await editCem(id);
      toast('Script saved');
    });
}
$('#nav-cems').onclick = () => {
  view = 'cems';
  render();
};
