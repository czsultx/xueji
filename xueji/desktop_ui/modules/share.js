import {
  $, api, appendSafeSvg, copyText, el, state, toast,
} from './core.js';

let deps = {
  disconnectChunkObserver: () => {},
};

export function initShare(nextDeps) {
  deps = { ...deps, ...nextDeps };
}

export function syncShareIndicator() {
  const running = Boolean(state.share?.running);
  $('shareDot')?.classList.toggle('on', running);
  $('mobileLinkBtn')?.classList.toggle('active', state.nav.kind === 'mobile_share');
}

export async function loadShareView() {
  deps.disconnectChunkObserver();
  try {
    state.share = await api('share_status');
    syncShareIndicator();
    renderShareView();
  } catch (err) {
    toast('获取手机共享状态失败：' + err.message, true);
  }
}

export function renderShareView() {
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
  toggleBtn.type = 'button';
  toggleBtn.style.cssText = 'height:42px;padding:0 20px;font-size:14px';
  top.append(left, toggleBtn);
  hero.append(top);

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
    appendSafeSvg(svgHost, s.qr_svg || '');
    qrBox.append(svgHost, el('div', 'qr-cap', '使用手机相机或学迹 Android 扫码直连'));

    const infoCol = el('div', 'share-info-col');

    const addrBox = el('div', 'share-code-box');
    const addrL = el('div');
    addrL.append(el('div', 'share-code-lbl', '局域网地址（手机浏览器或 Android App 输入）'), el('div', 'share-code-val', s.address || ''));
    const copyAddr = el('button', 'btn sm subtle', '复制地址');
    copyAddr.type = 'button';
    copyAddr.onclick = () => copyText(s.address, '局域网地址');
    addrBox.append(addrL, copyAddr);

    const pinBox = el('div', 'share-code-box');
    const pinL = el('div');
    const spacedPin = (s.pin || '').replace(/(\d{4})(\d{4})/, '$1  $2');
    pinL.append(el('div', 'share-code-lbl', '8 位一次性配对码'), el('div', 'share-code-val pin', spacedPin));
    const pinActs = el('div');
    pinActs.style.cssText = 'display:flex;gap:6px';
    const copyPin = el('button', 'btn sm subtle', '复制');
    copyPin.type = 'button';
    copyPin.onclick = () => copyText(s.pin, '配对码');
    const regenPin = el('button', 'btn sm subtle', '↻ 换码');
    regenPin.type = 'button';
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
