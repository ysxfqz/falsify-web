#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""falsify —— 回测可信度检查器（单文件 CLI，只依赖 pandas/numpy）。

定位：把 alpha-audit 项目结项后留下的一套"回测可信度检查"方法论做成独立工具。
它不跑策略、不预测收益、不打 0–100 分。它只回答一个问题：**这个回测可不可信**。

判定三态（不是评分，是裁决）：
    成立       无 veto、无 hard skip —— 证据链完整，可复核
    存疑       无 veto，但任一 hard skip —— 必需证据缺失，判定封顶
    不成立     任一 veto —— 证据与声明矛盾，证据链断裂

否决码（两位前缀，避免与 alpha-audit 引擎的 A1–A5 撞名）：
    DT 数据层   硬否决   DT-01 复权口径 · DT-02 拆股/单日≥100× · DT-03 市值口径
                        DT-04 杠杆缺失 · DT-05 跨源拼接 · DT-06 僵死序列
    AC 会计层   硬否决   AC-01 现金≥0 · AC-02 两段式净值恒等(需 open) · AC-03 独立复算 · AC-04 未测分支锁死
    TP 时点层   硬否决   TP-01 同 bar 执行 · TP-02 再平衡伪装 · TP-03 财报对齐 · TP-04 非 PIT 池(否决声明)
    EC 经济层   硬否决   EC-01 两表差 >3σ
    ST 统计层   仅警告   ST-01 夏普+t · ST-02 检出年限 · ST-03 参数组合 · ST-04 IC sweep(需 factor) · ST-05 短样本

SKIP 语义（缺输入不许 abort，改成封顶）：
    · 缺 capital → 从 equity[0] 推断（读数据，不是默认值），在报告 inputs 里标注
    · 缺 leverage → DT-04 SKIP；缺 open → AC-02 SKIP；缺 factor → ST-04 SKIP
    · 缺 trials → ST-03 警告"多重比较未校正"，不默认成 1
    · 任何**硬**检查 SKIP → 最终判定封顶为「存疑」，永远不能是「成立」
    · 报告卡显式列出哪些检查被 SKIP、因此判定被封顶，不许静默

20 个检查函数（第 1 部分）与 4 个严格闸门（第 0 部分）vendor 自 alpha-audit，
docstring 里每条都注明"本项目实例"——被哪个具体 bug 逼出来的。这是本工具的护城河：
用自己失败史校准过的检查器。falsify 不 import 任何 alpha-audit 模块，全部内联。

输入契约（`falsify run <dir>`，dir 内必须有）：
    trades.csv   date,ticker,side,shares,price,cost
    equity.csv   date,equity
    prices/*.csv 每只标的一文件，date,close[,adj_close,volume,open]
    spec.yaml    策略声明（信号/成交/价格/池子/成本/杠杆/初始资金/结论）
"""
from __future__ import annotations

import argparse
import ast
import inspect
import json
import re
import sys
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

VERSION = "0.1.0"
EPS = 1e-9
RAISE_X = 100.0        # 单日 |mult−1| ≥ 100× → 直接 veto（dataio 三层闸门第 1 层）
REBUILD_TOL = 0.01     # 独立复算相对偏差 >1% → veto（check_largecap_independent 口径）
CAP_TOL = 0.01         # 市值两口径差 >1% → veto
DIV_STEP_TOL = 5e-3    # 复权台阶归因为除息的反解股利相对误差上限（实测 134 处真实除息最大 5.1e-5）
SIGMA = 3.0            # 两表差 >3σ → 经济层 veto
_MISSING = object()    # 区分"键缺失"与"值为 null"


# =====================================================================
# 第 0 部分：严格模式闸门（vendor 自 alpha-audit code/strict.py）
# =====================================================================
def require_file(p, what: str = "文件"):
    p = Path(p)
    if not p.exists():
        raise FileNotFoundError(f"缺少{what}：{p}。请先跑上游步骤，不要用默认值顶替。")
    if p.stat().st_size == 0:
        raise ValueError(f"{what}为空：{p}。请检查上游抓取是否成功。")
    return p


def require_column(df, col: str, what: str = "列"):
    if col not in df.columns:
        raise KeyError(f"缺 {col} 列 → 无法审计，非存疑（实际列：{list(df.columns)[:12]}）")
    return df[col]


def require_notna(series, what: str):
    if series.isna().any():
        n = int(series.isna().sum())
        raise ValueError(f"{what} 有 {n} 个缺失值（首个：{series[series.isna()].index[0]}）。"
                         f"不得填 0 或中位数顶替。")
    return series


def no_default(value, what: str):
    if value is None:
        raise ValueError(f"{what} 未提供；拒绝使用默认值。")
    return value


# =====================================================================
# 第 1 部分：20 个检查函数（vendor 自 backtest-integrity skill）
# =====================================================================
def require_adj_basis(columns, has_adj_close: bool, assumed: str | None = None):
    """价格必须显式声明复权口径；缺 adj_close 直接 raise。

    本项目实例：微盘池 399 只只有 open/high/low/close，代码写的是
        p["adj_close"] if "adj_close" in p.columns else p["close"]
    静默走 else 分支，于是 SHAZ 的 1.5→52.5 被当成 +3400% 的单日收益。
    """
    if not has_adj_close and assumed is None:
        raise ValueError(
            "价格缺少 adj_close，且未声明假定口径。请显式传 assumed='price_only' "
            "并在报告中标注'未复权'。")
    return {"basis": "adj_close" if has_adj_close else (assumed or "price_only"),
            "columns": list(columns)[:5]}


def detect_splits_dollar_volume(close: pd.DataFrame, volume: pd.DataFrame,
                                jump_mult: float = 3.0, window: int = 20,
                                ratio_cut: float = 1.0):
    """拆股识别：用**美元成交额**对比 20 日中位数，不用股数。

    本项目实例：用股数比时把 ASST（美元额 1637×）、DJT（26754×）的真行情误判成拆股；
    换成美元额后，216/218 条跳变判为真实行情，只有 WGS（0.057×）判为拆股。
    """
    dv = (close * volume).ffill()
    rows = []
    for t in close.columns:
        r = close[t].ffill().pct_change()
        for d in r.index[r.abs() >= jump_mult - 1]:
            i = close.index.get_loc(d)
            if i < window:
                continue
            base = float(dv[t].iloc[i - window:i].median())
            cur = float(dv[t].iloc[i])
            vr = cur / base if base > 0 else np.nan
            rows.append({"ticker": t, "date": d, "multiple": float(1 + r.loc[d]),
                         "dv_ratio": vr,
                         "verdict": ("split" if np.isfinite(vr) and vr < ratio_cut
                                     else "real_move" if np.isfinite(vr) else "unknown")})
    return pd.DataFrame(rows)


def check_cap_consistency(shares: pd.Series, px_adj: pd.Series, px_asof: pd.Series,
                          tol: float = 0.01):
    """市值不得混用"拆股调整后价格 × 申报时点股数"。

    本项目实例：AMZN 2026 市值算成 139 亿（470M 股 × 调整价 29.35），实际 2798 亿；
    GE 反向拆股后虚高到 1.41T。必须乘回累计拆股比：cap = shares × close_adj × Π(splits after T)
    """
    cap_raw = float((shares * px_adj).sum())
    cap_fix = float((shares * px_asof).sum())
    rel = abs(cap_raw / cap_fix - 1) if cap_fix else np.nan
    if np.isfinite(rel) and rel > tol:
        raise AssertionError(
            f"市值口径不一致：调整价×申报股数={cap_raw:,.0f}，还原拆股后={cap_fix:,.0f}"
            f"（差 {rel:.1%}）。请用拆股比还原到申报时点价。")
    return {"cap": cap_fix, "gap": float(rel) if np.isfinite(rel) else 0.0}


def drop_dead_series(volume: pd.DataFrame, window: int = 20, min_days: int = 5):
    """长期零成交的僵死序列单独列名单剔除。

    本项目实例：SHAZ 前 20 日成交量为 0，价格隔日从 1.5 跳到 52.5，
    被当成策略收益，B 窗口 7 条跳变全是它。
    """
    dead = []
    for t in volume.columns:
        zero = (volume[t].rolling(window).apply(lambda x: (x == 0).sum(), raw=True).fillna(0) >= min_days)
        if float(zero.mean()) > 0.05:
            dead.append(t)
    return sorted(dead)


def report_clip(ret: pd.Series, clip: float | None):
    """clip 阈值必须写进报告，且同时给夹断前后两个数。

    本项目实例：RET_CLIP=0.5 让微盘池月频在 6.72%（夹断）与 10.80%（不夹断）之间摆动；
    WGS 的 3,138,814% 假跳变在夹断档几乎看不见，在不夹断档却把年化顶到 38.73%。
    """
    clipped = ret.clip(-clip, clip) if clip else ret
    return {"clip": clip, "n_clipped": int((ret != clipped).sum()),
            "max_abs_before": float(ret.abs().max()),
            "max_abs_after": float(clipped.abs().max()),
            "note": "报告必须同时列出夹断与不夹断两套结果"}


def assert_no_same_bar(signal_date, trade_date, signal_field: str, trade_field: str):
    """同一根 bar 上既算信号又成交 → 判失败。

    本项目实例：早期实验 B 的 +39.0% 全部来自"T 日收盘算信号、T 日收盘成交"。
    """
    if pd.Timestamp(signal_date) >= pd.Timestamp(trade_date) and signal_field == trade_field:
        raise AssertionError(
            f"同 bar 执行：信号 {signal_date}（{signal_field}）与成交 {trade_date}（{trade_field}）")
    return True


def assert_filed_alignment(facts: pd.DataFrame, decision_date, use_col: str = "filed"):
    """财报按 filed 对齐；用 period end 等于提前 4~8 周知道结果。"""
    if use_col != "filed":
        raise AssertionError(f"用了 {use_col} 对齐财报，必须用 filed（公开日）")
    return bool((facts[use_col] <= decision_date).all())


def warn_non_pit_pool(is_pit: bool, conclusion: str) -> str:
    """池子非 PIT 时，结论强制带标注。

    本项目实例：微盘池用 2026 年名单回溯 2021，退市/被并购的票全不在池内。
    """
    if is_pit:
        return conclusion
    return "【幸存者偏差未消除、方向未知】" + conclusion


def assert_accounting(equity: pd.Series, cash: pd.Series, shares: pd.DataFrame,
                      px: pd.DataFrame, eps: float = 1e-9):
    """cash ≥ 0 且 equity == cash + Σ(shares×px)。

    本项目实例：权重法 NAV_t = NAV_{t-1}(1+Σw_i r_i) 结构上没有 cash 变量，
    负现金、定份额用错价格这类错误三次都没被发现。
    """
    if (cash < -eps).any():
        d = cash[cash < -eps].index[0]
        raise AssertionError(f"负现金 @ {d}: {cash.loc[d]:.6f}")
    val = (shares * px.reindex_like(shares).ffill()).sum(axis=1, skipna=False)
    gap = (equity - (cash + val)).abs()
    bad = gap[gap > eps * np.maximum(1.0, equity.abs())]
    if len(bad):
        raise AssertionError(f"equity ≠ cash + Σshares×px @ {bad.index[0]}（差 {bad.iloc[0]:.3e}）")
    return True


def assert_delta_identity(eq: pd.Series, shares_prev: pd.DataFrame, shares_now: pd.DataFrame,
                          open_px: pd.DataFrame, close_px: pd.DataFrame,
                          cost: pd.Series, div: pd.Series, eps: float = 1e-9):
    """成交日净值变化必须两段式：老仓(昨收→今开) + 新仓(今开→今收) − 成本 + 分红。"""
    leg1 = (shares_prev * (open_px - close_px.shift(1))).sum(axis=1, skipna=False)
    leg2 = (shares_now * (close_px - open_px)).sum(axis=1, skipna=False)
    exp = leg1 + leg2 + div - cost
    gap = (eq.diff() - exp).abs()
    # 首行 eq.diff() 天然 NaN，排除后再查：其余非有限项都是缺价，调用方必须已做完整性前置
    if not np.isfinite(gap.iloc[1:]).all():
        raise ValueError("恒等式含非有限项，调用方未做完整性前置")
    bad = gap[gap > eps * np.maximum(1.0, eq.abs())]
    if len(bad):
        raise AssertionError(f"净值变化 ≠ 两段式 @ {bad.index[0]}（差 {bad.iloc[0]:.3e}）")
    return True


def independent_rebuild(trades: pd.DataFrame, px: pd.DataFrame, cash0: float):
    """独立复算：只读 trade_log + 价格，不 import 引擎。

    本项目实例：独立实现定份额用了原始价而非合成价，夹断档差 −38.01pp。
    """
    cash, sh = cash0, {}
    out = {}
    for d in sorted(trades.date.unique()):
        day = trades[trades.date == d]
        for _, r in day[day.side == "SELL"].iterrows():
            sh[r.ticker] = sh.get(r.ticker, 0.0) - r.shares
            cash += r.shares * r.price - r.cost
        for _, r in day[day.side == "BUY"].iterrows():
            sh[r.ticker] = sh.get(r.ticker, 0.0) + r.shares
            cash -= r.shares * r.price + r.cost
        out[d] = cash + sum(v * float(px.at[d, k]) for k, v in sh.items() if k in px.columns)
    return {"rebuilt": pd.Series(out), "cash_end": cash}


def lock_untested_branch(price_basis: str, div_is_zero: bool):
    """未测分支要么删、要么加断言锁死。

    本项目实例：用 adj_close（已含分红再投入）时再计现金分红就是双重计算。
    """
    if price_basis == "adj" and not div_is_zero:
        raise RuntimeError("adj 口径不得再计现金分红（会双重计算）；若用原始价请传 raw")
    return True


def sharpe_with_t(ret: pd.Series, rf: float = 0.04, periods: int = 252):
    """夏普必须配 t = Sharpe × √years。

    本项目实例：S4 合成夏普 0.64，t=2.1，但月度超额 t 只有 0.82 —— 两者不可互换。
    """
    r = ret.dropna()
    years = len(r) / periods
    vol = float(r.std() * np.sqrt(periods))
    sharpe = float((r.mean() * periods - rf) / vol) if vol else np.nan
    return {"sharpe": sharpe, "t": sharpe * np.sqrt(years), "years": years}


def years_to_detect(t: float, years: float) -> float:
    """N = (2/t)² × years：要检出这个差异需要多少年。"""
    return float((2 / t) ** 2 * years) if t else np.inf


def log_trials(n_trials: int, base_threshold: float = 2.0, per_trial_bump: float = 0.2):
    """记录参数组合数；>5 时抬高显著性阈值并注明。"""
    return {"trials": n_trials, "threshold": base_threshold + max(0, n_trials - 5) * per_trial_bump,
            "note": "报告里必须写明试过几组；未校正时按此抬阈值"}


def lag_ic_sweep(factor: pd.Series, returns: dict, min_n: int = 20):
    """IC 在 lag0/1/2/3/6/12 各算一次；lag0 显著为正 = 泄漏。

    本项目实例：MOM 的 lag0 = −0.0104（负）证明没偷看当月；
    峰值在 lag6 但与 lag1 差 +0.014 < 1 SE(0.021)，不能据此判错位。
    """
    out = {}
    for k, r in returns.items():
        j = pd.concat([factor.rename("f"), r.rename("r")], axis=1).dropna()
        out[k] = float(j.f.rank().corr(j.r.rank())) if len(j) >= min_n else np.nan
    return {"ic": out, "flag": "leak_suspect" if out.get(0, -1) > 0.05 else "ok"}


def flag_short_sample(years: float, claim: str, threshold: float = 3.0) -> str:
    """样本 <3 年时，任何"跑赢基准"默认标注不可区分。"""
    return f"【样本仅 {years:.1f} 年，不可与基准区分】{claim}" if years < threshold else claim


def decision_gate(**criteria) -> dict:
    """预注册判定：跑之前写死规则，跑完不许改。

    本项目实例：P1 +2.38 过、P2 0.82 不过 → 只能报"不可判定"，不许加变体。
    """
    passed = all(bool(v) for v in criteria.values())
    p1 = criteria.get("p1", None)
    if passed:
        verdict = "通过"
    elif p1 is not None and p1 >= 0.02:
        verdict = "不可判定"
    elif p1 is not None and p1 < 0:
        verdict = "失败，结案"
    else:
        verdict = "未通过验收"
    return {"criteria": criteria, "verdict": verdict,
            "note": "判定规则必须在跑之前锁定；失败后不许改参数重试"}


def cost_sensitivity(run_fn, costs_bp=(0, 5, 10, 20)) -> dict:
    """成本敏感性必跑 0/5/10/20bp，并报超额消失的临界成本。

    本项目实例：微盘 0.15% +3.8%、0.30% −6.0%、0.50% −20.1%，临界成本 0.19%。
    """
    res = {c: run_fn(c) for c in costs_bp}
    xs = sorted(res)
    crit = None
    for a, b in zip(xs, xs[1:]):
        if res[a] > 0 >= res[b]:
            crit = a + (b - a) * res[a] / (res[a] - res[b])
            break
    return {"by_cost": res, "breakeven_bp": crit,
            "note": "报告必须给出超额消失的临界成本"}


def sigma_audit(actual: float, expected: float, sigma: float, label: str = "") -> dict:
    """偏离预期 3σ 强制进审计：默认假设是 bug，不是发现。

    本项目实例：合成曾报 9.99% vs 分段 17.73%，根因是引擎从 2008 年空仓起算。
    """
    z = (actual - expected) / sigma if sigma else np.inf
    return {"label": label, "z": z, "audit_required": abs(z) > 3,
            "rule": "触发时先查实现（对齐/口径/分母），不要当成新发现"}


# =====================================================================
# 第 2 部分：输入契约
# =====================================================================
def _split_top(s: str, sep: str) -> list[str]:
    """按 sep 切分，只认深度 0（忽略 {}、[] 及引号内的 sep）。"""
    out: list[str] = []
    depth = 0
    quote: str | None = None
    cur: list[str] = []
    for ch in s:
        if quote is not None:
            cur.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in "[{":
            depth += 1
            cur.append(ch)
        elif ch in "]}":
            depth -= 1
            cur.append(ch)
        elif ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _partition_top(s: str, sep: str) -> tuple[str, str]:
    """在深度 0 处按 sep 第一次切分，返回 (left, right)。"""
    depth = 0
    quote: str | None = None
    for i, ch in enumerate(s):
        if quote is not None:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == sep and depth == 0:
            return s[:i], s[i + 1:]
    return s, ""


def _flow_map(v: str) -> dict:
    """解析内联字典 {k: v, ...}。"""
    d: dict = {}
    for part in _split_top(v[1:-1], ","):
        if not part.strip():
            continue
        k, val = _partition_top(part, ":")
        k = k.strip()
        if len(k) >= 2 and k[0] == k[-1] and k[0] in "'\"":
            k = k[1:-1]
        if val.strip() == "":
            raise ValueError(f"内联字典缺值：{part!r}")
        d[k] = _scalar(val)
    return d


def _scalar(v: str):
    v = v.strip()
    if v.startswith("{") or v.startswith("["):
        closer = "}" if v[0] == "{" else "]"
        if not v.endswith(closer):
            raise ValueError(f"spec 值疑似内联结构但括号不配对：{v!r}")
    if v in ("true", "True"):
        return True
    if v in ("false", "False"):
        return False
    if v in ("null", "None", "~", ""):
        return None
    if v in (".nan", ".NaN", ".NAN", "nan", "NaN", "NAN"):
        return float("nan")
    if v in (".inf", ".Inf", ".INF", "inf", "Inf", "INF"):
        return float("inf")
    if v in ("-.inf", "-.Inf", "-.INF", "-inf"):
        return float("-inf")
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    if v.startswith("[") and v.endswith("]"):
        return [_scalar(x) for x in _split_top(v[1:-1], ",") if x.strip()]
    if v.startswith("{") and v.endswith("}"):
        return _flow_map(v)
    if ":" in v:
        raise ValueError(f"spec 值疑似内联字典但缺括号：{v!r}")
    for conv in (int, float):
        try:
            return conv(v.replace("_", ""))
        except ValueError:
            pass
    return v


def parse_spec(text: str) -> dict:
    """极简 YAML 子集解析器（仅 stdlib，因为 falsify 只依赖 pandas/numpy）。

    支持：注释、标量（bool/int/float/str/null/nan）、嵌套 map（缩进）、内联字典 {k:v}、内联列表 [a,b]。
    不支持：多行字符串、锚点、块序列。spec.yaml 是 2 层以内的简单结构，够用。
    """
    root = {}
    stack = [(-1, root)]
    for ln, raw in enumerate(text.splitlines(), 1):
        s = raw.split("#", 1)[0]
        if not s.strip():
            continue
        indent = len(s) - len(s.lstrip(" "))
        body = s.strip()
        if body.startswith("- "):
            raise ValueError(f"spec.yaml 第 {ln} 行：不支持块序列，请用内联列表 [a, b]。")
        if ":" not in body:
            raise ValueError(f"spec.yaml 第 {ln} 行：无法解析 {body!r}")
        key, _, val = body.partition(":")
        key = key.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if val.strip() == "":
            child = {}
            if key in parent:
                raise ValueError(f"spec.yaml 第 {ln} 行：重复键 {key!r}")
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = _scalar(val)
    return root


def _offset(v) -> int:
    """把日期约定 T / T+1 / T-2 解析成相对锚点的整数偏移。"""
    s = str(v).strip().upper().replace(" ", "")
    if s == "T":
        return 0
    m = re.match(r"^T([+-])(\d+)$", s)
    if m:
        return (1 if m.group(1) == "+" else -1) * int(m.group(2))
    raise ValueError(f"无法解析日期约定 {v!r}（应为 T / T+1 / T-2 …）")


class Contract:
    def __init__(self, d: Path):
        self.dir = Path(d)
        self.spec = parse_spec(require_file(self.dir / "spec.yaml", "spec.yaml").read_text())
        self.trades = self._load_trades()
        self.equity = self._load_equity()
        (self.close, self.adj_close, self.volume, self.open,
         self.adj_open, self.px, self.dividend) = self._load_prices()

    def _load_trades(self):
        f = require_file(self.dir / "trades.csv", "trades.csv")
        t = pd.read_csv(f, parse_dates=["date"])
        for col in ("date", "ticker", "side", "shares", "price", "cost"):
            require_column(t, col, "trades.csv 列")
        t["side"] = t["side"].astype(str).str.upper()
        t["shares"] = t["shares"].astype(float)
        t["price"] = t["price"].astype(float)
        t["cost"] = t["cost"].astype(float)
        return t.sort_values("date").reset_index(drop=True)

    def _load_equity(self):
        f = require_file(self.dir / "equity.csv", "equity.csv")
        e = pd.read_csv(f, parse_dates=["date"])
        require_column(e, "equity", "equity.csv 列")
        return e.set_index("date")["equity"].astype(float).sort_index()

    def _load_prices(self):
        d = self.dir / "prices"
        if not d.is_dir():
            raise FileNotFoundError(f"缺少 prices/ 目录：{d}")
        files = sorted(d.glob("*.csv"))
        if not files:
            raise FileNotFoundError(f"prices/ 目录为空：{d}")
        close, adj, vol, opn, adj_opn, div = {}, {}, {}, {}, {}, {}
        for f in files:
            p = pd.read_csv(f, index_col=0, parse_dates=True)
            require_column(p, "close", f"{f.name} 列")
            close[f.stem] = p["close"].astype(float)
            if "adj_close" in p.columns:
                adj[f.stem] = p["adj_close"].astype(float)
            if "volume" in p.columns:
                vol[f.stem] = p["volume"].astype(float)
            if "open" in p.columns:
                opn[f.stem] = p["open"].astype(float)
            if "adj_open" in p.columns:
                adj_opn[f.stem] = p["adj_open"].astype(float)
            if "dividend" in p.columns:
                # 可选：每股现金股利（除息日当天填金额，其余日 0/空）。只用于 DT-03/DT-05 归因核对，
                # 不参与估值、不改任何收益。NaN 视同「该日无股利」。
                div[f.stem] = p["dividend"].astype(float)
        C = pd.DataFrame(close).sort_index()
        A = pd.DataFrame(adj).sort_index() if adj else None
        V = pd.DataFrame(vol).sort_index() if vol else None
        O = pd.DataFrame(opn).sort_index() if opn else None
        AO = pd.DataFrame(adj_opn).sort_index() if adj_opn else None
        field = self.field("price", "field")
        if field is _MISSING:
            field = "adj_close" if A is not None else "close"
        if field == "adj_close":
            if A is None:
                raise ValueError("spec 指定 price.field=adj_close，但 prices/*.csv 无 adj_close 列")
            px = A
        elif field == "close":
            px = C
        else:
            raise ValueError(f"未知 price.field={field!r}（只支持 close / adj_close）")
        return C, A, V, O, AO, px, (div or None)

    def field(self, *path, default=_MISSING):
        cur = self.spec
        for k in path:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur


def _rebuild_daily(trades: pd.DataFrame, px: pd.DataFrame, capital: float):
    """逐交易日复算现金/持仓/权益（先卖后买），只信成交价 + 估值价，不 import 引擎。

    返回 (equity, cash, shares_df(date×ticker), cost_day)。
    """
    dates = px.index
    cash = float(capital)
    shares = {t: 0.0 for t in px.columns}
    eq, cs, sh_hist, cost_day = {}, {}, {}, {}
    by_date = {d: g for d, g in trades.groupby("date")} if len(trades) else {}
    for d in dates:
        day = by_date.get(d)
        cost = 0.0
        if day is not None:
            for _, r in day[day["side"] == "SELL"].iterrows():
                shares[r["ticker"]] = shares.get(r["ticker"], 0.0) - r["shares"]
                cash += r["shares"] * r["price"] - r["cost"]
                cost += r["cost"]
            for _, r in day[day["side"] == "BUY"].iterrows():
                shares[r["ticker"]] = shares.get(r["ticker"], 0.0) + r["shares"]
                cash -= r["shares"] * r["price"] + r["cost"]
                cost += r["cost"]
        val = sum(sh * float(px.at[d, t]) for t, sh in shares.items()
                  if t in px.columns and np.isfinite(px.at[d, t]))
        eq[d], cs[d] = cash + val, cash
        cost_day[d] = cost
        sh_hist[d] = dict(shares)
    unknown = set(trades.ticker) - set(px.columns)
    if unknown:
        raise ValueError(f"trades 含 prices 缺失的 ticker：{sorted(unknown)}")
    shares_df = pd.DataFrame.from_dict(sh_hist, orient="index").reindex(index=dates, columns=px.columns).fillna(0.0)
    return pd.Series(eq), pd.Series(cs), shares_df, pd.Series(cost_day)


# =====================================================================
# 第 3 部分：检查项（code → 函数 → Contract → 结果）
# 结果：{"code","layer","severity","status","message","detail"}
#   status: pass | veto | warn | skip
# =====================================================================
def _mk(code, layer, severity, status, message, detail=None):
    return {"code": code, "layer": layer, "severity": severity,
            "status": status, "message": message, "detail": detail}


def _pass(code, layer, severity, message="通过", detail=None):
    return _mk(code, layer, severity, "pass", message, detail)


def _skip(code, layer, severity, message, detail=None):
    return _mk(code, layer, severity, "skip", message, detail)


def _guard(code, layer, severity, fn, *args, catch=(AssertionError,),
           veto_msg=None, detail=None, pass_msg=None) -> dict:
    """库函数抛异常 → 判定结果；每个接线点用 catch 单独指定哪些异常算 veto。"""
    try:
        fn(*args)
    except catch as e:
        return _mk(code, layer, severity, "veto",
                   veto_msg if veto_msg is not None else str(e), detail)
    return _pass(code, layer, severity,
                 pass_msg if pass_msg is not None else f"{code} 通过")


def check_dt01(c: Contract):
    """DT-01 复权口径：价格必须显式声明；缺 adj_close 且未声明假定口径 → veto。"""
    basis = c.field("price", "basis")
    has_adj = c.adj_close is not None
    assumed = basis if basis in ("raw", "price_only", "assumed") else None
    return _guard("DT-01", "数据层", "hard", require_adj_basis,
                  list(c.close.columns), has_adj, assumed,
                  catch=(ValueError,),
                  veto_msg="spec 声明 basis=adj，但 prices/*.csv 缺 adj_close 列（疑似静默退回未复权 close）",
                  detail={"basis": basis, "has_adj_close": has_adj},
                  pass_msg=f"口径显式：basis={basis}，adj_close={has_adj}")


def check_dt02(c: Contract):
    """DT-02 拆股/单日 ≥100×：直接 veto（dataio 三层闸门第 1 层）。"""
    P = c.close.ffill()
    hits = []
    for t in P.columns:
        col = P[t]
        prev = col.shift(1)
        mult = col / prev
        bad = (mult - 1).abs() >= RAISE_X
        for d in mult.index[bad]:
            hits.append({"ticker": t, "date": str(pd.Timestamp(d).date()),
                         "multiple": round(float(mult.loc[d]), 2)})
    if hits:
        return _mk("DT-02", "数据层", "hard", "veto",
                   f"{len(hits)} 处单日 |变动| ≥ {RAISE_X:.0f}×（数据异常中止）",
                   {"hits": hits[:5], "n": len(hits)})
    extra = None
    if c.volume is not None:
        sdf = detect_splits_dollar_volume(c.close, c.volume)
        if len(sdf):
            extra = {"detected_jumps": len(sdf),
                     "splits": int((sdf.verdict == "split").sum()),
                     "real_moves": int((sdf.verdict == "real_move").sum())}
    return _pass("DT-02", "数据层", "hard",
                 ("无 ≥100× 跳变" + ("；量比判定见 detail" if extra else "")), extra)


def _dividend_explains_step(c: Contract, ticker: str, day, step: float) -> bool:
    """该日复权因子台阶能否由 prices/<ticker>.csv 的 `dividend` 列解释（恒等式核对，不是放宽阈值）。

    含分红复权的 adj_close 在除息日必然上台阶，且满足
        ratio_t / ratio_{t−1} = 1 / (1 − d / prev_close)
    反解得 d = prev_close × step / (1 + step)；与记录股利的相对误差 ≤ DIV_STEP_TOL 才算解释得通。
    返回 False 的情形一律按「未解释」处理（上层据此 veto）：无 dividend 列、该日无股利、
    反解对不上、台阶为负（除息只会抬高 ratio）。宁 veto，不放过拼接。
    """
    div = c.dividend
    if not div or ticker not in div:
        return False
    if not np.isfinite(step) or step <= 0:
        return False
    day = pd.Timestamp(day)
    amt = div[ticker].get(day, np.nan)
    if amt is None or not np.isfinite(amt) or amt <= 0:
        return False
    prev = c.close[ticker].ffill().shift(1).get(day, np.nan)
    if prev is None or not np.isfinite(prev) or prev <= 0:
        return False
    implied = float(prev) * float(step) / (1.0 + float(step))
    return abs(implied - float(amt)) <= DIV_STEP_TOL * float(amt)


def _ratio_steps(c: Contract, ticker: str):
    """逐日 ratio (=adj_close/close) 的单日跳变，剔除能被 `dividend` 列解释的除息台阶。

    返回 (explained_n, unexplained)：unexplained 是 signed 跳变 Series（已去 NaN），
    上层拿它套各自的阈值判 veto。阈值不变，变的是「台阶能否归因为除息」这一步。
    """
    cc = c.close[ticker].ffill()
    aa = c.adj_close[ticker].ffill()
    valid = (cc > 0) & (aa > 0) & np.isfinite(cc) & np.isfinite(aa)
    if valid.sum() < 2:
        return 0, pd.Series(dtype=float)
    step = (aa[valid] / cc[valid]).pct_change()
    expl = [d for d, s in step.items()
            if np.isfinite(s) and s != 0 and _dividend_explains_step(c, ticker, d, float(s))]
    return len(expl), step.drop(index=expl).dropna()


def check_dt03(c: Contract):
    """DT-03 复权口径：ratio = adj_close/close 的两类异常，判据与序列锚点无关。

    · 整列缩放 / 双重复权：std(ratio) < 1e-9 且 |ratio−1| > 1e-6 → veto（ratio 恒定却不等于 1，
      说明整列被同一个因子缩放，或 adj 与 raw 是两套数）
    · 拼接 / 口径混用：单日 |Δratio| > 2%，且该台阶无法由 prices 的 `dividend` 列解释 → veto
    为什么除息不算异常：含分红复权的 adj_close 在每个除息日都上台阶（1/(1−d/prev_close)），
    把真实分红当拼接是误报；核对用恒等式反解股利，对得上才算除息，对不上仍 veto。
    2% 阈值本身不变；SPY 20 年最大除息台阶 0.81%，拆分 ≥50%、拼接通常 >3%。
    不用「末端 adj/close 差」做判据——那对任何不结束在抓取日的窗口都必然误报。
    """
    if c.adj_close is None:
        return _skip("DT-03", "数据层", "hard", "无 adj_close，无复权口径可比")
    per = {}          # ticker -> {"first", "last", "max_jump"}，逐标的，不跨标的混用
    worst = None      # {"ticker", "date", "jump"}，全池最大单日跳变
    explained = 0     # 已由 dividend 列核对的除息台阶数
    for t in c.close.columns:
        if t not in c.adj_close.columns:
            continue
        cc = c.close[t].ffill()
        aa = c.adj_close[t].ffill()
        valid = (cc > 0) & (aa > 0) & np.isfinite(cc) & np.isfinite(aa)
        if valid.sum() < 2:
            continue
        ratio = aa[valid] / cc[valid]
        r0 = float(ratio.iloc[0])
        n_expl, unexp = _ratio_steps(c, t)
        explained += n_expl
        j = float(unexp.abs().max()) if len(unexp) else 0.0
        per[t] = {"first": r0, "last": float(ratio.iloc[-1]), "max_jump": j,
                  "explained_steps": n_expl}
        if worst is None or j > worst["jump"]:
            d = unexp.abs().idxmax() if len(unexp) else ratio.index[-1]
            worst = {"ticker": t, "date": str(pd.Timestamp(d).date()), "jump": j}
        if float(ratio.std()) < 1e-9 and abs(r0 - 1.0) > 1e-6:
            return _mk("DT-03", "数据层", "hard", "veto",
                       f"复权因子恒为 {r0:.4f}（≠1，整列缩放或双重复权）",
                       {"ticker": t, "ratio": r0, "std": float(ratio.std())})
        over = unexp[unexp.abs() > 0.02]
        if len(over):
            d = over.abs().idxmax()
            return _mk("DT-03", "数据层", "hard", "veto",
                       f"复权因子单日跳变 {abs(float(over.loc[d])):.1%} > 2%，"
                       f"且无法由 dividend 列解释（拼接或口径混用）",
                       {"ticker": t, "date": str(pd.Timestamp(d).date()),
                        "jump": abs(float(over.loc[d])), "explained_steps": n_expl})
    if not per:
        return _pass("DT-03", "数据层", "hard", "无可比复权因子")
    n = len(per)
    w = worst if worst is not None else {"ticker": "?", "date": "?", "jump": 0.0}
    detail = {"tickers": per, "worst_jump": w, "explained_steps": explained}
    if w["jump"] < 1e-9:
        msg = f"{n} 个标的，无不解释的单日跳变"
    else:
        msg = f"{n} 个标的，最大未解释单日跳变 {w['jump']:.4%}（{w['ticker']} @ {w['date']}）"
    if explained:
        msg += f"；{explained} 处除息台阶已按 dividend 列核对"
    return _pass("DT-03", "数据层", "hard", msg, detail)


def check_dt04(c: Contract):
    """DT-04 杠杆缺失：spec.leverage 必须显式声明且有限；缺字段→SKIP，字段为 NaN→veto。"""
    lev = c.field("leverage")
    if lev is _MISSING:
        return _skip("DT-04", "数据层", "hard", "spec 未声明 leverage，杠杆检查跳过（判定封顶）")
    if lev is None or (isinstance(lev, float) and not np.isfinite(lev)):
        return _mk("DT-04", "数据层", "hard", "veto",
                   "spec.leverage 为 null/NaN（杠杆字段全空，疑似 np.nansum 静默填 0）",
                   {"leverage": lev})
    return _pass("DT-04", "数据层", "hard", f"杠杆显式声明 {float(lev):g}")


def check_dt05(c: Contract):
    """DT-05 跨源拼接：复权因子 (adj_close/close) 的台阶必须解释得通。

    相邻日因子跳变 >1% 且**无法由 prices 的 `dividend` 列解释** → 疑似跨源拼接断点 → veto。
    含分红复权的 adj_close 在每个除息日都上台阶（1/(1−d/prev_close)），那不是拼接：
    用恒等式反解股利与记录金额比对，对得上才算除息；该日无股利记录、反解对不上、
    或台阶为负（除息只会抬高 ratio）→ 一律按未解释处理。
    没有 dividend 列时行为与旧版一致（全部按未解释处理）——缺证据不放过，也不静默放行。
    """
    if c.adj_close is None:
        return _skip("DT-05", "数据层", "hard", "无 adj_close，无复权因子可比")
    susp = []
    explained = 0
    for t in c.close.columns:
        if t not in c.adj_close.columns:
            continue
        n_expl, unexp = _ratio_steps(c, t)
        explained += n_expl
        over = unexp[unexp.abs() > CAP_TOL]
        for d, s in over.items():
            susp.append({"ticker": t, "date": str(pd.Timestamp(d).date()),
                         "factor_jump": round(float(abs(s)), 4)})
    if susp:
        return _mk("DT-05", "数据层", "hard", "veto",
                   f"{len(susp)} 处复权因子跳变 >{CAP_TOL:.0%}，且无除息记录可解释（疑似跨源拼接断点）",
                   {"hits": susp[:5], "n": len(susp), "explained_steps": explained})
    msg = "复权因子连续，无未解释的拼接断点"
    if explained:
        msg += f"（{explained} 处除息台阶已核对）"
    return _pass("DT-05", "数据层", "hard", msg, {"explained_steps": explained})


def check_dt06(c: Contract):
    """DT-06 僵死序列：前 20 日零成交的标的若未剔除会污染收益 → veto（数据层=硬否决）。"""
    if c.volume is None:
        return _skip("DT-06", "数据层", "hard", "无 volume 列，僵死序列检查跳过")
    dead = drop_dead_series(c.volume)
    if dead:
        return _mk("DT-06", "数据层", "hard", "veto",
                   f"发现僵死序列 {len(dead)} 只：{dead[:8]}（请确认已剔除）",
                   {"dead": dead})
    return _pass("DT-06", "数据层", "hard", "无僵死序列")


def check_ac01(c: Contract, rebuilt):
    """AC-01 现金≥0：复算过程中任何一日现金为负 → veto。"""
    _, cash, _, _ = rebuilt
    neg = cash[cash < -EPS]
    if len(neg):
        d = neg.index[0]
        return _mk("AC-01", "会计层", "hard", "veto",
                   f"负现金 @ {pd.Timestamp(d).date()}: {float(neg.iloc[0]):.6f}（权重法无 cash 变量会漏掉）",
                   {"date": str(pd.Timestamp(d).date()), "cash": float(neg.iloc[0])})
    return _pass("AC-01", "会计层", "hard", "全程现金非负")


def check_ac02(c: Contract, rebuilt):
    """AC-02 两段式净值恒等：成交日 Δequity = 老仓(昨收→今开)+新仓(今开→今收)−成本+分红。

    需 open 价（开盘成交口径）。契约缺 open → SKIP（封顶）。
    空间一致性前置：div=0 只在「全链同一价格空间」下成立——若 price.field=adj_close，
    成交必须用 adj_open（prices 提供 adj_open 列且 trade.field=adj_open），否则硬 skip。
    混空间时恒等式必然差 股数×(adj−close)，那不是错账，是两套价格混用。
    完整性前置：任一持仓非零的标的，其 open 价必须齐全，缺 → hard skip（封顶）。
    缺 open 只会让 AC-02 逃到「存疑」，逃不到「成立」；缺数据可以伪装成「无法验证」，不能伪装成「可信」。
    """
    trade_field = c.field("trade", "field", default="open")
    if trade_field == "open" and c.open is None:
        return _skip("AC-02", "会计层", "hard",
                     "契约无 open 价且成交口径为 open，两段式净值恒等无法验证（判定封顶）")
    price_field = c.field("price", "field")
    if price_field == "adj_close" and (c.adj_open is None or trade_field != "adj_open"):
        return _skip("AC-02", "会计层", "hard",
                     "成交价与估值价不在同一价格空间，两段式恒等无法验证（判定封顶）")
    eq = c.equity
    _, _, shares_df, cost_day = rebuilt
    idx = shares_df.index
    open_px = c.open if trade_field == "open" else c.close
    close_px = c.close
    # 完整性前置：只算任一日期持仓非零的标的；缺 open 列或缺值 → hard skip（不许漏进恒等）
    needed = shares_df.columns[(shares_df != 0).any()]
    for t in needed:
        if t not in open_px.columns:
            return _skip("AC-02", "会计层", "hard",
                         f"标的 {t} 缺 open 价（缺 open 列），两段式恒等无法验证（判定封顶）")
        held = shares_df.index[shares_df[t] != 0]
        op = open_px[t].reindex(held)
        bad = held[~np.isfinite(op)]
        if len(bad):
            return _skip("AC-02", "会计层", "hard",
                         f"标的 {t} 缺 open 价（{pd.Timestamp(bad[0]).date()}），两段式恒等无法验证（判定封顶）")
    shares_prev = shares_df.shift(1).fillna(0.0)
    shares_now = shares_df
    o = open_px.reindex(idx).ffill()
    cl = close_px.reindex(idx).ffill()
    cost = cost_day.reindex(idx)
    if cost.isna().any():
        return _skip("AC-02", "会计层", "hard", "成交成本含 NaN，两段式净值恒等无法验证（判定封顶）")
    div = pd.Series(0.0, index=idx)
    try:
        assert_delta_identity(eq.reindex(idx), shares_prev, shares_now, o, cl, cost, div)
        return _pass("AC-02", "会计层", "hard", "两段式净值恒等成立")
    except AssertionError as e:
        return _mk("AC-02", "会计层", "hard", "veto", str(e))


def check_ac03(c: Contract, rebuilt):
    """AC-03 独立复算：只读 trades+价格重建权益，与 equity.csv 相对偏差 >1% → veto。"""
    reb_eq, _, _, _ = rebuilt
    eq = c.equity.reindex(reb_eq.index)
    if eq.isna().any():
        first = eq[eq.isna()].index[0]
        return _mk("AC-03", "会计层", "hard", "veto",
                   f"equity.csv 缺 {pd.Timestamp(first).date()}（价格区间内无权益）",
                   {"date": str(pd.Timestamp(first).date())})
    rel = (reb_eq - eq).abs() / eq.abs().clip(lower=1e-12)
    worst = float(rel.max(skipna=False))
    if not np.isfinite(worst):
        return _skip("AC-03", "会计层", "hard", "独立复算含 NaN，无法比对（判定封顶）")
    if worst > REBUILD_TOL:
        d = rel.idxmax()
        return _mk("AC-03", "会计层", "hard", "veto",
                   f"独立复算与 equity.csv 最大偏差 {worst:.2%} > {REBUILD_TOL:.0%} @ {pd.Timestamp(d).date()}",
                   {"worst": worst, "date": str(pd.Timestamp(d).date()),
                    "reported": float(eq.loc[d]), "rebuilt": float(reb_eq.loc[d])})
    return _pass("AC-03", "会计层", "hard", f"独立复算一致（最大偏差 {worst:.2e}）")


def check_ac04a(c: Contract):
    """AC-04a 未测分支锁死：basis=adj 却另计现金分红 → veto（双重计算）。"""
    basis = c.field("price", "basis", default="adj")
    counted = c.field("dividends", "counted", default=False)
    return _guard("AC-04a", "会计层", "hard", lock_untested_branch, basis, not counted,
                  catch=(RuntimeError,),
                  veto_msg="adj 口径已含分红再投入，spec 却声明另计现金分红（双重计算）",
                  detail={"basis": basis, "dividends_counted": True},
                  pass_msg="未测分支已锁死")


def check_ac04b(c: Contract):
    """AC-04b 成本核对（总量口径）：expected = Σ|shares×price|×bp/10000，actual = |Σ cost|，偏差 >10% → veto。

    残留弱点：总量口径抓不到「一半双倍一半为零但总量抵消」的逐笔错配；逐笔偏差只进 detail.rows。
    """
    bp = c.field("cost", "bp")
    if bp is _MISSING:
        return _skip("AC-04b", "会计层", "hard", "spec 未声明 cost.bp，成本无法核对（判定封顶）")
    bp = float(bp)
    trades = c.trades
    if len(trades) == 0:
        return _pass("AC-04b", "会计层", "hard", "无成交记录，成本无需核对")
    notional = (trades["shares"] * trades["price"]).abs()
    total_notional = float(notional.sum())
    expected = total_notional * bp / 10000.0
    actual = float(trades["cost"].astype(float).sum())
    if actual < 0:
        actual = abs(actual)
    per_expected = notional * bp / 10000.0
    per_actual = trades["cost"].astype(float)
    per_rel = (per_actual - per_expected).abs() / per_expected.clip(lower=1.0)
    detail_rows = []
    for i in range(len(trades)):
        r = float(per_rel.iloc[i])
        if r > 0.10:
            detail_rows.append({
                "date": str(trades["date"].iloc[i].date()),
                "ticker": str(trades["ticker"].iloc[i]),
                "notional": float(notional.iloc[i]),
                "expected": float(per_expected.iloc[i]),
                "actual": float(per_actual.iloc[i]),
                "rel": r,
            })
    measured_bp = actual / total_notional * 10000.0 if total_notional > 0 else 0.0
    dev = abs(actual - expected) / expected if expected > 0 else (0.0 if actual == 0 else float("inf"))
    if dev > 0.10:
        return _mk("AC-04b", "会计层", "hard", "veto",
                   f"成本核对失败：声明 {bp}bp、实测折算 {measured_bp:.2f}bp（总量偏差 {dev:.1%}）",
                   {"declared_bp": bp, "measured_bp": measured_bp, "total_dev": dev,
                    "expected": expected, "actual": actual, "rows": detail_rows})
    return _pass("AC-04b", "会计层", "hard",
                 f"成本对账一致（声明 {bp}bp，实测折算 {measured_bp:.2f}bp）",
                 {"declared_bp": bp, "measured_bp": measured_bp, "total_dev": dev})


def check_tp01(c: Contract):
    """TP-01 同 bar 执行：信号日与成交日同一根 bar 且同价格字段 → veto。"""
    sig = c.field("signal", "date", default="T")
    sig_f = c.field("signal", "field", default="close")
    trd = c.field("trade", "date", default="T+1")
    trd_f = c.field("trade", "field", default="open")
    so, to = _offset(sig), _offset(trd)
    if so >= to and sig_f == trd_f:
        return _mk("TP-01", "时点层", "hard", "veto",
                   f"同 bar 执行：信号 {sig}({sig_f}) 与成交 {trd}({trd_f})",
                   {"signal": [sig, sig_f], "trade": [trd, trd_f]})
    return _pass("TP-01", "时点层", "hard", f"信号 {sig}({sig_f}) → 成交 {trd}({trd_f}) 无同 bar")


def check_tp02(c: Contract):
    """TP-02 再平衡伪装：声明买入持有，却逐日/高频再平衡 → veto。

    第一版实现（D2 fixture 校准）：声明 rebalance=never 却 >5% 交易日有成交。
    """
    reb = c.field("rebalance", default="signal_driven")
    if reb != "never":
        return _pass("TP-02", "时点层", "hard", f"rebalance={reb}，不属买入持有")
    n_days = len(c.px.index)
    n_trade_days = c.trades["date"].nunique() if len(c.trades) else 0
    frac = n_trade_days / n_days if n_days else 0.0
    if frac > 0.05:
        return _mk("TP-02", "时点层", "hard", "veto",
                   f"声明买入持有（rebalance=never），但 {frac:.0%} 交易日有成交（{n_trade_days}/{n_days} 天）",
                   {"frac": frac, "n_trade_days": n_trade_days, "n_days": n_days})
    return _pass("TP-02", "时点层", "hard", "买入持有声明与成交一致")


def check_tp03(c: Contract):
    """TP-03 财报对齐：spec 声明 alignment 必须 filed（公开日），period_end 等于偷看。"""
    align = c.field("alignment", default="filed")
    if align != "filed":
        return _mk("TP-03", "时点层", "hard", "veto",
                   f"财报对齐用了 {align!r}，必须用 filed（公开日）",
                   {"alignment": align})
    return _pass("TP-03", "时点层", "hard", "财报按 filed 对齐")


def check_tp04(c: Contract):
    """TP-04 非 PIT 池：不否决处境，否决声明。

    · 声明 pit:true 但池名单 as_of 晚于回测起点 → veto（声明是假的）
    · 声明 pit:true 且 as_of 不可解析 → hard skip（PIT 声明无法验证，封顶）
    · 声明 pit:false 但结论文本没挂"幸存者偏差未消除、方向未知" → veto（缺披露）
    · 声明 pit:false 且结论已挂折扣 → hard skip（披露≠可复现，封顶）
    """
    pit = c.field("pool", "pit")
    if pit is _MISSING:
        return _skip("TP-04", "时点层", "hard", "spec 未声明 pool.pit，无法审计池子 PIT 口径（判定封顶）")
    backtest_start = c.equity.index[0]
    as_of = c.field("pool", "as_of")
    conclusion = c.field("conclusion")
    if pit:
        if as_of is not None and as_of is not _MISSING:
            try:
                as_of_ts = pd.Timestamp(as_of)
                if as_of_ts > backtest_start:
                    return _mk("TP-04", "时点层", "hard", "veto",
                               f"声明 PIT（pit:true）但池名单 as_of={as_of_ts.date()} 晚于回测起点 {backtest_start.date()}（回溯名单，声明是假的）",
                               {"as_of": str(as_of_ts.date()), "start": str(backtest_start.date())})
            except (ValueError, TypeError):
                return _skip("TP-04", "时点层", "hard",
                             f"pool.as_of={as_of!r} 无法解析为日期，PIT 声明无法验证（判定封顶）")
        return _pass("TP-04", "时点层", "hard", "声明 PIT，未检出回溯矛盾")
    if conclusion is None or conclusion is _MISSING:
        return _mk("TP-04", "时点层", "hard", "veto",
                   "声明非 PIT（pit:false）但无结论文本可查，缺披露",
                   {"pit": False, "conclusion": None})
    if "幸存者偏差" in str(conclusion) or "方向未知" in str(conclusion):
        return _mk("TP-04", "时点层", "hard", "skip",
                   "声明非 PIT 且已披露，但池子仍不可复现（判定封顶）",
                   {"pit": False, "disclosed": True})
    return _mk("TP-04", "时点层", "hard", "veto",
               "声明非 PIT 但结论文本未挂「幸存者偏差未消除、方向未知」（缺披露）",
               {"pit": False, "disclosed": False})


def check_ec01(c: Contract, rebuilt):
    """EC-01 两表差 >3σ：报告权益 vs 独立复算，日收益差 t 值 >3 → veto。

    与 AC-03 互补：AC-03 抓单日 >1% 记账错，EC-01 抓系统性经济偏离；可能同时触发。
    """
    reb_eq, _, _, _ = rebuilt
    eq = c.equity.reindex(reb_eq.index)
    if eq.isna().any():
        return _skip("EC-01", "经济层", "hard", "报告权益与独立复算两侧不等长（缺日期），3σ 审计无法比对（判定封顶）")
    if len(eq) < 30:
        return _skip("EC-01", "经济层", "hard", "样本不足，3σ 审计跳过")
    r_rep = eq.pct_change().dropna()
    r_reb = reb_eq.pct_change().dropna()
    j = pd.concat([r_rep.rename("rep"), r_reb.rename("reb")], axis=1).dropna()
    if len(j) < 30:
        return _skip("EC-01", "经济层", "hard", "样本不足，3σ 审计跳过")
    diff = j["rep"] - j["reb"]
    if diff.std() > 0:
        tstat = float(diff.mean() / (diff.std() / np.sqrt(len(diff))))
        if abs(tstat) > SIGMA:
            return _mk("EC-01", "经济层", "hard", "veto",
                       f"两表日收益差 t={tstat:.2f}，|t|>{SIGMA:.0f}σ（先查实现：对齐/口径/分母）",
                       {"t": tstat, "n": len(diff)})
        return _pass("EC-01", "经济层", "hard", f"两表一致（差 t={tstat:.2f}）")
    if abs(diff.mean()) > 1e-12:
        return _mk("EC-01", "经济层", "hard", "veto",
                   f"两表存在恒定日收益偏移 {diff.mean():.3e}（对齐/口径错位）",
                   {"offset": float(diff.mean()), "n": len(diff)})
    return _pass("EC-01", "经济层", "hard", "两表完全一致")


def check_st01(c: Contract):
    """ST-01 夏普+t（仅警告）。"""
    st = sharpe_with_t(c.equity.pct_change())
    if np.isfinite(st["t"]):
        return _mk("ST-01", "统计层", "warn", "warn",
                   f"夏普 {st['sharpe']:.3f}，t={st['t']:.2f}，{st['years']:.2f} 年", st)
    return _mk("ST-01", "统计层", "warn", "warn", "收益无波动，夏普无定义", st)


def check_st02(c: Contract, stats):
    """ST-02 检出年限（仅警告）：N = (2/t)² × years。"""
    t = stats.get("t")
    n = stats.get("years_to_detect", np.inf)
    if not np.isfinite(t) or t == 0:
        return _mk("ST-02", "统计层", "warn", "warn", "检出年限不可计算（t 无定义）",
                   {"years_to_detect": np.inf})
    return _mk("ST-02", "统计层", "warn", "warn",
               f"要检出该差异需 {n:.1f} 年" if np.isfinite(n) else "要检出该差异需 ∞ 年",
               {"years_to_detect": n})


def check_st03(c: Contract):
    """ST-03 参数组合（仅警告）：>5 组抬阈值；缺 trials 警告"多重比较未校正"。"""
    n = c.field("trials")
    if n is _MISSING:
        return _mk("ST-03", "统计层", "warn", "warn",
                   "未声明参数组合数（trials），多重比较未校正（不默认成 1）",
                   {"trials": None})
    n = int(n)
    lt = log_trials(n)
    if n > 5:
        return _mk("ST-03", "统计层", "warn", "warn",
                   f"试了 {n} 组参数，未校正阈值应抬到 {lt['threshold']:.1f}", lt)
    return _pass("ST-03", "统计层", "warn", f"参数组合 {n} 组，无需抬阈值")


def check_st04(c: Contract):
    """ST-04 IC sweep（仅警告）：需 factor + 前向收益，契约无 → SKIP。"""
    factor = c.field("factor")
    if factor is _MISSING:
        return _skip("ST-04", "统计层", "warn", "契约无 factor 输入，IC sweep 跳过")
    return _mk("ST-04", "统计层", "warn", "warn", "IC sweep 需外部 factor+returns，见库函数 lag_ic_sweep")


def check_st05(c: Contract, stats):
    """短样本不是统计显著性，是证据完整性：0.16 年的回测无法支撑年化结论。"""
    years = stats.get("years", 0)
    if years < 3:
        return _skip("ST-05", "统计层", "hard",
                     f"样本仅 {years:.1f} 年（<3 年），不足以支撑任何年化结论（判定封顶）",
                     {"years": years})
    return _pass("ST-05", "统计层", "warn", f"样本 {years:.1f} 年，够 3 年")


# 检查注册表：code → (函数, 层, 严重度)
REGISTRY = [
    ("DT-01", check_dt01, "数据层", "hard", ("prices", "spec")),
    ("DT-02", check_dt02, "数据层", "hard", ("prices",)),
    ("DT-03", check_dt03, "数据层", "hard", ("prices",)),
    ("DT-04", check_dt04, "数据层", "hard", ("spec",)),
    ("DT-05", check_dt05, "数据层", "hard", ("prices",)),
    ("DT-06", check_dt06, "数据层", "hard", ("prices",)),
    ("AC-01", check_ac01, "会计层", "hard", ("trades", "prices")),
    ("AC-02", check_ac02, "会计层", "hard", ("trades", "prices", "equity", "spec")),
    ("AC-03", check_ac03, "会计层", "hard", ("trades", "prices", "equity")),
    ("AC-04a", check_ac04a, "会计层", "hard", ("spec",)),
    ("AC-04b", check_ac04b, "会计层", "hard", ("trades", "spec")),
    ("TP-01", check_tp01, "时点层", "hard", ("spec",)),
    ("TP-02", check_tp02, "时点层", "hard", ("trades", "prices", "spec")),
    ("TP-03", check_tp03, "时点层", "hard", ("spec",)),
    ("TP-04", check_tp04, "时点层", "hard", ("equity", "spec")),
    ("EC-01", check_ec01, "经济层", "hard", ("trades", "prices", "equity")),
    ("ST-01", check_st01, "统计层", "warn", ("equity",)),
    ("ST-02", check_st02, "统计层", "warn", ("equity",)),
    ("ST-03", check_st03, "统计层", "warn", ("spec",)),
    ("ST-04", check_st04, "统计层", "warn", ("spec",)),
    ("ST-05", check_st05, "统计层", "warn", ("equity",)),
]


def has_veto_branch(fn) -> bool:
    """检查函数是否有 veto 分支：剥 docstring 后用 AST 扫 body。

    判据：body 里出现字符串常量 "veto"（`_mk(..., "veto", ...)`）或 veto_msg 关键字
    （`_guard(..., veto_msg=...)`）。先剥 docstring，避免「→ veto」这类文档描述被误判成分支。
    """
    src = inspect.getsource(fn)
    tree = ast.parse(src)
    node = tree.body[0]
    if isinstance(node, ast.FunctionDef) and node.body:
        first = node.body[0]
        if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            node.body = node.body[1:]  # 剥 docstring
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and sub.value == "veto":
            return True
        if isinstance(sub, ast.keyword) and sub.arg == "veto_msg":
            return True
    return False


# =====================================================================
# 第 4 部分：三态判定 + 报告
# =====================================================================
def decide(has_veto: bool, has_hard_skip: bool, stats: dict) -> str:
    """本工具判断证据是否可信，不判断策略是否有效。夏普高低、样本长短都属证据的描述，不属证据的完整性。"""
    if has_veto:
        return "不成立"
    if has_hard_skip:
        return "存疑"
    return "成立"


def _scan_nonfinite(c: Contract):
    """全量体检输入的非有限值；返回首个命中描述 dict，无则 None。"""
    for col in ("shares", "price", "cost"):
        s = c.trades[col]
        mask = ~np.isfinite(s)
        if mask.any():
            first = c.trades.loc[mask, "date"].iloc[0]
            return {"table": "trades", "column": col, "n": int(mask.sum()),
                    "first_date": str(pd.Timestamp(first).date())}
    mask = ~np.isfinite(c.equity)
    if mask.any():
        return {"table": "equity", "column": "equity", "n": int(mask.sum()),
                "first_date": str(pd.Timestamp(c.equity.index[mask][0]).date())}
    for name, df in (("close", c.close), ("adj_close", c.adj_close), ("open", c.open)):
        if df is None:
            continue
        mask = ~np.isfinite(df)
        if mask.any().any():
            rows, cols = np.where(mask.to_numpy())
            return {"table": "prices", "column": name, "n": int(len(rows)),
                    "first_date": str(pd.Timestamp(df.index[rows[0]]).date()),
                    "ticker": str(df.columns[cols[0]])}
    return None


def run_audit(d: str | Path) -> dict:
    c = Contract(Path(d))
    bad = _scan_nonfinite(c)
    capital = c.field("capital")
    capital_inferred = capital is _MISSING
    capital = float(c.equity.iloc[0]) if capital_inferred else float(capital)

    rebuilt = _rebuild_daily(c.trades, c.px, capital)

    stats = sharpe_with_t(c.equity.pct_change())
    t, years = stats["t"], stats["years"]
    stats["years_to_detect"] = years_to_detect(t, years) if (np.isfinite(t) and t != 0) else np.inf

    bad_table = bad["table"] if bad is not None else None
    checks = []
    for code, fn, layer, sev, needs in REGISTRY:
        if bad_table is not None and bad_table in needs:
            skip_msg = (f"输入非有限（{bad['table']}.{bad['column']} 首个 {bad['first_date']}"
                        + (f"，{bad['ticker']}" if "ticker" in bad else "") + "），无法跑")
            checks.append(_skip(code, layer, sev, skip_msg, bad))
            continue
        if code in ("AC-01", "AC-02", "AC-03", "EC-01"):
            r = fn(c, rebuilt)
        elif code in ("ST-02", "ST-05"):
            r = fn(c, stats)
        else:
            r = fn(c)
        checks.append(r)

    vetoes = [x for x in checks if x["status"] == "veto"]
    warnings = [x for x in checks if x["status"] == "warn"]
    skips = [x for x in checks if x["status"] == "skip"]
    hard_skips = [x for x in skips if x["severity"] == "hard"]
    verdict = decide(len(vetoes) > 0, len(hard_skips) > 0, stats)

    def _fin(v):
        return None if (isinstance(v, float) and not np.isfinite(v)) else v

    card = {
        "version": VERSION,
        "dir": str(Path(d).resolve()),
        "verdict": verdict,
        "capped": len(hard_skips) > 0 and len(vetoes) == 0,
        "cap_reason": ("、".join(s["code"] for s in hard_skips)
                       if (len(hard_skips) > 0 and len(vetoes) == 0) else None),
        "vetoes": vetoes,
        "warnings": warnings,
        "skips": skips,
        "inputs": {"capital": _fin(capital), "capital_inferred": capital_inferred},
        "stats": {k: _fin(v) for k, v in stats.items()},
        "checks": checks,
    }
    return card


def render(card: dict) -> str:
    lines = []
    lines.append(f"falsify v{card['version']} —— 回测可信度检查")
    lines.append(f"输入: {card['dir']}")
    lines.append("")
    lines.append("否决 / 警告 / 跳过清单：")
    for x in card["checks"]:
        mark = {"pass": "·", "veto": "✗", "warn": "⚠", "skip": "—"}[x["status"]]
        lines.append(f"  {mark} [{x['code']}] {x['layer']:<4} {x['message']}")
    lines.append("")
    st = card["stats"]
    t = st.get("t")
    if t is not None and np.isfinite(t):
        lines.append(f"统计：夏普 {st['sharpe']:.3f} | t={t:.2f} | {st['years']:.2f} 年")
    else:
        lines.append("统计：夏普/ t 无定义（收益无波动）")
    n = st.get("years_to_detect")
    lines.append(f"  检出该差异需 {n:.1f} 年" if n is not None and np.isfinite(n) else "  检出该差异需 ∞ 年")
    lines.append("")
    lines.append(f"判定: {card['verdict']}")
    if card["vetoes"]:
        lines.append(f"VETO 清单: {', '.join(v['code'] for v in card['vetoes'])}")
    else:
        lines.append("VETO 清单: （空）")
    if card["capped"]:
        lines.append(f"⚠ 判定被封顶：以下硬检查 SKIP → {card['cap_reason']}")
    return "\n".join(lines)


# =====================================================================
# 第 5 部分：CLI
# =====================================================================
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="falsify", description="回测可信度检查器（三态判定 + VETO 清单）")
    ap.add_argument("--version", action="version", version=f"falsify {VERSION}")
    sub = ap.add_subparsers(dest="cmd")

    prun = sub.add_parser("run", help="审计一个回测目录")
    prun.add_argument("dir", help="输入目录（trades.csv / equity.csv / prices/ / spec.yaml）")
    prun.add_argument("--json", action="store_true",
                      help="报告卡 JSON 打到 stdout 且不写 report_card.json（给程序调用）")

    sub.add_parser("checks", help="列出所有检查项")

    a = ap.parse_args(argv)
    if a.cmd == "checks":
        print(f"falsify v{VERSION} 检查项（硬否决层：DT 数据 / AC 会计 / TP 时点 / EC 经济；ST 统计层仅警告）：")
        for code, _fn, layer, sev, _needs in REGISTRY:
            print(f"  [{code}] {layer:<4} {'硬否决' if sev == 'hard' else '仅警告'}")
        return 0
    if a.cmd == "run":
        try:
            card = run_audit(a.dir)
        except (ValueError, KeyError, FileNotFoundError, IndexError) as e:
            print(f"输入不可解析：{type(e).__name__}: {e}")
            return 2
        except Exception as e:
            traceback.print_exc()
            print(f"内部错误：{type(e).__name__}: {e}")
            return 3
        if a.json:
            print(json.dumps(card, ensure_ascii=False, indent=2, default=str))
            return 0 if card["verdict"] != "不成立" else 1
        out = Path(a.dir) / "report_card.json"
        try:
            out.write_text(json.dumps(card, ensure_ascii=False, indent=2, default=str))
        except Exception as e:
            traceback.print_exc()
            print(f"内部错误：{type(e).__name__}: {e}")
            return 3
        print(render(card))
        print(f"\n报告卡已写: {out}")
        return 0 if card["verdict"] != "不成立" else 1
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())