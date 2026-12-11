export const TOKEN = document.querySelector('meta[name="xueji-token"]')?.content || '';
export const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
export const CHUNK_SIZE = 60;
export const PAGE_SIZE = 120;

export const state = {
  boot: null,
  nav: { kind: 'all' }, // all | continue | favorites | milk | duplicates | mobile_share | source | collection | tag
  lastSourceNav: null, // remembers latest source/folder for duplicate-scope toggle
  scrollMemory: new Map(),
  videos: [],
  folders: [],
  totalVideos: 0,
  hasMore: false,
  loadingMore: false,
  listQueryParams: null,
  scopedTags: null,
  showAllTags: false,
  favTreeMode: localStorage.getItem('xj_fav_tree') === '1',
  catalogItems: [],
  nodeByKey: new Map(),
  renderedCount: 0,
  chunkObserver: null,
  dragVideoId: null,
  share: null,
  selected: new Set(), // 'v:<id>' or 'f:<sid>:<rel>'
  prevSelected: new Set(),
  lastSelectedKey: null,
  viewMode: localStorage.getItem('xj_view') || 'grid',
  theme: localStorage.getItem('xj_theme') || 'light',
  q: '',
  filterState: '',
  sort: 'name',
  drawerOpen: false,
  detailVideoId: null,
  drawerDirty: false,
  drawerSaveFn: null,
  coverBust: 0,
  coverVersions: new Map(),
  expandedSources: new Set(),
  expandedFolders: new Set(),
  milk: {
    year: new Date().getFullYear(),
    month: null,
    date: null,
    videoFilter: null,
    tab: 'timeline',
    q: '',
    sort: 'count',
    data: null,
    sig: null,
  },
  dup: {
    precision: 'seconds',
    same_resolution: true,
    all: true,
    groups: [],
    missingMediaCount: 0,
    checked: new Set(),
    sizeById: new Map(),
    delBtn: null,
  },
  tasks: { scan: false, thumbs: false, move: false },
  reqSeq: { catalog: 0, detail: 0, milk: 0, dup: 0 },
  aborts: { catalog: null, detail: null, milk: null, dup: null },
};

export const $ = id => document.getElementById(id);

export const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

export function toast(text, err = false) {
  const t = el('div', 'toast' + (err ? ' err' : ''), text);
  $('toasts').append(t);
  setTimeout(() => t.remove(), err ? 4200 : 2800);
}

export async function api(op, params = {}, { signal } = {}) {
  const res = await fetch('/api', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-XueJi-Token': TOKEN },
    body: JSON.stringify({ ...params, op }),
    signal,
  });
  const data = await res.json().catch(() => ({ error: `请求失败 (${res.status})` }));
  if (!res.ok) throw new Error(data.error || '操作失败');
  return data;
}

export function runAction(fn) {
  Promise.resolve().then(fn).catch(err => {
    if (err && err.name === 'AbortError') return;
    toast(err?.message || '操作失败', true);
  });
}

export function nextAbortSignal(slot) {
  if (state.aborts[slot]) {
    try { state.aborts[slot].abort(); } catch (_) {}
  }
  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
  state.aborts[slot] = ctrl;
  state.reqSeq[slot] += 1;
  return { seq: state.reqSeq[slot], signal: ctrl?.signal };
}

export function navScrollKey(nav = state.nav) {
  if (nav.kind === 'source') return `source:${nav.source_id}:${nav.folder || ''}`;
  if (nav.kind === 'favorites') return `fav:${nav.source_id || ''}:${nav.folder || ''}`;
  if (nav.kind === 'collection') return `col:${nav.collection_id}`;
  if (nav.kind === 'tag') return `tag:${nav.tag}`;
  return nav.kind;
}

export function fmtDur(sec) {
  if (!sec || sec <= 0) return '';
  const s = Math.floor(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${m}:${String(r).padStart(2, '0')}`;
}

export function fmtBytes(bytes) {
  const n = Math.max(0, Number(bytes || 0));
  if (n >= 1099511627776) return (n / 1099511627776).toFixed(2) + ' TB';
  if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
  if (n >= 1024) return Math.round(n / 1024) + ' KB';
  return Math.round(n) + ' B';
}

export function fmtSize(bytes) {
  const n = Number(bytes || 0);
  if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
  return Math.max(1, Math.round(n / 1024)) + ' KB';
}

export function fmtRes(w, h) {
  if (!w || !h) return '';
  const m = Math.min(w, h);
  if (m >= 2100) return '4K';
  if (m >= 1400) return '2K';
  if (m >= 1000) return '1080p';
  if (m >= 700) return '720p';
  return `${w}×${h}`;
}

export function coverUrl(vid) {
  const ver = state.coverVersions.get(vid) ?? state.coverBust;
  return `/cover/${vid}` + (ver ? `?v=${ver}` : '');
}

export function bumpCovers(videoIds = null) {
  if (Array.isArray(videoIds) && videoIds.length > 0) {
    const stamp = Date.now();
    for (const vid of videoIds) state.coverVersions.set(Number(vid), stamp);
  } else {
    state.coverBust += 1;
    state.coverVersions.clear();
  }
}

export function refreshCoverElements(videoIds = null) {
  const idSet = Array.isArray(videoIds) && videoIds.length > 0 ? new Set(videoIds.map(Number)) : null;
  for (const img of document.querySelectorAll('img[src*="/cover/"]')) {
    const match = img.getAttribute('src')?.match(/\/cover\/(\d+)/);
    if (!match) continue;
    const vid = Number(match[1]);
    if (!idSet || idSet.has(vid)) {
      img.src = coverUrl(vid);
    }
  }
}

export function toLocalInputValue(d = new Date()) {
  const pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function applyTheme(t) {
  state.theme = t === 'dark' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', state.theme);
  $('themeBtn').textContent = state.theme === 'dark' ? '☀️' : '🌙';
  localStorage.setItem('xj_theme', state.theme);
  try { window.pywebview?.api?.set_theme?.(state.theme); } catch (_) {}
}

export function applyViewMode(m) {
  state.viewMode = m === 'list' ? 'list' : 'grid';
  $('viewGridBtn').classList.toggle('active', state.viewMode === 'grid');
  $('viewListBtn').classList.toggle('active', state.viewMode === 'list');
  localStorage.setItem('xj_view', state.viewMode);
}

export function hideCtx() {
  $('ctxMenu').classList.remove('open');
}

document.addEventListener('click', hideCtx);

export function showCtx(x, y, items) {
  const m = $('ctxMenu');
  m.replaceChildren();
  for (const it of items) {
    if (it === 'sep') { m.append(el('div', 'ctx-sep')); continue; }
    const b = el('button', 'ctx-item' + (it.danger ? ' danger' : ''));
    b.type = 'button';
    b.textContent = it.label;
    b.onclick = () => { hideCtx(); runAction(it.fn); };
    m.append(b);
  }
  m.classList.add('open');
  const rect = m.getBoundingClientRect();
  m.style.left = Math.max(8, Math.min(window.innerWidth - rect.width - 8, x)) + 'px';
  m.style.top = Math.max(8, Math.min(window.innerHeight - rect.height - 8, y)) + 'px';
}

export function appendSafeSvg(host, svgText) {
  host.replaceChildren();
  if (!svgText) return;
  try {
    const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
    const root = doc.documentElement;
    if (root && root.nodeName.toLowerCase() === 'svg' && !doc.querySelector('parsererror')) {
      host.append(document.importNode(root, true));
    }
  } catch (_) {}
}

export function copyText(text, label) {
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(() => toast(`已复制${label}`)).catch(() => toast(`复制失败：${text}`, true));
  } else {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.append(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
    toast(`已复制${label}`);
  }
}
