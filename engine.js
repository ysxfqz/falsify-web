/* falsify · in-browser engine
 *
 * Runs the vendored py/falsify.py inside Pyodide (CPython → WASM).
 * Nothing leaves the browser: no upload, no server, no account.
 *
 * Loaded lazily — the ~17MB runtime is only fetched when someone actually
 * audits something. Everything else on the page works without it.
 */

'use strict';

const WASM = {
  py: null,
  loading: null,
  runtime: null,
  url: null,
};

function pyodideUrl() {
  const meta = document.querySelector('meta[name="pyodide-url"]');
  return (meta && meta.content) || 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/';
}

async function readFalsifySource() {
  try {
    const res = await fetch('py/falsify.py', { cache: 'no-store' });
    if (res.ok) return await res.text();
  } catch {
    /* file:// 下 fetch 被拦，走内嵌副本 */
  }
  if (window.__FALSIFY_SOURCE__) return window.__FALSIFY_SOURCE__;
  throw new Error('读不到 py/falsify.py（也没有内嵌副本）');
}

/* Python 侧：解包 / 落盘 / 调 falsify.main，全部在浏览器内存里完成。 */
const PY_RUNNER = String.raw`
import io, os, re, json, zipfile, contextlib, importlib.util

DEST = __DEST__
ZIP = __ZIP__

ROOT_RE = re.compile(r'^(trades\.csv|equity\.csv|spec\.yaml)$', re.I)
PRICE_RE = re.compile(r'^prices/[A-Za-z0-9][A-Za-z0-9._-]*\.csv$')
MAX_FILE = 40 * 1024 * 1024
MAX_TOTAL = 80 * 1024 * 1024


def _safe(n):
    n = n.replace('\\', '/')
    if n.startswith('/') or n.startswith('../') or '/../' in n or n == '..':
        return None
    if ':' in n.split('/')[0]:
        return None
    return n


def _strip_root(names):
    if len(names) < 2:
        return names
    parts = [n.split('/') for n in names]
    if len({p[0] for p in parts}) != 1 or any(len(p) < 2 for p in parts):
        return names
    return ['/'.join(p[1:]) for p in parts]


written, ignored = [], []
os.makedirs(DEST, exist_ok=True)

if ZIP:
    with zipfile.ZipFile(ZIP) as zf:
        entries = []
        for zi in zf.infolist():
            if zi.is_dir():
                continue
            safe = _safe(zi.filename)
            if not safe:
                ignored.append(zi.filename)
                continue
            entries.append((safe, zi))
        names = _strip_root([e[0] for e in entries])
        total = 0
        for (orig, zi), name in zip(entries, names):
            if not (ROOT_RE.match(name) or PRICE_RE.match(name)):
                ignored.append(orig)
                continue
            if zi.file_size > MAX_FILE:
                raise ValueError('单个文件超过 40MB：' + name)
            total += zi.file_size
            if total > MAX_TOTAL:
                raise ValueError('解压后总大小超过上限')
            target = os.path.join(DEST, name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(zi) as fh:
                data = fh.read()
            with open(target, 'wb') as out:
                out.write(data)
            written.append(name)

spec = importlib.util.spec_from_file_location('falsify_cli', '/falsify.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

buf = io.StringIO()
code = 0
try:
    with contextlib.redirect_stdout(buf):
        code = mod.main(['run', DEST, '--json'])
except SystemExit as e:
    code = int(e.code or 0)
except Exception as e:  # noqa: BLE001
    code = 3
    buf.write('内部错误：%s: %s' % (type(e).__name__, e))

json.dumps({'code': code, 'out': buf.getvalue(), 'written': written, 'ignored': ignored[:50]})
`;

function pySource(dir, zipPath) {
  return PY_RUNNER
    .replace('__DEST__', JSON.stringify(dir))
    .replace('__ZIP__', zipPath ? JSON.stringify(zipPath) : 'None');
}

async function ensureEngine(stage) {
  if (WASM.py) return WASM.py;
  if (WASM.loading) return WASM.loading;

  WASM.loading = (async () => {
    const url = pyodideUrl();
    WASM.url = url;

    stage('下载 Python 运行时（约 12MB，首次）…');
    let mod;
    try {
      mod = await import(url + 'pyodide.mjs');
    } catch (err) {
      throw new Error(
        `运行时下载失败（${err && err.message ? err.message : err}）。` +
          '如果是网络原因，可以换一个镜像：改 index.html 里 pyodide-url 这个 meta。'
      );
    }

    stage('启动 CPython…');
    const py = await mod.loadPyodide({ indexURL: url });

    stage('加载 pandas / numpy（约 5MB）…');
    await py.loadPackage(['pandas']);

    stage('载入 falsify.py…');
    const src = await readFalsifySource();
    py.FS.writeFile('/falsify.py', src);

    const info = py.runPython(
      "import sys, pandas, numpy; '|'.join([sys.version.split()[0], pandas.__version__, numpy.__version__])"
    );
    const [python, pandas, numpy] = String(info).split('|');
    WASM.runtime = { engine: 'pyodide', python_version: python, pandas, numpy, pyodide: url.match(/v([\d.]+)\//)?.[1] || null };
    WASM.py = py;
    return py;
  })();

  try {
    return await WASM.loading;
  } finally {
    if (!WASM.py) WASM.loading = null;
  }
}

function mkdirs(py, path) {
  try {
    py.FS.mkdirTree(path);
  } catch {
    /* 已存在 */
  }
}

/* 与 serve.py 返回同一个形状，前端渲染层不需要知道这是哪条路 */
async function auditInBrowser(slot, stage) {
  const t0 = performance.now();
  const py = await ensureEngine(stage);

  const name = (typeof safeName === 'function' ? safeName(slot.name) : slot.name) || 'upload';
  const dir = '/work/' + name;
  mkdirs(py, dir);

  let zipPath = null;
  let filesCount = 0;

  if (slot.kind === 'zip') {
    stage('解包…');
    const bytes = new Uint8Array(await slot.file.arrayBuffer());
    zipPath = '/work/upload.zip';
    py.FS.writeFile(zipPath, bytes);
  } else {
    stage('写入文件…');
    for (const f of slot.files) {
      const bytes = new Uint8Array(await f.file.arrayBuffer());
      const target = dir + '/' + f.path;
      mkdirs(py, target.slice(0, target.lastIndexOf('/')) || dir);
      py.FS.writeFile(target, bytes);
      filesCount += 1;
    }
  }

  stage('跑 21 条检查…');
  let raw;
  try {
    raw = await py.runPythonAsync(pySource(dir, zipPath));
  } catch (err) {
    // Python 侧抛出来（比如 import 失败、内存不足）
    return {
      ok: false,
      exit_code: 3,
      error: `浏览器内引擎出错：${err && err.message ? err.message : err}`,
      runtime: WASM.runtime,
      elapsed_ms: Math.round(performance.now() - t0),
      upload: { name, files: filesCount },
    };
  }

  const result = JSON.parse(String(raw));
  const out = String(result.out || '').trim();

  // 清理，别把用户数据留在内存文件系统里
  try {
    py.runPython(`import shutil; shutil.rmtree('/work', ignore_errors=True)`);
  } catch {
    /* 忽略 */
  }

  let card = null;
  if (result.code === 0 || result.code === 1) {
    try {
      card = JSON.parse(out);
    } catch {
      card = null;
    }
  }

  const uploaded = {
    name,
    files: slot.kind === 'zip' ? (result.written || []).length : filesCount,
    bytes: slot.kind === 'zip' ? slot.file.size : slot.files.reduce((a, f) => a + f.file.size, 0),
  };

  return {
    ok: !!card,
    exit_code: result.code,
    card,
    error: card ? null : out || 'falsify 没有返回报告卡',
    raw: card ? null : out,
    ignored: result.ignored || [],
    runtime: WASM.runtime,
    elapsed_ms: Math.round(performance.now() - t0),
    upload: uploaded,
  };
}
