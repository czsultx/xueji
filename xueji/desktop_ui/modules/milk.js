import {
  $, WEEKDAYS, api, coverUrl, el, fmtDur, nextAbortSignal, runAction, state, toast,
} from './core.js';
import {
  confirmModal, openBackfillMilkModal, openEditMilkModal, openMilkModal,
} from './modals.js';

let deps = {
  navigate: async () => {},
  playVideo: async () => {},
};

export function initMilk(nextDeps) {
  deps = { ...deps, ...nextDeps };
}

export async function loadMilkView({ resultsOnly = false } = {}) {
  const { seq, signal } = nextAbortSignal('milk');
  const m = state.milk;
  let data;
  try {
    data = await api('milk_stats', {
      year: m.year === 'all' ? null : m.year,
      month: m.month,
      date: m.date,
      video_id: m.videoFilter?.video_id ?? null,
      snapshot_key: m.videoFilter?.snapshot_key ?? null,
      q: m.q,
      sort: m.sort,
    }, { signal });
  } catch (err) {
    if (err?.name === 'AbortError') return;
    toast(err?.message || '加载牛奶记录失败', true);
    return;
  }
  if (seq !== state.reqSeq.milk) return;
  m.data = data;
  if (state.boot && data.counts) {
    state.boot.counts = { ...state.boot.counts, ...data.counts };
    $('badgeMilk').textContent = data.counts.milk_year ?? 0;
  }
  if (resultsOnly && $('milkResultsHost')) {
    renderMilkResultsOnly();
  } else {
    renderMilkView();
  }
}

export function renderMilkResultsOnly() {
  const host = $('milkResultsHost');
  const m = state.milk;
  const d = m.data;
  if (!host || !d) return;
  host.replaceChildren();
  const t1 = $('milkTabTimeline');
  const t2 = $('milkTabVideos');
  if (t1) t1.textContent = `📅 牛奶时间线 (${d.timeline.length})`;
  if (t2) t2.textContent = `🏆 视频年度统计 (${d.videos.length})`;
  const periodLabel = m.year === 'all' ? '全部累计' : `${m.year} 年`;
  if (m.tab === 'timeline') renderMilkTimeline(host, d.timeline);
  else renderMilkRanking(host, d.videos, periodLabel);
}

export function renderMilkView() {
  const stage = $('stage');
  stage.replaceChildren();
  const m = state.milk;
  const d = m.data;
  if (!d) return;

  const curYear = new Date().getFullYear();
  const years = [...new Set([curYear, ...(d.years || [])])].sort((a, b) => b - a);
  const periodLabel = m.year === 'all' ? '全部累计' : `${m.year} 年`;

  const head = el('div', 'milk-head');
  const pills = el('div', 'year-pills');
  for (const y of years) {
    const b = el('button', 'year-pill' + (m.year === y ? ' active' : ''), `${y} 年`);
    b.type = 'button';
    b.onclick = () => { m.year = y; m.month = null; m.date = null; loadMilkView(); };
    pills.append(b);
  }
  const allB = el('button', 'year-pill' + (m.year === 'all' ? ' active' : ''), '全部年份');
  allB.type = 'button';
  allB.onclick = () => { m.year = 'all'; m.month = null; m.date = null; loadMilkView(); };
  pills.append(allB);
  const headRight = el('div', '');
  headRight.style.cssText = 'display:flex;gap:8px;align-items:center';
  const addOldB = el('button', 'btn amber sm', '＋ 补记牛奶');
  addOldB.type = 'button';
  addOldB.onclick = openBackfillMilkModal;
  const refB = el('button', 'btn subtle sm', '↻ 同步刷新');
  refB.type = 'button';
  refB.onclick = () => loadMilkView();
  headRight.append(addOldB, refB);
  head.append(pills, headRight);
  stage.append(head);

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

  const ag = el('div', 'analytics-grid');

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

  const heatCard = el('div', 'panel-card');
  const hh = el('div', 'panel-head');
  const heatYear = m.year === 'all' ? curYear : m.year;
  hh.append(el('span', 'panel-title', `${heatYear} 每日热力图`), el('span', 'panel-hint', '点击某天查看当日记录'));
  heatCard.append(hh);
  const hScroll = el('div', 'heatmap-scroll');
  const hGrid = el('div', 'heatmap-grid');
  const hFrag = document.createDocumentFragment();
  const daily = d.daily || {};
  const jan1 = new Date(heatYear, 0, 1);
  const dec31 = new Date(heatYear, 11, 31);
  const startPad = jan1.getDay();
  for (let i = 0; i < startPad; i++) {
    const blank = el('div', 'heat-cell');
    blank.style.visibility = 'hidden';
    hFrag.append(blank);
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
    hFrag.append(cell);
  }
  hGrid.append(hFrag);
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

  if (m.month || m.date || m.videoFilter) {
    const fc = el('div', 'filter-chips');
    if (m.month) {
      const ch = el('button', 'f-chip', `${m.month} 月  ✕`);
      ch.type = 'button';
      ch.onclick = () => { m.month = null; loadMilkView(); };
      fc.append(ch);
    }
    if (m.date) {
      const ch = el('button', 'f-chip', `日期：${m.date}  ✕`);
      ch.type = 'button';
      ch.onclick = () => { m.date = null; loadMilkView(); };
      fc.append(ch);
    }
    if (m.videoFilter) {
      const ch = el('button', 'f-chip', `视频：${m.videoFilter.label}  ✕`);
      ch.type = 'button';
      ch.onclick = () => { m.videoFilter = null; loadMilkView(); };
      fc.append(ch);
    }
    stage.append(fc);
  }

  const tbar = el('div', 'milk-tabs-bar');
  const seg = el('div', 'tab-seg');
  const t1 = el('button', 'tab-btn' + (m.tab === 'timeline' ? ' active' : ''), `📅 牛奶时间线 (${d.timeline.length})`);
  t1.id = 'milkTabTimeline';
  t1.type = 'button';
  const t2 = el('button', 'tab-btn' + (m.tab === 'videos' ? ' active' : ''), `🏆 视频年度统计 (${d.videos.length})`);
  t2.id = 'milkTabVideos';
  t2.type = 'button';
  const right = el('div', '');
  right.style.cssText = 'display:flex;align-items:center;gap:8px';
  const sortSel = el('select', 'ctrl-select');
  for (const [val, lbl] of [['count', '按本年杯数'], ['total', '按累计杯数'], ['recent', '按最近记录']]) {
    const o = document.createElement('option'); o.value = val; o.textContent = lbl;
    if (m.sort === val) o.selected = true;
    sortSel.append(o);
  }
  sortSel.style.display = m.tab === 'videos' ? '' : 'none';
  sortSel.onchange = () => { m.sort = sortSel.value; loadMilkView({ resultsOnly: true }); };

  t1.onclick = () => {
    m.tab = 'timeline';
    t1.classList.add('active'); t2.classList.remove('active');
    sortSel.style.display = 'none';
    renderMilkResultsOnly();
  };
  t2.onclick = () => {
    m.tab = 'videos';
    t2.classList.add('active'); t1.classList.remove('active');
    sortSel.style.display = '';
    renderMilkResultsOnly();
  };
  seg.append(t1, t2);

  const sb = el('div', 'search-box');
  sb.style.width = '220px';
  sb.append(el('span', 'search-ico', '⌕'));
  const mq = document.createElement('input');
  mq.placeholder = '搜索视频名、备注或日期…';
  mq.value = m.q;
  let mTimer = null;
  mq.oninput = () => {
    clearTimeout(mTimer);
    mTimer = setTimeout(() => { m.q = mq.value; loadMilkView({ resultsOnly: true }); }, 220);
  };
  sb.append(mq);
  right.append(sb, sortSel);
  tbar.append(seg, right);
  stage.append(tbar);

  const host = el('div', '');
  host.id = 'milkResultsHost';
  stage.append(host);
  renderMilkResultsOnly();
}

export function filterMilkToVideo(row) {
  state.milk.videoFilter = row.video_id != null
    ? { video_id: row.video_id, snapshot_key: null, label: row.video_name }
    : { video_id: null, snapshot_key: [row.video_name, row.source_name, row.relative_path], label: row.video_name };
  state.milk.tab = 'timeline';
  loadMilkView();
}

export function openVideoMilkTimeline(video) {
  state.milk.year = 'all';
  state.milk.month = null;
  state.milk.date = null;
  state.milk.q = '';
  state.milk.tab = 'timeline';
  state.milk.videoFilter = { video_id: video.id, snapshot_key: null, label: video.name };
  deps.navigate({ kind: 'milk' });
}

function renderMilkTimeline(host, logs) {
  if (!logs.length) {
    const box = el('div', 'empty-state');
    box.append(el('div', 'empty-ico', '🥛'), el('h3', '', '暂无牛奶记录'), el('p', '', '在 PC、手机网页或 Android 播放视频时点击「🥛 牛奶」即可留下时间线记录。'));
    host.append(box);
    return;
  }
  const grouped = new Map();
  for (const r of logs) {
    if (!grouped.has(r.date)) grouped.set(r.date, []);
    grouped.get(r.date).push(r);
  }
  const frag = document.createDocumentFragment();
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
      posBtn.type = 'button';
      posBtn.title = '从记录时刻直接播放';
      posBtn.onclick = () => {
        if (it.video_exists && it.video_id) deps.playVideo(it.video_id, it.position);
        else toast('该视频已从资料库移除，仅保留历史记录', true);
      };
      sub.append(posBtn);
      if (it.note) sub.append(el('span', 'tl-note', it.note));
      if (it.source_name) sub.append(el('span', '', it.source_name));
      info.append(sub);
      card.append(info);

      const acts = el('div', 'tl-actions');
      const editB = el('button', 'btn sm subtle', '编辑');
      editB.type = 'button';
      editB.onclick = () => openEditMilkModal(it);
      const delB = el('button', 'btn sm danger', '删除');
      delB.type = 'button';
      delB.onclick = () => runAction(async () => {
        if (await confirmModal('删除牛奶记录', `确定删除 ${it.recorded_at.replace('T', ' ')} 的记录？\n视频：${it.video_name}`, '删除', true)) {
          await api('milk_delete', { log_id: it.id });
          toast('已删除记录');
          loadMilkView();
        }
      });
      acts.append(editB, delB);
      card.append(acts);
      list.append(card);
    }
    sec.append(list);
    frag.append(sec);
  }
  host.append(frag);
}

function renderMilkRanking(host, videos, periodLabel) {
  if (!videos.length) {
    const box = el('div', 'empty-state');
    box.append(el('div', 'empty-ico', '🏆'), el('h3', '', '本周期暂无视频牛奶记录'), el('p', '', '切换年份或去播放视频记录一杯吧。'));
    host.append(box);
    return;
  }
  const maxC = Math.max(1, ...videos.map(v => v.year_count));
  const list = el('div', 'rank-list');
  const frag = document.createDocumentFragment();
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
      pb.type = 'button';
      pb.onclick = () => deps.playVideo(row.video_id);
      const ab = el('button', 'btn sm amber', '🥛 +1');
      ab.type = 'button';
      ab.onclick = () => openMilkModal({ id: row.video_id, name: row.video_name, milk_year: row.year_count, milk_total: row.total_count }, 0);
      acts.append(pb, ab);
    }
    const tb = el('button', 'btn sm subtle', '时间线');
    tb.type = 'button';
    tb.onclick = () => filterMilkToVideo(row);
    acts.append(tb);
    card.append(acts);
    frag.append(card);
  });
  list.append(frag);
  host.append(list);
}
