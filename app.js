/* falsify · report card renderer
   Consumes the report_card contract only. No scores, no invented fields. */

'use strict';

/* -------------------------------------------------------------------------- */
/* Contract                                                                    */
/* -------------------------------------------------------------------------- */

// Fixed order, straight from the schema / falsify.REGISTRY. Never reorder.
const ORDER = [
  'DT-01', 'DT-02', 'DT-03', 'DT-04', 'DT-05', 'DT-06',
  'AC-01', 'AC-02', 'AC-03', 'AC-04a', 'AC-04b',
  'TP-01', 'TP-02', 'TP-03', 'TP-04',
  'EC-01',
  'ST-01', 'ST-02', 'ST-03', 'ST-04', 'ST-05',
];

const STATUS_CN = { pass: '通过', veto: '否决', skip: '跳过', warn: '提示' };
const STATE_CLASS = { 成立: 'is-pass', 存疑: 'is-cap', 不成立: 'is-veto' };

// State 5 has no real payload in the handoff (exit 3). This entry exists only so
// the fifth screen can be reviewed; it is labelled as constructed everywhere.
const EXTRA_SAMPLE = {
  file: 'tool_error.txt',
  state: '工具自身出错',
  exit_code: 3,
  capped: null,
  cap_reason: null,
  source: '构造的演示样本：handoff 里没有退出码 3 的真实 payload',
  ui_hint: '工具自身出错：没有 JSON，只有一行 stderr，退出码 3。',
  synthetic: true,
};

const ICON = {
  pass: '<svg viewBox="0 0 13 13"><path d="M2.6 6.9 5.2 9.4 10.4 3.6"/></svg>',
  veto: '<svg viewBox="0 0 13 13"><path d="M3.4 3.4l6.2 6.2M9.6 3.4 3.4 9.6"/></svg>',
  skip: '<svg viewBox="0 0 13 13"><path d="M3.2 6.5h6.6"/></svg>',
  warn: '<svg viewBox="0 0 13 13"><circle cx="6.5" cy="6.5" r="2.2" fill="currentColor" stroke="none"/></svg>',
  caret: '<svg viewBox="0 0 11 11"><path d="M3.6 2.2 7.4 5.5 3.6 8.8"/></svg>',
  check: '<svg viewBox="0 0 13 13"><path d="M2.6 6.9 5.2 9.4 10.4 3.6"/></svg>',
  folder: '<svg viewBox="0 0 44 44"><path d="M6 14.5A2.5 2.5 0 0 1 8.5 12h9.2l3.2 4h14.6A2.5 2.5 0 0 1 38 18.5v13A2.5 2.5 0 0 1 35.5 34h-27A2.5 2.5 0 0 1 6 31.5z"/><path d="M6 20h32"/></svg>',
  alert: '<svg viewBox="0 0 13 13"><path d="M6.5 2.2v5.1"/><circle cx="6.5" cy="10.4" r="0.9" fill="currentColor" stroke="none"/></svg>',
  doc: '<svg viewBox="0 0 44 44"><path d="M12 10h13.5L32 16.5V34H12z"/><path d="M25.5 10v6.5H32"/><path d="M17 24h10M17 28h7"/></svg>',
};

/* -------------------------------------------------------------------------- */
/* Utils                                                                       */
/* -------------------------------------------------------------------------- */

const esc = (v) =>
  String(v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function baseName(p) {
  if (!p) return '—';
  const parts = String(p).replace(/[\\/]+$/, '').split(/[\\/]/);
  return parts[parts.length - 1] || String(p);
}

// Never put a host absolute path on screen: fold the home prefix into ~.
function maskPath(p) {
  return String(p)
    .replace(/\/Users\/[^/\s]+/g, '~')
    .replace(/\/home\/[^/\s]+/g, '~')
    .replace(/[A-Za-z]:\\Users\\[^\\\s]+/g, '~')
    .replace(/\/(?:private\/)?var\/folders\/[^\s]+?\/falsify-run-[^/\s]+\//g, '');
}

function kv(pairs) {
  const rows = pairs.filter(([, v]) => v !== undefined);
  if (!rows.length) return '';
  return `<dl class="kv">${rows
    .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v === null ? '—' : v)}</dd>`)
    .join('')}</dl>`;
}

function table(rows, cols) {
  if (!rows || !rows.length) return '';
  return `<div class="table-wrap"><table class="grid"><thead><tr>${cols
    .map((c) => `<th>${esc(c)}</th>`)
    .join('')}</tr></thead><tbody>${rows
    .map((r) => `<tr>${r.map((v) => `<td>${esc(v === null || v === undefined ? '—' : v)}</td>`).join('')}</tr>`)
    .join('')}</tbody></table></div>`;
}

const iconFor = (c) => ICON[c.status] || ICON.warn;

/* -------------------------------------------------------------------------- */
/* Per-code detail renderers                                                   */
/* `detail` is a free-form object that differs per check. Only codes listed     */
/* here are rendered; anything else stays folded, per the handoff.             */
/* -------------------------------------------------------------------------- */

const DETAIL = {
  'DT-02': (d) => {
    if (!d || !Array.isArray(d.hits)) return null;
    return table(d.hits.map((h) => [h.ticker, h.date, h.jump]), ['ticker', 'date', 'jump']) +
      kv([['n', d.n]]);
  },

  'DT-03': (d) => {
    if (!d) return null;
    // veto shape: {ticker,date,jump,explained_steps}
    if (d.ticker) {
      return kv([
        ['ticker', d.ticker],
        ['date', d.date],
        ['jump', d.jump],
        ['explained_steps', d.explained_steps],
      ]);
    }
    // pass shape: {tickers{...}, worst_jump{...}, explained_steps}
    const head = d.worst_jump
      ? kv([
          ['最差跳变', `${d.worst_jump.ticker} @ ${d.worst_jump.date}`],
          ['jump', d.worst_jump.jump],
          ['explained_steps', d.explained_steps],
        ])
      : '';
    const tickers = d.tickers
      ? table(
          Object.entries(d.tickers).map(([t, v]) => [t, v.first, v.last, v.max_jump, v.explained_steps]),
          ['ticker', 'first', 'last', 'max_jump', 'explained_steps']
        )
      : '';
    return head + tickers;
  },

  'DT-05': (d) => {
    if (!d) return null;
    if (Array.isArray(d.hits)) {
      return table(d.hits.map((h) => [h.ticker, h.date, h.factor_jump]), ['ticker', 'date', 'factor_jump']) +
        kv([['n', d.n], ['explained_steps', d.explained_steps]]);
    }
    return kv([['explained_steps', d.explained_steps]]);
  },

  'AC-04b': (d) =>
    d ? kv([['declared_bp', d.declared_bp], ['measured_bp', d.measured_bp], ['total_dev', d.total_dev]]) : null,

  'ST-01': (d) => (d ? kv([['sharpe', d.sharpe], ['t', d.t], ['years', d.years]]) : null),

  'ST-02': (d) => (d ? kv([['years_to_detect', d.years_to_detect]]) : null),

  'TP-04': (d) =>
    d
      ? kv([
          ['声明 PIT', d.pit ? '是' : '否'],
          ['已披露', d.disclosed ? '是' : '否'],
        ])
      : null,
};

/* -------------------------------------------------------------------------- */
/* Loader                                                                      */
/* -------------------------------------------------------------------------- */

const embedded = window.__FALSIFY_EMBEDDED__ || {};
let offline = false;
let SAMPLES = [];
let activeFile = null;

async function loadText(path) {
  if (!offline) {
    try {
      const res = await fetch(path, { cache: 'no-store' });
      if (res.ok) return await res.text();
      offline = true;
    } catch {
      offline = true;
    }
  }
  if (Object.prototype.hasOwnProperty.call(embedded, path)) return embedded[path];
  throw new Error('读不到 ' + path);
}

function showModeNote() {
  const el = document.getElementById('mode-note');
  if (!el) return;
  el.textContent = 'file:// 内嵌副本';
  el.hidden = false;
  el.title = '当前以 file:// 直接打开，浏览器禁止读取本地 JSON，页面用的是同名内嵌快照。启动本地静态服务即可直读 samples/*.json。';
}

/* -------------------------------------------------------------------------- */
/* Validation                                                                  */
/* -------------------------------------------------------------------------- */

function validate(card) {
  const problems = [];
  if (!card || typeof card !== 'object' || Array.isArray(card)) return ['不是一个 JSON 对象'];
  const required = ['version', 'dir', 'verdict', 'capped', 'cap_reason', 'vetoes', 'warnings', 'skips', 'inputs', 'stats', 'checks'];
  required.forEach((k) => {
    if (!(k in card)) problems.push(`缺少顶层字段 ${k}`);
  });
  if (!['成立', '存疑', '不成立'].includes(card.verdict)) problems.push(`verdict 不在三态里：${card.verdict}`);
  if (!Array.isArray(card.checks)) {
    problems.push('checks 不是数组');
  } else if (card.checks.length !== 21) {
    problems.push(`checks 是 ${card.checks.length} 条，契约要求 21 条`);
  } else if (card.checks.map((c) => c && c.code).join(' ') !== ORDER.join(' ')) {
    problems.push('checks 的码或顺序与固定枚举不一致');
  }
  return problems;
}

/* -------------------------------------------------------------------------- */
/* Rail                                                                        */
/* -------------------------------------------------------------------------- */

function renderRail() {
  const rail = document.getElementById('rail');
  const real = SAMPLES.filter((s) => !s.synthetic);
  const extra = SAMPLES.filter((s) => s.synthetic);

  const item = (s) => {
    const cls = STATE_CLASS[s.state] || 'is-err';
    return `<button class="sample" type="button" data-file="${esc(s.file)}" aria-pressed="false">
      <span class="sample-dot ${cls}" aria-hidden="true"></span>
      <span class="sample-body">
        <span class="sample-state">${esc(s.state)}</span>
        <span class="sample-file">${esc(s.file)}</span>
        <span class="sample-note">${esc(s.source || '').replace(/\//g, '/&#8203;')}</span>
      </span>
    </button>`;
  };

  rail.innerHTML = `
    <button class="rail-upload" type="button" id="rail-upload">
      <span class="rail-upload-plus">+</span> 上传回测
    </button>
    <div class="rail-head"><span>示例 payload</span><span class="mono">${real.length}</span></div>
    ${real.map(item).join('')}
    <div class="rail-sep">无真实样本</div>
    ${extra.map(item).join('')}
    <div class="rail-foot">全部 payload 由 <span class="mono">falsify.py run --json</span> 生成，未经手工编辑。</div>
  `;

  const up = rail.querySelector('#rail-upload');
  if (up) up.addEventListener('click', renderEntry);

  rail.querySelectorAll('.sample').forEach((btn) => {
    btn.addEventListener('click', () => {
      const entry = SAMPLES.find((s) => s.file === btn.dataset.file);
      if (entry) select(entry);
    });
  });
}

function markActive(file) {
  document.querySelectorAll('.sample').forEach((btn) => {
    const on = btn.dataset.file === file;
    btn.classList.toggle('is-active', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

/* -------------------------------------------------------------------------- */
/* Card rendering                                                              */
/* -------------------------------------------------------------------------- */

function glossFor(card, hardSkips, capCodes) {
  const hardTotal = card.checks.filter((c) => c.severity === 'hard').length;
  if (card.verdict === '成立') {
    const warn = card.checks.filter((c) => c.severity === 'warn').length;
    return `${hardTotal} 条硬检查全部通过。统计层 ${warn} 条只作提示，不参与判定。`;
  }
  if (card.verdict === '存疑') {
    if (hardSkips.length) {
      return `没有否决项。${hardSkips.map((s) => s.code).join('、')} 是硬跳过，${
        hardSkips.length > 1 ? '它们' : '它'
      }把判定压在存疑。`;
    }
    return '没有否决项；判定被封顶在存疑。';
  }
  const codes = card.vetoes.map((v) => v.code).join('、');
  return `${card.vetoes.length} 条硬检查被否决：${codes}。有否决项时封顶不适用，capped 恒为 false。`;
}

function decisiveHTML(card, capCodes) {
  if (card.vetoes.length) {
    return `<div class="veto-list">${card.vetoes
      .map((v, i) => {
        const det = DETAIL[v.code] ? DETAIL[v.code](v.detail) : null;
        return `<article class="veto">
          <div class="veto-top">
            <span class="veto-idx">${String(i + 1).padStart(2, '0')}</span>
            <span class="veto-code">${esc(v.code)}</span>
            <span class="veto-meta">${esc(v.layer)} · 硬否决</span>
          </div>
          <p class="veto-msg">${esc(v.message)}</p>
          ${det ? `<div class="detail">${det}</div>` : ''}
        </article>`;
      })
      .join('')}</div>`;
  }

  if (card.capped && capCodes.length) {
    const items = capCodes.map((code) => {
      const chk = card.checks.find((c) => c.code === code);
      const det = chk && DETAIL[code] ? DETAIL[code](chk.detail) : null;
      return { code, chk, det };
    });
    const multi = items.length > 1;
    const first = items.find((i) => i.chk) || items[0];
    return `<section class="cap">
      <div class="cap-top">
        <span class="cap-label">封顶原因</span>
        ${items.map((i) => `<span class="cap-code">${esc(i.code)}</span>`).join('')}
        <span class="cap-meta">${first.chk ? esc(first.chk.layer) : ''} · 硬跳过</span>
      </div>
      <div class="cap-body">
        ${items
          .map(
            (i) => `<div class="cap-item">
              ${multi ? `<span class="cap-item-code">${esc(i.code)}</span>` : ''}
              <p class="cap-item-msg">${esc(i.chk ? i.chk.message : '这条检查没有出现在 checks 里')}</p>
              ${i.det ? `<div class="detail">${i.det}</div>` : ''}
            </div>`
          )
          .join('')}
      </div>
      <p class="cap-note">封顶只由硬跳过触发：这条检查没能执行完，整份证据最多只能到存疑。</p>
    </section>`;
  }

  // clean pass
  const soft = card.skips.filter((s) => s.severity !== 'hard').length;
  return `<div class="passbar">
    <div class="passbar-lead">${ICON.check}<span>证据链完整</span></div>
    <div class="passbar-item"><b>${card.checks.length}</b><span>条检查</span></div>
    <div class="passbar-item"><b>0</b><span>否决</span></div>
    <div class="passbar-item"><b>0</b><span>硬跳过</span></div>
    <div class="passbar-item"><b>${soft}</b><span>软跳过</span></div>
  </div>`;
}

function statsHTML(card) {
  const s = card.stats || {};
  const cell = (label, value, unit) =>
    `<div class="stat"><span class="stat-label">${label}</span><span class="stat-value${
      value === null || value === undefined ? ' is-null' : ''
    }">${value === null || value === undefined ? '—' : esc(value)}${
      unit && value !== null && value !== undefined ? `<span class="unit">${unit}</span>` : ''
    }</span></div>`;

  const sharpe = s.sharpe === null || s.sharpe === undefined ? null : s.sharpe.toFixed(3);
  const t = s.t === null || s.t === undefined ? null : s.t.toFixed(2);
  const years = s.years === null || s.years === undefined ? null : s.years.toFixed(2);
  const ytd = s.years_to_detect === null || s.years_to_detect === undefined ? null : s.years_to_detect.toFixed(1);

  return `<div class="sec-head">
      <h2>证据描述</h2>
      <div class="sec-meta"><span>仅描述，不参与判定</span></div>
    </div>
    <div class="stats">
      ${cell('夏普', sharpe)}
      ${cell('t 值', t)}
      ${cell('样本长度', years, '年')}
      ${cell('检出差异所需', ytd, '年')}
    </div>`;
}

function checksHTML(card, capCodes) {
  // Group by layer without reordering: layers are contiguous in the fixed order.
  const groups = [];
  card.checks.forEach((c) => {
    let g = groups.find((x) => x.layer === c.layer);
    if (!g) {
      g = { layer: c.layer, items: [] };
      groups.push(g);
    }
    g.items.push(c);
  });

  const counts = { pass: 0, veto: 0, skip: 0, warn: 0 };
  card.checks.forEach((c) => { counts[c.status] = (counts[c.status] || 0) + 1; });

  const rowHTML = (c) => {
    const det = DETAIL[c.code] && c.detail ? DETAIL[c.code](c.detail) : null;
    const expandable = !!det;
    const isCap = capCodes.includes(c.code);
    const sevClass = c.severity === 'hard' ? 'sev-hard' : 'sev-warn';

    const tags = [];
    if (c.status !== 'pass') tags.push(`<span class="tag">${STATUS_CN[c.status]}</span>`);
    if (c.severity === 'hard' && c.status !== 'pass') tags.push('<span class="tag is-hard">hard</span>');
    if (c.severity === 'warn' && c.status !== 'pass') tags.push('<span class="tag">warn</span>');
    if (isCap) tags.push('<span class="tag is-cap">封顶</span>');

    const caret = expandable ? `<span class="chk-caret">${ICON.caret}</span>` : '<span></span>';
    const inner = `
      <span class="chk-code">${esc(c.code)}</span>
      <span class="chk-mark">${iconFor(c)}</span>
      <span class="chk-msg">${esc(c.message)}</span>
      <span class="chk-tags">${tags.join('')}</span>
      ${caret}`;

    if (!expandable) {
      return `<div class="chk is-${c.status} ${sevClass}"><div class="chk-row">${inner}</div></div>`;
    }
    return `<div class="chk is-${c.status} ${sevClass}">
      <button class="chk-row is-clickable" type="button" aria-expanded="false" aria-controls="d-${esc(c.code)}" data-toggle="${esc(c.code)}">${inner}</button>
      <div class="chk-detail" id="d-${esc(c.code)}" hidden>${det}</div>
    </div>`;
  };

  return `<div class="sec-head">
      <h2>21 条检查</h2>
      <div class="sec-meta">
        <span class="mono">${counts.pass} 通过 · ${counts.veto} 否决 · ${counts.skip} 跳过 · ${counts.warn} 提示</span>
        <button class="link-btn" type="button" id="toggle-all">展开 detail</button>
      </div>
    </div>
    ${groups
      .map(
        (g) => `<section class="layer">
        <div class="layer-head"><span>${esc(g.layer)}</span><span class="layer-count">${g.items.length}</span></div>
        ${g.items.map(rowHTML).join('')}
      </section>`
      )
      .join('')}`;
}

function footerHTML(version, entry) {
  const uploaded = !!(entry && entry.upload);
  const shared = !!(entry && entry.shared);
  return `<footer class="foot">
    <p class="foot-strong">成立 ≠ 能赚钱：这里只判断证据链是否完整，不预测收益，也不推荐标的。</p>
    <p>工具信任 spec 与 dividend 申报；申报造假查不出来。这是契约层边界，不是 bug。</p>
    <div class="foot-meta">
      <span>falsify ${esc(version || '0.1.0')}</span>
      <span>${
        uploaded
          ? (entry.runtime && entry.runtime.engine === 'pyodide'
              ? '浏览器内计算 · 文件未离开本机'
              : '本次上传 · 临时目录已删除')
          : entry && entry.shared
            ? '分享的报告卡'
            : '数据快照 2026-12-09'
      }</span>
      <span>21 条检查 · 固定顺序</span>
    </div>
  </footer>`;
}

function headerHTML(card, entry, cls) {
  const uploaded = !!(entry && entry.upload);
  const full = uploaded ? '' : maskPath(card.dir || '');
  const short = uploaded ? entry.upload.name : baseName(card.dir);
  return `<header>
    <div class="head-line">
      <span class="head-label">${uploaded ? '本次上传' : '被审计目录'}</span>
      <span class="head-path">${esc(short)}</span>
      ${!uploaded && full !== short ? `<span class="head-fullpath" title="${esc(full)}">${esc(full)}</span>` : ''}
      <span class="head-capital">
        <span class="head-label">初始资金</span>
        <b class="mono">${money(card.inputs && card.inputs.capital)}</b>
        ${card.inputs && card.inputs.capital_inferred ? '<span class="tag is-inferred">推断值</span>' : ''}
      </span>
      <span class="head-right">
        ${entry.synthetic ? '<span class="exit-chip is-synthetic">构造样本 · 无真实 payload</span>' : ''}
        ${entry.exit_code === undefined || entry.exit_code === null ? '' : `<span class="exit-chip ${cls === 'is-veto' ? 'is-veto' : cls === 'is-err' ? 'is-err' : ''}">exit ${esc(entry.exit_code)}</span>`}
        <span class="mono head-version">v${esc(card.version)}</span>
      </span>
    </div>
    <div class="verdict-row">
      <h1 class="verdict ${cls}">${esc(card.verdict)}</h1>
      <p class="verdict-gloss">${esc(glossFor(card, card.skips.filter((s) => s.severity === 'hard'), card.capped && card.cap_reason ? card.cap_reason.split('、').map((s) => s.trim()) : []))}</p>
    </div>
    <p class="caveat">${caveatFor(card.verdict)}</p>
  </header>`;
}

/* ---- share link: 卡片压进 URL fragment，不上传、不存储 ---- */

const b64urlOf = (bytes) => {
  let bin = '';
  const CH = 0x8000;
  for (let i = 0; i < bytes.length; i += CH) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
};

const bytesOfB64url = (s) => {
  const b64 = s.replace(/-/g, '+').replace(/_/g, '/');
  const bin = atob(b64 + '='.repeat((4 - (b64.length % 4)) % 4));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
};

function slimCard(card) {
  // 分享出去的卡不带本机绝对路径，只留目录名
  const c = JSON.parse(JSON.stringify(card));
  c.dir = baseName(card.dir || '');
  return c;
}

async function encodeShare(card) {
  const bytes = new TextEncoder().encode(JSON.stringify(slimCard(card)));
  let payload;
  if (typeof CompressionStream === 'function') {
    const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream('gzip'));
    payload = '1.' + b64urlOf(new Uint8Array(await new Response(stream).arrayBuffer()));
  } else {
    payload = '0.' + b64urlOf(bytes);
  }
  return location.origin + location.pathname + '#r=' + payload;
}

async function decodeShare(hash) {
  const body = hash.replace(/^#r=/, '');
  const dot = body.indexOf('.');
  const ver = dot > 0 ? body.slice(0, dot) : '0';
  const data = dot > 0 ? body.slice(dot + 1) : body;
  let bytes = bytesOfB64url(data);
  if (ver === '1') {
    if (typeof DecompressionStream !== 'function') throw new Error('这个浏览器不支持解压分享链接');
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
    bytes = new Uint8Array(await new Response(stream).arrayBuffer());
  }
  return JSON.parse(new TextDecoder().decode(bytes));
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    ta.remove();
    return ok;
  }
}

async function shareCurrent() {
  if (!CURRENT) return;
  const btn = document.getElementById('share-btn');
  const note = document.getElementById('share-note');
  try {
    const url = await encodeShare(CURRENT);
    const ok = await copyText(url);
    if (btn) btn.textContent = ok ? '已复制' : '复制被拦，用下面的地址';
    if (note) {
      note.hidden = false;
      if (ok) {
        note.textContent = `链接 ${url.length} 字符 · 只含这张卡（目录名、资金、ticker、检查结果），不含原始行情与成交。`;
      } else {
        note.innerHTML = `<span>浏览器没给剪贴板权限，手动复制这个地址：</span>
          <input class="share-url mono" readonly value="${esc(url)}" />`;
        const inp = note.querySelector('input');
        if (inp) { inp.focus(); inp.select(); }
      }
    }
    setTimeout(() => { if (btn) btn.textContent = '复制分享链接'; }, 2600);
  } catch (err) {
    if (note) {
      note.hidden = false;
      note.textContent = `生成失败：${err && err.message ? err.message : err}`;
    }
  }
}

let CURRENT = null;

function money(v) {
  if (v === null || v === undefined) return '—';
  return Number(v).toLocaleString('en-US');
}

function caveatFor(verdict) {
  if (verdict === '成立') return '<strong>成立</strong>只说明这份证据自洽，<strong>不代表能赚钱</strong>。';
  if (verdict === '存疑') return '封顶不是数据出错，而是这条检查没能执行完。';
  return '不成立的依据是数据自相矛盾，与收益高低无关。';
}

function renderCard(root, entry, card) {
  const problems = validate(card);
  if (problems.length) return renderContractError(root, entry, card, problems);

  const cls = STATE_CLASS[card.verdict] || 'err';
  const capCodes = card.capped && card.cap_reason ? card.cap_reason.split('、').map((s) => s.trim()) : [];
  const hardSkips = card.skips.filter((s) => s.severity === 'hard');

  CURRENT = card;
  root.innerHTML = `<div class="report">
    ${headerHTML(card, entry, cls)}
    ${metaStrip(entry)}
    ${decisiveHTML(card, capCodes)}
    ${statsHTML(card)}
    ${checksHTML(card, capCodes)}
    <div class="grow"></div>
    ${footerHTML(card.version, entry)}
  </div>`;

  wireChecks(root);
  const again = root.querySelector('#again-btn');
  if (again) again.addEventListener('click', renderEntry);
  const share = root.querySelector('#share-btn');
  if (share) share.addEventListener('click', shareCurrent);
  document.getElementById('top-version').textContent = card.version;
}

function renderContractError(root, entry, card, problems) {
  root.innerHTML = `<div class="report">
    <header>
      <div class="head-line">
        <span class="head-label">${entry.upload ? '本次上传' : '样本'}</span>
        <span class="head-path">${esc(entry.upload ? entry.upload.name : entry.file)}</span>
        <span class="head-right"><span class="exit-chip is-err">不合约</span></span>
      </div>
      <div class="verdict-row">
        <h1 class="verdict err">无法渲染</h1>
        <p class="verdict-gloss">这份 JSON 不符合 report_card 契约，页面不会猜字段。</p>
      </div>
    </header>
    <div class="err-block">
      <p class="err-lead">契约检查没通过：</p>
      <ul class="err-steps" style="margin-top:10px">
        ${problems.map((p) => `<li>${esc(p)}</li>`).join('')}
      </ul>
    </div>
    <div class="grow"></div>
    ${footerHTML(card && card.version)}
  </div>`;
}

/* -------------------------------------------------------------------------- */
/* Error state (exit 2 / exit 3)                                               */
/* -------------------------------------------------------------------------- */

const CONTRACT_HTML = `<div class="err-contract">
  <h3>输入契约 · 4 类文件</h3>
  <dl class="kv">
    <dt>trades.csv</dt><dd>date · ticker · side · shares · price · cost</dd>
    <dt>equity.csv</dt><dd>date · equity</dd>
    <dt>prices/&lt;TICKER&gt;.csv</dt><dd>date · close（可选 adj_close / open / adj_open / volume / dividend）</dd>
    <dt>spec.yaml</dt><dd>pool.pit · leverage · cost.bp</dd>
  </dl>
  <p class="table-note">分红标的必须给 dividend 列，否则 DT-03 / DT-05 会把真实除息当成拼接。</p>
</div>`;

function renderError(root, entry, text) {
  const isTool = entry.exit_code === 3;
  const raw = maskPath(String(text).trim());

  const steps = isTool
    ? [
        '用 <code>--json</code> 重跑一次，绕开写报告卡这一步。',
        '仍然失败，就把上面这一行原文贴给维护者。',
        '默认模式会往被审计目录写 report_card.json，只读目录会以退出码 3 失败。',
      ]
    : [
        '<code>prices/</code> 目录非空，每只票一个 <code>&lt;TICKER&gt;.csv</code>。',
        '每个 csv 至少有 <code>date</code>、<code>close</code> 两列。',
        '<code>spec.yaml</code> 里 <code>pool.pit</code>、<code>leverage</code>、<code>cost.bp</code> 齐备。',
        'prices 文件名去掉 .csv 就是 ticker，要和 <code>trades.csv</code> 对得上。',
      ];

  root.innerHTML = `<div class="report">
    <header>
      <div class="head-line">
        <span class="head-label">样本</span>
        <span class="head-path">${esc(entry.file)}</span>
        <span class="head-right">
          <span class="exit-chip is-err">exit ${esc(entry.exit_code)}</span>
        </span>
      </div>
      <div class="verdict-row">
        <h1 class="verdict err">${isTool ? '工具自身出错' : '输入不可解析'}</h1>
        <p class="verdict-gloss">${
          isTool
            ? 'falsify 跑起来了，但在内部处理或写报告卡时失败，没有产出报告卡。'
            : 'falsify 在读取输入时就停下了：没有执行任何检查，也没有生成报告卡。'
        }</p>
      </div>
      <p class="caveat">${
        isTool ? '这是工具自身的问题，不是你的回测的问题。' : '退出码 2 表示这份输入没法被审计，不是你的回测被否决了。'
      }</p>
    </header>

    <div class="err-block">
      <p class="err-lead">这一类返回没有 JSON，只有一行中文错误文本。</p>
      <p class="err-raw-label">原始错误</p>
      <pre class="err-raw">${esc(raw)}</pre>
      <div class="err-steps">
        <h3>${isTool ? '下一步' : '先检查这几件事'}</h3>
        <ul>${steps.map((s) => `<li>${s}</li>`).join('')}</ul>
      </div>
      ${isTool ? '' : CONTRACT_HTML}
    </div>

    <div class="err-empty">没有报告卡：21 条检查一条也没有执行，因此这里没有可展示的检查明细。</div>
    ${entry.upload ? '<div class="intake-actions"><button class="btn-solid" type="button" id="again-btn">重新上传</button></div>' : ''}
    <div class="grow"></div>
    ${footerHTML('0.1.0', entry)}
  </div>`;

  const again = root.querySelector('#again-btn');
  if (again) again.addEventListener('click', renderEntry);
}

/* -------------------------------------------------------------------------- */
/* Interactions                                                                */
/* -------------------------------------------------------------------------- */

function wireChecks(root) {
  root.querySelectorAll('.chk-row.is-clickable').forEach((btn) => {
    btn.addEventListener('click', () => {
      const panel = document.getElementById(btn.getAttribute('aria-controls'));
      const open = btn.getAttribute('aria-expanded') === 'true';
      btn.setAttribute('aria-expanded', open ? 'false' : 'true');
      btn.classList.toggle('is-open', !open);
      if (panel) panel.hidden = open;
    });
  });

  const all = document.getElementById('toggle-all');
  if (all) {
    all.addEventListener('click', () => {
      const rows = [...root.querySelectorAll('.chk-row.is-clickable')];
      const anyClosed = rows.some((r) => r.getAttribute('aria-expanded') !== 'true');
      rows.forEach((r) => {
        r.setAttribute('aria-expanded', anyClosed ? 'true' : 'false');
        r.classList.toggle('is-open', anyClosed);
        const panel = document.getElementById(r.getAttribute('aria-controls'));
        if (panel) panel.hidden = !anyClosed;
      });
      all.textContent = anyClosed ? '收起 detail' : '展开 detail';
    });
  }
}

async function select(entry) {
  activeFile = entry.file;
  markActive(entry.file);
  const main = document.getElementById('report');
  main.innerHTML = `<div class="report"><div class="boot">读取 ${esc(entry.file)}…</div></div>`;

  try {
    const text = await loadText('samples/' + entry.file);
    let parsed = null;
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
    if (parsed) renderCard(main, entry, parsed);
    else renderError(main, entry, text);
  } catch (err) {
    renderError(main, entry, String(err && err.message ? err.message : err));
  }

  document.title = `falsify · ${entry.state} · ${entry.file}`;
  setTopMeta('2026-12-09 快照');
  if (location.hash.slice(1) !== entry.file) history.replaceState(null, '', '#' + entry.file);
}

/* -------------------------------------------------------------------------- */
/* Upload & audit                                                              */
/* -------------------------------------------------------------------------- */

const UPLOAD = { health: null, sel: null, busy: false };

const setTopMeta = (text) => {
  const el = document.getElementById('top-meta');
  if (el) el.textContent = text;
};
const RE_ROOT_FILE = /^(trades\.csv|equity\.csv|spec\.yaml)$/i;
const RE_PRICE_FILE = /^prices\/[A-Za-z0-9][A-Za-z0-9._-]*\.csv$/;

const fmtBytes = (n) => {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
};

async function probeHealth() {
  try {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 2500);
    const res = await fetch('api/health', { signal: ctl.signal, cache: 'no-store' });
    clearTimeout(timer);
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

function renderEntry() {
  const main = document.getElementById('report');
  const health = UPLOAD.health;
  const server = !!(health && health.ok);
  const rt = (server && health.runtime) || {};
  markActive(null);
  setTopMeta(server ? '本机服务 · 不联网' : '浏览器内计算 · 不联网');

  main.innerHTML = `<div class="report"><section class="intake">
    <div class="intake-head">
      <p class="intake-kicker">上传审计</p>
      <h1 class="intake-name">把回测产出交给 falsify</h1>
      <p class="intake-lede">${
        server
          ? '拖入回测目录，由本机的 <span class="mono">falsify.py</span> 跑完 21 条检查：快，而且文件不出这台电脑。'
          : '拖入回测目录，浏览器里直接跑真的 <span class="mono">falsify.py</span>（编译成 WebAssembly）。文件不上传、没有服务器、不需要账号；代价是首次要下载约 17MB 运行时。'
      }</p>
    </div>

    <div class="drop" id="drop-inline">
      ${ICON.folder}
      <p class="drop-title">拖入回测文件夹</p>
      <p class="drop-sub mono">trades.csv · equity.csv · prices/&lt;TICKER&gt;.csv · spec.yaml</p>
      <div class="drop-actions">
        <button class="btn-solid" type="button" id="pick-folder">选择文件夹</button>
        <button class="btn-ghost" type="button" id="pick-zip">上传 zip</button>
      </div>
      <p class="drop-hint">也可以把 <span class="mono">report_card.json</span> 拖到窗口任意位置——那只是回放，不计算。</p>
    </div>

    <div class="intake-foot">
      <span class="mono">${
        server
          ? `falsify ${esc(rt.version || '—')} · pandas ${esc(rt.pandas || '—')} · python ${esc(rt.python_version || '—')}`
          : 'pyodide · python 3.14 · pandas 3.0（首次运行时下载）'
      }</span>
      <span>${server ? '127.0.0.1 · 不联网' : '全部计算在本页完成 · 不联网'}</span>
    </div>

    <p class="intake-note">不知道要准备哪些文件、每列什么意思？<a class="doc-link" href="https://github.com/ysxfqz/falsify-web/blob/main/FORMAT.md" target="_blank" rel="noopener">输入格式说明 →</a></p>

    <p class="intake-note">已经有卡了？直接把 <span class="mono">report_card.json</span> 拖进来即可回放。想先用 CLI 生成一张：<span class="mono">./run.sh falsify.py run &lt;目录&gt; --json &gt; card.json</span>。</p>
  </section></div>`;

  document.getElementById('pick-folder').addEventListener('click', pickFolder);
  document.getElementById('pick-zip').addEventListener('click', pickZip);
  wireInlineDrop();
}

function pickFolder() {
  const input = document.createElement('input');
  input.type = 'file';
  input.webkitdirectory = true;
  input.multiple = true;
  input.style.display = 'none';
  document.body.appendChild(input);
  input.addEventListener('change', () => {
    const files = [...input.files].map((f) => ({ path: f.webkitRelativePath || f.name, file: f }));
    input.remove();
    if (files.length) acceptFiles(files, rootNameOf(files));
  });
  input.click();
}

function pickZip() {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.zip,application/zip';
  input.style.display = 'none';
  document.body.appendChild(input);
  input.addEventListener('change', () => {
    const file = input.files && input.files[0];
    input.remove();
    if (file) acceptZip(file);
  });
  input.click();
}

function rootNameOf(files) {
  const first = files[0] && files[0].path ? files[0].path.split('/') : [];
  return first.length > 1 ? first[0] : 'upload';
}

function stripCommonRoot(files) {
  if (files.length < 2) return files;
  const parts = files.map((f) => f.path.split('/'));
  const firsts = new Set(parts.map((x) => x[0]));
  if (firsts.size !== 1 || parts.some((x) => x.length < 2)) return files;
  return files.map((f, i) => ({ ...f, path: parts[i].slice(1).join('/') }));
}

function acceptFiles(rawFiles, name) {
  const stripped = stripCommonRoot(rawFiles);
  const kept = stripped.filter((f) => RE_ROOT_FILE.test(f.path) || RE_PRICE_FILE.test(f.path));
  const dropped = stripped.length - kept.length;
  if (!kept.length) {
    UPLOAD.sel = { kind: 'files', name, files: [], dropped };
    return renderPreflightEmpty(name);
  }
  UPLOAD.sel = { kind: 'files', name, files: kept, dropped };
  renderPreflight(UPLOAD.sel);
}

function acceptZip(file) {
  UPLOAD.sel = { kind: 'zip', name: file.name.replace(/\.zip$/i, ''), file, size: file.size };
  renderPreflight(UPLOAD.sel);
}

/* ---- preflight ---- */

async function readText(file, limit) {
  return await file.slice(0, limit).text();
}

const colsOf = (text) => {
  const line = (text.split(/\r?\n/, 1)[0] || '').replace(/^\uFEFF/, '');
  return line.split(',').map((s) => s.trim().replace(/^"|"$/g, '').toLowerCase());
};

function countRowsOf(text) {
  if (!text) return 0;
  const n = text.split('\n').length - 1;
  return Math.max(0, n - (text.endsWith('\n') ? 1 : 0));
}

async function analyze(slot) {
  const files = slot.files;
  const find = (p) => files.find((f) => f.path.toLowerCase() === p);
  const rows = [];
  let hardMissing = 0;

  // trades.csv
  const trades = find('trades.csv');
  const tradeTickers = new Set();
  if (!trades) {
    rows.push({ name: 'trades.csv', state: 'bad', meta: '没有这个文件', note: 'falsify 会以退出码 2 结束' });
    hardMissing += 1;
  } else {
    const text = await readText(trades.file, 4 * 1048576);
    const cols = colsOf(text);
    const need = ['date', 'ticker', 'side', 'shares', 'price', 'cost'];
    const miss = need.filter((c) => !cols.includes(c));
    const ti = cols.indexOf('ticker');
    if (ti >= 0) {
      text.split(/\r?\n/).slice(1, 5001).forEach((line) => {
        const v = (line.split(',')[ti] || '').trim().replace(/^"|"$/g, '');
        if (v) tradeTickers.add(v);
      });
    }
    const rows_ = trades.file.size <= 32 * 1048576 ? countRowsOf(text) : null;
    if (miss.length) hardMissing += 1;
    rows.push({
      name: 'trades.csv',
      state: miss.length ? 'bad' : 'ok',
      meta: [cols.length && `${cols.length} 列`, rows_ !== null && `${rows_} 行`, tradeTickers.size && `${tradeTickers.size} 个 ticker`]
        .filter(Boolean).join(' · ') || '已就绪',
      note: miss.length ? `缺列 ${miss.join(' / ')}` : '',
    });
  }

  // equity.csv
  const equity = find('equity.csv');
  if (!equity) {
    rows.push({ name: 'equity.csv', state: 'bad', meta: '没有这个文件', note: 'falsify 会以退出码 2 结束' });
    hardMissing += 1;
  } else {
    const text = await readText(equity.file, 4 * 1048576);
    const cols = colsOf(text);
    const ok = cols.includes('date') && cols.includes('equity');
    if (!ok) hardMissing += 1;
    rows.push({
      name: 'equity.csv',
      state: ok ? 'ok' : 'bad',
      meta: `${countRowsOf(text)} 行`,
      note: ok ? '' : '缺 date 或 equity 列',
    });
  }

  // prices/
  const prices = files.filter((f) => RE_PRICE_FILE.test(f.path));
  const priceTickers = new Set(prices.map((f) => f.path.replace(/^prices\//, '').replace(/\.csv$/i, '')));
  const strayCsv = files.filter((f) => !f.path.includes('/') && !RE_ROOT_FILE.test(f.path) && /\.csv$/i.test(f.path));
  if (!prices.length) {
    rows.push({
      name: 'prices/',
      state: 'bad',
      meta: strayCsv.length ? `根目录有 ${strayCsv.length} 个 csv` : '没有价格文件',
      note: strayCsv.length ? '价格必须放在 prices/ 子目录，文件名即 ticker' : 'falsify 会以退出码 2 结束',
    });
    hardMissing += 1;
  } else {
    const missing = [...tradeTickers].filter((t) => !priceTickers.has(t));
    rows.push({
      name: 'prices/',
      state: missing.length ? 'warn' : 'ok',
      meta: `${prices.length} 个文件 · ${priceTickers.size} 只标的`,
      note: missing.length ? `${missing.length} 个 ticker 没有价格文件：${missing.slice(0, 4).join(', ')}` : '',
    });
  }

  // spec.yaml
  const spec = find('spec.yaml');
  if (!spec) {
    rows.push({ name: 'spec.yaml', state: 'bad', meta: '没有这个文件', note: 'falsify 会以退出码 2 结束' });
    hardMissing += 1;
  } else {
    const text = await readText(spec.file, 512 * 1024);
    const keys = new Set((text.match(/^([A-Za-z_][\w-]*):/gm) || []).map((m) => m.slice(0, -1)));
    const must = ['pool', 'leverage', 'cost'];
    const miss = must.filter((k) => !keys.has(k));
    rows.push({
      name: 'spec.yaml',
      state: miss.length ? 'warn' : 'ok',
      meta: `${keys.size} 个顶层键`,
      note: miss.length ? `缺 ${miss.join(' / ')} → 对应检查会 skip 并封顶` : '',
    });
  }

  return { rows, hardMissing, counts: { files: files.length, bytes: files.reduce((a, f) => a + f.file.size, 0) } };
}

function renderPreflightEmpty(name) {
  const main = document.getElementById('report');
  main.innerHTML = `<div class="report"><section class="intake">
    <div class="intake-head">
      <p class="intake-kicker">待审计</p>
      <h1 class="intake-name">${esc(name)}</h1>
      <p class="intake-lede">这堆文件里没有 falsify 能读的东西。它只认这四类：</p>
    </div>
    <div class="setup">
      <pre class="setup-cmd">trades.csv          date, ticker, side, shares, price, cost
equity.csv          date, equity
prices/&lt;TICKER&gt;.csv  date, close（可选 adj_close / open / volume / dividend）
spec.yaml           pool.pit · leverage · cost.bp</pre>
    </div>
    <div class="intake-actions">
      <button class="btn-solid" type="button" id="reset-btn">重新选择</button>
    </div>
  </section></div>`;
  document.getElementById('reset-btn').addEventListener('click', renderEntry);
}

async function renderPreflight(slot) {
  const main = document.getElementById('report');
  main.innerHTML = `<div class="report"><section class="intake">
    <div class="intake-head">
      <p class="intake-kicker">待审计</p>
      <h1 class="intake-name">${esc(slot.name)}</h1>
      <p class="intake-sub" id="pf-sub">检查输入…</p>
    </div>
    <div id="pf-body"></div>
  </section></div>`;

  if (slot.kind === 'zip') {
    document.getElementById('pf-sub').textContent = `zip · ${fmtBytes(slot.size)} · 由服务端解包`;
    document.getElementById('pf-body').innerHTML = `
      <p class="intake-note">zip 会在服务端解包、按白名单落盘，只认四类文件；其余文件忽略并回报。解包后直接开审。</p>
      <div class="intake-actions">
        <button class="btn-solid" type="button" id="run-btn">开始审计</button>
        <button class="btn-ghost" type="button" id="reset-btn">重新选择</button>
      </div>`;
    wirePreflightActions();
    return;
  }

  const { rows, hardMissing, counts } = await analyze(slot);
  document.getElementById('pf-sub').textContent =
    `${counts.files} 个文件 · ${fmtBytes(counts.bytes)}` +
    (slot.dropped ? ` · 忽略 ${slot.dropped} 个非契约文件` : '');

  const icon = (state) => (state === 'ok' ? ICON.check : ICON.alert);
  document.getElementById('pf-body').innerHTML = `
    <ul class="filelist">
      ${rows.map((r) => `<li class="file is-${r.state}">
        <span class="file-icon">${icon(r.state)}</span>
        <span class="file-name mono">${esc(r.name)}</span>
        <span class="file-meta">${esc(r.meta)}</span>
        <span class="file-note">${esc(r.note)}</span>
      </li>`).join('')}
    </ul>
    <p class="intake-note">${hardMissing
      ? `<strong>${hardMissing} 类必需输入缺失或不合契约</strong>，预计以退出码 2 结束。仍然可以点「开始审计」，让 falsify 自己给结论。`
      : '四类输入齐了。缺字段不会让审计崩掉，但对应检查会 skip 并把判定封顶在「存疑」。'}</p>
    <div class="intake-actions">
      <button class="btn-solid" type="button" id="run-btn">开始审计</button>
      <button class="btn-ghost" type="button" id="reset-btn">重新选择</button>
    </div>`;
  wirePreflightActions();
}

function wirePreflightActions() {
  const run = document.getElementById('run-btn');
  const reset = document.getElementById('reset-btn');
  if (run) run.addEventListener('click', () => runAudit(UPLOAD.sel));
  if (reset) reset.addEventListener('click', renderEntry);
}

/* ---- run ---- */

const toB64 = async (file) => {
  const buf = new Uint8Array(await file.arrayBuffer());
  let bin = '';
  const CH = 0x8000;
  for (let i = 0; i < buf.length; i += CH) {
    bin += String.fromCharCode.apply(null, buf.subarray(i, i + CH));
  }
  return btoa(bin);
};

const safeName = (v) =>
  String(v || 'upload')
    .replace(/[^0-9A-Za-z\u4e00-\u9fff._-]+/g, '_')
    .slice(0, 60)
    .replace(/^[._-]+|[._-]+$/g, '') || 'upload';

async function runAudit(slot) {
  const server = !!(UPLOAD.health && UPLOAD.health.ok);
  const main = document.getElementById('report');

  main.innerHTML = `<div class="report"><section class="intake is-running">
    <p class="intake-kicker">审计中</p>
    <h1 class="intake-name">${esc(slot.name)}</h1>
    <p class="intake-sub" id="run-stage">${server ? '把文件交给本机 falsify…' : '准备运行时…'}</p>
    <p class="intake-sub mono" id="run-clock">0.0s</p>
    <div class="runbar"><span></span></div>
  </section></div>`;

  const clock = document.getElementById('run-clock');
  const stage = (t) => {
    const el = document.getElementById('run-stage');
    if (el) el.textContent = t;
  };
  const t0 = performance.now();
  const timer = setInterval(() => {
    if (clock) clock.textContent = `${((performance.now() - t0) / 1000).toFixed(1)}s`;
  }, 100);

  try {
    const resp = server ? await auditViaServer(slot, stage) : await auditInBrowser(slot, stage);
    showResult(resp, slot);
  } catch (err) {
    showResult({ ok: false, exit_code: 3, error: `运行失败：${err && err.message ? err.message : err}` }, slot);
  } finally {
    clearInterval(timer);
  }
}

async function auditViaServer(slot, stage) {
  stage('上传文件…');
  let payload;
  if (slot.kind === 'zip') {
    payload = { name: slot.name, zip: await toB64(slot.file) };
  } else {
    const files = [];
    for (const f of slot.files) files.push({ path: f.path, b64: await toB64(f.file) });
    payload = { name: slot.name, files };
  }
  stage('跑 21 条检查…');
  const res = await fetch('api/audit', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  return await res.json();
}

function showResult(resp, slot) {
  const main = document.getElementById('report');
  const rt = resp.runtime || (UPLOAD.health && UPLOAD.health.runtime) || {};
  if (resp.card) {
    const entry = {
      file: slot.name,
      state: resp.card.verdict,
      exit_code: resp.exit_code,
      upload: resp.upload || { name: slot.name },
      runtime: rt,
      elapsed_ms: resp.elapsed_ms,
      ignored: resp.ignored || [],
    };
    renderCard(main, entry, resp.card);
    document.title = `falsify · ${resp.card.verdict} · ${slot.name}`;
    return;
  }
  const entry = {
    file: slot.name,
    state: '输入不可解析',
    exit_code: resp.exit_code === 1 ? 1 : resp.exit_code === 2 ? 2 : 3,
    upload: resp.upload || { name: slot.name },
    runtime: rt,
    elapsed_ms: resp.elapsed_ms,
  };
  renderError(main, entry, resp.raw || resp.error || '服务没有返回内容');
  document.title = `falsify · 出错 · ${slot.name}`;
  const again = main.querySelector('#again-btn');
  if (again) again.addEventListener('click', renderEntry);
}

function metaStrip(entry) {
  const uploaded = !!entry.upload;
  const rt = entry.runtime || {};
  let label = '只读回放';
  let bits = [];
  if (uploaded) {
    label = '本次运行';
    bits = [
      `exit ${entry.exit_code}`,
      entry.elapsed_ms ? `${(entry.elapsed_ms / 1000).toFixed(1)}s` : null,
      entry.upload && entry.upload.files ? `${entry.upload.files} 个文件` : null,
      rt.version ? `falsify ${rt.version}` : null,
      rt.pandas ? `pandas ${rt.pandas}` : null,
      rt.python_version ? `python ${rt.python_version}` : null,
      rt.engine === 'pyodide' ? '浏览器内计算' : null,
    ].filter(Boolean);
  } else if (entry.shared) {
    label = '分享链接';
    bits = [entry.file || '报告卡', '内容来自链接，未连网'];
  } else {
    bits = [entry.file || '示例', '示例 payload'];
  }

  return `<div class="run-strip">
    <span class="run-label">${label}</span>
    <span class="run-bits mono">${bits.map(esc).join(' · ')}</span>
    <button class="link-btn" type="button" id="share-btn" title="生成一个只含这张卡的链接">复制分享链接</button>
  </div>
  <p class="strip-note" id="share-note" hidden></p>`;
}

/* -------------------------------------------------------------------------- */
/* Drag & drop (folder / zip / report_card.json)                               */
/* -------------------------------------------------------------------------- */

async function readEntry(entry, prefix) {
  if (entry.isFile) {
    const file = await new Promise((res, rej) => entry.file(res, rej));
    return [{ path: prefix + file.name, file }];
  }
  if (entry.isDirectory) {
    const reader = entry.createReader();
    const batch = [];
    for (;;) {
      const chunk = await new Promise((res, rej) => reader.readEntries(res, rej));
      if (!chunk.length) break;
      batch.push(...chunk);
    }
    const out = [];
    for (const e of batch) out.push(...await readEntry(e, `${prefix}${entry.name}/`));
    return out;
  }
  return [];
}

function wireDrop() {
  const zone = document.getElementById('dropzone');
  let depth = 0;
  const hasFiles = (e) => e.dataTransfer && [...(e.dataTransfer.types || [])].includes('Files');

  window.addEventListener('dragenter', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth += 1;
    zone.hidden = false;
  });
  window.addEventListener('dragover', (e) => {
    if (hasFiles(e)) e.preventDefault();
  });
  window.addEventListener('dragleave', () => {
    depth = Math.max(0, depth - 1);
    if (depth === 0) zone.hidden = true;
  });
  window.addEventListener('drop', async (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    zone.hidden = true;
    await handleDrop(e.dataTransfer);
  });
}

function wireInlineDrop() {
  const el = document.getElementById('drop-inline');
  if (!el) return;
  ['dragenter', 'dragover'].forEach((t) => el.addEventListener(t, (e) => {
    e.preventDefault();
    el.classList.add('is-over');
  }));
  ['dragleave', 'drop'].forEach((t) => el.addEventListener(t, () => el.classList.remove('is-over')));
  el.addEventListener('drop', async (e) => {
    e.preventDefault();
    await handleDrop(e.dataTransfer);
  });
}

async function handleDrop(dt) {
  const files = [...(dt.files || [])];
  if (files.length === 1 && /\.json$/i.test(files[0].name)) return replayCard(files[0]);
  if (files.length === 1 && /\.zip$/i.test(files[0].name)) return acceptZip(files[0]);

  const entries = [...(dt.items || [])]
    .map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null))
    .filter(Boolean);
  if (entries.length) {
    const out = [];
    for (const en of entries) out.push(...await readEntry(en, ''));
    if (out.length) return acceptFiles(out, rootNameOf(out));
  }
  if (files.length) {
    return acceptFiles(files.map((f) => ({ path: f.webkitRelativePath || f.name, file: f })), rootNameOf(files.map((f) => ({ path: f.webkitRelativePath || f.name }))));
  }
}

async function replayCard(file) {
  const text = await file.text();
  let card = null;
  try {
    card = JSON.parse(text);
  } catch {
    card = null;
  }
  markActive(null);
  const main = document.getElementById('report');
  if (!card) {
    renderError(main, { file: file.name, exit_code: 2 }, text);
    return;
  }
  const entry = {
    file: file.name,
    state: card.verdict || '不合约',
    exit_code: card.verdict === '不成立' ? 1 : 0,
    source: '拖入的文件',
  };
  renderCard(main, entry, card);
  document.title = `falsify · ${entry.state} · ${file.name}`;
}

/* -------------------------------------------------------------------------- */
/* Boot                                                                        */
/* -------------------------------------------------------------------------- */

(async function boot() {
  try {
    UPLOAD.health = await probeHealth();

    const index = JSON.parse(await loadText('samples/index.json'));
    SAMPLES = (index.samples || []).slice();
    SAMPLES.push(EXTRA_SAMPLE);
    renderRail();
    wireDrop();

    if (location.hash.startsWith('#r=')) {
      try {
        const card = await decodeShare(location.hash);
        const entry = { file: '分享的报告卡', state: card.verdict, shared: true };
        markActive(null);
        renderCard(document.getElementById('report'), entry, card);
        setTopMeta('分享链接 · 未连网');
        document.title = `falsify · ${card.verdict} · 分享的报告卡`;
        if (offline) showModeNote();
        return;
      } catch (err) {
        document.getElementById('report').innerHTML = `<div class="report">
          <div class="err-block">
            <p class="err-lead">这条分享链接读不出来。</p>
            <p class="err-raw-label">常见原因：复制时被聊天软件截断、链接被改过、或浏览器太旧不支持解压。让分享者重新生成一次，并保证整条地址完整复制。</p>
          </div>
        </div>`;
        return;
      }
    }

    const want = new URLSearchParams(location.search).get('sample') || location.hash.slice(1);
    if (want) {
      const entry = SAMPLES.find((s) => s.file === want) || SAMPLES[0];
      await select(entry);
    } else {
      // 没有服务时也落在入口：公开站的主动作是「拖入报告卡」，示例在左侧一键可达
      renderEntry();
    }
    if (offline) showModeNote();

    // 已经在页面上时改 hash（或点别人的链接）也要生效
    window.addEventListener('hashchange', () => {
      if (location.hash.startsWith('#r=')) location.reload();
    });
  } catch (err) {
    document.getElementById('report').innerHTML = `<div class="report">
      <div class="err-block">
        <p class="err-lead">启动失败：${esc(err && err.message ? err.message : err)}</p>
        <p class="err-raw-label">通常是直接用 file:// 打开、又不带内嵌副本导致的。</p>
        <pre class="err-raw">python3 serve.py
# 然后打开 http://127.0.0.1:8765/</pre>
      </div>
    </div>`;
  }
})();
