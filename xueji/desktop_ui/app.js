(() => {
  const TOKEN = document.querySelector('meta[name="xueji-token"]')?.content || '';
  const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

  const CHUNK_SIZE = 120;

  const state = {
    boot: null,
    nav: { kind: 'all' }, // all | continue | favorites | milk | duplicates | mobile_share | source | collection | tag
    history: [],
    videos: [],
    folders: [],
    catalogItems: [],
    renderedCount: 0,
    chunkObserver: null,
    dragVideoId: null,
    share: null,
    selected: new Set(), // 'v:<id>' or 'f:<sid>:<rel>'
    lastSelectedKey: null,
    viewMode: localStorage.getItem('xj_view') || 'grid',
    theme: localStorage.getItem('xj_theme') || 'light',
    q: '',
    filterState: '',
    sort: 'name',
    drawerOpen: false,
    detailVideoId: null,
    coverBust: 0,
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
      checked: new Set(),
    },
    activeTask: null,
  };

  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };

  function toast(text, err = false) {
    const t = el('div', 'toast' + (err ? ' err' : ''), text);
    $('toasts').append(t);
    setTimeout(() => t.remove(), err ? 4200 : 2800);
  }

  async function api(op, params = {}) {
    const res = await fetch('/api', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-XueJi-Token': TOKEN },
      body: JSON.stringify({ ...params, op }),
    });
    const data = await res.json().catch(() => ({ error: `请求失败 (${res.status})` }));
    if (!res.ok) throw new Error(data.error || '操作失败');
    return data;
  }

  function fmtDur(sec) {
    if (!sec || sec <= 0) return '';
    const s = Math.floor(sec);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${m}:${String(r).padStart(2, '0')}`;
  }

  function fmtSize(bytes) {
    const n = Number(bytes || 0);
    if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
    if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
    return Math.max(1, Math.round(n / 1024)) + ' KB';
  }

  function fmtRes(w, h) {
    if (!w || !h) return '';
    const m = Math.min(w, h);
    if (m >= 2100) return '4K';
    if (m >= 1400) return '2K';
    if (m >= 1000) return '1080p';
    if (m >= 700) return '720p';
    return `${w}×${h}`;
  }

  function coverUrl(vid) {
    return `/cover/${vid}` + (state.coverBust ? `?v=${state.coverBust}` : '');
  }

  function toLocalInputValue(d = new Date()) {
    const pad = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function applyTheme(t) {
    state.theme = t === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', state.theme);
    $('themeBtn').textContent = state.theme === 'dark' ? '☀️' : '🌙';
    localStorage.setItem('xj_theme', state.theme);
    try { window.pywebview?.api?.set_theme?.(state.theme); } catch (_) {}
  }

  function applyViewMode(m) {
    state.viewMode = m === 'list' ? 'list' : 'grid';
    $('viewGridBtn').classList.toggle('active', state.viewMode === 'grid');
    $('viewListBtn').classList.toggle('active', state.viewMode === 'list');
    localStorage.setItem('xj_view', state.viewMode);
  }

  /* ---------- Modal System ---------- */
  function openModal(buildFn) {
    const card = $('modalCard');
    card.replaceChildren();
    buildFn(card, closeModal);
    $('modalBackdrop').classList.add('open');
  }
  function closeModal() {
    $('modalBackdrop').classList.remove('open');
  }
  $('modalBackdrop').addEventListener('click', e => {
    if (e.target === $('modalBackdrop')) closeModal();
  });

  function confirmModal(title, message, confirmText = '确定', danger = false) {
    return new Promise(resolve => {
      openModal((card, close) => {
        card.append(el('h3', '', title), el('p', 'modal-sub', message));
        const acts = el('div', 'modal-acts');
        const cBtn = el('button', 'btn', '取消');
        cBtn.onclick = () => { close(); resolve(false); };
        const okBtn = el('button', 'btn ' + (danger ? 'danger' : 'primary'), confirmText);
        okBtn.onclick = () => { close(); resolve(true); };
        acts.append(cBtn, okBtn);
        card.append(acts);
        setTimeout(() => okBtn.focus(), 30);
      });
    });
  }

  function promptModal(title, subtitle, initial = '', placeholder = '', confirmText = '保存') {
    return new Promise(resolve => {
      openModal((card, close) => {
        card.append(el('h3', '', title));
        if (subtitle) card.append(el('p', 'modal-sub', subtitle));
        const inp = el('input', 'd-input');
        inp.value = initial;
        inp.placeholder = placeholder;
        card.append(inp);
        const acts = el('div', 'modal-acts');
        const cBtn = el('button', 'btn', '取消');
        cBtn.onclick = () => { close(); resolve(null); };
        const okBtn = el('button', 'btn primary', confirmText);
        const submit = () => { close(); resolve(inp.value); };
        okBtn.onclick = submit;
        inp.addEventListener('keydown', e => { if (e.key === 'Enter') submit(); });
        acts.append(cBtn, okBtn);
        card.append(acts);
        setTimeout(() => { inp.focus(); inp.select(); }, 30);
      });
    });
  }

  function openMilkModal(video, position = 0) {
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
      cBtn.onclick = close;
      const okBtn = el('button', 'btn amber', '确认记录 🥛');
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
          await refreshAll();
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

  function openEditMilkModal(it) {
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
      cBtn.onclick = close;
      const okBtn = el('button', 'btn primary', '保存修改');
      const submit = async () => {
        okBtn.disabled = true;
        try {
          const payload = { log_id: it.id, note: noteInp.value.trim() };
          if (dtInp.value) payload.recorded_at = dtInp.value.length === 16 ? dtInp.value + ':00' : dtInp.value;
          await api('milk_update', payload);
          close();
          toast('牛奶记录已更新');
          await loadMilkView();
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

  async function openBackfillMilkModal() {
    let allVideos = [];
    try {
      const res = await api('list', { sort: 'milk' });
      allVideos = res.videos || [];
    } catch (err) {
      toast(err.message, true);
      return;
    }
    if (!allVideos.length) {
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
      const fillOptions = (kw = '') => {
        vSel.replaceChildren();
        const needle = kw.trim().toLowerCase();
        const matched = (needle ? allVideos.filter(v => v.name.toLowerCase().includes(needle)) : allVideos).slice(0, 120);
        for (const v of matched) {
          const o = document.createElement('option');
          o.value = String(v.id);
          o.textContent = v.name + (v.milk_total ? ` (累计 ${v.milk_total} 杯)` : '');
          vSel.append(o);
        }
      };
      fillOptions();
      qInp.oninput = () => fillOptions(qInp.value);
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
      cBtn.onclick = close;
      const okBtn = el('button', 'btn amber', '确认补记 🥛');
      okBtn.onclick = async () => {
        if (!vSel.value) { toast('请先选择一个视频', true); return; }
        okBtn.disabled = true;
        try {
          const rec = dtInp.value ? (dtInp.value.length === 16 ? dtInp.value + ':00' : dtInp.value) : null;
          await api('milk_add', { video_id: Number(vSel.value), position: 0, note: noteInp.value.trim(), recorded_at: rec });
          close();
          toast('🥛 历史牛奶记录已补记');
          await refreshAll();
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

  function openSourceModal(existing = null) {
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
        } catch (err) {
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
      cBtn.onclick = close;
      const okBtn = el('button', 'btn primary', existing ? '保存修改' : '保存资料源');
      okBtn.onclick = async () => {
        okBtn.disabled = true;
        try {
          if (existing) {
            await api('source_edit', { source_id: existing.id, name: nameInp.value.trim(), root: rootInp.value.trim() });
            close();
            toast('资料源已更新');
            await refreshAll();
          } else {
            const res = await api('source_add', {
              name: nameInp.value.trim(), root: rootInp.value.trim(), scan: Boolean(scanChk?.checked),
            });
            close();
            toast('资料源已添加');
            if (scanChk?.checked) watchTask('scan');
            await navigate({ kind: 'source', source_id: res.id, folder: '' });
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

  function openBackupModal() {
    openModal((card, close) => {
      card.append(el('h3', '', '💾 本机资料库备份与恢复'));
      card.append(el('p', 'modal-sub', `当前存档位置：${state.boot?.db_path || ''}\n备份仅保存目录、标签、备注、专题与牛奶记录，不包含视频文件。`));
      const acts = el('div', 'd-btn-row');
      const expBtn = el('button', 'btn primary', '📤 导出备份 (.xueji)…');
      expBtn.onclick = async () => {
        const res = await window.pywebview?.api?.export_backup?.();
        if (res?.error) toast(res.error, true);
        else if (res?.ok) { close(); toast('备份已导出：' + res.path); }
      };
      const impBtn = el('button', 'btn', '📥 恢复已有备份…');
      impBtn.onclick = async () => {
        const res = await window.pywebview?.api?.restore_backup?.();
        if (res?.error) toast(res.error, true);
        else if (res?.ok) {
          close();
          toast('资料库已恢复（旧库已自动另存备份）');
          state.coverBust++;
          await navigate({ kind: 'all' });
        }
      };
      acts.append(expBtn, impBtn);
      card.append(acts);
      const foot = el('div', 'modal-acts');
      const closeBtn = el('button', 'btn', '关闭');
      closeBtn.onclick = close;
      foot.append(closeBtn);
      card.append(foot);
    });
  }

  function openTagPickerModal(ids, folders = [], initial = [], replace = false) {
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
      cBtn.onclick = close;
      const okBtn = el('button', 'btn primary', '保存标签');
      const submit = async () => {
        const extra = inp.value.split(/[,，;；\n]+/).map(x => x.trim()).filter(Boolean);
        for (const t of extra) selected.add(t);
        try {
          await api('batch_tags', { ids, folders, tags: [...selected], replace });
          close();
          toast('标签已保存');
          await refreshAll();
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

  /* ---------- Context Menu ---------- */
  function hideCtx() { $('ctxMenu').classList.remove('open'); }
  document.addEventListener('click', hideCtx);
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { hideCtx(); closeModal(); } });

  function showCtx(x, y, items) {
    const m = $('ctxMenu');
    m.replaceChildren();
    for (const it of items) {
      if (it === 'sep') { m.append(el('div', 'ctx-sep')); continue; }
      const b = el('button', 'ctx-item' + (it.danger ? ' danger' : ''));
      b.type = 'button';
      b.textContent = it.label;
      b.onclick = () => { hideCtx(); it.fn(); };
      m.append(b);
    }
    m.classList.add('open');
    const rect = m.getBoundingClientRect();
    m.style.left = Math.min(window.innerWidth - rect.width - 8, x) + 'px';
    m.style.top = Math.min(window.innerHeight - rect.height - 8, y) + 'px';
  }

  /* ---------- Sidebar Rendering ---------- */
  function syncShareIndicator() {
    const running = Boolean(state.share?.running);
    $('shareDot')?.classList.toggle('on', running);
    $('mobileLinkBtn')?.classList.toggle('active', state.nav.kind === 'mobile_share');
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

    // Sources & folder tree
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
          { label: '🔄 手动扫描目录', fn: () => startScan(s.id) },
          { label: '🖼 补充视频封面', fn: () => startThumbs({ source_id: s.id }) },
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

    // Collections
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
            if (val && val.trim()) { await api('collection_rename', { collection_id: c.id, name: val.trim() }); await refreshAll(); }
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

    // Tags
    const tagWrap = $('tagNav');
    tagWrap.replaceChildren();
    for (const t of b.tags.slice(0, 36)) {
      const active = state.nav.kind === 'tag' && state.nav.tag === t.tag;
      const p = el('button', 'tag-pill' + (active ? ' active' : ''), `#${t.tag} · ${t.count}`);
      p.type = 'button';
      p.onclick = () => navigate({ kind: 'tag', tag: t.tag });
      tagWrap.append(p);
    }
  }

  /* ---------- Topbar Breadcrumbs ---------- */
  function renderTopbar() {
    const crumbs = $('crumbs');
    crumbs.replaceChildren();
    const isCatalog = !['milk', 'duplicates', 'mobile_share'].includes(state.nav.kind);
    $('catalogControls').style.display = isCatalog ? 'flex' : 'none';
    $('sortSelect').style.display = (state.nav.kind === 'collection' || state.nav.kind === 'continue') ? 'none' : '';
    $('upBtn').disabled = !(state.nav.kind === 'source' && state.nav.folder);

    const pushCrumb = (label, fn, isCur = false) => {
      if (crumbs.childElementCount) crumbs.append(el('span', 'crumb-sep', '/'));
      const b = el('button', 'crumb' + (isCur ? ' current' : ''), label);
      b.type = 'button';
      if (fn) b.onclick = fn;
      crumbs.append(b);
    };

    if (state.nav.kind === 'all') pushCrumb('全部视频', null, true);
    else if (state.nav.kind === 'continue') pushCrumb('⏱ 继续观看', null, true);
    else if (state.nav.kind === 'favorites') pushCrumb('♥ 我喜欢的', null, true);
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

  /* ---------- Selection Helpers ---------- */
  function selectedVideoIds() {
    return [...state.selected].filter(k => k.startsWith('v:')).map(k => Number(k.slice(2)));
  }
  function selectedFolders() {
    const out = [];
    for (const k of state.selected) {
      if (k.startsWith('f:')) {
        const rest = k.slice(2);
        const idx = rest.indexOf(':');
        out.push({ source_id: Number(rest.slice(0, idx)), relative_path: rest.slice(idx + 1) });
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
    for (const node of document.querySelectorAll('[data-key]')) {
      node.classList.toggle('selected', state.selected.has(node.dataset.key));
    }
    if (vids.length === 1 && state.drawerOpen) {
      loadDetailDrawer(vids[0]);
    }
  }

  function handleSelect(key, e) {
    const allKeys = state.catalogItems.length
      ? state.catalogItems.map(it => it.key)
      : [...document.querySelectorAll('[data-key]')].map(n => n.dataset.key);
    if (e.shiftKey && state.lastSelectedKey && allKeys.includes(state.lastSelectedKey)) {
      const a = allKeys.indexOf(state.lastSelectedKey);
      const b = allKeys.indexOf(key);
      const [lo, hi] = a < b ? [a, b] : [b, a];
      if (!e.ctrlKey && !e.metaKey) state.selected.clear();
      for (let i = lo; i <= hi; i++) state.selected.add(allKeys[i]);
    } else if (e.ctrlKey || e.metaKey) {
      state.selected.has(key) ? state.selected.delete(key) : state.selected.add(key);
      state.lastSelectedKey = key;
    } else {
      state.selected.clear();
      state.selected.add(key);
      state.lastSelectedKey = key;
    }
    updateSelectionUI();
  }

  function disconnectChunkObserver() {
    if (state.chunkObserver) {
      state.chunkObserver.disconnect();
      state.chunkObserver = null;
    }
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
    await loadCatalog();
  }

  async function removeFromCurrentCollection(ids) {
    if (state.nav.kind !== 'collection' || !ids.length) return;
    await api('collection_remove', { collection_id: state.nav.collection_id, ids });
    toast(`已从专题移出 ${ids.length} 个视频`);
    await refreshAll();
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
    await loadCatalog();
  }

  /* ---------- Catalog Rendering (Incremental Chunked Batching) ---------- */
  async function loadCatalog() {
    const params = {
      q: state.q,
      state: state.filterState,
      sort: state.sort,
    };
    if (state.nav.kind === 'source') { params.source_id = state.nav.source_id; params.folder = state.nav.folder || ''; }
    else if (state.nav.kind === 'continue') params.continue_watching = true;
    else if (state.nav.kind === 'favorites') params.favorite = true;
    else if (state.nav.kind === 'collection') params.collection_id = state.nav.collection_id;
    else if (state.nav.kind === 'tag') params.tag = state.nav.tag;

    const data = await api('list', params);
    state.videos = data.videos;
    state.folders = data.folders;
    state.selected.clear();
    updateSelectionUI();
    renderCatalog(data);
  }

  function renderCatalog() {
    disconnectChunkObserver();
    const stage = $('stage');
    stage.replaceChildren();

    const meta = el('div', 'stage-meta');
    const summaryParts = [];
    if (state.folders.length) summaryParts.push(`${state.folders.length} 个文件夹`);
    summaryParts.push(`${state.videos.length.toLocaleString()} 个视频`);
    if (state.nav.kind === 'collection') summaryParts.push('按专题顺序排列（可拖拽卡片或点上下按钮调整顺序）');
    else if (state.nav.kind === 'continue') summaryParts.push('按最近观看排序 · 双击立即续播');
    meta.append(el('span', '', summaryParts.join(' · ')), el('span', '', '双击播放 · 右键更多操作 · Ctrl/Shift 多选'));
    stage.append(meta);

    state.catalogItems = [
      ...state.folders.map(f => ({ kind: 'folder', key: `f:${f.source_id}:${f.relative_path}`, data: f })),
      ...state.videos.map((v, idx) => ({ kind: 'video', key: `v:${v.id}`, data: v, videoIndex: idx })),
    ];
    state.renderedCount = 0;

    if (!state.catalogItems.length) {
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

    const appendChunk = () => {
      if (state.renderedCount >= state.catalogItems.length) return;
      const end = Math.min(state.catalogItems.length, state.renderedCount + CHUNK_SIZE);
      const frag = document.createDocumentFragment();
      for (let i = state.renderedCount; i < end; i++) {
        const it = state.catalogItems[i];
        const node = it.kind === 'folder'
          ? (isList ? buildFolderListRow(it.data) : buildFolderCard(it.data))
          : (isList ? buildVideoListRow(it.data, it.videoIndex) : buildVideoCard(it.data, it.videoIndex));
        if (state.selected.has(it.key)) node.classList.add('selected');
        frag.append(node);
      }
      container.append(frag);
      state.renderedCount = end;
      if (state.renderedCount < state.catalogItems.length) {
        sentinel.style.display = 'flex';
        sentinelText.textContent = `已加载 ${state.renderedCount.toLocaleString()} / ${state.catalogItems.length.toLocaleString()} 项 · 下拉自动补齐`;
      } else {
        sentinel.style.display = 'none';
        disconnectChunkObserver();
      }
    };

    loadMoreBtn.onclick = appendChunk;
    appendChunk();

    if (state.renderedCount < state.catalogItems.length && typeof IntersectionObserver !== 'undefined') {
      state.chunkObserver = new IntersectionObserver(entries => {
        if (entries.some(e => e.isIntersecting)) appendChunk();
      }, { root: stage, rootMargin: '420px 0px' });
      state.chunkObserver.observe(sentinel);
    }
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
          col.append(img);
        } else {
          col.append(el('div', 'fc-empty'));
        }
      }
      cover.append(col);
    } else {
      const ph = el('div', 'cover-placeholder');
      ph.append(el('div', 'ph-ico', '📁'), el('span', '', f.video_count != null ? `${f.video_count} 个视频` : '文件夹'));
      cover.append(ph);
    }
    cover.append(el('span', 'pill-folder-tag', (f.pinned ? '📌 ' : '') + '文件夹'));

    const tr = el('div', 'cover-badges-tr');
    const hb = el('button', 'badge-heart' + (f.favorite ? ' liked' : ''), f.favorite ? `♥ ${f.favorite}` : '♡');
    hb.type = 'button';
    hb.onclick = async e => {
      e.stopPropagation();
      await api('batch_favorite', { folders: [{ source_id: f.source_id, relative_path: f.relative_path }], add: true });
      await refreshAll();
    };
    tr.append(hb);
    cover.append(tr);

    const body = el('div', 'card-body');
    body.append(el('div', 'card-title', f.name));
    const sub = el('div', 'card-sub');
    const info = [f.video_count != null ? `${f.video_count} 个视频` : '', f.opens ? `进入 ${f.opens} 次` : '', f.source_name].filter(Boolean).join(' · ');
    sub.append(el('span', 'card-sub-left', info || '双击进入文件夹'));
    body.append(sub);
    if (f.tags?.length) {
      const tRow = el('div', 'card-tags');
      for (const t of f.tags.slice(0, 3)) tRow.append(el('span', 'mini-tag', '#' + t));
      body.append(tRow);
    }
    card.append(cover, body);

    card.onclick = e => handleSelect(key, e);
    card.ondblclick = () => openFolderNav(f.source_id, f.relative_path);
    card.oncontextmenu = e => {
      e.preventDefault();
      if (!state.selected.has(key)) handleSelect(key, e);
      showCtx(e.clientX, e.clientY, [
        { label: '📂 打开文件夹', fn: () => openFolderNav(f.source_id, f.relative_path) },
        'sep',
        { label: '♥ 喜欢 +1', fn: async () => { await api('batch_favorite', { folders: [{ source_id: f.source_id, relative_path: f.relative_path }], add: true }); await refreshAll(); } },
        { label: f.pinned ? '取消置顶' : '📌 置顶文件夹', fn: async () => { await api('folder_pin', { source_id: f.source_id, folder: f.relative_path, value: !f.pinned }); await refreshAll(); } },
        { label: '🏷 编辑文件夹标签…', fn: () => openTagPickerModal([], [{ source_id: f.source_id, relative_path: f.relative_path }], f.tags || [], true) },
        'sep',
        { label: '✂ 剪切文件夹', fn: () => copySelection(true) },
        { label: '📋 复制文件夹', fn: () => copySelection(false) },
      ]);
    };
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
        reorderCollectionDrag(state.dragVideoId, v.id);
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
    hb.onclick = async e => {
      e.stopPropagation();
      await api('batch_favorite', { ids: [v.id], add: true });
      await refreshAll();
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
      upB.onclick = e => { e.stopPropagation(); moveCollectionItem(v.id, -1); };
      const dnB = el('button', 'col-mini-btn', '↓ 下移');
      dnB.type = 'button'; dnB.disabled = idx >= state.videos.length - 1;
      dnB.onclick = e => { e.stopPropagation(); moveCollectionItem(v.id, 1); };
      const rmB = el('button', 'col-mini-btn danger', '移出');
      rmB.type = 'button';
      rmB.onclick = e => { e.stopPropagation(); removeFromCurrentCollection([v.id]); };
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
    const th = el('div', 'list-thumb', '📁');
    const info = el('div');
    info.append(el('div', 'list-name', (f.pinned ? '📌 ' : '') + f.name), el('div', 'list-sub', `${f.video_count ?? 0} 个视频`));
    row.append(
      th, info,
      el('div', 'list-sub', (f.tags || []).map(t => '#' + t).join(' ') || '—'),
      el('span', 'list-sub', '文件夹'),
      el('span', 'list-sub', f.favorite ? `♥ ${f.favorite}` : '—'),
      el('span', 'list-sub', f.source_name || ''),
    );
    row.onclick = e => handleSelect(key, e);
    row.ondblclick = () => openFolderNav(f.source_id, f.relative_path);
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
      const u = el('button', 'btn sm subtle', '↑'); u.disabled = idx === 0;
      u.onclick = e => { e.stopPropagation(); moveCollectionItem(v.id, -1); };
      const d = el('button', 'btn sm subtle', '↓'); d.disabled = idx >= state.videos.length - 1;
      d.onclick = e => { e.stopPropagation(); moveCollectionItem(v.id, 1); };
      const r = el('button', 'btn sm danger', '✕');
      r.onclick = e => { e.stopPropagation(); removeFromCurrentCollection([v.id]); };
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
    const items = [
      { label: '▶ 沉浸播放器播放', fn: () => playVideo(v.id) },
      { label: '🪟 系统默认播放器', fn: () => playVideo(v.id, null, true) },
      { label: '📂 打开所在文件夹', fn: () => openFolderOnDisk(v.id) },
      'sep',
      { label: '🥛 记录一杯牛奶…', fn: () => openMilkModal(v, v.play_position || 0) },
      { label: '📅 查看本视频牛奶时间线', fn: () => openVideoMilkTimeline(v) },
      { label: '♥ 喜欢 +1', fn: async () => { await api('batch_favorite', { ids: [v.id], add: true }); await refreshAll(); } },
      { label: '✎ 自定义喜欢次数…', fn: async () => {
        const n = await promptModal('自定义喜欢次数', '输入 0 表示取消喜欢', String(v.favorite || 0));
        if (n !== null && /^\d+$/.test(n.trim())) { await api('set_like_count', { vid: v.id, value: Number(n.trim()) }); await refreshAll(); }
      }},
      { label: 'ⓘ 查看 / 编辑详情', fn: () => { setDrawer(true); loadDetailDrawer(v.id); } },
      { label: '🏷 编辑标签…', fn: () => openTagPickerModal([v.id], [], v.tags || [], true) },
      { label: '🖼 重新生成封面', fn: () => startThumbs({ video_ids: [v.id], force: true }) },
    ];
    if (state.nav.kind === 'collection') {
      items.push(
        'sep',
        { label: '⬆ 专题中上移', fn: () => moveCollectionItem(v.id, -1) },
        { label: '⬇ 专题中下移', fn: () => moveCollectionItem(v.id, 1) },
        { label: '↩ 移出当前专题', fn: () => removeFromCurrentCollection([v.id]) },
      );
    }
    items.push(
      'sep',
      { label: '✂ 剪切', fn: () => copySelection(true) },
      { label: '📋 复制', fn: () => copySelection(false) },
      'sep',
      { label: '🗑 移入系统回收站…', danger: true, fn: () => trashSelectedVideos([v.id]) },
    );
    showCtx(e.clientX, e.clientY, items);
  }

  function openVideoMilkTimeline(video) {
    state.milk.year = 'all';
    state.milk.month = null;
    state.milk.date = null;
    state.milk.q = '';
    state.milk.tab = 'timeline';
    state.milk.videoFilter = { video_id: video.id, snapshot_key: null, label: video.name };
    navigate({ kind: 'milk' });
  }

  /* ---------- Detail Drawer ---------- */
  function setDrawer(open) {
    state.drawerOpen = open;
    $('detailDrawer').classList.toggle('open', open);
    $('detailToggleBtn').classList.toggle('active', open);
    if (open) {
      const vids = selectedVideoIds();
      if (vids.length === 1) loadDetailDrawer(vids[0]);
      else if (state.detailVideoId) loadDetailDrawer(state.detailVideoId);
      else $('drawerBody').replaceChildren(el('p', 'modal-sub', '在列表中单击一个视频，这里会显示完整详情、标签、备注与片段标记。'));
    }
  }

  async function loadDetailDrawer(vid) {
    state.detailVideoId = vid;
    const body = $('drawerBody');
    try {
      const v = await api('video_detail', { id: vid });
      body.replaceChildren();

      const cov = el('div', 'd-cover');
      if (v.has_thumb) {
        const img = document.createElement('img');
        img.src = coverUrl(v.id);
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
      playB.style.flex = '1';
      playB.onclick = () => playVideo(v.id);
      const dirB = el('button', 'btn', '📂 目录');
      dirB.onclick = () => openFolderOnDisk(v.id);
      row1.append(playB, dirB);
      body.append(row1);

      const row2 = el('div', 'd-btn-row');
      const favB = el('button', 'btn ' + (v.favorite ? 'rose' : ''), v.favorite ? `♥ 喜欢 ${v.favorite}` : '♡ 喜欢');
      favB.style.flex = '1';
      favB.onclick = async () => { await api('batch_favorite', { ids: [v.id], add: true }); await refreshAll(); await loadDetailDrawer(v.id); };
      const mk = v.milk || { year: 0, total: 0 };
      const milkLbl = mk.total > 0 ? `🥛 本年${mk.year}/总${mk.total}` : '🥛 记一杯';
      const milkB = el('button', 'btn ' + (mk.total > 0 ? 'amber' : ''), milkLbl);
      milkB.style.flex = '1';
      milkB.onclick = () => openMilkModal(v, v.playback?.position || 0);
      row2.append(favB, milkB);
      body.append(row2);

      const tlBtn = el('button', 'btn sm subtle', mk.total > 0 ? `📅 查看本视频牛奶时间线 (${mk.total} 条)` : '📅 查看本视频牛奶时间线');
      tlBtn.style.cssText = 'width:100%;margin-bottom:14px';
      tlBtn.onclick = () => openVideoMilkTimeline(v);
      body.append(tlBtn);

      // Tags
      const tagF = el('div', 'd-field');
      const tl = el('div', 'd-label');
      tl.append(el('span', '', '标签'));
      const pickB = el('button', 'mini-add', '选择 / 新增');
      pickB.onclick = () => openTagPickerModal([v.id], [], v.tags || [], true);
      tl.append(pickB);
      const tagInp = el('input', 'd-input');
      tagInp.value = (v.tags || []).join('，');
      tagInp.placeholder = '逗号分隔，如：Python，入门';
      tagF.append(tl, tagInp);
      body.append(tagF);

      // State
      const stF = el('div', 'd-field');
      stF.append(el('div', 'd-label', '学习状态'));
      let curState = v.state;
      const seg = el('div', 'state-seg');
      const renderSeg = () => {
        seg.replaceChildren();
        for (const s of ['未学', '在学', '已学']) {
          const b = el('button', 'state-opt' + (s === curState ? ' active' : ''), s);
          b.type = 'button';
          b.onclick = () => { curState = s; renderSeg(); };
          seg.append(b);
        }
      };
      renderSeg();
      stF.append(seg);
      body.append(stF);

      // Notes
      const noteF = el('div', 'd-field');
      noteF.append(el('div', 'd-label', '独立备注'));
      const noteTa = el('textarea', 'd-textarea');
      noteTa.value = v.notes || '';
      noteTa.placeholder = '记录内容摘要、心得或重点…';
      noteF.append(noteTa);
      body.append(noteF);

      const saveB = el('button', 'btn primary', '保存修改');
      saveB.style.width = '100%';
      saveB.onclick = async () => {
        const tags = tagInp.value.split(/[,，;；\n]+/).map(x => x.trim()).filter(Boolean);
        await api('video_edit', { id: v.id, tags, notes: noteTa.value, state: curState });
        toast('详情修改已保存');
        await refreshAll();
      };
      body.append(saveB);

      // Markers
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

      // Path & Relink
      const pf = el('div', 'd-field');
      pf.style.marginTop = '16px';
      const pl = el('div', 'd-label');
      pl.append(el('span', '', '相对路径'));
      const relB = el('button', 'mini-add', '重新定位…');
      relB.onclick = async () => {
        const res = await window.pywebview?.api?.relink_video?.(v.id);
        if (res?.error) toast(res.error, true);
        else if (res?.ok) { toast('已重新定位视频路径'); await refreshAll(); await loadDetailDrawer(v.id); }
      };
      pl.append(relB);
      const pInp = el('input', 'd-input');
      pInp.readOnly = true;
      pInp.value = v.relative_path;
      pf.append(pl, pInp);
      body.append(pf);
    } catch (err) {
      body.replaceChildren(el('p', 'modal-sub', err.message));
    }
  }

  /* ---------- Milk Dashboard View ---------- */
  async function loadMilkView() {
    const m = state.milk;
    const data = await api('milk_stats', {
      year: m.year === 'all' ? null : m.year,
      month: m.month,
      date: m.date,
      video_id: m.videoFilter?.video_id ?? null,
      snapshot_key: m.videoFilter?.snapshot_key ?? null,
      q: m.q,
      sort: m.sort,
    });
    m.data = data;
    if (state.boot && data.counts) {
      state.boot.counts = { ...state.boot.counts, ...data.counts };
      $('badgeMilk').textContent = data.counts.milk_year ?? 0;
    }
    renderMilkView();
  }

  function renderMilkView() {
    const stage = $('stage');
    stage.replaceChildren();
    const m = state.milk;
    const d = m.data;
    if (!d) return;

    const curYear = new Date().getFullYear();
    const years = [...new Set([curYear, ...(d.years || [])])].sort((a, b) => b - a);
    const periodLabel = m.year === 'all' ? '全部累计' : `${m.year} 年`;

    // Year Pills + Refresh
    const head = el('div', 'milk-head');
    const pills = el('div', 'year-pills');
    for (const y of years) {
      const b = el('button', 'year-pill' + (m.year === y ? ' active' : ''), `${y} 年`);
      b.onclick = () => { m.year = y; m.month = null; m.date = null; loadMilkView(); };
      pills.append(b);
    }
    const allB = el('button', 'year-pill' + (m.year === 'all' ? ' active' : ''), '全部年份');
    allB.onclick = () => { m.year = 'all'; m.month = null; m.date = null; loadMilkView(); };
    pills.append(allB);
    const headRight = el('div', '');
    headRight.style.cssText = 'display:flex;gap:8px;align-items:center';
    const addOldB = el('button', 'btn amber sm', '＋ 补记牛奶');
    addOldB.onclick = openBackfillMilkModal;
    const refB = el('button', 'btn subtle sm', '↻ 同步刷新');
    refB.onclick = () => loadMilkView();
    headRight.append(addOldB, refB);
    head.append(pills, headRight);
    stage.append(head);

    // 4 KPI Cards
    const s = d.summary;
    const kpi = el('div', 'kpi-grid');
    const addKpi = (lbl, val, sub, valCls = '', onClick = null) => {
      const c = el('div', 'kpi-card' + (onClick ? ' clickable' : ''));
      c.append(el('div', 'kpi-lbl', lbl), el('div', 'kpi-val ' + valCls, val), el('div', 'kpi-sub', sub));
      if (onClick) c.onclick = onClick;
      kpi.append(c);
    };
    addKpi(
      `${periodLabel}牛奶`, `${s.total.toLocaleString()} 杯`,
      (m.year === 'all' || m.year === curYear) ? `今日 ${s.today} 杯 · 本月 ${s.this_month} 杯` : `${m.year} 全年总计`,
      'amber',
    );
    const avg = s.days ? (s.total / s.days).toFixed(2) : '0.00';
    addKpi('打卡天数', `${s.days.toLocaleString()} 天`, s.days ? `活跃日均 ${avg} 杯` : '尚未打卡', 'accent');
    addKpi('涉及视频', `${s.videos.toLocaleString()} 个`, '去重统计 · 删除视频保留历史');
    if (s.top_video) {
      const tv = s.top_video;
      addKpi(
        '本周期最爱视频', tv.video_name,
        `${periodLabel} ${tv.year_count} 杯 · 累计 ${tv.total_count} 杯（点击筛选）`,
        'sm',
        () => filterMilkToVideo(tv),
      );
    } else {
      addKpi('本周期最爱视频', '暂无记录', '播放视频时点「🥛 牛奶」打卡', 'sm');
    }
    stage.append(kpi);

    // Dual Analytics Row: 12-Month Bars + 52-Week Calendar Heatmap
    const ag = el('div', 'analytics-grid');

    // Left: Monthly bar chart
    const barCard = el('div', 'panel-card');
    const bh = el('div', 'panel-head');
    bh.append(el('span', 'panel-title', `${periodLabel}月度分布`), el('span', 'panel-hint', '点击月份筛选'));
    barCard.append(bh);
    const bars = el('div', 'month-bars');
    const maxM = Math.max(1, ...(s.monthly || [0]));
    (s.monthly || Array(12).fill(0)).forEach((cnt, idx) => {
      const mon = idx + 1;
      const col = el('div', 'm-col' + (m.month === mon ? ' selected' : ''));
      const val = el('div', 'm-val', cnt > 0 ? String(cnt) : '');
      const bw = el('div', 'm-bar-wrap');
      const bar = el('div', 'm-bar' + (cnt === 0 ? ' zero' : ''));
      bar.style.height = cnt > 0 ? Math.max(10, Math.round((cnt / maxM) * 100)) + '%' : '4px';
      bw.append(bar);
      col.append(val, bw, el('div', 'm-lbl', `${mon}月`));
      col.onclick = () => {
        m.month = m.month === mon ? null : mon;
        m.date = null;
        loadMilkView();
      };
      bars.append(col);
    });
    barCard.append(bars);
    ag.append(barCard);

    // Right: Annual Calendar Heatmap
    const heatCard = el('div', 'panel-card');
    const hh = el('div', 'panel-head');
    const heatYear = m.year === 'all' ? curYear : m.year;
    hh.append(el('span', 'panel-title', `${heatYear} 每日热力图`), el('span', 'panel-hint', '点击某天查看当日记录'));
    heatCard.append(hh);
    const hScroll = el('div', 'heatmap-scroll');
    const hGrid = el('div', 'heatmap-grid');
    const daily = d.daily || {};
    const jan1 = new Date(heatYear, 0, 1);
    const dec31 = new Date(heatYear, 11, 31);
    // Align start to Sunday of first week
    const startPad = jan1.getDay();
    for (let i = 0; i < startPad; i++) {
      const blank = el('div', 'heat-cell');
      blank.style.visibility = 'hidden';
      hGrid.append(blank);
    }
    for (let dt = new Date(jan1); dt <= dec31; dt.setDate(dt.getDate() + 1)) {
      const ds = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
      const c = daily[ds] || 0;
      const lvl = c === 0 ? '' : c === 1 ? ' l1' : c === 2 ? ' l2' : c === 3 ? ' l3' : ' l4';
      const cell = el('div', 'heat-cell' + lvl + (m.date === ds ? ' active' : ''));
      cell.title = `${ds} · ${c} 杯`;
      cell.onclick = () => {
        if (m.year === 'all') m.year = heatYear;
        m.date = m.date === ds ? null : ds;
        m.month = null;
        m.tab = 'timeline';
        loadMilkView();
      };
      hGrid.append(cell);
    }
    hScroll.append(hGrid);
    const legend = el('div', 'heat-legend');
    legend.append(document.createTextNode('少 '));
    for (const c of ['var(--heat-0)', 'var(--heat-1)', 'var(--heat-2)', 'var(--heat-3)', 'var(--heat-4)']) {
      const dot = document.createElement('i');
      dot.style.background = c;
      legend.append(dot);
    }
    legend.append(document.createTextNode(' 多'));
    heatCard.append(hScroll, legend);
    ag.append(heatCard);
    stage.append(ag);

    // Filter Chips
    if (m.month || m.date || m.videoFilter) {
      const fc = el('div', 'filter-chips');
      if (m.month) {
        const ch = el('button', 'f-chip', `${m.month} 月  ✕`);
        ch.onclick = () => { m.month = null; loadMilkView(); };
        fc.append(ch);
      }
      if (m.date) {
        const ch = el('button', 'f-chip', `日期：${m.date}  ✕`);
        ch.onclick = () => { m.date = null; loadMilkView(); };
        fc.append(ch);
      }
      if (m.videoFilter) {
        const ch = el('button', 'f-chip', `视频：${m.videoFilter.label}  ✕`);
        ch.onclick = () => { m.videoFilter = null; loadMilkView(); };
        fc.append(ch);
      }
      stage.append(fc);
    }

    // Tabs + Search / Sort Bar
    const tbar = el('div', 'milk-tabs-bar');
    const seg = el('div', 'tab-seg');
    const t1 = el('button', 'tab-btn' + (m.tab === 'timeline' ? ' active' : ''), `📅 牛奶时间线 (${d.timeline.length})`);
    t1.onclick = () => { m.tab = 'timeline'; renderMilkView(); };
    const t2 = el('button', 'tab-btn' + (m.tab === 'videos' ? ' active' : ''), `🏆 视频年度统计 (${d.videos.length})`);
    t2.onclick = () => { m.tab = 'videos'; renderMilkView(); };
    seg.append(t1, t2);

    const right = el('div', '');
    right.style.cssText = 'display:flex;align-items:center;gap:8px';
    const sb = el('div', 'search-box');
    sb.style.width = '220px';
    sb.append(el('span', 'search-ico', '⌕'));
    const mq = document.createElement('input');
    mq.placeholder = '搜索视频名、备注或日期…';
    mq.value = m.q;
    let mTimer = null;
    mq.oninput = () => { clearTimeout(mTimer); mTimer = setTimeout(() => { m.q = mq.value; loadMilkView(); }, 220); };
    sb.append(mq);
    right.append(sb);

    if (m.tab === 'videos') {
      const sel = el('select', 'ctrl-select');
      for (const [val, lbl] of [['count', '按本年杯数'], ['total', '按累计杯数'], ['recent', '按最近记录']]) {
        const o = document.createElement('option'); o.value = val; o.textContent = lbl;
        if (m.sort === val) o.selected = true;
        sel.append(o);
      }
      sel.onchange = () => { m.sort = sel.value; loadMilkView(); };
      right.append(sel);
    }
    tbar.append(seg, right);
    stage.append(tbar);

    if (m.tab === 'timeline') renderMilkTimeline(stage, d.timeline);
    else renderMilkRanking(stage, d.videos, periodLabel);
  }

  function filterMilkToVideo(row) {
    state.milk.videoFilter = row.video_id != null
      ? { video_id: row.video_id, snapshot_key: null, label: row.video_name }
      : { video_id: null, snapshot_key: [row.video_name, row.source_name, row.relative_path], label: row.video_name };
    state.milk.tab = 'timeline';
    loadMilkView();
  }

  function renderMilkTimeline(stage, logs) {
    if (!logs.length) {
      const box = el('div', 'empty-state');
      box.append(el('div', 'empty-ico', '🥛'), el('h3', '', '暂无牛奶记录'), el('p', '', '在 PC、手机网页或 Android 播放视频时点击「🥛 牛奶」即可留下时间线记录。'));
      stage.append(box);
      return;
    }
    const grouped = new Map();
    for (const r of logs) {
      if (!grouped.has(r.date)) grouped.set(r.date, []);
      grouped.get(r.date).push(r);
    }
    for (const [dateStr, items] of grouped) {
      const sec = el('div', 'tl-day');
      const wd = WEEKDAYS[new Date(dateStr + 'T00:00:00').getDay()] || '';
      const dh = el('div', 'tl-day-head');
      dh.append(el('span', '', `${dateStr}  ${wd}`), el('span', 'tl-day-pill', `${items.length} 杯`));
      sec.append(dh);

      const list = el('div', 'tl-list');
      for (const it of items) {
        const card = el('div', 'tl-card');
        card.append(el('div', 'tl-clock', it.time.slice(0, 5)));
        const th = el('div', 'tl-thumb');
        if (it.video_exists && it.video_id) {
          const img = document.createElement('img');
          img.loading = 'lazy';
          img.src = coverUrl(it.video_id);
          img.onerror = () => { th.textContent = '🎬'; };
          th.append(img);
        } else th.textContent = '🎬';
        card.append(th);

        const info = el('div', 'tl-info');
        info.append(el('div', 'tl-vname', it.video_exists ? it.video_name : `[已移除] ${it.video_name}`));
        const sub = el('div', 'tl-sub');
        const posBtn = el('button', 'tl-pos-btn', `▶ ${fmtDur(it.position) || '0:00'}`);
        posBtn.title = '从记录时刻直接播放';
        posBtn.onclick = () => {
          if (it.video_exists && it.video_id) playVideo(it.video_id, it.position);
          else toast('该视频已从资料库移除，仅保留历史记录', true);
        };
        sub.append(posBtn);
        if (it.note) sub.append(el('span', 'tl-note', it.note));
        if (it.source_name) sub.append(el('span', '', it.source_name));
        info.append(sub);
        card.append(info);

        const acts = el('div', 'tl-actions');
        const editB = el('button', 'btn sm subtle', '编辑');
        editB.onclick = () => openEditMilkModal(it);
        const delB = el('button', 'btn sm danger', '删除');
        delB.onclick = async () => {
          if (await confirmModal('删除牛奶记录', `确定删除 ${it.recorded_at.replace('T', ' ')} 的记录？\n视频：${it.video_name}`, '删除', true)) {
            await api('milk_delete', { log_id: it.id });
            toast('已删除记录');
            loadMilkView();
          }
        };
        acts.append(editB, delB);
        card.append(acts);
        list.append(card);
      }
      sec.append(list);
      stage.append(sec);
    }
  }

  function renderMilkRanking(stage, videos, periodLabel) {
    if (!videos.length) {
      const box = el('div', 'empty-state');
      box.append(el('div', 'empty-ico', '🏆'), el('h3', '', '本周期暂无视频牛奶记录'), el('p', '', '切换年份或去播放视频记录一杯吧。'));
      stage.append(box);
      return;
    }
    const maxC = Math.max(1, ...videos.map(v => v.year_count));
    const list = el('div', 'rank-list');
    const medals = ['🥇', '🥈', '🥉'];
    videos.forEach((row, idx) => {
      const card = el('div', 'rank-card');
      card.append(el('div', 'rank-num' + (idx < 3 ? ' top' : ''), idx < 3 ? medals[idx] : `#${idx + 1}`));
      const th = el('div', 'tl-thumb');
      if (row.video_exists && row.video_id) {
        const img = document.createElement('img');
        img.loading = 'lazy';
        img.src = coverUrl(row.video_id);
        img.onerror = () => { th.textContent = '🎬'; };
        th.append(img);
      } else th.textContent = '🎬';
      card.append(th);

      const info = el('div', 'tl-info');
      info.append(el('div', 'tl-vname', row.video_exists ? row.video_name : `[已移除] ${row.video_name}`));
      info.append(el('div', 'tl-sub', `${row.days_count} 天活跃 · 最近 ${(row.last_recorded_at || '').replace('T', ' ').slice(0, 16)} · ${row.source_name || ''}`));
      card.append(info);

      const barBg = el('div', 'rank-bar-bg');
      const fill = el('div', 'rank-bar-fill');
      fill.style.width = Math.max(8, Math.round((row.year_count / maxC) * 100)) + '%';
      barBg.append(fill);
      card.append(barBg);

      const st = el('div', 'rank-stat');
      st.append(el('strong', '', `${row.year_count} 杯`), el('small', '', `${periodLabel} / 累计 ${row.total_count}`));
      card.append(st);

      const acts = el('div', 'tl-actions');
      if (row.video_exists && row.video_id) {
        const pb = el('button', 'btn sm primary', '▶ 播放');
        pb.onclick = () => playVideo(row.video_id);
        const ab = el('button', 'btn sm amber', '🥛 +1');
        ab.onclick = () => openMilkModal({ id: row.video_id, name: row.video_name, milk_year: row.year_count, milk_total: row.total_count }, 0);
        acts.append(pb, ab);
      }
      const tb = el('button', 'btn sm subtle', '时间线');
      tb.onclick = () => filterMilkToVideo(row);
      acts.append(tb);
      card.append(acts);
      list.append(card);
    });
    stage.append(list);
  }

  /* ---------- Embedded LAN Mobile Share View ---------- */
  async function loadShareView() {
    disconnectChunkObserver();
    try {
      state.share = await api('share_status');
      syncShareIndicator();
      renderShareView();
    } catch (err) {
      toast('获取手机共享状态失败：' + err.message, true);
    }
  }

  function copyText(text, label) {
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

  function renderShareView() {
    const stage = $('stage');
    stage.replaceChildren();
    const s = state.share || {};
    const wrap = el('div', 'share-wrap');
    const hero = el('div', 'share-hero');

    const top = el('div', 'share-top');
    const left = el('div');
    const pill = el('span', 'share-status-pill' + (s.running ? ' on' : ''));
    pill.textContent = s.running ? '● 局域网共享运行中' : '○ 局域网共享未开启';
    const title = el('h2', '', '📱 手机 / 平板局域网连接');
    title.style.cssText = 'margin:10px 0 4px;font-size:20px';
    const sub = el('div', 'panel-hint', `电脑和手机连入同一 Wi-Fi 后开启，共用当前资料库（${s.db_path || ''}），不上传云端。`);
    left.append(pill, title, sub);

    const toggleBtn = el('button', 'btn ' + (s.running ? 'danger' : 'primary'), s.running ? '⏹ 停止共享' : '▶ 开启手机共享');
    toggleBtn.style.cssText = 'height:42px;padding:0 20px;font-size:14px';
    top.append(left, toggleBtn);
    hero.append(top);

    // Config row: IP + Preferred Port
    const cfg = el('div', 'share-form-grid');
    const ipField = el('div');
    ipField.append(el('div', 'd-label', '局域网 IP 地址'));
    const ipSel = el('select', 'd-input');
    const ips = s.ips || [];
    if (!ips.length) {
      const o = document.createElement('option');
      o.value = ''; o.textContent = '未检测到局域网 IP（请检查网络连接）';
      ipSel.append(o);
    } else {
      for (const ip of ips) {
        const o = document.createElement('option');
        o.value = ip; o.textContent = ip;
        if (ip === s.host) o.selected = true;
        ipSel.append(o);
      }
    }
    ipSel.disabled = Boolean(s.running);
    ipField.append(ipSel);

    const portField = el('div');
    portField.append(el('div', 'd-label', '优先端口（0=随机）'));
    const portInp = el('input', 'd-input');
    portInp.type = 'number';
    portInp.min = '0';
    portInp.max = '65535';
    portInp.value = String(s.preferred_port ?? 8080);
    portInp.disabled = Boolean(s.running);
    portField.append(portInp);
    cfg.append(ipField, portField);
    hero.append(cfg);

    // Safe mode toggle (works live even while running!)
    const sw = el('label', 'switch-row');
    const swText = el('div');
    const swT = el('div', '', '允许手机端管理文件与资料源');
    swT.style.cssText = 'font-weight:600;font-size:13.5px';
    const swSub = el('div', 'panel-hint', '默认关闭（保护模式）：手机端可浏览、播放、续播、喜欢、打标签与记录牛奶；开启后允许移动/删除文件及修改资料源。');
    swText.append(swT, swSub);
    const swChk = document.createElement('input');
    swChk.type = 'checkbox';
    swChk.checked = Boolean(s.allow_file_ops);
    swChk.onchange = async () => {
      try {
        state.share = await api('share_set_file_ops', { allow_file_ops: swChk.checked });
        toast(swChk.checked ? '已开启手机端完整管理权限' : '已切回安全保护模式');
      } catch (err) {
        toast(err.message, true);
        swChk.checked = !swChk.checked;
      }
    };
    sw.append(swText, swChk);
    hero.append(sw);

    toggleBtn.onclick = async () => {
      toggleBtn.disabled = true;
      try {
        if (s.running) {
          state.share = await api('share_stop');
          toast('手机局域网共享已关闭');
        } else {
          state.share = await api('share_start', {
            host: ipSel.value,
            preferred_port: Number(portInp.value || 8080),
            allow_file_ops: swChk.checked,
          });
          toast(`共享已开启：${state.share.address}`);
        }
        syncShareIndicator();
        renderShareView();
      } catch (err) {
        toast(err.message, true);
        toggleBtn.disabled = false;
      }
    };

    if (s.running) {
      const grid = el('div', 'share-grid');
      const qrBox = el('div', 'qr-card');
      const svgHost = el('div');
      svgHost.innerHTML = s.qr_svg || '';
      qrBox.append(svgHost, el('div', 'qr-cap', '使用手机相机或学迹 Android 扫码直连'));

      const infoCol = el('div', 'share-info-col');

      const addrBox = el('div', 'share-code-box');
      const addrL = el('div');
      addrL.append(el('div', 'share-code-lbl', '局域网地址（手机浏览器或 Android App 输入）'), el('div', 'share-code-val', s.address || ''));
      const copyAddr = el('button', 'btn sm subtle', '复制地址');
      copyAddr.onclick = () => copyText(s.address, '局域网地址');
      addrBox.append(addrL, copyAddr);

      const pinBox = el('div', 'share-code-box');
      const pinL = el('div');
      const spacedPin = (s.pin || '').replace(/(\d{4})(\d{4})/, '$1  $2');
      pinL.append(el('div', 'share-code-lbl', '8 位一次性配对码'), el('div', 'share-code-val pin', spacedPin));
      const pinActs = el('div');
      pinActs.style.cssText = 'display:flex;gap:6px';
      const copyPin = el('button', 'btn sm subtle', '复制');
      copyPin.onclick = () => copyText(s.pin, '配对码');
      const regenPin = el('button', 'btn sm subtle', '↻ 换码');
      regenPin.onclick = async () => {
        try {
          state.share = await api('share_regenerate_pin');
          toast('已生成新的配对码（旧设备需重新配对）');
          renderShareView();
        } catch (err) { toast(err.message, true); }
      };
      pinActs.append(copyPin, regenPin);
      pinBox.append(pinL, pinActs);

      const tip = el('div', 'share-discovery-tip');
      tip.textContent = `📡 局域网自动发现已启动（设备名：${s.hostname || '本机'} · UDP ${s.discovery_port || 41888}），手机打开学迹 App 可自动搜到本机免输 IP。`;

      const webTip = el('div', 'panel-hint', `也可在手机浏览器直接访问：${s.url}，输入上方 8 位配对码即可浏览和播放。`);
      infoCol.append(addrBox, pinBox, tip, webTip);
      grid.append(qrBox, infoCol);
      hero.append(grid);
    }

    wrap.append(hero);
    stage.append(wrap);
  }

  /* ---------- Duplicate Finder View ---------- */
  async function loadDuplicatesView() {
    const res = await api('duplicates_scan', {
      precision: state.dup.precision,
      same_resolution: state.dup.same_resolution,
      all: true,
    });
    state.dup.groups = res.groups || [];
    state.dup.checked.clear();
    renderDuplicatesView();
  }

  function renderDuplicatesView() {
    const stage = $('stage');
    stage.replaceChildren();
    const bar = el('div', 'dup-toolbar');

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
    lowResB.onclick = () => autoSelectDup(v => (v.width || 0) * (v.height || 0));
    const smallB = el('button', 'btn subtle', '勾选较小文件');
    smallB.onclick = () => autoSelectDup(v => v.size || 0);
    const delB = el('button', 'btn danger', `🗑 移入回收站 (${state.dup.checked.size})`);
    delB.disabled = state.dup.checked.size === 0;
    delB.onclick = async () => {
      const chosen = [];
      for (const g of state.dup.groups) for (const v of g) if (state.dup.checked.has(v.id)) chosen.push({ id: v.id, stamp: v.stamp });
      if (!chosen.length) return;
      if (!await confirmModal('移入系统回收站', `将选中的 ${chosen.length} 个重复视频文件移入 Windows 回收站？`, '移入回收站', true)) return;
      try {
        const res = await api('duplicates_trash', { items: chosen });
        toast(`已移入回收站 ${res.removed} 个文件`);
        await refreshAll();
      } catch (err) { toast(err.message, true); }
    };

    bar.append(precSel, modeSel, lowResB, smallB, delB);
    stage.append(bar);

    if (!state.dup.groups.length) {
      const box = el('div', 'empty-state');
      box.append(el('div', 'empty-ico', '✨'), el('h3', '', '未发现重复视频'), el('p', '', '当前规则下同目录没有相同长度的重复视频。'));
      stage.append(box);
      return;
    }

    for (const g of state.dup.groups) {
      const box = el('div', 'dup-group');
      for (const v of g) {
        const row = el('div', 'dup-item');
        const chk = document.createElement('input');
        chk.type = 'checkbox';
        chk.checked = state.dup.checked.has(v.id);
        chk.onchange = () => { chk.checked ? state.dup.checked.add(v.id) : state.dup.checked.delete(v.id); renderDuplicatesView(); };
        const th = el('div', 'tl-thumb');
        if (v.has_thumb) { const img = document.createElement('img'); img.src = coverUrl(v.id); th.append(img); }
        else th.textContent = '🎬';
        const info = el('div', 'tl-info');
        info.append(el('div', 'tl-vname', v.name), el('div', 'tl-sub', `${v.source_name} / ${v.relative_path} · ${v.width}×${v.height} · ${fmtSize(v.size)} · ${(v.ms / 1000).toFixed(1)}s`));
        const pb = el('button', 'btn sm subtle', '▶ 预览');
        pb.onclick = () => playVideo(v.id);
        row.append(chk, th, info, pb);
        box.append(row);
      }
      stage.append(box);
    }
  }

  function autoSelectDup(scoreFn) {
    state.dup.checked.clear();
    for (const g of state.dup.groups) {
      const best = Math.max(...g.map(scoreFn));
      let kept = false;
      for (const v of g) {
        if (!kept && scoreFn(v) === best) { kept = true; continue; }
        state.dup.checked.add(v.id);
      }
    }
    renderDuplicatesView();
  }

  /* ---------- Actions & Background Tasks ---------- */
  async function playVideo(id, start_at = null, external = false) {
    try {
      await api('play_video', { id, start_at, external });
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
      await refreshAll();
    } catch (err) { toast(err.message, true); }
  }

  async function trashSelectedVideos(ids) {
    if (!ids.length) return;
    if (!await confirmModal('移入系统回收站', `将选中的 ${ids.length} 个视频文件移入 Windows 回收站？`, '移入回收站', true)) return;
    try {
      const res = await api('video_trash', { ids });
      toast(`已移入回收站 ${res.removed} 个视频`);
      await refreshAll();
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

  async function startThumbs(opts = {}) {
    try {
      await api('thumbs_start', opts);
      watchTask('thumbs');
    } catch (err) { toast(err.message, true); }
  }

  let taskTimer = null;
  function watchTask(kind) {
    state.activeTask = kind;
    $('taskPill').classList.add('show');
    clearInterval(taskTimer);
    const poll = async () => {
      try {
        if (kind === 'scan') {
          const st = await api('scan_status');
          if (st.running) {
            $('taskText').textContent = `正在扫描 ${st.source_name} · 已找到 ${st.found || 0} 个视频…`;
          } else {
            clearInterval(taskTimer);
            $('taskPill').classList.remove('show');
            if (st.error) toast(st.error, true);
            else if (st.summary) toast(`扫描完成：共 ${st.summary.found} 个，新增 ${st.summary.new} 个`);
            await refreshAll();
          }
        } else {
          const st = await api('thumbs_status');
          if (st.running) {
            $('taskText').textContent = `正在生成封面 ${st.done}/${st.total} · ${st.current || ''}`;
          } else {
            clearInterval(taskTimer);
            $('taskPill').classList.remove('show');
            if (st.error) toast(st.error, true);
            else toast(`封面生成完成：新增 ${st.saved || 0} 张`);
            state.coverBust++;
            await refreshAll();
          }
        }
      } catch (e) {
        clearInterval(taskTimer);
        $('taskPill').classList.remove('show');
      }
    };
    poll();
    taskTimer = setInterval(poll, 450);
  }

  $('taskCancelBtn').onclick = () => {
    if (state.activeTask === 'scan') api('scan_cancel');
    else if (state.activeTask === 'thumbs') api('thumbs_cancel');
  };

  /* ---------- Navigation & Refresh ---------- */
  async function openFolderNav(sid, folder) {
    state.expandedSources.add(sid);
    await api('folder_open', { source_id: sid, folder }).catch(() => {});
    await navigate({ kind: 'source', source_id: sid, folder });
  }

  async function navigate(nav) {
    state.nav = nav;
    renderTopbar();
    renderSidebar();
    if (nav.kind === 'milk') await loadMilkView();
    else if (nav.kind === 'duplicates') await loadDuplicatesView();
    else if (nav.kind === 'mobile_share') await loadShareView();
    else await loadCatalog();
  }

  async function refreshAll() {
    state.boot = await api('bootstrap');
    renderSidebar();
    renderTopbar();
    if (state.nav.kind === 'milk') await loadMilkView();
    else if (state.nav.kind === 'duplicates') await loadDuplicatesView();
    else if (state.nav.kind === 'mobile_share') await loadShareView();
    else await loadCatalog();
    if (state.drawerOpen && state.detailVideoId) loadDetailDrawer(state.detailVideoId);
  }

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
  $('addColBtn').onclick = async () => {
    const name = await promptModal('新建专题', '将不同硬盘的视频整理到同一课程路线。', '', '输入专题名称', '创建');
    if (name && name.trim()) {
      const res = await api('collection_new', { name: name.trim() });
      toast('专题已创建');
      await navigate({ kind: 'collection', collection_id: res.id });
    }
  };
  $('mobileLinkBtn').onclick = () => navigate({ kind: 'mobile_share' });
  $('backupBtn').onclick = openBackupModal;

  $('upBtn').onclick = () => {
    if (state.nav.kind === 'source' && state.nav.folder) {
      const parent = state.nav.folder.includes('/') ? state.nav.folder.slice(0, state.nav.folder.lastIndexOf('/')) : '';
      navigate({ kind: 'source', source_id: state.nav.source_id, folder: parent });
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
    const items = [];
    if (sid != null) {
      items.push({ label: '🔄 手动扫描当前资料源', fn: () => startScan(sid) });
      items.push({ label: '🖼 补充缺失视频封面', fn: () => startThumbs({ source_id: sid }) });
    } else {
      items.push({ label: '🖼 补充全部缺失封面', fn: () => startThumbs({}) });
    }
    items.push('sep', { label: '＋ 添加新资料源…', fn: () => openSourceModal() });
    showCtx(rect.left, rect.bottom + 6, items);
  };

  $('selBar').addEventListener('click', async e => {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.dataset.act;
    const ids = selectedVideoIds();
    const folders = selectedFolders();
    if (act === 'clear') { state.selected.clear(); updateSelectionUI(); return; }
    if (act === 'like') { await api('batch_favorite', { ids, folders, add: true }); toast('已标记为喜欢'); await refreshAll(); }
    else if (act === 'tags') openTagPickerModal(ids, folders, [], false);
    else if (act === 'col_remove' && ids.length) await removeFromCurrentCollection(ids);
    else if (act === 'trash') trashSelectedVideos(ids);
    else if (act === 'state' && ids.length) {
      openModal((card, close) => {
        card.append(el('h3', '', `设置学习状态 (${ids.length} 个视频)`));
        const row = el('div', 'd-btn-row');
        for (const s of ['未学', '在学', '已学']) {
          const b = el('button', 'btn', s);
          b.style.flex = '1';
          b.onclick = async () => { await api('batch_state', { ids, state: s }); close(); toast('学习状态已更新'); await refreshAll(); };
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
          b.style.justifyContent = 'flex-start';
          b.onclick = async () => { await api('collection_add', { collection_id: c.id, ids }); close(); toast(`已加入专题「${c.name}」`); await refreshAll(); };
          list.append(b);
        }
        card.append(list);
      });
    }
  });

  document.addEventListener('keydown', e => {
    const inInput = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
      e.preventDefault();
      $('searchInput').focus();
      $('searchInput').select();
      return;
    }
    if (inInput) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
      e.preventDefault();
      if (state.catalogItems.length) {
        for (const it of state.catalogItems) state.selected.add(it.key);
      } else {
        for (const n of document.querySelectorAll('[data-key]')) state.selected.add(n.dataset.key);
      }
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
    } else if (e.key === 'Enter' && state.selected.size === 1) {
      const [only] = state.selected;
      if (only.startsWith('v:')) playVideo(Number(only.slice(2)));
    }
  });

  // Live push hook from libmpv Dark Cinema Player worker!
  window.onNativeEvent = ev => {
    if (!ev) return;
    if (ev.event === 'changed') {
      if (ev.kind === 'cover') state.coverBust++;
      refreshAll();
    } else if (ev.event === 'error' && ev.message) {
      toast(ev.message, true);
    }
  };

  // Auto-sync phone/Android milk records every 4 seconds while viewing Milk dashboard
  setInterval(async () => {
    if (state.nav.kind !== 'milk' || document.hidden) return;
    try {
      const res = await api('milk_signature');
      const sigStr = JSON.stringify(res.sig);
      if (state.milk.sig && state.milk.sig !== sigStr) {
        state.milk.sig = sigStr;
        await loadMilkView();
      } else {
        state.milk.sig = sigStr;
      }
    } catch (_) {}
  }, 4000);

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
})();
