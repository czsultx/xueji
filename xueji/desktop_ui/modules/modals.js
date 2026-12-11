import {
  $, api, bumpCovers, el, fmtBytes, fmtDur, hideCtx, runAction, state, toast, toLocalInputValue,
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
  card.classList.remove('wide');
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

export function infoModal(title, message, btnText = '知道了') {
  openModal((card, close) => {
    card.append(el('h3', '', title));
    const sub = el('p', 'modal-sub', message);
    sub.style.whiteSpace = 'pre-line';
    card.append(sub);
    const acts = el('div', 'modal-acts');
    const okBtn = el('button', 'btn primary', btnText);
    okBtn.type = 'button';
    okBtn.onclick = close;
    acts.append(okBtn);
    card.append(acts);
    setTimeout(() => okBtn.focus(), 30);
  });
}

export function openMoveSourceModal(source) {
  const defaultName = (source.root || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop() || source.name || '资料源';
  const otherSources = (state.boot?.sources || []).filter(s => s.id !== source.id);

  openModal((card, close) => {
    card.classList.add('wide');
    card.append(el('h3', '', '📦 移动资料源'));
    card.append(el('p', 'modal-sub', `将「${source.name}」的 Windows 文件夹与全部标签、笔记、封面、进度、专题及牛奶记录一并迁移。`));

    const srcInfo = el('div', 'modal-source-info');
    srcInfo.append(
      el('div', '', `当前路径：${source.root}`),
      el('div', '', `已收录视频：${Number(source.count || 0).toLocaleString()} 个`),
    );
    card.append(srcInfo);

    let destInp = null;
    let nameInp = null;
    let okBtn = null;
    let previewBox = null;
    let lastPreview = null;
    let previewTimer = null;
    let previewSeq = 0;

    let srcSel = null;
    if (otherSources.length) {
      const quickRow = el('div', 'modal-row');
      quickRow.append(el('label', '', '快捷选择移入已有资料源（将自动合并存档）'));
      srcSel = document.createElement('select');
      srcSel.className = 'd-input';
      const emptyOpt = document.createElement('option');
      emptyOpt.value = '';
      emptyOpt.textContent = '-- 手动指定磁盘目录（或从下方选择目标资料源） --';
      srcSel.append(emptyOpt);
      for (const s of otherSources) {
        const opt = document.createElement('option');
        opt.value = s.root;
        opt.textContent = `${s.name} (${s.root})`;
        srcSel.append(opt);
      }
      quickRow.append(srcSel);
      card.append(quickRow);
    }

    const rDest = el('div', 'modal-row');
    rDest.append(el('label', '', '目标父目录（新文件夹将放入此目录下）'));
    const grp = el('div', 'input-group');
    destInp = el('input', 'd-input');
    destInp.placeholder = '例如：D:\\learn 或 E:\\归档';
    const browseBtn = el('button', 'btn subtle', '浏览…');
    browseBtn.type = 'button';
    browseBtn.onclick = async () => {
      try {
        const picked = await window.pywebview?.api?.pick_folder?.('选择目标父目录', destInp.value.trim() || '');
        if (picked) {
          destInp.value = picked;
          if (srcSel) {
            const matched = otherSources.find(s => s.root.toLowerCase() === picked.toLowerCase());
            srcSel.value = matched ? matched.root : '';
          }
          schedulePreview(true);
        }
      } catch (_) {
        toast('打开文件夹选择框失败', true);
      }
    };
    grp.append(destInp, browseBtn);
    rDest.append(grp);
    card.append(rDest);

    const rName = el('div', 'modal-row');
    rName.append(el('label', '', '移动后的文件夹名称'));
    nameInp = el('input', 'd-input');
    nameInp.value = defaultName;
    nameInp.placeholder = '输入新文件夹名';
    rName.append(nameInp);
    card.append(rName);

    previewBox = el('div', 'move-preview-box');
    previewBox.textContent = '请选择目标父目录以预览迁移方式与冲突检查。';
    card.append(previewBox);

    const chkRow = el('label', 'chk-row');
    const chkBackup = document.createElement('input');
    chkBackup.type = 'checkbox';
    chkBackup.checked = true;
    chkRow.append(chkBackup, document.createTextNode('移动前自动生成一份本机 .xueji 安全备份（推荐）'));
    card.append(chkRow);

    const acts = el('div', 'modal-acts');
    const cBtn = el('button', 'btn', '取消');
    cBtn.type = 'button';
    cBtn.onclick = close;
    okBtn = el('button', 'btn primary', '开始移动');
    okBtn.type = 'button';
    okBtn.disabled = true;
    acts.append(cBtn, okBtn);
    card.append(acts);

    const renderPreview = res => {
      previewBox.className = 'move-preview-box';
      previewBox.replaceChildren();
      if (!res) {
        previewBox.textContent = '请选择目标父目录以预览迁移方式与冲突检查。';
        okBtn.disabled = true;
        return;
      }
      if (res.ok) {
        previewBox.classList.add('ok');
        const modeTitle = res.mode === 'merge'
          ? `🔗 将移动并合并到资料源「${res.target_source_name}」`
          : '📦 将整体搬家到新位置（保留独立资料源）';
        previewBox.append(el('div', 'move-preview-title', modeTitle));
        previewBox.append(el('div', '', res.mode === 'merge'
          ? `原「${source.name}」将被移除，所有视频与文件夹数据将迁入「${res.target_source_name} / ${res.dest_prefix}」，原有标签、笔记、封面、进度与专题全部保留。`
          : `资料源「${source.name}」的根目录将更新为以下新位置，全部存档保留。`));
        previewBox.append(el('div', 'move-preview-path', res.target_dir));
        const grid = el('div', 'move-preview-grid');
        grid.append(
          el('span', '', `磁盘大小：${res.file_count} 个文件 · ${fmtBytes(res.total_bytes)}`),
          el('span', '', `目标盘可用：${fmtBytes(res.free_bytes)}`),
          el('span', '', `移动方式：${res.same_volume ? '同分区直接移动（极快）' : '跨分区复制校验后清理原目录'}`),
          el('span', '', `目录数：${res.dir_count} 个子文件夹`),
        );
        previewBox.append(grid);
        okBtn.disabled = false;
      } else if (res.conflict) {
        previewBox.classList.add('warn');
        previewBox.append(el('div', 'move-preview-title', '⚠ 目标位置存在同名冲突'));
        previewBox.append(el('div', '', res.error));
        if (res.suggested_name) {
          const bar = el('div', 'move-conflict-bar');
          const useBtn = el('button', 'btn sm primary', `采用建议名称「${res.suggested_name}」`);
          useBtn.type = 'button';
          useBtn.onclick = () => {
            nameInp.value = res.suggested_name;
            schedulePreview(true);
          };
          bar.append(useBtn);
          previewBox.append(bar);
        }
        okBtn.disabled = true;
      } else {
        previewBox.classList.add('err');
        previewBox.append(el('div', 'move-preview-title', '无法执行移动'));
        previewBox.append(el('div', '', res.error || '请检查目标路径。'));
        okBtn.disabled = true;
      }
    };

    const runPreview = async () => {
      const destParent = destInp.value.trim();
      const folderName = nameInp.value.trim();
      if (!destParent) {
        lastPreview = null;
        renderPreview(null);
        return;
      }
      const seq = ++previewSeq;
      okBtn.disabled = true;
      previewBox.className = 'move-preview-box';
      previewBox.textContent = '正在检查路径、冲突与磁盘空间…';
      try {
        const res = await api('source_move_preview', {
          source_id: source.id,
          dest_parent: destParent,
          folder_name: folderName,
        });
        if (seq !== previewSeq) return;
        lastPreview = res;
        renderPreview(res);
      } catch (err) {
        if (seq !== previewSeq) return;
        lastPreview = null;
        renderPreview({ ok: false, error: err?.message || '预检失败' });
      }
    };

    const schedulePreview = (immediate = false) => {
      clearTimeout(previewTimer);
      if (immediate) {
        runPreview();
      } else {
        previewTimer = setTimeout(runPreview, 220);
      }
    };

    if (srcSel) {
      srcSel.onchange = () => {
        if (srcSel.value) {
          destInp.value = srcSel.value;
          schedulePreview(true);
        }
      };
    }
    destInp.oninput = () => {
      if (srcSel && srcSel.value && srcSel.value !== destInp.value.trim()) srcSel.value = '';
      schedulePreview(false);
    };
    nameInp.oninput = () => schedulePreview(false);

    okBtn.onclick = async () => {
      if (!lastPreview?.ok) return;
      okBtn.disabled = true;
      try {
        await api('source_move_start', {
          source_id: source.id,
          dest_parent: destInp.value.trim(),
          folder_name: nameInp.value.trim(),
          auto_backup: Boolean(chkBackup.checked),
        });
        close();
        toast(`已开始移动资料源「${source.name}」`);
        deps.watchTask('move');
      } catch (err) {
        toast(err.message, true);
        okBtn.disabled = false;
      }
    };
  }, { onCancel: () => {} });
}

export function openIncrementalScanModal(source, baseFolder = '') {
  const discoveredSet = new Set();
  const manualSet = new Set();
  const checkedSet = new Set();

  openModal((card, close) => {
    card.classList.add('wide');
    card.append(el('h3', '', '⚡ 扫描新增 / 指定文件夹'));
    card.append(el(
      'p',
      'modal-sub',
      baseFolder
        ? `资料源「${source.name}」 · 起始目录：${baseFolder}\n只扫描选中的文件夹，不扫描资料源其余目录。`
        : `资料源「${source.name}」 · ${source.root}\n自动发现新增文件夹或手动指定文件夹进行局部更新。`,
    ));

    const discoverBox = el('div', 'discover-box');
    const topBar = el('div', 'discover-toolbar');
    const topOnlyLbl = el('label', 'chk-row');
    topOnlyLbl.style.marginTop = '0';
    const topOnlyChk = document.createElement('input');
    topOnlyChk.type = 'checkbox';
    topOnlyChk.checked = false;
    topOnlyLbl.append(topOnlyChk, document.createTextNode('仅检查当前层一级目录（超快）'));
    const redetectBtn = el('button', 'btn sm subtle', '🔄 重新检测');
    redetectBtn.type = 'button';
    topBar.append(topOnlyLbl, redetectBtn);

    const statusLine = el('div', 'discover-toolbar');
    const statusText = el('span', '', '正在检测新增文件夹…');
    const selBtns = el('div', 'fav-mode-bar');
    const selAllBtn = el('button', 'mini-add', '全选');
    selAllBtn.type = 'button';
    const selNoneBtn = el('button', 'mini-add', '全不选');
    selNoneBtn.type = 'button';
    selBtns.append(selAllBtn, selNoneBtn);
    statusLine.append(statusText, selBtns);

    const listEl = el('div', 'discover-list');
    discoverBox.append(topBar, statusLine, listEl);
    card.append(discoverBox);

    const manualRow = el('div', 'modal-row');
    manualRow.append(el('label', '', '手动指定要局部扫描的文件夹（可输入相对路径或浏览选择）'));
    const grp = el('div', 'input-group');
    const pathInp = el('input', 'd-input');
    pathInp.placeholder = baseFolder ? `例如：${baseFolder}/新章节` : '例如：2026新增课程 或 完整磁盘路径';
    const addBtn = el('button', 'btn subtle', '加入');
    addBtn.type = 'button';
    const browseBtn = el('button', 'btn subtle', '📂 浏览…');
    browseBtn.type = 'button';
    grp.append(pathInp, addBtn, browseBtn);
    manualRow.append(grp);
    card.append(manualRow);

    const rootPrompt = el('div', 'move-preview-box warn');
    rootPrompt.style.display = 'none';
    card.append(rootPrompt);

    const acts = el('div', 'modal-acts');
    const cBtn = el('button', 'btn', '取消');
    cBtn.type = 'button';
    cBtn.onclick = close;
    const okBtn = el('button', 'btn primary', '开始局部扫描');
    okBtn.type = 'button';
    okBtn.disabled = true;
    acts.append(cBtn, okBtn);
    card.append(acts);

    const allKnownItems = () => {
      const map = new Map();
      for (const p of discoveredSet) map.set(p.toLowerCase(), { path: p, kind: 'new' });
      for (const p of manualSet) {
        if (!map.has(p.toLowerCase())) map.set(p.toLowerCase(), { path: p, kind: 'manual' });
      }
      return [...map.values()].sort((a, b) => a.path.localeCompare(b.path, undefined, { sensitivity: 'base' }));
    };

    const syncSubmitBtn = () => {
      const count = checkedSet.size;
      okBtn.disabled = count === 0;
      okBtn.textContent = count > 0 ? `开始局部扫描 (${count} 个文件夹)` : '开始局部扫描';
    };

    const renderList = () => {
      listEl.replaceChildren();
      const items = allKnownItems();
      if (!items.length) {
        const emptyMsg = el('div', 'modal-sub', '暂未发现未收录的新文件夹；你可以在上方点击“浏览…”直接指定任意已有文件夹局部更新。');
        emptyMsg.style.margin = '10px 8px';
        listEl.append(emptyMsg);
        syncSubmitBtn();
        return;
      }
      for (const item of items) {
        const row = el('label', 'discover-item');
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = checkedSet.has(item.path);
        cb.onchange = () => {
          if (cb.checked) checkedSet.add(item.path);
          else checkedSet.delete(item.path);
          syncSubmitBtn();
        };
        row.append(
          cb,
          el('span', 'discover-path', `📁 ${item.path}`),
          el('span', 'discover-badge', item.kind === 'new' ? '新增' : '指定'),
        );
        listEl.append(row);
      }
      syncSubmitBtn();
    };

    const showRootPrompt = () => {
      rootPrompt.style.display = 'block';
      rootPrompt.replaceChildren();
      rootPrompt.append(el('div', 'move-preview-title', '你选择了资料源根目录'));
      rootPrompt.append(el('div', '', '扫描根目录等同于全量扫描当前资料源。'));
      const bar = el('div', 'move-conflict-bar');
      const fullBtn = el('button', 'btn sm primary', '🔄 立即全量扫描根目录');
      fullBtn.type = 'button';
      fullBtn.onclick = async () => {
        fullBtn.disabled = true;
        try {
          await api('scan_start', { source_id: source.id });
          close();
          deps.watchTask('scan');
        } catch (err) {
          toast(err.message, true);
          fullBtn.disabled = false;
        }
      };
      bar.append(fullBtn);
      rootPrompt.append(bar);
    };

    const addTargetFolder = async rawPath => {
      const raw = String(rawPath || '').trim();
      if (!raw) return;
      rootPrompt.style.display = 'none';
      try {
        const res = await api('scan_resolve_folder', { source_id: source.id, path: raw });
        if (res.is_root) {
          showRootPrompt();
          return;
        }
        manualSet.add(res.relative_path);
        checkedSet.add(res.relative_path);
        pathInp.value = '';
        renderList();
      } catch (err) {
        toast(err.message, true);
      }
    };

    let detectSeq = 0;
    const runDiscover = async () => {
      const seq = ++detectSeq;
      redetectBtn.disabled = true;
      statusText.textContent = '正在快速检测新增文件夹…';
      try {
        const res = await api('scan_discover_new', {
          source_id: source.id,
          folder: baseFolder || '',
          top_level_only: Boolean(topOnlyChk.checked),
        });
        if (seq !== detectSeq) return;
        for (const p of discoveredSet) checkedSet.delete(p);
        discoveredSet.clear();
        for (const p of (res.folders || [])) {
          discoveredSet.add(p);
          checkedSet.add(p);
        }
        const n = discoveredSet.size;
        const skipNote = res.skipped ? `（跳过 ${res.skipped} 个受限项）` : '';
        statusText.textContent = n > 0
          ? `检测到 ${n} 个未收录的新文件夹${skipNote}`
          : `未发现未收录的新文件夹${skipNote}`;
        renderList();
      } catch (err) {
        if (seq !== detectSeq) return;
        statusText.textContent = err?.message || '检测失败';
        renderList();
      } finally {
        if (seq === detectSeq) redetectBtn.disabled = false;
      }
    };

    topOnlyChk.onchange = runDiscover;
    redetectBtn.onclick = runDiscover;
    selAllBtn.onclick = () => {
      for (const item of allKnownItems()) checkedSet.add(item.path);
      renderList();
    };
    selNoneBtn.onclick = () => {
      checkedSet.clear();
      renderList();
    };
    addBtn.onclick = () => addTargetFolder(pathInp.value);
    pathInp.addEventListener('keydown', e => {
      if (e.key === 'Enter') {
        e.preventDefault();
        addTargetFolder(pathInp.value);
      }
    });
    browseBtn.onclick = async () => {
      try {
        const baseClean = (source.root || '').replace(/[\\/]+$/, '');
        const initialDir = baseFolder ? `${baseClean}\\${baseFolder.replaceAll('/', '\\')}` : source.root;
        const picked = await window.pywebview?.api?.pick_folder?.('选择要扫描的文件夹', initialDir || '');
        if (picked) await addTargetFolder(picked);
      } catch (_) {
        toast('打开文件夹选择框失败', true);
      }
    };

    okBtn.onclick = async () => {
      const folders = [...checkedSet];
      if (!folders.length) return;
      okBtn.disabled = true;
      try {
        await api('scan_folders_start', { source_id: source.id, folders });
        close();
        deps.watchTask('scan');
      } catch (err) {
        toast(err.message, true);
        okBtn.disabled = false;
      }
    };

    runDiscover();
  });
}
