import {
  $, api, bumpCovers, el, fmtDur, hideCtx, runAction, state, toast, toLocalInputValue,
} from './core.js';

let deps = {
  navigate: async () => {},
  refreshAll: async () => {},
  refreshBootstrap: async () => {},
  watchTask: () => {},
  loadMilkView: async () => {},
};

let modalCancelFn = null;
let modalPrevFocus = null;
let initialized = false;

export function initModals(nextDeps) {
  deps = { ...deps, ...nextDeps };
  if (initialized) return;
  initialized = true;

  $('modalBackdrop').addEventListener('click', e => {
    if (e.target === $('modalBackdrop')) closeModal(true);
  });

  $('modalBackdrop').addEventListener('keydown', e => {
    if (e.key !== 'Tab' || !isModalOpen()) return;
    const focusables = [...$('modalCard').querySelectorAll(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )];
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      hideCtx();
      if (isModalOpen()) closeModal(true);
    }
  });
}

export function isModalOpen() {
  return $('modalBackdrop').classList.contains('open');
}

export function openModal(buildFn, { onCancel = null } = {}) {
  if (isModalOpen() && modalCancelFn) {
    const prevCancel = modalCancelFn;
    modalCancelFn = null;
    prevCancel();
  }
  modalPrevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  modalCancelFn = onCancel;
  const card = $('modalCard');
  card.replaceChildren();
  buildFn(card, () => closeModal(false));
  $('modalBackdrop').classList.add('open');
}

export function closeModal(cancelled = false) {
  const cancel = modalCancelFn;
  modalCancelFn = null;
  $('modalBackdrop').classList.remove('open');
  if (cancelled && cancel) cancel();
  if (modalPrevFocus && document.contains(modalPrevFocus)) {
    try { modalPrevFocus.focus(); } catch (_) {}
  }
  modalPrevFocus = null;
}

export function confirmModal(title, message, confirmText = '确定', danger = false) {
  return new Promise(resolve => {
    let settled = false;
    const done = val => {
      if (settled) return;
      settled = true;
      resolve(val);
    };
    openModal((card, close) => {
      card.append(el('h3', '', title), el('p', 'modal-sub', message));
      const acts = el('div', 'modal-acts');
      const cBtn = el('button', 'btn', '取消');
      cBtn.type = 'button';
      cBtn.onclick = () => { close(); done(false); };
      const okBtn = el('button', 'btn ' + (danger ? 'danger' : 'primary'), confirmText);
      okBtn.type = 'button';
      okBtn.onclick = () => { close(); done(true); };
      acts.append(cBtn, okBtn);
      card.append(acts);
      setTimeout(() => okBtn.focus(), 30);
    }, { onCancel: () => done(false) });
  });
}

export function promptModal(title, subtitle, initial = '', placeholder = '', confirmText = '保存') {
  return new Promise(resolve => {
    let settled = false;
    const done = val => {
      if (settled) return;
      settled = true;
      resolve(val);
    };
    openModal((card, close) => {
      card.append(el('h3', '', title));
      if (subtitle) card.append(el('p', 'modal-sub', subtitle));
      const inp = el('input', 'd-input');
      inp.value = initial;
      inp.placeholder = placeholder;
      card.append(inp);
      const acts = el('div', 'modal-acts');
      const cBtn = el('button', 'btn', '取消');
      cBtn.type = 'button';
      cBtn.onclick = () => { close(); done(null); };
      const okBtn = el('button', 'btn primary', confirmText);
      okBtn.type = 'button';
      const submit = () => { close(); done(inp.value); };
      okBtn.onclick = submit;
      inp.addEventListener('keydown', e => { if (e.key === 'Enter') submit(); });
      acts.append(cBtn, okBtn);
      card.append(acts);
      setTimeout(() => { inp.focus(); inp.select(); }, 30);
    }, { onCancel: () => done(null) });
  });
}

export function openMilkModal(video, position = 0) {
  openModal((card, close) => {
    card.append(el('h3', '', '🥛 记录一杯牛奶'));
    const initialLocal = toLocalInputValue(new Date());
    const yc = video.milk?.year ?? video.milk_year ?? 0;
    const tc = video.milk?.total ?? video.milk_total ?? 0;
    card.append(el('p', 'modal-sub', `${video.name}\n视频位置：${fmtDur(position) || '0:00'} · 本年 ${yc} 杯 / 累计 ${tc} 杯`));

    const timeRow = el('div', 'modal-row');
    timeRow.append(el('label', '', '记录日期与时间（可修改补记历史）'));
    const dtInp = el('input', 'd-input');
    dtInp.type = 'datetime-local';
    dtInp.value = initialLocal;
    const qRow = el('div', 'quick-date-row');
    for (const [lbl, daysAgo] of [['现在', 0], ['昨天此时', 1], ['前天此时', 2]]) {
      const qb = el('button', 'btn sm subtle', lbl);
      qb.type = 'button';
      qb.onclick = () => {
        const d = new Date(Date.now() - daysAgo * 86400000);
        dtInp.value = toLocalInputValue(d);
      };
      qRow.append(qb);
    }
    timeRow.append(dtInp, qRow);
    card.append(timeRow);

    const row = el('div', 'modal-row');
    row.append(el('label', '', '备注（可选，直接回车即可确认）'));
    const inp = el('input', 'd-input');
    inp.maxLength = 500;
    inp.placeholder = '写一句备注…';
    row.append(inp);
    card.append(row);

    const acts = el('div', 'modal-acts');
    const cBtn = el('button', 'btn', '取消');
    cBtn.type = 'button';
    cBtn.onclick = close;
    const okBtn = el('button', 'btn amber', '确认记录 🥛');
    okBtn.type = 'button';
    const submit = async () => {
      okBtn.disabled = true;
      try {
        const payload = { video_id: video.id, position, note: inp.value.trim() };
        if (dtInp.value && dtInp.value !== initialLocal) {
          payload.recorded_at = dtInp.value.length === 16 ? dtInp.value + ':00' : dtInp.value;
        }
        const res = await api('milk_add', payload);
        close();
        toast(`🥛 已记录「${video.name}」· 本年共 ${res.video_milk.year} 杯`);
        await deps.refreshAll({ preserveScroll: true });
      } catch (err) {
        toast(err.message, true);
        okBtn.disabled = false;
      }
    };
    okBtn.onclick = submit;
    inp.addEventListener('keydown', e => { if (e.key === 'Enter') submit(); });
    acts.append(cBtn, okBtn);
    card.append(acts);
    setTimeout(() => inp.focus(), 40);
  });
}

export function openEditMilkModal(it) {
  openModal((card, close) => {
    card.append(el('h3', '', '✎ 编辑牛奶记录'));
    card.append(el('p', 'modal-sub', it.video_name));
    const tRow = el('div', 'modal-row');
    tRow.append(el('label', '', '记录日期与时间'));
    const dtInp = el('input', 'd-input');
    dtInp.type = 'datetime-local';
    dtInp.value = (it.recorded_at || '').slice(0, 16);
    tRow.append(dtInp);

    const nRow = el('div', 'modal-row');
    nRow.append(el('label', '', '备注（留空可清空）'));
    const noteInp = el('input', 'd-input');
    noteInp.maxLength = 500;
    noteInp.value = it.note || '';
    nRow.append(noteInp);
    card.append(tRow, nRow);

    const acts = el('div', 'modal-acts');
    const cBtn = el('button', 'btn', '取消');
    cBtn.type = 'button';
    cBtn.onclick = close;
    const okBtn = el('button', 'btn primary', '保存修改');
    okBtn.type = 'button';
    const submit = async () => {
      okBtn.disabled = true;
      try {
        const payload = { log_id: it.id, note: noteInp.value.trim() };
        if (dtInp.value) payload.recorded_at = dtInp.value.length === 16 ? dtInp.value + ':00' : dtInp.value;
        await api('milk_update', payload);
        close();
        toast('牛奶记录已更新');
        await deps.loadMilkView();
      } catch (err) {
        toast(err.message, true);
        okBtn.disabled = false;
      }
    };
    okBtn.onclick = submit;
    noteInp.addEventListener('keydown', e => { if (e.key === 'Enter') submit(); });
    acts.append(cBtn, okBtn);
    card.append(acts);
    setTimeout(() => noteInp.focus(), 40);
  });
}

export async function openBackfillMilkModal() {
  let initialVideos = [];
  try {
    const res = await api('video_picker', { limit: 150 });
    initialVideos = res.videos || [];
  } catch (err) {
    toast(err.message, true);
    return;
  }
  if (!initialVideos.length) {
    toast('资料库中还没有视频，请先添加并扫描资料源', true);
    return;
  }
  openModal((card, close) => {
    card.append(el('h3', '', '🥛 补记历史牛奶'));
    card.append(el('p', 'modal-sub', '选择视频与发生日期时间，自动计入年度统计与每日热力图。'));

    const searchRow = el('div', 'modal-row');
    searchRow.append(el('label', '', '筛选并选择视频'));
    const qInp = el('input', 'd-input');
    qInp.placeholder = '输入关键词筛选视频名…';
    const vSel = el('select', 'd-input');
    vSel.style.marginTop = '6px';
    const fillOptions = rows => {
      vSel.replaceChildren();
      for (const v of rows) {
        const o = document.createElement('option');
        o.value = String(v.id);
        const extra = [v.milk_total ? `累计 ${v.milk_total} 杯` : '', v.source_name || ''].filter(Boolean).join(' · ');
        o.textContent = v.name + (extra ? ` (${extra})` : '');
        vSel.append(o);
      }
    };
    fillOptions(initialVideos);
    let pickTimer = null;
    qInp.oninput = () => {
      clearTimeout(pickTimer);
      pickTimer = setTimeout(() => runAction(async () => {
        const kw = qInp.value.trim();
        if (!kw) { fillOptions(initialVideos); return; }
        const res = await api('video_picker', { q: kw, limit: 150 });
        fillOptions(res.videos || []);
      }), 180);
    };
    searchRow.append(qInp, vSel);

    const timeRow = el('div', 'modal-row');
    timeRow.append(el('label', '', '记录日期与时间'));
    const dtInp = el('input', 'd-input');
    dtInp.type = 'datetime-local';
    dtInp.value = toLocalInputValue(new Date());
    const qRow = el('div', 'quick-date-row');
    for (const [lbl, daysAgo] of [['现在', 0], ['昨天此时', 1], ['前天此时', 2], ['一周前', 7]]) {
      const qb = el('button', 'btn sm subtle', lbl);
      qb.type = 'button';
      qb.onclick = () => { dtInp.value = toLocalInputValue(new Date(Date.now() - daysAgo * 86400000)); };
      qRow.append(qb);
    }
    timeRow.append(dtInp, qRow);

    const noteRow = el('div', 'modal-row');
    noteRow.append(el('label', '', '备注（可选）'));
    const noteInp = el('input', 'd-input');
    noteInp.maxLength = 500;
    noteInp.placeholder = '补记备注…';
    noteRow.append(noteInp);

    card.append(searchRow, timeRow, noteRow);

    const acts = el('div', 'modal-acts');
    const cBtn = el('button', 'btn', '取消');
    cBtn.type = 'button';
    cBtn.onclick = close;
    const okBtn = el('button', 'btn amber', '确认补记 🥛');
    okBtn.type = 'button';
    okBtn.onclick = async () => {
      if (!vSel.value) { toast('请先选择一个视频', true); return; }
      okBtn.disabled = true;
      try {
        const rec = dtInp.value ? (dtInp.value.length === 16 ? dtInp.value + ':00' : dtInp.value) : null;
        await api('milk_add', { video_id: Number(vSel.value), position: 0, note: noteInp.value.trim(), recorded_at: rec });
        close();
        toast('🥛 历史牛奶记录已补记');
        await deps.refreshAll({ preserveScroll: true });
      } catch (err) {
        toast(err.message, true);
        okBtn.disabled = false;
      }
    };
    acts.append(cBtn, okBtn);
    card.append(acts);
    setTimeout(() => qInp.focus(), 40);
  });
}

export function openSourceModal(existing = null) {
  openModal((card, close) => {
    card.append(el('h3', '', existing ? '编辑资料源' : '添加资料源'));
    card.append(el('p', 'modal-sub', '目录信息保存在本机，断开硬盘后仍可浏览和整理；绝不修改硬盘原文件。'));
    const r1 = el('div', 'modal-row');
    r1.append(el('label', '', '资料源名称'));
    const nameInp = el('input', 'd-input');
    nameInp.value = existing?.name || '';
    nameInp.placeholder = '例如：学习移动硬盘';
    r1.append(nameInp);

    const r2 = el('div', 'modal-row');
    r2.append(el('label', '', '根目录路径'));
    const grp = el('div', 'input-group');
    const rootInp = el('input', 'd-input');
    rootInp.value = existing?.root || '';
    rootInp.placeholder = '例如：E:\\学习视频';
    const browseBtn = el('button', 'btn subtle', '浏览…');
    browseBtn.type = 'button';
    browseBtn.onclick = async () => {
      try {
        const picked = await window.pywebview?.api?.pick_folder?.('选择资料源根目录');
        if (picked) {
          rootInp.value = picked;
          if (!nameInp.value.trim()) {
            const parts = picked.replace(/[\\/]+$/, '').split(/[\\/]/);
            nameInp.value = parts[parts.length - 1] || '资料硬盘';
          }
        }
      } catch (_) {
        toast('打开文件夹选择框失败', true);
      }
    };
    grp.append(rootInp, browseBtn);
    r2.append(grp);
    card.append(r1, r2);

    let scanChk = null;
    if (!existing) {
      const chkRow = el('label', '');
      chkRow.style.cssText = 'display:flex;align-items:center;gap:8px;font-size:13px;cursor:pointer;margin-top:6px';
      scanChk = document.createElement('input');
      scanChk.type = 'checkbox';
      scanChk.checked = true;
      chkRow.append(scanChk, document.createTextNode('添加后立即扫描视频（需已接入硬盘）'));
      card.append(chkRow);
    }

    const acts = el('div', 'modal-acts');
    const cBtn = el('button', 'btn', '取消');
    cBtn.type = 'button';
    cBtn.onclick = close;
    const okBtn = el('button', 'btn primary', existing ? '保存修改' : '保存资料源');
    okBtn.type = 'button';
    okBtn.onclick = async () => {
      okBtn.disabled = true;
      try {
        if (existing) {
          await api('source_edit', { source_id: existing.id, name: nameInp.value.trim(), root: rootInp.value.trim() });
          close();
          toast('资料源已更新');
          await deps.refreshAll({ preserveScroll: true });
        } else {
          const res = await api('source_add', {
            name: nameInp.value.trim(), root: rootInp.value.trim(), scan: Boolean(scanChk?.checked),
          });
          close();
          toast('资料源已添加');
          if (scanChk?.checked) deps.watchTask('scan');
          await deps.refreshBootstrap();
          await deps.navigate({ kind: 'source', source_id: res.id, folder: '' });
        }
      } catch (err) {
        toast(err.message, true);
        okBtn.disabled = false;
      }
    };
    acts.append(cBtn, okBtn);
    card.append(acts);
    setTimeout(() => nameInp.focus(), 40);
  });
}

export function openBackupModal() {
  openModal((card, close) => {
    card.append(el('h3', '', '💾 本机资料库备份与恢复'));
    card.append(el('p', 'modal-sub', `当前存档位置：${state.boot?.db_path || ''}\n备份仅保存目录、标签、备注、专题与牛奶记录，不包含视频文件。`));
    const acts = el('div', 'd-btn-row');
    const expBtn = el('button', 'btn primary', '📤 导出备份 (.xueji)…');
    expBtn.type = 'button';
    expBtn.onclick = () => runAction(async () => {
      const res = await window.pywebview?.api?.export_backup?.();
      if (res?.error) toast(res.error, true);
      else if (res?.ok) { close(); toast('备份已导出：' + res.path); }
    });
    const impBtn = el('button', 'btn', '📥 恢复已有备份…');
    impBtn.type = 'button';
    impBtn.onclick = () => runAction(async () => {
      const res = await window.pywebview?.api?.restore_backup?.();
      if (res?.error) toast(res.error, true);
      else if (res?.ok) {
        close();
        toast('资料库已恢复（旧库已自动另存备份）');
        bumpCovers();
        await deps.refreshBootstrap();
        await deps.navigate({ kind: 'all' });
      }
    });
    acts.append(expBtn, impBtn);
    card.append(acts);
    const foot = el('div', 'modal-acts');
    const closeBtn = el('button', 'btn', '关闭');
    closeBtn.type = 'button';
    closeBtn.onclick = close;
    foot.append(closeBtn);
    card.append(foot);
  });
}

export function openTagPickerModal(ids, folders = [], initial = [], replace = false) {
  const selected = new Set(initial);
  const available = (state.boot?.tags || []).map(t => t.tag);
  for (const t of initial) if (!available.includes(t)) available.push(t);
  openModal((card, close) => {
    card.append(el('h3', '', replace ? '编辑标签' : '追加标签'));
    card.append(el('p', 'modal-sub', '点击已有标签勾选，或在下方输入新标签（逗号分隔）。'));
    const grid = el('div', 'tag-picker-grid');
    const renderPills = () => {
      grid.replaceChildren();
      for (const tag of available) {
        const p = el('button', 'tag-pill' + (selected.has(tag) ? ' active' : ''), '# ' + tag);
        p.type = 'button';
        p.onclick = () => { selected.has(tag) ? selected.delete(tag) : selected.add(tag); renderPills(); };
        grid.append(p);
      }
    };
    renderPills();
    card.append(grid);
    const inp = el('input', 'd-input');
    inp.placeholder = '输入新标签，多个用逗号分隔…';
    card.append(inp);
    const acts = el('div', 'modal-acts');
    const cBtn = el('button', 'btn', '取消');
    cBtn.type = 'button';
    cBtn.onclick = close;
    const okBtn = el('button', 'btn primary', '保存标签');
    okBtn.type = 'button';
    const submit = async () => {
      const extra = inp.value.split(/[,，;；\n]+/).map(x => x.trim()).filter(Boolean);
      for (const t of extra) selected.add(t);
      try {
        await api('batch_tags', { ids, folders, tags: [...selected], replace });
        close();
        toast('标签已保存');
        await deps.refreshAll({ preserveScroll: true });
      } catch (err) {
        toast(err.message, true);
      }
    };
    okBtn.onclick = submit;
    inp.addEventListener('keydown', e => { if (e.key === 'Enter') submit(); });
    acts.append(cBtn, okBtn);
    card.append(acts);
  });
}
