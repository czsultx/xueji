import {
  $, CHUNK_SIZE, PAGE_SIZE, api, applyTheme, applyViewMode, bumpCovers, coverUrl, el,
  fmtBytes, fmtDur, fmtRes, fmtSize, navScrollKey, nextAbortSignal, refreshCoverElements,
  runAction, showCtx, state, toast,
} from './modules/core.js';
import {
  confirmModal, infoModal, initModals, isModalOpen, openBackupModal, openIncrementalScanModal,
  openMilkModal, openModal, openMoveSourceModal, openSourceModal, openTagPickerModal, promptModal,
} from './modules/modals.js';
import { initMilk, loadMilkView, openVideoMilkTimeline } from './modules/milk.js';
import { initDuplicates, loadDuplicatesView } from './modules/duplicates.js';
import { initShare, loadShareView, syncShareIndicator } from './modules/share.js';

let appendChunkRef = null;
let fetchNextPageRef = null;

function disconnectChunkObserver() {
  if (state.chunkObserver) {
    state.chunkObserver.disconnect();
    state.chunkObserver = null;
  }
}

/* ---------- Sidebar Rendering ---------- */
function renderSidebarTags() {
  const tagWrap = $('tagNav');
  if (!tagWrap) return;
  tagWrap.replaceChildren();
  const isScoped = state.nav.kind === 'source' && Array.isArray(state.scopedTags);
  const list = isScoped ? state.scopedTags : (state.boot?.tags || []);
  const titleEl = $('tagSecTitle');
  if (titleEl) {
    if (isScoped) {
      const src = state.boot?.sources.find(x => x.id === state.nav.source_id);
      titleEl.textContent = src ? `标签 · ${src.name}` : '标签';
    } else {
      titleEl.textContent = `标签${list.length ? ` (${list.length})` : ''}`;
    }
  }
  const visible = state.showAllTags ? list : list.slice(0, 36);
  for (const t of visible) {
    const active = state.nav.kind === 'tag' && state.nav.tag === t.tag;
    const p = el('button', 'tag-pill' + (active ? ' active' : ''), `#${t.tag} · ${t.count}`);
    p.type = 'button';
    p.onclick = () => navigate({ kind: 'tag', tag: t.tag });
    tagWrap.append(p);
  }
  if (list.length > 36) {
    const toggle = el('button', 'tag-toggle-btn', state.showAllTags ? '收起标签' : `展开全部 (${list.length})`);
    toggle.type = 'button';
    toggle.onclick = () => { state.showAllTags = !state.showAllTags; renderSidebarTags(); };
    tagWrap.append(toggle);
  }
}

function renderSidebar() {
  const b = state.boot;
  if (!b) return;
  $('badgeAll').textContent = b.counts.total;
  $('badgeContinue').textContent = b.counts.continue_watching ?? 0;
  $('badgeFav').textContent = b.counts.favorites_total ?? b.counts.favorites;
  $('badgeMilk').textContent = b.counts.milk_year ?? 0;
  syncShareIndicator();

  for (const btn of document.querySelectorAll('.sidebar .nav-item[data-nav]')) {
    btn.classList.toggle('active', btn.dataset.nav === state.nav.kind);
  }

  const srcWrap = $('sourceNav');
  srcWrap.replaceChildren();
  for (const s of b.sources) {
    const folders = b.folders_by_source[String(s.id)] || [];
    const row = el('div', 'nav-tree-row');
    const caret = el('button', 'nav-caret', folders.length ? (state.expandedSources.has(s.id) ? '▾' : '▸') : '');
    caret.type = 'button';
    caret.onclick = e => {
      e.stopPropagation();
      if (!folders.length) return;
      state.expandedSources.has(s.id) ? state.expandedSources.delete(s.id) : state.expandedSources.add(s.id);
      renderSidebar();
    };
    const item = el('button', 'nav-item' + (state.nav.kind === 'source' && state.nav.source_id === s.id && !state.nav.folder ? ' active' : ''));
    item.type = 'button';
    item.append(el('span', 'nav-ico', '💿'), el('span', 'nav-lbl', s.name), el('span', 'nav-badge', String(s.count)));
    item.onclick = () => navigate({ kind: 'source', source_id: s.id, folder: '' });
    item.oncontextmenu = e => {
      e.preventDefault();
      showCtx(e.clientX, e.clientY, [
        { label: '⚡ 扫描新增 / 指定文件夹…', fn: () => openIncrementalScanModal(s) },
        { label: '🔄 全量扫描目录', fn: () => startScan(s.id) },
        { label: '🖼 补充视频封面', fn: () => startThumbs({ source_id: s.id }) },
        'sep',
        { label: '📦 移动资料源…', fn: () => openMoveSourceModal(s) },
        { label: '✎ 编辑资料源 / 路径…', fn: () => openSourceModal(s) },
        'sep',
        { label: '🗑 移除资料源存档…', danger: true, fn: () => deleteSource(s) },
      ]);
    };
    row.append(caret, item);
    srcWrap.append(row);

    if (folders.length && state.expandedSources.has(s.id)) {
      const byParent = new Map();
      for (const f of folders) {
        if (!byParent.has(f.parent)) byParent.set(f.parent, []);
        byParent.get(f.parent).push(f);
      }
      const renderBranch = (parentPath, container) => {
        const kids = (byParent.get(parentPath) || []).slice().sort((a, c) => (Number(c.pinned) - Number(a.pinned)) || (c.favorite - a.favorite));
        for (const f of kids) {
          const sub = byParent.get(f.path) || [];
          const key = `${s.id}:${f.path}`;
          const fRow = el('div', 'nav-tree-row');
          const fCaret = el('button', 'nav-caret', sub.length ? (state.expandedFolders.has(key) ? '▾' : '▸') : '');
          fCaret.type = 'button';
          fCaret.onclick = e => {
            e.stopPropagation();
            if (!sub.length) return;
            state.expandedFolders.has(key) ? state.expandedFolders.delete(key) : state.expandedFolders.add(key);
            renderSidebar();
          };
          const active = state.nav.kind === 'source' && state.nav.source_id === s.id && state.nav.folder === f.path;
          const fb = el('button', 'nav-item nav-folder-item' + (active ? ' active' : ''));
          fb.type = 'button';
          const prefix = (f.pinned ? '📌 ' : '') + (f.favorite ? `♥${f.favorite} ` : '');
          fb.append(el('span', 'nav-ico', '📁'), el('span', 'nav-lbl', prefix + f.name));
          fb.onclick = () => openFolderNav(s.id, f.path);
          fb.oncontextmenu = e => {
            e.preventDefault();
            showCtx(e.clientX, e.clientY, [
              { label: '📂 打开文件夹', fn: () => openFolderNav(s.id, f.path) },
              { label: '🔄 仅扫描此文件夹', fn: () => startFoldersScan(s.id, [f.path]) },
              { label: '⚡ 发现新增子文件夹…', fn: () => openIncrementalScanModal(s, f.path) },
            ]);
          };
          fRow.append(fCaret, fb);
          container.append(fRow);
          if (sub.length && state.expandedFolders.has(key)) {
            const subBox = el('div', 'nav-children open');
            renderBranch(f.path, subBox);
            container.append(subBox);
          }
        }
      };
      const box = el('div', 'nav-children open');
      renderBranch('', box);
      srcWrap.append(box);
    }
  }

  const colWrap = $('colNav');
  colWrap.replaceChildren();
  for (const c of b.collections) {
    const btn = el('button', 'nav-item' + (state.nav.kind === 'collection' && state.nav.collection_id === c.id ? ' active' : ''));
    btn.type = 'button';
    btn.append(el('span', 'nav-ico', '📚'), el('span', 'nav-lbl', c.name), el('span', 'nav-badge', String(c.count)));
    btn.onclick = () => navigate({ kind: 'collection', collection_id: c.id });
    btn.oncontextmenu = e => {
      e.preventDefault();
      showCtx(e.clientX, e.clientY, [
        { label: '✎ 重命名专题…', fn: async () => {
          const val = await promptModal('重命名专题', '', c.name, '输入专题名称');
          if (val && val.trim()) { await api('collection_rename', { collection_id: c.id, name: val.trim() }); await refreshAll({ preserveScroll: true }); }
        }},
        { label: '🗑 删除专题…', danger: true, fn: async () => {
          if (await confirmModal('删除专题', `删除「${c.name}」？视频原文件和存档都会保留。`, '删除', true)) {
            await api('collection_delete', { collection_id: c.id });
            if (state.nav.kind === 'collection' && state.nav.collection_id === c.id) state.nav = { kind: 'all' };
            await refreshAll();
          }
        }},
      ]);
    };
    colWrap.append(btn);
  }

  renderSidebarTags();
}

/* ---------- Topbar Breadcrumbs ---------- */
function canNavigateUp() {
  if (state.nav.kind === 'source' && state.nav.folder) return true;
  if (state.nav.kind === 'favorites' && state.favTreeMode && state.nav.source_id != null) return true;
  return false;
}

function renderTopbar() {
  const crumbs = $('crumbs');
  crumbs.replaceChildren();
  const isCatalog = !['milk', 'duplicates', 'mobile_share'].includes(state.nav.kind);
  $('catalogControls').style.display = isCatalog ? 'flex' : 'none';
  $('sortSelect').style.display = (state.nav.kind === 'collection' || state.nav.kind === 'continue') ? 'none' : '';
  $('upBtn').disabled = !canNavigateUp();

  const pushCrumb = (label, fn, isCur = false) => {
    if (crumbs.childElementCount) crumbs.append(el('span', 'crumb-sep', '/'));
    const b = el('button', 'crumb' + (isCur ? ' current' : ''), label);
    b.type = 'button';
    if (fn) b.onclick = fn;
    crumbs.append(b);
  };

  if (state.nav.kind === 'all') pushCrumb('全部视频', null, true);
  else if (state.nav.kind === 'continue') pushCrumb('⏱ 继续观看', null, true);
  else if (state.nav.kind === 'favorites') {
    if (state.favTreeMode && state.nav.source_id != null) {
      const src = state.boot?.sources.find(x => x.id === state.nav.source_id);
      const parts = state.nav.folder ? state.nav.folder.split('/') : [];
      pushCrumb('♥ 我喜欢的', () => navigate({ kind: 'favorites' }), false);
      pushCrumb(src?.name || '资料源', parts.length ? () => navigate({ kind: 'favorites', source_id: state.nav.source_id, folder: '' }) : null, parts.length === 0);
      parts.forEach((seg, idx) => {
        const sub = parts.slice(0, idx + 1).join('/');
        const isLast = idx === parts.length - 1;
        pushCrumb(seg, isLast ? null : () => navigate({ kind: 'favorites', source_id: state.nav.source_id, folder: sub }), isLast);
      });
    } else {
      pushCrumb('♥ 我喜欢的', null, true);
    }
  }
  else if (state.nav.kind === 'milk') pushCrumb('🥛 牛奶记录与统计', null, true);
  else if (state.nav.kind === 'duplicates') pushCrumb('✨ 视频查重', null, true);
  else if (state.nav.kind === 'mobile_share') pushCrumb('📱 手机连接与局域网共享', null, true);
  else if (state.nav.kind === 'tag') pushCrumb('# ' + state.nav.tag, null, true);
  else if (state.nav.kind === 'collection') {
    const col = state.boot?.collections.find(x => x.id === state.nav.collection_id);
    pushCrumb('专题', () => navigate({ kind: 'all' }));
    pushCrumb(col?.name || '专题', null, true);
  } else if (state.nav.kind === 'source') {
    const src = state.boot?.sources.find(x => x.id === state.nav.source_id);
    const parts = state.nav.folder ? state.nav.folder.split('/') : [];
    pushCrumb(src?.name || '资料源', parts.length ? () => navigate({ kind: 'source', source_id: state.nav.source_id, folder: '' }) : null, parts.length === 0);
    parts.forEach((seg, idx) => {
      const sub = parts.slice(0, idx + 1).join('/');
      const isLast = idx === parts.length - 1;
      pushCrumb(seg, isLast ? null : () => openFolderNav(state.nav.source_id, sub), isLast);
    });
  }
}

/* ---------- Selection Helpers (O(Delta) DOM diffing) ---------- */
function selectedVideoIds() {
  return [...state.selected].filter(k => k.startsWith('v:')).map(k => Number(k.slice(2)));
}

function selectedFolders() {
  const out = [];
  for (const k of state.selected) {
    if (k.startsWith('f:')) {
      const rest = k.slice(2);
      const idx = rest.indexOf(':');
      const rel = rest.slice(idx + 1);
      if (rel) out.push({ source_id: Number(rest.slice(0, idx)), relative_path: rel });
    }
  }
  return out;
}

function updateSelectionUI() {
  const count = state.selected.size;
  $('selCount').textContent = `已选 ${count} 项`;
  const showBar = count > 0 && !['milk', 'duplicates', 'mobile_share'].includes(state.nav.kind);
  $('selBar').classList.toggle('show', showBar);
  const vids = selectedVideoIds();
  const colRem = $('selColRemoveBtn');
  if (colRem) colRem.style.display = (state.nav.kind === 'collection' && vids.length > 0) ? '' : 'none';

  for (const key of state.prevSelected) {
    if (!state.selected.has(key)) {
      state.nodeByKey.get(key)?.classList.remove('selected');
    }
  }
  for (const key of state.selected) {
    if (!state.prevSelected.has(key)) {
      state.nodeByKey.get(key)?.classList.add('selected');
    }
  }
  state.prevSelected = new Set(state.selected);

  if (vids.length === 1 && state.drawerOpen && vids[0] !== state.detailVideoId) {
    loadDetailDrawer(vids[0]);
  }
}

function handleSelect(key, e) {
  const allKeys = state.catalogItems.map(it => it.key);
  if (e?.shiftKey && state.lastSelectedKey && allKeys.includes(state.lastSelectedKey)) {
    const a = allKeys.indexOf(state.lastSelectedKey);
    const b = allKeys.indexOf(key);
    const [lo, hi] = a < b ? [a, b] : [b, a];
    if (!e.ctrlKey && !e.metaKey) state.selected.clear();
    for (let i = lo; i <= hi; i++) state.selected.add(allKeys[i]);
  } else if (e?.ctrlKey || e?.metaKey) {
    state.selected.has(key) ? state.selected.delete(key) : state.selected.add(key);
    state.lastSelectedKey = key;
  } else {
    state.selected.clear();
    state.selected.add(key);
    state.lastSelectedKey = key;
  }
  updateSelectionUI();
}

function buildProgressStrip(pos, dur) {
  if (!dur || dur <= 0 || !pos || pos <= 0) return null;
  const ratio = Math.max(0, Math.min(1, pos / dur));
  const pct = Math.max(2, Math.min(100, Math.round(ratio * 100)));
  const done = ratio >= 0.96 || (dur - pos) <= 3;
  const wrap = el('div', 'cover-progress');
  const fill = el('div', 'cover-progress-fill' + (done ? ' done' : ''));
  fill.style.width = pct + '%';
  wrap.append(fill);
  return wrap;
}

async function moveCollectionItem(vid, direction) {
  if (state.nav.kind !== 'collection') return;
  await api('collection_move', { collection_id: state.nav.collection_id, video_id: vid, direction });
  await loadCatalog({ preserveScroll: true, preserveSelection: true });
}

async function removeFromCurrentCollection(ids) {
  if (state.nav.kind !== 'collection' || !ids.length) return;
  await api('collection_remove', { collection_id: state.nav.collection_id, ids });
  toast(`已从专题移出 ${ids.length} 个视频`);
  await refreshAll({ preserveScroll: true });
}

async function reorderCollectionDrag(fromVid, toVid) {
  if (state.nav.kind !== 'collection' || fromVid === toVid) return;
  const ids = state.videos.map(v => v.id);
  const fromIdx = ids.indexOf(fromVid);
  const toIdx = ids.indexOf(toVid);
  if (fromIdx < 0 || toIdx < 0) return;
  ids.splice(fromIdx, 1);
  ids.splice(toIdx, 0, fromVid);
  await api('collection_reorder', { collection_id: state.nav.collection_id, ids });
  await loadCatalog({ preserveScroll: true, preserveSelection: true });
}

async function restoreStageScroll(targetTop) {
  const stage = $('stage');
  if (!stage || targetTop <= 0) {
    if (stage) stage.scrollTop = 0;
    return;
  }
  for (let i = 0; i < 40 && stage.scrollHeight < targetTop + stage.clientHeight; i++) {
    if (state.renderedCount < state.catalogItems.length && appendChunkRef) {
      appendChunkRef();
    } else if (state.hasMore && fetchNextPageRef) {
      const fetched = await fetchNextPageRef();
      if (!fetched) break;
    } else {
      break;
    }
  }
  stage.scrollTop = targetTop;
}

/* ---------- Catalog Rendering (Server Pagination + Chunked Batching) ---------- */
async function loadCatalog({ preserveScroll = false, preserveSelection = false, restoreScroll = false } = {}) {
  const { seq, signal } = nextAbortSignal('catalog');
  const prevScroll = $('stage').scrollTop;
  const prevSel = preserveSelection ? new Set(state.selected) : new Set();

  const baseParams = {
    q: state.q,
    state: state.filterState,
    sort: state.sort,
  };
  if (state.nav.kind === 'source') {
    baseParams.source_id = state.nav.source_id;
    baseParams.folder = state.nav.folder || '';
    state.lastSourceNav = { source_id: state.nav.source_id, folder: state.nav.folder || '' };
  } else if (state.nav.kind === 'continue') {
    baseParams.continue_watching = true;
  } else if (state.nav.kind === 'favorites') {
    baseParams.favorite = true;
    if (state.favTreeMode) {
      baseParams.favorite_tree = true;
      if (state.nav.source_id != null) baseParams.source_id = state.nav.source_id;
      if (state.nav.folder) baseParams.folder = state.nav.folder;
    }
  } else if (state.nav.kind === 'collection') {
    baseParams.collection_id = state.nav.collection_id;
  } else if (state.nav.kind === 'tag') {
    baseParams.tag = state.nav.tag;
  }
  state.listQueryParams = baseParams;

  let data;
  try {
    data = await api('list', { ...baseParams, limit: PAGE_SIZE, offset: 0 }, { signal });
  } catch (err) {
    if (err?.name === 'AbortError') return;
    toast(err?.message || '加载列表失败', true);
    return;
  }
  if (seq !== state.reqSeq.catalog) return;

  state.videos = data.videos || [];
  state.folders = data.folders || [];
  state.totalVideos = data.total_videos ?? state.videos.length;
  state.hasMore = Boolean(data.has_more);
  state.loadingMore = false;
  state.scopedTags = state.nav.kind === 'source' && Array.isArray(data.tags) ? data.tags : null;
  renderSidebarTags();

  state.selected.clear();
  if (preserveSelection && prevSel.size) {
    const validKeys = new Set([
      ...state.folders.map(f => `f:${f.source_id}:${f.relative_path}`),
      ...state.videos.map(v => `v:${v.id}`),
    ]);
    for (const k of prevSel) if (validKeys.has(k)) state.selected.add(k);
  }
  state.prevSelected.clear();
  renderCatalog();
  updateSelectionUI();

  if (preserveScroll) {
    await restoreStageScroll(prevScroll);
  } else if (restoreScroll) {
    const saved = state.scrollMemory.get(navScrollKey());
    if (saved != null) await restoreStageScroll(saved);
  } else {
    $('stage').scrollTop = 0;
  }
}

function renderCatalog() {
  disconnectChunkObserver();
  appendChunkRef = null;
  fetchNextPageRef = null;
  state.nodeByKey.clear();
  state.prevSelected.clear();
  const stage = $('stage');
  stage.replaceChildren();

  const meta = el('div', 'stage-meta');
  const summaryParts = [];
  if (state.folders.length) summaryParts.push(`${state.folders.length} 个${state.folders[0]?.kind === 'source' ? '资料盘' : '文件夹'}`);
  summaryParts.push(`${state.totalVideos.toLocaleString()} 个视频`);
  if (state.nav.kind === 'collection') summaryParts.push('按专题顺序排列（可拖拽卡片或点上下按钮调整顺序）');
  else if (state.nav.kind === 'continue') summaryParts.push('按最近观看排序 · 双击立即续播');
  meta.append(el('span', '', summaryParts.join(' · ')));

  const metaRight = el('div', 'fav-mode-bar');
  if (state.nav.kind === 'favorites') {
    const treeBtn = el('button', 'btn sm ' + (state.favTreeMode ? 'primary' : 'subtle'), state.favTreeMode ? '📁 按盘/目录分层' : '📃 全部平铺');
    treeBtn.type = 'button';
    treeBtn.title = '切换“我喜欢的”分层目录 / 平铺视图';
    treeBtn.onclick = () => {
      state.favTreeMode = !state.favTreeMode;
      localStorage.setItem('xj_fav_tree', state.favTreeMode ? '1' : '0');
      navigate({ kind: 'favorites' });
    };
    metaRight.append(treeBtn);
  }
  metaRight.append(el('span', '', '双击播放 · 右键更多操作 · 方向键/Ctrl/Shift 选择'));
  meta.append(metaRight);
  stage.append(meta);

  state.catalogItems = [
    ...state.folders.map(f => ({ kind: 'folder', key: `f:${f.source_id}:${f.relative_path}`, data: f })),
    ...state.videos.map((v, idx) => ({ kind: 'video', key: `v:${v.id}`, data: v, videoIndex: idx })),
  ];
  state.renderedCount = 0;

  if (!state.catalogItems.length && !state.hasMore) {
    const noSources = !(state.boot?.sources?.length);
    const isContinue = state.nav.kind === 'continue';
    const box = el('div', 'empty-state');
    box.append(
      el('div', 'empty-ico', isContinue ? '⏱' : (noSources ? '💿' : '🎞️')),
      el('h3', '', isContinue ? '暂时没有正在观看的视频' : (noSources ? '让视频资料，有迹可循' : '这里还没有匹配的视频')),
      el('p', '', isContinue
        ? '播放任意视频并留下观看进度后，会自动出现在这里方便一键续播。'
        : (noSources ? '添加一块硬盘或本地视频文件夹，扫描一次后，断开硬盘也能随时离线浏览与整理。' : '试试清空搜索条件、切换分类，或接入硬盘后扫描更新目录。')),
    );
    if (noSources && !isContinue) {
      const b = el('button', 'btn primary', '＋ 添加第一个资料源');
      b.type = 'button';
      b.onclick = () => openSourceModal();
      box.append(b);
    }
    stage.append(box);
    return;
  }

  const isList = state.viewMode === 'list';
  let container;
  if (isList) {
    container = el('div', 'list-table');
    const head = el('div', 'list-row head');
    head.append(el('span', '', '封面'), el('span', '', '名称 / 路径'), el('span', '', '标签'), el('span', '', '状态'), el('span', '', '喜欢 / 牛奶'), el('span', '', state.nav.kind === 'collection' ? '专题顺序' : '资料源'));
    container.append(head);
  } else {
    container = el('div', 'grid');
  }
  stage.append(container);

  const sentinel = el('div', 'load-more-bar');
  sentinel.style.display = 'none';
  const sentinelText = el('span', '');
  const loadMoreBtn = el('button', 'btn sm subtle', '立即加载更多');
  loadMoreBtn.type = 'button';
  sentinel.append(sentinelText, loadMoreBtn);
  stage.append(sentinel);

  const syncSentinel = () => {
    const totalCount = state.folders.length + Math.max(state.totalVideos, state.videos.length);
    if (state.renderedCount < state.catalogItems.length || state.hasMore) {
      sentinel.style.display = 'flex';
      sentinelText.textContent = state.loadingMore
        ? `正在加载更多… (${state.renderedCount.toLocaleString()} / ${totalCount.toLocaleString()})`
        : `已加载 ${state.renderedCount.toLocaleString()} / ${totalCount.toLocaleString()} 项 · 下拉自动补齐`;
    } else {
      sentinel.style.display = 'none';
      disconnectChunkObserver();
    }
  };

  const appendChunk = () => {
    if (state.renderedCount < state.catalogItems.length) {
      const end = Math.min(state.catalogItems.length, state.renderedCount + CHUNK_SIZE);
      const frag = document.createDocumentFragment();
      for (let i = state.renderedCount; i < end; i++) {
        const it = state.catalogItems[i];
        const node = it.kind === 'folder'
          ? (isList ? buildFolderListRow(it.data) : buildFolderCard(it.data))
          : (isList ? buildVideoListRow(it.data, it.videoIndex) : buildVideoCard(it.data, it.videoIndex));
        state.nodeByKey.set(it.key, node);
        if (state.selected.has(it.key)) node.classList.add('selected');
        frag.append(node);
      }
      container.append(frag);
      state.renderedCount = end;
    }
    syncSentinel();
  };

  const fetchNextPage = async () => {
    if (state.loadingMore || !state.hasMore || !state.listQueryParams) return false;
    const reqSeq = state.reqSeq.catalog;
    state.loadingMore = true;
    loadMoreBtn.disabled = true;
    syncSentinel();
    try {
      const next = await api(
        'list',
        { ...state.listQueryParams, limit: PAGE_SIZE, offset: state.videos.length },
        { signal: state.aborts.catalog?.signal },
      );
      if (reqSeq !== state.reqSeq.catalog) return false;
      const incoming = next.videos || [];
      const baseIdx = state.videos.length;
      for (let i = 0; i < incoming.length; i++) {
        const v = incoming[i];
        state.videos.push(v);
        state.catalogItems.push({ kind: 'video', key: `v:${v.id}`, data: v, videoIndex: baseIdx + i });
      }
      if (typeof next.total_videos === 'number') state.totalVideos = next.total_videos;
      state.hasMore = Boolean(next.has_more) && incoming.length > 0;
      return incoming.length > 0;
    } catch (err) {
      if (err?.name !== 'AbortError') toast(err?.message || '加载更多失败', true);
      return false;
    } finally {
      if (reqSeq === state.reqSeq.catalog) {
        state.loadingMore = false;
        loadMoreBtn.disabled = false;
        appendChunk();
      }
    }
  };

  appendChunkRef = appendChunk;
  fetchNextPageRef = fetchNextPage;

  loadMoreBtn.onclick = () => {
    if (state.renderedCount < state.catalogItems.length) appendChunk();
    else fetchNextPage();
  };
  appendChunk();

  if ((state.renderedCount < state.catalogItems.length || state.hasMore) && typeof IntersectionObserver !== 'undefined') {
    state.chunkObserver = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting)) {
        if (state.renderedCount < state.catalogItems.length) appendChunk();
        else fetchNextPage();
      }
    }, { root: stage, rootMargin: '420px 0px' });
    state.chunkObserver.observe(sentinel);
  }
}

function openFolderItem(f) {
  if (state.nav.kind === 'favorites' && state.favTreeMode) {
    navigate({ kind: 'favorites', source_id: f.source_id, folder: f.relative_path || '' });
  } else {
    openFolderNav(f.source_id, f.relative_path);
  }
}

function openFolderContextMenu(e, f, key) {
  e.preventDefault();
  if (!state.selected.has(key)) handleSelect(key, e);
  if (f.kind === 'source' && !f.relative_path) {
    showCtx(e.clientX, e.clientY, [
      { label: '📂 进入收藏目录', fn: () => openFolderItem(f) },
    ]);
    return;
  }
  const targetFolders = selectedFolders().length ? selectedFolders() : [{ source_id: f.source_id, relative_path: f.relative_path }];
  const items = [
    { label: '📂 打开文件夹', fn: () => openFolderItem(f) },
  ];
  if (targetFolders.length === 1) {
    const src = state.boot?.sources.find(x => x.id === f.source_id);
    items.push(
      { label: '🔄 仅扫描此文件夹', fn: () => startFoldersScan(f.source_id, [f.relative_path]) },
      ...(src ? [{ label: '⚡ 发现新增子文件夹…', fn: () => openIncrementalScanModal(src, f.relative_path) }] : []),
    );
  } else if (new Set(targetFolders.map(x => x.source_id)).size === 1) {
    items.push({
      label: `🔄 仅扫描所选文件夹 (${targetFolders.length} 个)`,
      fn: () => startFoldersScan(targetFolders[0].source_id, targetFolders.map(x => x.relative_path)),
    });
  }
  items.push(
    'sep',
    { label: '♥ 喜欢 +1', fn: async () => { await api('batch_favorite', { folders: targetFolders, add: true }); await refreshAll({ preserveScroll: true }); } },
  );
  if (f.favorite || targetFolders.length > 1) {
    items.push({ label: '♡ 取消喜欢', fn: async () => { await api('batch_favorite', { folders: targetFolders, add: false }); await refreshAll({ preserveScroll: true }); } });
  }
  if (targetFolders.length === 1) {
    items.push(
      { label: '✎ 自定义喜欢次数…', fn: async () => {
        const n = await promptModal('自定义文件夹喜欢次数', '输入 0 表示取消喜欢', String(f.favorite || 0));
        if (n !== null && /^\d+$/.test(n.trim())) {
          await api('set_like_count', { folder: { source_id: f.source_id, relative_path: f.relative_path }, value: Number(n.trim()) });
          await refreshAll({ preserveScroll: true });
        }
      }},
      { label: f.pinned ? '取消置顶' : '📌 置顶文件夹', fn: async () => { await api('folder_pin', { source_id: f.source_id, folder: f.relative_path, value: !f.pinned }); await refreshAll({ preserveScroll: true }); } },
    );
  }
  items.push(
    { label: '🏷 编辑文件夹标签…', fn: () => openTagPickerModal([], targetFolders, targetFolders.length === 1 ? (f.tags || []) : [], targetFolders.length === 1) },
    'sep',
    { label: '✂ 剪切文件夹', fn: () => copySelection(true) },
    { label: '📋 复制文件夹', fn: () => copySelection(false) },
  );
  showCtx(e.clientX, e.clientY, items);
}

function buildFolderCard(f) {
  const key = `f:${f.source_id}:${f.relative_path}`;
  const card = el('div', 'card');
  card.dataset.key = key;

  const cover = el('div', 'cover-wrap');
  const ids = (f.cover_ids || []).slice(0, 4);
  if (ids.length) {
    const col = el('div', 'folder-collage' + (ids.length === 1 ? ' single' : ''));
    const slots = ids.length === 1 ? 1 : 4;
    for (let i = 0; i < slots; i++) {
      if (ids[i]) {
        const img = document.createElement('img');
        img.loading = 'lazy';
        img.src = coverUrl(ids[i]);
        img.onerror = () => img.replaceWith(el('div', 'fc-empty'));
        col.append(img);
      } else {
        col.append(el('div', 'fc-empty'));
      }
    }
    cover.append(col);
  } else {
    const ph = el('div', 'cover-placeholder');
    ph.append(el('div', 'ph-ico', f.kind === 'source' ? '💿' : '📁'), el('span', '', f.video_count != null ? `${f.video_count} 个视频` : '文件夹'));
    cover.append(ph);
  }
  cover.append(el('span', 'pill-folder-tag', (f.pinned ? '📌 ' : '') + (f.kind === 'source' ? '资料盘' : '文件夹')));

  if (f.relative_path) {
    const tr = el('div', 'cover-badges-tr');
    const hb = el('button', 'badge-heart' + (f.favorite ? ' liked' : ''), f.favorite ? `♥ ${f.favorite}` : '♡');
    hb.type = 'button';
    hb.onclick = e => {
      e.stopPropagation();
      const nextFav = (f.favorite || 0) + 1;
      f.favorite = nextFav;
      hb.classList.add('liked');
      hb.textContent = `♥ ${nextFav}`;
      runAction(async () => {
        await api('batch_favorite', { folders: [{ source_id: f.source_id, relative_path: f.relative_path }], add: true });
        await refreshAll({ preserveScroll: true });
      });
    };
    tr.append(hb);
    cover.append(tr);
  }

  const body = el('div', 'card-body');
  body.append(el('div', 'card-title', f.name));
  const sub = el('div', 'card-sub');
  const info = [f.video_count != null ? `${f.video_count} 个视频` : '', f.opens ? `进入 ${f.opens} 次` : '', f.kind === 'source' ? '' : f.source_name].filter(Boolean).join(' · ');
  sub.append(el('span', 'card-sub-left', info || '双击进入文件夹'));
  body.append(sub);
  if (f.tags?.length) {
    const tRow = el('div', 'card-tags');
    for (const t of f.tags.slice(0, 3)) tRow.append(el('span', 'mini-tag', '#' + t));
    body.append(tRow);
  }
  card.append(cover, body);

  card.onclick = e => handleSelect(key, e);
  card.ondblclick = () => openFolderItem(f);
  card.oncontextmenu = e => openFolderContextMenu(e, f, key);
  return card;
}

function attachCollectionDrag(node, v) {
  node.draggable = true;
  node.addEventListener('dragstart', e => {
    state.dragVideoId = v.id;
    node.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', String(v.id));
  });
  node.addEventListener('dragend', () => {
    state.dragVideoId = null;
    node.classList.remove('dragging');
    for (const n of document.querySelectorAll('.drag-over')) n.classList.remove('drag-over');
  });
  node.addEventListener('dragover', e => {
    if (state.dragVideoId == null || state.dragVideoId === v.id) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    node.classList.add('drag-over');
  });
  node.addEventListener('dragleave', () => node.classList.remove('drag-over'));
  node.addEventListener('drop', e => {
    e.preventDefault();
    node.classList.remove('drag-over');
    if (state.dragVideoId != null && state.dragVideoId !== v.id) {
      runAction(() => reorderCollectionDrag(state.dragVideoId, v.id));
    }
  });
}

function buildVideoCard(v, idx = 0) {
  const key = `v:${v.id}`;
  const inCol = state.nav.kind === 'collection';
  const card = el('div', 'card');
  card.dataset.key = key;

  const cover = el('div', 'cover-wrap');
  if (v.has_thumb) {
    const img = el('img', 'cover-img');
    img.loading = 'lazy';
    img.src = coverUrl(v.id);
    img.onerror = () => img.replaceWith(makeVideoPlaceholder());
    cover.append(img);
  } else {
    cover.append(makeVideoPlaceholder());
  }
  const hov = el('div', 'play-hover');
  hov.append(el('div', 'play-circle', '▶'));
  cover.append(hov);

  if (inCol) cover.append(el('span', 'pill-order', `#${idx + 1}`));
  const dur = fmtDur(v.duration);
  if (dur) cover.append(el('span', 'pill-dur', dur));
  const res = fmtRes(v.width, v.height);
  if (res) cover.append(el('span', 'pill-res', res));

  const tr = el('div', 'cover-badges-tr');
  if (v.milk_year > 0 || v.milk_total > 0) {
    const mb = el('button', 'badge-milk', `🥛 ${v.milk_year || v.milk_total}`);
    mb.type = 'button';
    mb.title = `本年 ${v.milk_year} 杯 · 累计 ${v.milk_total} 杯（点击记一杯）`;
    mb.onclick = e => { e.stopPropagation(); openMilkModal(v, 0); };
    tr.append(mb);
  }
  const hb = el('button', 'badge-heart' + (v.favorite ? ' liked' : ''), v.favorite ? `♥ ${v.favorite}` : '♡');
  hb.type = 'button';
  hb.title = '喜欢 +1';
  hb.onclick = e => {
    e.stopPropagation();
    const nextFav = (v.favorite || 0) + 1;
    v.favorite = nextFav;
    hb.classList.add('liked');
    hb.textContent = `♥ ${nextFav}`;
    runAction(async () => {
      await api('batch_favorite', { ids: [v.id], add: true });
      await refreshAll({ preserveScroll: true, preserveSelection: true });
    });
  };
  tr.append(hb);
  cover.append(tr);

  const pStrip = buildProgressStrip(v.play_position, v.play_duration);
  if (pStrip) cover.append(pStrip);

  const body = el('div', 'card-body');
  body.append(el('div', 'card-title', v.name));
  const sub = el('div', 'card-sub');
  let leftText;
  if (v.missing) leftText = '原文件暂不可见';
  else if (v.play_duration > 0 && v.play_position > 0 && state.nav.kind === 'continue') {
    leftText = `已看 ${fmtDur(v.play_position)} / ${fmtDur(v.play_duration)} · ${v.source_name}`;
  } else {
    leftText = `${v.source_name} · ${fmtSize(v.size)} · 打开 ${v.opens || 0} 次`;
  }
  sub.append(el('span', 'card-sub-left' + (v.missing ? ' missing-lbl' : ''), leftText));
  sub.append(el('span', `state-dot s-${v.state}`, v.state));
  body.append(sub);
  if (v.tags?.length) {
    const tRow = el('div', 'card-tags');
    for (const t of v.tags.slice(0, 3)) tRow.append(el('span', 'mini-tag', '#' + t));
    body.append(tRow);
  }
  if (inCol) {
    const bar = el('div', 'col-move-bar');
    const upB = el('button', 'col-mini-btn', '↑ 上移');
    upB.type = 'button'; upB.disabled = idx === 0;
    upB.onclick = e => { e.stopPropagation(); runAction(() => moveCollectionItem(v.id, -1)); };
    const dnB = el('button', 'col-mini-btn', '↓ 下移');
    dnB.type = 'button'; dnB.disabled = idx >= state.totalVideos - 1;
    dnB.onclick = e => { e.stopPropagation(); runAction(() => moveCollectionItem(v.id, 1)); };
    const rmB = el('button', 'col-mini-btn danger', '移出');
    rmB.type = 'button';
    rmB.onclick = e => { e.stopPropagation(); runAction(() => removeFromCurrentCollection([v.id])); };
    bar.append(upB, dnB, rmB);
    body.append(bar);
    attachCollectionDrag(card, v);
  }
  card.append(cover, body);

  card.onclick = e => handleSelect(key, e);
  card.ondblclick = () => playVideo(v.id);
  card.oncontextmenu = e => openVideoContextMenu(e, v, key);
  return card;
}

function makeVideoPlaceholder() {
  const ph = el('div', 'cover-placeholder');
  ph.append(el('div', 'ph-ico', '▶'), el('span', '', '暂无封面'));
  return ph;
}

function buildFolderListRow(f) {
  const key = `f:${f.source_id}:${f.relative_path}`;
  const row = el('div', 'list-row');
  row.dataset.key = key;
  const th = el('div', 'list-thumb', f.kind === 'source' ? '💿' : '📁');
  const info = el('div');
  info.append(el('div', 'list-name', (f.pinned ? '📌 ' : '') + f.name), el('div', 'list-sub', `${f.video_count ?? 0} 个视频`));
  row.append(
    th, info,
    el('div', 'list-sub', (f.tags || []).map(t => '#' + t).join(' ') || '—'),
    el('span', 'list-sub', f.kind === 'source' ? '资料盘' : '文件夹'),
    el('span', 'list-sub', f.favorite ? `♥ ${f.favorite}` : '—'),
    el('span', 'list-sub', f.source_name || ''),
  );
  row.onclick = e => handleSelect(key, e);
  row.ondblclick = () => openFolderItem(f);
  row.oncontextmenu = e => openFolderContextMenu(e, f, key);
  return row;
}

function buildVideoListRow(v, idx = 0) {
  const key = `v:${v.id}`;
  const inCol = state.nav.kind === 'collection';
  const row = el('div', 'list-row');
  row.dataset.key = key;
  const th = el('div', 'list-thumb');
  if (v.has_thumb) {
    const img = document.createElement('img');
    img.loading = 'lazy';
    img.src = coverUrl(v.id);
    img.onerror = () => { th.textContent = '▶'; };
    th.append(img);
  } else th.textContent = '▶';
  const pStrip = buildProgressStrip(v.play_position, v.play_duration);
  if (pStrip) th.append(pStrip);

  const info = el('div');
  const titlePrefix = inCol ? `#${idx + 1} ` : '';
  const subParts = [
    v.play_duration > 0 && v.play_position > 0 ? `已看 ${fmtDur(v.play_position)}/${fmtDur(v.play_duration)}` : (fmtDur(v.duration) || '--:--'),
    fmtRes(v.width, v.height) || '',
    fmtSize(v.size),
  ].filter(Boolean).join(' · ');
  info.append(el('div', 'list-name', titlePrefix + v.name), el('div', 'list-sub', subParts));
  const badgeStr = [v.favorite ? `♥ ${v.favorite}` : '', v.milk_year ? `🥛 ${v.milk_year}` : ''].filter(Boolean).join('  ') || '—';

  let lastCol;
  if (inCol) {
    lastCol = el('div', '');
    lastCol.style.cssText = 'display:flex;gap:4px';
    const u = el('button', 'btn sm subtle', '↑'); u.type = 'button'; u.disabled = idx === 0;
    u.onclick = e => { e.stopPropagation(); runAction(() => moveCollectionItem(v.id, -1)); };
    const d = el('button', 'btn sm subtle', '↓'); d.type = 'button'; d.disabled = idx >= state.totalVideos - 1;
    d.onclick = e => { e.stopPropagation(); runAction(() => moveCollectionItem(v.id, 1)); };
    const r = el('button', 'btn sm danger', '✕'); r.type = 'button';
    r.onclick = e => { e.stopPropagation(); runAction(() => removeFromCurrentCollection([v.id])); };
    lastCol.append(u, d, r);
    attachCollectionDrag(row, v);
  } else {
    lastCol = el('span', 'list-sub', v.source_name);
  }

  row.append(
    th, info,
    el('div', 'list-sub', (v.tags || []).map(t => '#' + t).join(' ') || '—'),
    el('span', `state-dot s-${v.state}`, v.state),
    el('span', 'list-sub', badgeStr),
    lastCol,
  );
  row.onclick = e => handleSelect(key, e);
  row.ondblclick = () => playVideo(v.id);
  row.oncontextmenu = e => openVideoContextMenu(e, v, key);
  return row;
}

function openVideoContextMenu(e, v, key) {
  e.preventDefault();
  if (!state.selected.has(key)) handleSelect(key, e);
  const selIds = selectedVideoIds();
  const targetIds = selIds.length > 0 ? selIds : [v.id];
  const multi = targetIds.length > 1;
  const suffix = multi ? ` (${targetIds.length} 项)` : '';
  const items = [
    { label: '▶ 沉浸播放器播放', fn: () => playVideo(v.id) },
    { label: '🪟 系统默认播放器', fn: () => playVideo(v.id, null, true) },
    { label: '📂 打开所在文件夹', fn: () => openFolderOnDisk(v.id) },
    'sep',
    { label: '🥛 记录一杯牛奶…', fn: () => openMilkModal(v, v.play_position || 0) },
    { label: '📅 查看本视频牛奶时间线', fn: () => openVideoMilkTimeline(v) },
    { label: `♥ 喜欢 +1${suffix}`, fn: async () => { await api('batch_favorite', { ids: targetIds, add: true }); await refreshAll({ preserveScroll: true, preserveSelection: true }); } },
  ];
  if (v.favorite || multi) {
    items.push({ label: `♡ 取消喜欢${suffix}`, fn: async () => { await api('batch_favorite', { ids: targetIds, add: false }); await refreshAll({ preserveScroll: true, preserveSelection: true }); } });
  }
  if (!multi) {
    items.push(
      { label: '✎ 自定义喜欢次数…', fn: async () => {
        const n = await promptModal('自定义喜欢次数', '输入 0 表示取消喜欢', String(v.favorite || 0));
        if (n !== null && /^\d+$/.test(n.trim())) {
          await api('set_like_count', { vid: v.id, value: Number(n.trim()) });
          await refreshAll({ preserveScroll: true, preserveSelection: true });
        }
      }},
      { label: 'ⓘ 查看 / 编辑详情', fn: () => { setDrawer(true); loadDetailDrawer(v.id, { force: true }); } },
    );
  }
  items.push(
    { label: multi ? `🏷 批量追加标签${suffix}…` : '🏷 编辑标签…', fn: () => openTagPickerModal(targetIds, [], multi ? [] : (v.tags || []), !multi) },
    { label: `🖼 重新生成封面${suffix}`, fn: () => startThumbs({ video_ids: targetIds, force: true }) },
  );
  if (state.nav.kind === 'collection') {
    items.push('sep');
    if (!multi) {
      items.push(
        { label: '⬆ 专题中上移', fn: () => moveCollectionItem(v.id, -1) },
        { label: '⬇ 专题中下移', fn: () => moveCollectionItem(v.id, 1) },
      );
    }
    items.push({ label: `↩ 移出当前专题${suffix}`, fn: () => removeFromCurrentCollection(targetIds) });
  }
  items.push(
    'sep',
    { label: '✂ 剪切', fn: () => copySelection(true) },
    { label: '📋 复制', fn: () => copySelection(false) },
    'sep',
    { label: `🗂 仅从存档移除${suffix}…`, fn: () => removeArchiveVideos(targetIds) },
    { label: `🗑 移入系统回收站${suffix}…`, danger: true, fn: () => trashSelectedVideos(targetIds) },
  );
  showCtx(e.clientX, e.clientY, items);
}

/* ---------- Detail Drawer (Dirty Guard + Auto-Flush) ---------- */
async function flushDetailDrawer() {
  if (state.drawerDirty && typeof state.drawerSaveFn === 'function') {
    const fn = state.drawerSaveFn;
    state.drawerDirty = false;
    try {
      await fn({ silent: true });
    } catch (err) {
      toast('自动保存详情失败：' + (err?.message || ''), true);
    }
  }
}

function setDrawer(open) {
  if (!open) flushDetailDrawer();
  state.drawerOpen = open;
  $('detailDrawer').classList.toggle('open', open);
  $('detailToggleBtn').classList.toggle('active', open);
  if (open) {
    const vids = selectedVideoIds();
    if (vids.length === 1) loadDetailDrawer(vids[0], { force: true });
    else if (state.detailVideoId) loadDetailDrawer(state.detailVideoId, { force: true });
    else $('drawerBody').replaceChildren(el('p', 'modal-sub', '在列表中单击一个视频，这里会显示完整详情、标签、备注与片段标记。'));
  }
}

async function loadDetailDrawer(vid, { force = false } = {}) {
  if (!force && vid === state.detailVideoId && state.drawerDirty) return;
  if (state.detailVideoId && state.detailVideoId !== vid && state.drawerDirty) {
    await flushDetailDrawer();
  }
  const { seq, signal } = nextAbortSignal('detail');
  state.detailVideoId = vid;
  state.drawerDirty = false;
  state.drawerSaveFn = null;
  const body = $('drawerBody');
  try {
    const v = await api('video_detail', { id: vid }, { signal });
    if (seq !== state.reqSeq.detail) return;
    body.replaceChildren();

    const cov = el('div', 'd-cover');
    if (v.has_thumb) {
      const img = document.createElement('img');
      img.src = coverUrl(v.id);
      img.onerror = () => img.replaceWith(makeVideoPlaceholder());
      cov.append(img);
    } else cov.append(makeVideoPlaceholder());
    if (v.playback?.duration > 0 && v.playback?.position > 0) {
      const ps = buildProgressStrip(v.playback.position, v.playback.duration);
      if (ps) cov.append(ps);
    }
    body.append(cov);

    body.append(el('div', 'd-title', v.name));
    const metaParts = [v.source_name, fmtDur(v.duration), fmtRes(v.width, v.height), fmtSize(v.size), `打开 ${v.opens || 0} 次`].filter(Boolean);
    if (v.playback?.duration > 0 && v.playback?.position > 0) {
      metaParts.push(`已看 ${fmtDur(v.playback.position)} / ${fmtDur(v.playback.duration)}`);
    }
    body.append(el('div', 'd-meta', metaParts.join(' · ') + (v.missing ? '\n⚠ 上次扫描未找到原文件（存档已保留）' : '')));

    const row1 = el('div', 'd-btn-row');
    const playB = el('button', 'btn primary', v.playback?.position > 3 ? `▶ 继续播放 (${fmtDur(v.playback.position)})` : '▶ 立即播放');
    playB.type = 'button';
    playB.style.flex = '1';
    playB.onclick = () => playVideo(v.id);
    const dirB = el('button', 'btn', '📂 目录');
    dirB.type = 'button';
    dirB.onclick = () => openFolderOnDisk(v.id);
    row1.append(playB, dirB);
    body.append(row1);

    const row2 = el('div', 'd-btn-row');
    const favB = el('button', 'btn ' + (v.favorite ? 'rose' : ''), v.favorite ? `♥ 喜欢 ${v.favorite}` : '♡ 喜欢');
    favB.type = 'button';
    favB.style.flex = '1';
    favB.onclick = () => runAction(async () => {
      await api('batch_favorite', { ids: [v.id], add: true });
      await refreshAll({ preserveScroll: true, preserveSelection: true });
    });
    const mk = v.milk || { year: 0, total: 0 };
    const milkLbl = mk.total > 0 ? `🥛 本年${mk.year}/总${mk.total}` : '🥛 记一杯';
    const milkB = el('button', 'btn ' + (mk.total > 0 ? 'amber' : ''), milkLbl);
    milkB.type = 'button';
    milkB.style.flex = '1';
    milkB.onclick = () => openMilkModal(v, v.playback?.position || 0);
    row2.append(favB, milkB);
    body.append(row2);

    const tlBtn = el('button', 'btn sm subtle', mk.total > 0 ? `📅 查看本视频牛奶时间线 (${mk.total} 条)` : '📅 查看本视频牛奶时间线');
    tlBtn.type = 'button';
    tlBtn.style.cssText = 'width:100%;margin-bottom:14px';
    tlBtn.onclick = () => openVideoMilkTimeline(v);
    body.append(tlBtn);

    const tagF = el('div', 'd-field');
    const tl = el('div', 'd-label');
    tl.append(el('span', '', '标签'));
    const pickB = el('button', 'mini-add', '选择 / 新增');
    pickB.type = 'button';
    pickB.onclick = () => openTagPickerModal([v.id], [], v.tags || [], true);
    tl.append(pickB);
    const tagInp = el('input', 'd-input');
    tagInp.value = (v.tags || []).join('，');
    tagInp.placeholder = '逗号分隔，如：Python，入门';
    tagInp.oninput = () => { state.drawerDirty = true; };
    tagF.append(tl, tagInp);
    body.append(tagF);

    const stF = el('div', 'd-field');
    stF.append(el('div', 'd-label', '学习状态'));
    let curState = v.state;
    const seg = el('div', 'state-seg');
    const renderSeg = () => {
      seg.replaceChildren();
      for (const s of ['未学', '在学', '已学']) {
        const b = el('button', 'state-opt' + (s === curState ? ' active' : ''), s);
        b.type = 'button';
        b.onclick = () => { curState = s; state.drawerDirty = true; renderSeg(); };
        seg.append(b);
      }
    };
    renderSeg();
    stF.append(seg);
    body.append(stF);

    const noteF = el('div', 'd-field');
    noteF.append(el('div', 'd-label', '独立备注'));
    const noteTa = el('textarea', 'd-textarea');
    noteTa.value = v.notes || '';
    noteTa.placeholder = '记录内容摘要、心得或重点…';
    noteTa.oninput = () => { state.drawerDirty = true; };
    noteF.append(noteTa);
    body.append(noteF);

    const saveEdits = async ({ silent = false } = {}) => {
      const tags = tagInp.value.split(/[,，;；\n]+/).map(x => x.trim()).filter(Boolean);
      await api('video_edit', { id: v.id, tags, notes: noteTa.value, state: curState });
      state.drawerDirty = false;
      if (!silent) {
        toast('详情修改已保存');
        await refreshAll({ preserveScroll: true, preserveSelection: true });
      }
    };
    state.drawerSaveFn = saveEdits;

    const saveB = el('button', 'btn primary', '保存修改 (Ctrl+S)');
    saveB.type = 'button';
    saveB.style.width = '100%';
    saveB.onclick = () => runAction(() => saveEdits({ silent: false }));
    body.append(saveB);

    if (v.markers?.length) {
      const mf = el('div', 'd-field');
      mf.style.marginTop = '16px';
      mf.append(el('div', 'd-label', `片段标记 (${v.markers.length})`));
      const ml = el('div', 'marker-list');
      for (const m of v.markers) {
        const mr = el('div', 'marker-row');
        mr.append(el('span', 'marker-time', fmtDur(m.time) || '0:00'), el('span', '', m.title || '未命名标记'));
        mr.onclick = () => playVideo(v.id, m.time);
        ml.append(mr);
      }
      mf.append(ml);
      body.append(mf);
    }

    const pf = el('div', 'd-field');
    pf.style.marginTop = '16px';
    const pl = el('div', 'd-label');
    pl.append(el('span', '', '相对路径'));
    const relB = el('button', 'mini-add', '重新定位…');
    relB.type = 'button';
    relB.onclick = () => runAction(async () => {
      const res = await window.pywebview?.api?.relink_video?.(v.id);
      if (res?.error) toast(res.error, true);
      else if (res?.ok) {
        toast('已重新定位视频路径');
        await refreshAll({ preserveScroll: true, preserveSelection: true });
      }
    });
    pl.append(relB);
    const pInp = el('input', 'd-input');
    pInp.readOnly = true;
    pInp.value = v.relative_path;
    pf.append(pl, pInp);
    body.append(pf);
  } catch (err) {
    if (err?.name === 'AbortError') return;
    body.replaceChildren(el('p', 'modal-sub', err.message));
  }
}

/* ---------- Actions & Background Tasks ---------- */
async function playVideo(id, start_at = null, external = false) {
  try {
    const payload = { id, start_at, external };
    if (!external && ['collection', 'continue', 'favorites', 'tag'].includes(state.nav.kind) && state.videos.length > 1) {
      payload.playlist_ids = state.videos.slice(0, 500).map(v => v.id);
    }
    await api('play_video', payload);
  } catch (err) {
    toast(err.message, true);
  }
}

async function openFolderOnDisk(id) {
  try { await api('open_folder', { id }); } catch (err) { toast(err.message, true); }
}

async function copySelection(cut) {
  try {
    const res = await api('copy_paths', { ids: selectedVideoIds(), folders: selectedFolders(), cut });
    toast(`已${cut ? '剪切' : '复制'} ${res.count} 项，可在目标文件夹按 Ctrl+V 粘贴`);
  } catch (err) { toast(err.message, true); }
}

async function pasteHere() {
  if (state.nav.kind !== 'source') return;
  try {
    const res = await api('paste_into', { source_id: state.nav.source_id, folder: state.nav.folder || '' });
    toast(`粘贴完成：${res.count} 项`);
    await refreshAll({ preserveScroll: true });
  } catch (err) { toast(err.message, true); }
}

async function removeArchiveVideos(ids) {
  if (!ids.length) return;
  if (!await confirmModal('仅从存档移除', `从资料库移除选中的 ${ids.length} 个视频存档？\n硬盘上的原视频文件不会被删除。`, '移除存档', false)) return;
  try {
    await api('video_remove_archive', { ids });
    toast(`已从存档移除 ${ids.length} 个视频`);
    await refreshAll({ preserveScroll: true });
  } catch (err) { toast(err.message, true); }
}

async function trashSelectedVideos(ids) {
  if (!ids.length) return;
  if (!await confirmModal('移入系统回收站', `将选中的 ${ids.length} 个视频文件移入 Windows 回收站？`, '移入回收站', true)) return;
  try {
    const res = await api('video_trash', { ids });
    const msg = res.errors?.length
      ? `已移入回收站 ${res.removed} 个，${res.errors.length} 个失败：${res.errors[0]}`
      : `已移入回收站 ${res.removed} 个视频`;
    toast(msg, Boolean(res.errors?.length));
    await refreshAll({ preserveScroll: true });
  } catch (err) { toast(err.message, true); }
}

async function deleteSource(s) {
  if (!await confirmModal('移除资料源存档', `移除「${s.name}」的目录、标签与专题引用？\n原硬盘视频文件不会被删除。`, '移除存档', true)) return;
  await api('source_delete', { source_id: s.id });
  if (state.nav.kind === 'source' && state.nav.source_id === s.id) state.nav = { kind: 'all' };
  toast('已移除资料源存档');
  await refreshAll();
}

async function startScan(sid) {
  try {
    await api('scan_start', { source_id: sid });
    watchTask('scan');
  } catch (err) { toast(err.message, true); }
}

async function startFoldersScan(sid, folders) {
  try {
    await api('scan_folders_start', { source_id: sid, folders });
    watchTask('scan');
  } catch (err) { toast(err.message, true); }
}

async function startThumbs(opts = {}) {
  try {
    await api('thumbs_start', opts);
    watchTask('thumbs', opts.video_ids || null);
  } catch (err) { toast(err.message, true); }
}

const taskTimers = { scan: null, thumbs: null, move: null };
const taskTexts = { scan: '', thumbs: '', move: '' };

function syncTaskPill() {
  const active = state.tasks.scan || state.tasks.thumbs || state.tasks.move;
  $('taskPill').classList.toggle('show', active);
  if (active) {
    $('taskText').textContent = [
      state.tasks.move ? taskTexts.move : '',
      state.tasks.scan ? taskTexts.scan : '',
      state.tasks.thumbs ? taskTexts.thumbs : '',
    ].filter(Boolean).join(' · ');
  }
}

function watchTask(kind, targetVideoIds = null) {
  if (taskTimers[kind]) { clearTimeout(taskTimers[kind]); taskTimers[kind] = null; }
  state.tasks[kind] = true;
  syncTaskPill();

  const poll = async () => {
    try {
      if (kind === 'scan') {
        const st = await api('scan_status');
        if (st.running) {
          taskTexts.scan = st.partial
            ? `正在局部扫描 ${st.source_name}${st.current_folder ? ` · ${st.current_folder}` : ''} · 已找到 ${st.found || 0} 个视频…`
            : `正在扫描 ${st.source_name} · 已找到 ${st.found || 0} 个视频…`;
          syncTaskPill();
          taskTimers.scan = setTimeout(poll, 450);
        } else {
          state.tasks.scan = false;
          taskTexts.scan = '';
          syncTaskPill();
          if (st.error) toast(st.error, true);
          else if (st.summary) {
            if (st.partial) {
              const fCnt = st.summary.folders?.length || 1;
              toast(`局部扫描完成：更新 ${fCnt} 个文件夹，共 ${st.summary.found} 个，新增 ${st.summary.new} 个`);
            } else {
              toast(`扫描完成：共 ${st.summary.found} 个，新增 ${st.summary.new} 个`);
            }
          }
          await refreshAll({ preserveScroll: true });
        }
      } else if (kind === 'move') {
        const st = await api('source_move_status');
        if (st.running) {
          if (st.phase === 'committing') {
            taskTexts.move = `正在写入资料库并校准存档…`;
          } else if (st.phase === 'moving') {
            taskTexts.move = `正在同盘迁移 ${st.source_name}…`;
          } else {
            taskTexts.move = `正在移动 ${st.source_name} · ${st.files_done || 0}/${st.files_total || 0} · ${fmtBytes(st.bytes_done || 0)} / ${fmtBytes(st.bytes_total || 0)}`;
          }
          syncTaskPill();
          taskTimers.move = setTimeout(poll, 350);
        } else {
          state.tasks.move = false;
          taskTexts.move = '';
          syncTaskPill();
          if (st.error) {
            toast(st.error, true);
          } else if (st.result) {
            const r = st.result;
            bumpCovers();
            if (r.mode === 'merge') {
              toast(`已合并到「${r.target_source_name} / ${r.dest_prefix}」（迁移 ${r.moved_videos} 个${r.new_videos ? `，新增录入 ${r.new_videos} 个` : ''}）`);
              state.expandedSources.add(r.target_source_id);
              state.nav = { kind: 'source', source_id: r.target_source_id, folder: r.dest_prefix };
            } else {
              toast(`资料源已移至 ${r.target_dir}`);
            }
            await refreshAll();
            if (r.cleanup_warning) {
              infoModal('原目录未完全清理', r.cleanup_warning);
            }
          }
        }
      } else {
        const st = await api('thumbs_status');
        if (st.running) {
          taskTexts.thumbs = `正在生成封面 ${st.done}/${st.total} · ${st.current || ''}`;
          syncTaskPill();
          taskTimers.thumbs = setTimeout(poll, 450);
        } else {
          state.tasks.thumbs = false;
          taskTexts.thumbs = '';
          syncTaskPill();
          if (st.error) toast(st.error, true);
          else toast(`封面生成完成：新增 ${st.saved || 0} 张`);
          bumpCovers(targetVideoIds);
          await refreshAll({ preserveScroll: true, preserveSelection: true });
        }
      }
    } catch (_) {
      state.tasks[kind] = false;
      taskTexts[kind] = '';
      syncTaskPill();
    }
  };
  poll();
}

$('taskCancelBtn').onclick = () => {
  if (state.tasks.move) api('source_move_cancel').catch(() => {});
  if (state.tasks.scan) api('scan_cancel').catch(() => {});
  if (state.tasks.thumbs) api('thumbs_cancel').catch(() => {});
};

/* ---------- Navigation & Refresh ---------- */
async function refreshBootstrap() {
  state.boot = await api('bootstrap');
  renderSidebar();
  renderTopbar();
}

async function openFolderNav(sid, folder) {
  state.expandedSources.add(sid);
  await api('folder_open', { source_id: sid, folder }).catch(() => {});
  await navigate({ kind: 'source', source_id: sid, folder });
}

async function navigate(nav, { restoreScroll = false } = {}) {
  if (state.drawerDirty) await flushDetailDrawer();
  state.scrollMemory.set(navScrollKey(state.nav), $('stage').scrollTop);
  state.nav = nav;
  if (nav.kind !== 'source') state.scopedTags = null;
  renderTopbar();
  renderSidebar();
  if (nav.kind === 'milk') await loadMilkView();
  else if (nav.kind === 'duplicates') await loadDuplicatesView();
  else if (nav.kind === 'mobile_share') await loadShareView();
  else await loadCatalog({ restoreScroll });
}

async function refreshAll({ preserveScroll = false, preserveSelection = false } = {}) {
  state.boot = await api('bootstrap');
  renderSidebar();
  renderTopbar();
  if (state.nav.kind === 'milk') await loadMilkView();
  else if (state.nav.kind === 'duplicates') await loadDuplicatesView();
  else if (state.nav.kind === 'mobile_share') await loadShareView();
  else await loadCatalog({ preserveScroll, preserveSelection });
  if (state.drawerOpen && state.detailVideoId && !state.drawerDirty) {
    await loadDetailDrawer(state.detailVideoId, { force: true });
  }
}

initModals({ navigate, refreshAll, refreshBootstrap, watchTask, loadMilkView });
initMilk({ navigate, playVideo });
initDuplicates({ playVideo, refreshAll });
initShare({ disconnectChunkObserver });

/* ---------- Wire Controls & Shortcuts ---------- */
$('themeBtn').onclick = () => {
  const next = state.theme === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  api('save_prefs', { prefs: { theme: next } }).catch(() => {});
};
$('viewGridBtn').onclick = () => { applyViewMode('grid'); if (!['milk', 'duplicates', 'mobile_share'].includes(state.nav.kind)) renderCatalog(); };
$('viewListBtn').onclick = () => { applyViewMode('list'); if (!['milk', 'duplicates', 'mobile_share'].includes(state.nav.kind)) renderCatalog(); };
$('detailToggleBtn').onclick = () => setDrawer(!state.drawerOpen);
$('closeDrawerBtn').onclick = () => setDrawer(false);

$('navAll').onclick = () => navigate({ kind: 'all' });
$('navContinue').onclick = () => navigate({ kind: 'continue' });
$('navFav').onclick = () => navigate({ kind: 'favorites' });
$('navMilk').onclick = () => navigate({ kind: 'milk' });
$('navDup').onclick = () => navigate({ kind: 'duplicates' });
$('addSourceBtn').onclick = () => openSourceModal();
$('addColBtn').onclick = () => runAction(async () => {
  const name = await promptModal('新建专题', '将不同硬盘的视频整理到同一课程路线。', '', '输入专题名称', '创建');
  if (name && name.trim()) {
    const res = await api('collection_new', { name: name.trim() });
    toast('专题已创建');
    await refreshBootstrap();
    await navigate({ kind: 'collection', collection_id: res.id });
  }
});
$('mobileLinkBtn').onclick = () => navigate({ kind: 'mobile_share' });
$('backupBtn').onclick = openBackupModal;

$('upBtn').onclick = () => {
  if (state.nav.kind === 'source' && state.nav.folder) {
    const parent = state.nav.folder.includes('/') ? state.nav.folder.slice(0, state.nav.folder.lastIndexOf('/')) : '';
    navigate({ kind: 'source', source_id: state.nav.source_id, folder: parent }, { restoreScroll: true });
  } else if (state.nav.kind === 'favorites' && state.favTreeMode && state.nav.source_id != null) {
    if (state.nav.folder) {
      const parent = state.nav.folder.includes('/') ? state.nav.folder.slice(0, state.nav.folder.lastIndexOf('/')) : '';
      navigate({ kind: 'favorites', source_id: state.nav.source_id, folder: parent }, { restoreScroll: true });
    } else {
      navigate({ kind: 'favorites' }, { restoreScroll: true });
    }
  }
};

let searchTimer = null;
$('searchInput').oninput = () => {
  state.q = $('searchInput').value;
  $('searchClear').classList.toggle('show', Boolean(state.q));
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { if (!['milk', 'duplicates', 'mobile_share'].includes(state.nav.kind)) loadCatalog(); }, 220);
};
$('searchClear').onclick = () => {
  $('searchInput').value = '';
  state.q = '';
  $('searchClear').classList.remove('show');
  loadCatalog();
};
$('stateFilter').onchange = () => { state.filterState = $('stateFilter').value; loadCatalog(); };
$('sortSelect').onchange = () => { state.sort = $('sortSelect').value; loadCatalog(); };

$('manageBtn').onclick = e => {
  e.stopPropagation();
  const rect = $('manageBtn').getBoundingClientRect();
  const sid = state.nav.kind === 'source' ? state.nav.source_id : (state.boot?.sources[0]?.id ?? null);
  const src = sid != null ? state.boot?.sources.find(x => x.id === sid) : null;
  const items = [];
  if (sid != null && src) {
    if (state.nav.kind === 'source' && state.nav.folder) {
      items.push({ label: '🔄 仅扫描当前文件夹', fn: () => startFoldersScan(sid, [state.nav.folder]) });
      items.push({ label: '⚡ 扫描新增 / 指定文件夹…', fn: () => openIncrementalScanModal(src, state.nav.folder) });
    } else {
      items.push({ label: '⚡ 扫描新增 / 指定文件夹…', fn: () => openIncrementalScanModal(src) });
    }
    items.push({ label: '🔄 全量扫描当前资料源 (F5)', fn: () => startScan(sid) });
    items.push({ label: '🖼 补充缺失视频封面', fn: () => startThumbs({ source_id: sid }) });
    items.push('sep', { label: '📦 移动当前资料源…', fn: () => openMoveSourceModal(src) });
  } else {
    items.push({ label: '🖼 补充全部缺失封面', fn: () => startThumbs({}) });
  }
  items.push('sep', { label: '＋ 添加新资料源…', fn: () => openSourceModal() });
  showCtx(rect.left, rect.bottom + 6, items);
};

$('selBar').addEventListener('click', e => {
  const btn = e.target.closest('[data-act]');
  if (!btn) return;
  runAction(async () => {
    const act = btn.dataset.act;
    const ids = selectedVideoIds();
    const folders = selectedFolders();
    if (act === 'clear') { state.selected.clear(); updateSelectionUI(); return; }
    if (act === 'like') { await api('batch_favorite', { ids, folders, add: true }); toast('已标记为喜欢'); await refreshAll({ preserveScroll: true, preserveSelection: true }); }
    else if (act === 'unlike') { await api('batch_favorite', { ids, folders, add: false }); toast('已取消喜欢'); await refreshAll({ preserveScroll: true, preserveSelection: true }); }
    else if (act === 'tags') openTagPickerModal(ids, folders, [], false);
    else if (act === 'col_remove' && ids.length) await removeFromCurrentCollection(ids);
    else if (act === 'remove_archive' && ids.length) await removeArchiveVideos(ids);
    else if (act === 'trash' && ids.length) await trashSelectedVideos(ids);
    else if (act === 'state' && ids.length) {
      openModal((card, close) => {
        card.append(el('h3', '', `设置学习状态 (${ids.length} 个视频)`));
        const row = el('div', 'd-btn-row');
        for (const s of ['未学', '在学', '已学']) {
          const b = el('button', 'btn', s);
          b.type = 'button';
          b.style.flex = '1';
          b.onclick = () => runAction(async () => { await api('batch_state', { ids, state: s }); close(); toast('学习状态已更新'); await refreshAll({ preserveScroll: true, preserveSelection: true }); });
          row.append(b);
        }
        card.append(row);
      });
    } else if (act === 'col' && ids.length) {
      const cols = state.boot?.collections || [];
      if (!cols.length) { toast('请先在左侧新建一个专题'); return; }
      openModal((card, close) => {
        card.append(el('h3', '', `加入专题 (${ids.length} 个视频)`));
        const list = el('div', 'tl-list');
        for (const c of cols) {
          const b = el('button', 'btn subtle', `📚 ${c.name} (${c.count})`);
          b.type = 'button';
          b.style.justifyContent = 'flex-start';
          b.onclick = () => runAction(async () => { await api('collection_add', { collection_id: c.id, ids }); close(); toast(`已加入专题「${c.name}」`); await refreshAll({ preserveScroll: true, preserveSelection: true }); });
          list.append(b);
        }
        card.append(list);
      });
    }
  });
});

function moveSelectionByArrow(key) {
  if (!state.catalogItems.length) return;
  let step = 1;
  if (key === 'ArrowLeft') step = -1;
  else if (key === 'ArrowRight') step = 1;
  else if (key === 'ArrowUp' || key === 'ArrowDown') {
    if (state.viewMode === 'list') {
      step = key === 'ArrowUp' ? -1 : 1;
    } else {
      const grid = $('stage').querySelector('.grid');
      const cols = grid ? Math.max(1, getComputedStyle(grid).gridTemplateColumns.split(' ').length) : 4;
      step = key === 'ArrowUp' ? -cols : cols;
    }
  }
  const keys = state.catalogItems.map(it => it.key);
  let idx = state.lastSelectedKey ? keys.indexOf(state.lastSelectedKey) : -1;
  idx = idx < 0 ? 0 : Math.max(0, Math.min(keys.length - 1, idx + step));
  const nextKey = keys[idx];
  state.selected.clear();
  state.selected.add(nextKey);
  state.lastSelectedKey = nextKey;
  updateSelectionUI();
  state.nodeByKey.get(nextKey)?.scrollIntoView({ block: 'nearest' });
}

document.addEventListener('keydown', e => {
  if (isModalOpen()) return;
  const inInput = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName);
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && state.drawerOpen && state.drawerSaveFn) {
    e.preventDefault();
    runAction(() => state.drawerSaveFn({ silent: false }));
    return;
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
    e.preventDefault();
    $('searchInput').focus();
    $('searchInput').select();
    return;
  }
  if (e.key === 'F5') {
    e.preventDefault();
    const sid = state.nav.kind === 'source' ? state.nav.source_id : (state.boot?.sources[0]?.id ?? null);
    if (sid != null) startScan(sid);
    return;
  }
  if (inInput) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
    e.preventDefault();
    for (const it of state.catalogItems) state.selected.add(it.key);
    updateSelectionUI();
  } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c' && state.selected.size) {
    e.preventDefault(); copySelection(false);
  } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'x' && state.selected.size) {
    e.preventDefault(); copySelection(true);
  } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v') {
    e.preventDefault(); pasteHere();
  } else if (e.key === 'Backspace' && !$('upBtn').disabled) {
    e.preventDefault(); $('upBtn').click();
  } else if (e.key === 'Delete' && selectedVideoIds().length) {
    e.preventDefault(); trashSelectedVideos(selectedVideoIds());
  } else if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key) && !['milk', 'duplicates', 'mobile_share'].includes(state.nav.kind)) {
    e.preventDefault(); moveSelectionByArrow(e.key);
  } else if (e.key === 'Enter' && state.selected.size === 1) {
    const [only] = state.selected;
    if (only.startsWith('v:')) {
      playVideo(Number(only.slice(2)));
    } else if (only.startsWith('f:')) {
      const found = state.catalogItems.find(it => it.key === only);
      if (found) openFolderItem(found.data);
    }
  }
});

// Live push hook from libmpv Dark Cinema Player worker and embedded Mobile LAN Share (debounced)
let nativeRefreshTimer = null;
window.onNativeEvent = ev => {
  if (!ev) return;
  if (ev.event === 'changed') {
    if (ev.kind === 'cover') {
      const ids = ev.video_id ? [ev.video_id] : null;
      bumpCovers(ids);
      refreshCoverElements(ids);
    }
    clearTimeout(nativeRefreshTimer);
    nativeRefreshTimer = setTimeout(() => {
      nativeRefreshTimer = null;
      runAction(() => refreshAll({ preserveScroll: true, preserveSelection: true }));
    }, 300);
  } else if (ev.event === 'error' && ev.message) {
    toast(ev.message, true);
  }
};

// Chained auto-sync poller for Milk dashboard
(function scheduleMilkPoll() {
  setTimeout(async () => {
    try {
      if (state.nav.kind === 'milk' && !document.hidden) {
        const res = await api('milk_signature');
        const sigStr = JSON.stringify(res.sig);
        if (state.milk.sig && state.milk.sig !== sigStr) {
          state.milk.sig = sigStr;
          await loadMilkView();
        } else {
          state.milk.sig = sigStr;
        }
      }
    } catch (_) {}
    scheduleMilkPoll();
  }, 4000);
})();

// Boot!
applyTheme(state.theme);
applyViewMode(state.viewMode);
(async () => {
  try {
    state.boot = await api('bootstrap');
    state.share = await api('share_status').catch(() => null);
    if (state.boot.prefs?.theme && !localStorage.getItem('xj_theme')) {
      applyTheme(state.boot.prefs.theme);
    } else {
      applyTheme(state.theme);
    }
    if (state.boot.sources.length === 1) state.expandedSources.add(state.boot.sources[0].id);
    renderSidebar();
    renderTopbar();
    await loadCatalog();
  } catch (err) {
    toast('初始化失败：' + err.message, true);
  }
})();
