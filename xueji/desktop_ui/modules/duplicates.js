import {
  $, api, coverUrl, el, fmtSize, nextAbortSignal, state, toast,
} from './core.js';
import { confirmModal } from './modals.js';

let deps = {
  playVideo: async () => {},
  refreshAll: async () => {},
};

export function initDuplicates(nextDeps) {
  deps = { ...deps, ...nextDeps };
}

export function updateDupDeleteButton() {
  const delB = state.dup.delBtn;
  if (!delB) return;
  let totalBytes = 0;
  for (const vid of state.dup.checked) totalBytes += state.dup.sizeById.get(vid) || 0;
  const count = state.dup.checked.size;
  delB.disabled = count === 0;
  delB.textContent = count > 0
    ? `🗑 移入回收站 (${count} 个 · 释放 ${fmtSize(totalBytes)})`
    : '🗑 移入回收站 (0)';
}

export async function loadDuplicatesView() {
  const { seq, signal } = nextAbortSignal('dup');
  const payload = {
    precision: state.dup.precision,
    same_resolution: state.dup.same_resolution,
    all: state.dup.all,
  };
  if (!state.dup.all && state.lastSourceNav) {
    payload.source_id = state.lastSourceNav.source_id;
    payload.folder = state.lastSourceNav.folder || '';
  } else {
    payload.all = true;
  }
  let res;
  try {
    res = await api('duplicates_scan', payload, { signal });
  } catch (err) {
    if (err?.name === 'AbortError') return;
    toast(err?.message || '查重扫描失败', true);
    return;
  }
  if (seq !== state.reqSeq.dup) return;
  state.dup.groups = res.groups || [];
  state.dup.missingMediaCount = res.missing_media_count || 0;
  state.dup.checked.clear();
  state.dup.sizeById.clear();
  for (const g of state.dup.groups) for (const v of g) state.dup.sizeById.set(v.id, v.size || 0);
  renderDuplicatesView();
}

export function renderDuplicatesView() {
  const stage = $('stage');
  stage.replaceChildren();
  const bar = el('div', 'dup-toolbar');

  const scopeSel = el('select', 'ctrl-select');
  const oAll = document.createElement('option');
  oAll.value = 'all'; oAll.textContent = '范围：全部资料库';
  scopeSel.append(oAll);
  if (state.lastSourceNav) {
    const src = state.boot?.sources.find(x => x.id === state.lastSourceNav.source_id);
    const lbl = state.lastSourceNav.folder ? `${src?.name || '资料源'} / ${state.lastSourceNav.folder}` : (src?.name || '当前资料源');
    const oCur = document.createElement('option');
    oCur.value = 'folder'; oCur.textContent = `范围：当前目录 (${lbl})`;
    scopeSel.append(oCur);
  }
  scopeSel.value = (!state.dup.all && state.lastSourceNav) ? 'folder' : 'all';
  scopeSel.onchange = () => { state.dup.all = scopeSel.value === 'all'; loadDuplicatesView(); };

  const precSel = el('select', 'ctrl-select');
  for (const [v, l] of [['seconds', '时长精度：秒'], ['milliseconds', '时长精度：毫秒']]) {
    const o = document.createElement('option'); o.value = v; o.textContent = l;
    if (state.dup.precision === v) o.selected = true;
    precSel.append(o);
  }
  precSel.onchange = () => { state.dup.precision = precSel.value; loadDuplicatesView(); };

  const modeSel = el('select', 'ctrl-select');
  for (const [v, l] of [['1', '全部同长重复'], ['0', '仅异分辨率版本']]) {
    const o = document.createElement('option'); o.value = v; o.textContent = l;
    if (String(Number(state.dup.same_resolution)) === v) o.selected = true;
    modeSel.append(o);
  }
  modeSel.onchange = () => { state.dup.same_resolution = modeSel.value === '1'; loadDuplicatesView(); };

  const lowResB = el('button', 'btn subtle', '勾选较低分辨率');
  lowResB.type = 'button';
  lowResB.onclick = () => autoSelectDup(v => (v.width || 0) * (v.height || 0), 'max');
  const smallB = el('button', 'btn subtle', '勾选较小文件');
  smallB.type = 'button';
  smallB.onclick = () => autoSelectDup(v => v.size || 0, 'max');
  const keepSmallB = el('button', 'btn subtle', '勾选较大文件（留最小）');
  keepSmallB.type = 'button';
  keepSmallB.onclick = () => autoSelectDup(v => v.size || 0, 'min');

  const delB = el('button', 'btn danger', '🗑 移入回收站 (0)');
  delB.type = 'button';
  state.dup.delBtn = delB;
  updateDupDeleteButton();
  delB.onclick = async () => {
    const chosen = [];
    for (const g of state.dup.groups) for (const v of g) if (state.dup.checked.has(v.id)) chosen.push({ id: v.id, stamp: v.stamp });
    if (!chosen.length) return;
    if (!await confirmModal('移入系统回收站', `将选中的 ${chosen.length} 个重复视频文件移入 Windows 回收站？`, '移入回收站', true)) return;
    try {
      const res = await api('duplicates_trash', { items: chosen });
      const msg = res.errors?.length
        ? `已移入回收站 ${res.removed} 个，${res.errors.length} 个失败：${res.errors[0]}`
        : `已移入回收站 ${res.removed} 个文件`;
      toast(msg, Boolean(res.errors?.length));
      await deps.refreshAll();
    } catch (err) { toast(err.message, true); }
  };

  bar.append(scopeSel, precSel, modeSel, lowResB, smallB, keepSmallB, delB);
  stage.append(bar);

  if (state.dup.missingMediaCount > 0) {
    stage.append(el('div', 'dup-warning', `⚠ 当前范围有 ${state.dup.missingMediaCount} 个视频尚未解析时长/分辨率，可能未被查重覆盖；接入硬盘后执行一次手动扫描即可补齐。`));
  }

  if (!state.dup.groups.length) {
    const box = el('div', 'empty-state');
    box.append(el('div', 'empty-ico', '✨'), el('h3', '', '未发现重复视频'), el('p', '', '当前规则下同目录没有相同长度的重复视频。'));
    stage.append(box);
    return;
  }

  const frag = document.createDocumentFragment();
  for (const g of state.dup.groups) {
    const box = el('div', 'dup-group');
    for (const v of g) {
      const row = el('div', 'dup-item');
      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.dataset.dupVid = String(v.id);
      chk.checked = state.dup.checked.has(v.id);
      chk.onchange = () => {
        chk.checked ? state.dup.checked.add(v.id) : state.dup.checked.delete(v.id);
        updateDupDeleteButton();
      };
      const th = el('div', 'tl-thumb');
      if (v.has_thumb) {
        const img = document.createElement('img');
        img.loading = 'lazy';
        img.src = coverUrl(v.id);
        img.onerror = () => { th.textContent = '🎬'; };
        th.append(img);
      } else th.textContent = '🎬';
      const info = el('div', 'tl-info');
      info.append(el('div', 'tl-vname', v.name), el('div', 'tl-sub', `${v.source_name} / ${v.relative_path} · ${v.width}×${v.height} · ${fmtSize(v.size)} · ${(v.ms / 1000).toFixed(1)}s`));
      const pb = el('button', 'btn sm subtle', '▶ 预览');
      pb.type = 'button';
      pb.onclick = () => deps.playVideo(v.id);
      row.append(chk, th, info, pb);
      box.append(row);
    }
    frag.append(box);
  }
  stage.append(frag);
}

export function autoSelectDup(scoreFn, keepMode = 'max') {
  state.dup.checked.clear();
  for (const g of state.dup.groups) {
    const scores = g.map(scoreFn);
    const target = keepMode === 'min' ? Math.min(...scores) : Math.max(...scores);
    let kept = false;
    for (const v of g) {
      if (!kept && scoreFn(v) === target) { kept = true; continue; }
      state.dup.checked.add(v.id);
    }
  }
  for (const chk of document.querySelectorAll('input[data-dup-vid]')) {
    chk.checked = state.dup.checked.has(Number(chk.dataset.dupVid));
  }
  updateDupDeleteButton();
}
