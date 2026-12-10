#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""falsify 本地服务：静态页 + 上传审计。

职责只有两件：
  1. 把 falsify-web/ 当静态站吐出去；
  2. POST /api/audit —— 收上传的回测产出，落进临时目录，真跑 falsify.py run --json，
     把报告卡原样返回。

刻意不做的事：
  · 不在浏览器里复刻那 21 条检查（等于养第二套实现，必然漂移）；
  · 不执行任何上传内容（只把 CSV / YAML 当数据读）；
  · 不在上传目录里留下任何文件（--json 模式不写盘；临时目录 finally 删除）；
  · 不监听 0.0.0.0（默认 127.0.0.1，单用户本机工具）。

用法：
    python3 serve.py                     # → http://127.0.0.1:8765
    FALSIFY_CLI=~/projects/falsify/falsify.py python3 serve.py
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
HOST = os.environ.get("FALSIFY_HOST", "127.0.0.1")
PORT = int(os.environ.get("FALSIFY_PORT", "8765"))

MAX_FILES = 3000
MAX_FILE_BYTES = 40 * 1024 * 1024
MAX_TOTAL_BYTES = 80 * 1024 * 1024
MAX_BODY_BYTES = 120 * 1024 * 1024
RUN_TIMEOUT = 180

# 白名单：只有契约里的四类文件会被写进临时目录，别的直接忽略并回报。
RE_ROOT_FILE = re.compile(r"^(trades\.csv|equity\.csv|spec\.yaml)$", re.IGNORECASE)
RE_PRICE_FILE = re.compile(r"^prices/[A-Za-z0-9][A-Za-z0-9._-]*\.csv$")
RE_UNSAFE = re.compile(r"(^/)|(^[A-Za-z]:)|(\\\\)|(^\.\./)|(/\.\./)|(/\.\.$)")


# --------------------------------------------------------------------------------------
# 找 falsify.py 和能跑它的解释器
# --------------------------------------------------------------------------------------
def find_cli() -> Path | None:
    cands = [
        os.environ.get("FALSIFY_CLI"),
        Path.home() / "projects" / "falsify" / "falsify.py",
        ROOT.parent / "falsify" / "falsify.py",
        Path.home() / "Desktop" / "Hermes" / "falsify-handoff" / "code" / "falsify.py",
        ROOT / "falsify.py",
    ]
    for c in cands:
        if c and Path(c).is_file():
            return Path(c).expanduser().resolve()
    return None


def find_python(cli: Path) -> Path:
    cands = [
        os.environ.get("FALSIFY_PYTHON"),
        cli.parent / ".venv" / "bin" / "python",
        cli.parent / "run.sh",  # 存在只用于提示，不用
        Path(sys.executable),
    ]
    for c in cands:
        if c and str(c).endswith("run.sh"):
            continue
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return Path(c).expanduser()
    return Path(sys.executable)


def probe_runtime(cli: Path, python: Path) -> dict:
    """确认这套 CLI + 解释器真能跑：checks 子命令 + pandas/numpy 版本。"""
    info = {"ok": False, "cli": str(cli), "python": str(python),
            "version": None, "python_version": None, "pandas": None, "numpy": None,
            "checks": 0, "error": None}
    try:
        r = subprocess.run([str(python), str(cli), "checks"], capture_output=True,
                           text=True, timeout=30, cwd=str(cli.parent))
        if r.returncode != 0:
            info["error"] = (r.stderr or r.stdout).strip()[:400]
            return info
        info["checks"] = len(re.findall(r"\[[A-Z]{2}-\d\d[ab]?\]", r.stdout))
        ver = re.search(r"falsify v([\w.\-]+)", r.stdout)
        info["version"] = ver.group(1) if ver else None
    except Exception as e:  # noqa: BLE001
        info["error"] = f"{type(e).__name__}: {e}"
        return info
    try:
        r = subprocess.run(
            [str(python), "-c",
             "import sys,pandas,numpy;print(sys.version.split()[0]);"
             "print(pandas.__version__);print(numpy.__version__)"],
            capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            py, pd_, np_ = (r.stdout.strip().splitlines() + ["", "", ""])[:3]
            info.update(python_version=py, pandas=pd_, numpy=np_)
    except Exception:  # noqa: BLE001
        pass
    info["ok"] = info["checks"] == 21
    return info


CLI = find_cli()
PYTHON = find_python(CLI) if CLI else Path(sys.executable)
RUNTIME = probe_runtime(CLI, PYTHON) if CLI else {
    "ok": False, "error": "找不到 falsify.py：设置 FALSIFY_CLI 指向它，或把它放在 ~/projects/falsify/",
    "cli": None, "python": str(PYTHON), "checks": 0,
}


# --------------------------------------------------------------------------------------
# 上传 → 临时目录
# --------------------------------------------------------------------------------------
def safe_name(name: str) -> str:
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", (name or "").strip())[:60]
    return s.strip("._-") or "upload"


def strip_common_root(paths: list[str]) -> list[str]:
    """把 `spy_bh/trades.csv` 这类共同前缀去掉；单文件不动。"""
    if len(paths) < 2:
        return paths
    parts = [p.split("/") for p in paths]
    if len({p[0] for p in parts}) != 1 or any(len(p) < 2 for p in parts):
        return paths
    return ["/".join(p[1:]) for p in parts]


def normalize_entry(name: str) -> str | None:
    """规范化 zip / 浏览器给的路径；不安全返回 None。"""
    n = name.replace("\\", "/").strip()
    if not n or n.endswith("/"):
        return None
    if RE_UNSAFE.search(n):
        return None
    if any(seg in ("..", ".", "") for seg in n.split("/")):
        return None
    return n


def collect_from_zip(data: bytes) -> tuple[list[tuple[str, bytes]], list[str]]:
    files, ignored = [], []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_FILES * 2:
            raise ValueError(f"压缩包内文件过多（{len(infos)}）")
        budget = MAX_TOTAL_BYTES
        for zi in infos:
            name = normalize_entry(zi.filename)
            if name is None:
                ignored.append(zi.filename)
                continue
            if name.startswith("__MACOSX/") or name.endswith(".DS_Store"):
                continue
            if zi.file_size > MAX_FILE_BYTES:
                raise ValueError(f"单文件超过 {MAX_FILE_BYTES // 1048576}MB：{name}")
            budget -= zi.file_size
            if budget < 0:
                raise ValueError("解压后总大小超过上限")
            with zf.open(zi) as fh:
                files.append((name, fh.read(MAX_FILE_BYTES + 1)))
    return files, ignored


def collect_from_json(payload: dict) -> tuple[list[tuple[str, bytes]], list[str]]:
    files, ignored = [], []
    total = 0
    for item in payload.get("files") or []:
        name = normalize_entry(str(item.get("path", "")))
        b64 = item.get("b64") or ""
        if name is None or not b64:
            ignored.append(str(item.get("path", "")))
            continue
        blob = base64.b64decode(b64, validate=False)
        if len(blob) > MAX_FILE_BYTES:
            raise ValueError(f"单文件超过 {MAX_FILE_BYTES // 1048576}MB：{name}")
        total += len(blob)
        if total > MAX_TOTAL_BYTES:
            raise ValueError("总大小超过上限")
        files.append((name, blob))
        if len(files) > MAX_FILES:
            raise ValueError("文件数量超过上限")
    return files, ignored


def write_tree(files: list[tuple[str, bytes]], dest: Path) -> tuple[list[str], list[str]]:
    """按白名单落盘，返回 (写入的相对路径, 被忽略的相对路径)。"""
    written, ignored = [], []
    for name, blob in files:
        if RE_ROOT_FILE.match(name) or RE_PRICE_FILE.match(name):
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(blob)
            written.append(name)
        else:
            ignored.append(name)
    return written, ignored


def run_audit(root: Path) -> dict:
    started = time.time()
    proc = subprocess.run(
        [str(PYTHON), str(CLI), "run", str(root), "--json"],
        capture_output=True, text=True, timeout=RUN_TIMEOUT, cwd=str(CLI.parent),
    )
    elapsed = int((time.time() - started) * 1000)
    out, err = proc.stdout.strip(), proc.stderr.strip()

    card = None
    if out:
        try:
            card = json.loads(out)
        except json.JSONDecodeError:
            card = None

    return {"exit_code": proc.returncode, "card": card, "stdout": out, "stderr": err,
            "elapsed_ms": elapsed}


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------
class Handler(SimpleHTTPRequestHandler):
    server_version = "falsify-web"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    # ---- 静态 ----
    def end_headers(self):
        if self.path.endswith((".html", ".js", ".css")) or self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def list_directory(self, path):
        self.send_error(404)
        return None

    def log_message(self, fmt, *args):  # 简洁日志
        sys.stdout.write("  %s  %s\n" % (self.log_date_time_string(), fmt % args))

    # ---- API ----
    def do_GET(self):
        if self.path.startswith("/api/health"):
            return self._json({
                "ok": bool(RUNTIME.get("ok")),
                "runtime": RUNTIME,
                "limits": {"files": MAX_FILES, "file_mb": MAX_FILE_BYTES // 1048576,
                           "total_mb": MAX_TOTAL_BYTES // 1048576},
            })
        if self.path.startswith("/api/"):
            return self._json({"ok": False, "error": "unknown endpoint"}, 404)
        return super().do_GET()

    def do_POST(self):
        if urlparse(self.path).path != "/api/audit":
            return self._json({"ok": False, "error": "unknown endpoint"}, 404)
        if not RUNTIME.get("ok"):
            return self._json({"ok": False, "exit_code": 3,
                               "error": "服务端跑不了 falsify.py：" + str(RUNTIME.get("error"))}, 503)

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json({"ok": False, "error": "bad Content-Length"}, 400)
        if length <= 0 or length > MAX_BODY_BYTES:
            return self._json({"ok": False, "error": "请求体为空或超过上限"}, 413)

        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return self._json({"ok": False, "error": "请求体不是合法 JSON"}, 400)

        name = safe_name(payload.get("name") or "upload")
        run_root = Path(tempfile.mkdtemp(prefix="falsify-run-"))
        root = run_root / name
        try:
            if payload.get("zip"):
                try:
                    raw = base64.b64decode(payload["zip"], validate=False)
                except Exception:  # noqa: BLE001
                    return self._json({"ok": False, "error": "zip base64 解码失败"}, 400)
                if len(raw) > MAX_TOTAL_BYTES:
                    return self._json({"ok": False, "error": "压缩包超过上限"}, 413)
                try:
                    files, ignored = collect_from_zip(raw)
                except (ValueError, zipfile.BadZipFile) as e:
                    return self._json({"ok": False, "error": f"压缩包无法解析：{e}"}, 400)
            else:
                try:
                    files, ignored = collect_from_json(payload)
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 413)

            if not files:
                return self._json({"ok": False, "error": "没有收到任何文件"}, 400)

            paths = strip_common_root([p for p, _ in files])
            files = [(p, b) for p, (_, b) in zip(paths, files)]

            root.mkdir(parents=True, exist_ok=True)
            written, ignored2 = write_tree(files, root)

            if not written:
                return self._json({
                    "ok": False, "exit_code": 2,
                    "error": "上传的文件里没有 falsify 能读的东西（只接受 trades.csv / equity.csv / prices/<TICKER>.csv / spec.yaml）",
                    "ignored": (ignored + ignored2)[:50],
                }, 200)

            result = run_audit(root)

            # 错误文本里不要把本机临时路径怼给页面：折成上传里的相对路径
            def localize(t: str) -> str:
                if not t:
                    return t
                for prefix in (str(run_root) + "/", str(root) + "/"):
                    t = t.replace(prefix, "")
                return t

            result["stderr"] = localize(result["stderr"])
            result["stdout"] = localize(result["stdout"])

            resp = {
                "ok": bool(result["card"]),
                "exit_code": result["exit_code"],
                "card": result["card"],
                "elapsed_ms": result["elapsed_ms"],
                "runtime": RUNTIME,
                "upload": {"name": name, "files": len(written), "bytes": sum(
                    (root / p).stat().st_size for p in written)},
                "ignored": (ignored + ignored2)[:50],
            }
            if not result["card"]:
                resp["error"] = (result["stderr"] or result["stdout"] or "falsify 没有返回报告卡")
                resp["raw"] = (result["stderr"] or result["stdout"] or "")[:4000]
            return self._json(resp, 200)
        except subprocess.TimeoutExpired:
            return self._json({"ok": False, "exit_code": 3,
                               "error": f"审计超时（>{RUN_TIMEOUT}s）"}, 200)
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "exit_code": 3,
                               "error": f"{type(e).__name__}: {e}"}, 200)
        finally:
            shutil.rmtree(run_root, ignore_errors=True)

    def _json(self, obj: dict, code: int = 200):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> int:
    if not RUNTIME.get("ok"):
        print("⚠ 服务能起，但跑不了审计：", RUNTIME.get("error"))
        print("  设 FALSIFY_CLI=<repo>/falsify.py，或确认解释器能 import pandas。")
    else:
        print(f"  falsify {RUNTIME['version']} · python {RUNTIME['python_version']} · "
              f"pandas {RUNTIME['pandas']} · {RUNTIME['checks']} 条检查")
        print(f"  CLI: {RUNTIME['cli']}")
    print(f"\n  → http://{HOST}:{PORT}\n")
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  bye")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
