# falsify 输入格式

这个页面要的不是回测代码，是**回测跑完之后导出的四类文件**。四类齐全、格式对，才能审计。

```
你的回测目录/
├── trades.csv            成交记录（必填）
├── equity.csv            逐日权益（必填）
├── prices/
│   ├── SPY.csv           每只标的一个文件，文件名就是 ticker（必填）
│   └── QQQ.csv
└── spec.yaml             策略声明（必填）
```

页面上可以拖整个目录，也可以打成一个 zip 上传。

---

## 0. 先看三件事

1. **文件名和列名大小写敏感**。`Trades.csv` 不认，`Close` 不认。
2. **日期两种写法都行**：`2024-01-02` 或 `2024-01-02 14:30:00`（会按日期解析）。
3. **样本至少 3 年**（约 757 个交易日）才可能判「成立」。短于 3 年会因 `ST-05` 封顶为「存疑」——这是设计，不是 bug：0.2 年的数据支撑不了任何年化结论。

---

## 1. `trades.csv` — 成交记录

| 列 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | 日期 | ✅ | 成交日 |
| `ticker` | 字符串 | ✅ | 必须能在 `prices/` 里找到同名文件 |
| `side` | 字符串 | ✅ | `BUY` / `SELL`（大小写不敏感，内部统一转大写） |
| `shares` | 数字 | ✅ | 股数，正数；方向由 `side` 决定 |
| `price` | 数字 | ✅ | 成交价（用你声称的成交口径：开盘价就填开盘价） |
| `cost` | 数字 | ✅ | 该笔交易的**总成本金额**（正数），不是比例 |

```csv
date,ticker,side,shares,price,cost
2024-01-03,AAA,BUY,100,100.30,5.015
```

要点：

- `cost` 是绝对金额。声明 `cost.bp=5`，那么每笔应满足 `cost ≈ shares × price × 5 / 10000`，否则 `AC-04b` 会否决。
- 同一天多笔就写多行；先卖后买会被引擎按这个顺序复算。
- `ticker` 拼错了（`AAPL` 写成 `aapl`、`BRK.B` 文件名叫 `BRK-B`）会直接退出码 2。

---

## 2. `equity.csv` — 逐日权益

| 列 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | 日期 | ✅ | 每个交易日一行 |
| `equity` | 数字 | ✅ | 当日收盘后的总权益 = 现金 + Σ(持仓 × 估值价) |

```csv
date,equity
2024-01-02,20000.0
2024-01-03,20074.985
```

要点：

- **必须覆盖价格表里出现的所有日期**。缺日期 → `AC-03` 直接否决（「equity.csv 缺 X」）。
- 这一列是「你说的」权益；工具会**独立复算**一遍再对账（`AC-03`，容差 1%）。两套数差太多就会被否决，且不会告诉你是哪边错——这正是它要抓的东西。
- 首行通常是初始资金（除非你第一笔交易就在第一天）。

---

## 3. `prices/<TICKER>.csv` — 行情

文件名去掉 `.csv` 就是 ticker，**必须和 `trades.csv` 里的 `ticker` 完全一致**。

| 列 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | 日期 | ✅ | 第一列，作为索引 |
| `close` | 数字 | ✅ | 收盘价 |
| `adj_close` | 数字 | 建议 | 复权收盘价（**含分红再投入**的那种） |
| `open` | 数字 | 建议 | 开盘价；缺了 `AC-02` 会跳过并封顶 |
| `adj_open` | 数字 | 可选 | 复权开盘价；只有当 `price.field=adj_close` 且 `trade.field=adj_open` 时才需要 |
| `volume` | 数字 | 建议 | 成交量；缺了 `DT-06`（僵死序列）会跳过并封顶 |
| `dividend` | 数字 | 分红标的**必须** | 每股现金股利，**只在除息日当天填金额**，其余日填 `0` 或留空 |

```csv
date,close,adj_close,volume,open,dividend
2024-01-02,100.00,100.00,1000000,100.20,0
2024-01-03,101.10,101.10,1000000,100.30,0
```

关于 `dividend`（最容易漏的一列）：

- `adj_close` 是**含分红**复权，所以每个除息日 `adj_close/close` 都会跳一个台阶。
- 工具用这个台阶反解「当天应该发多少钱」，和 `dividend` 列的金额比对：
  - 对得上 → 认作除息，放行；
  - 没有这一列 / 当天没填 / 金额对不上 / 台阶是负的 → 认作**跨源拼接**，`DT-03` 或 `DT-05` 否决。
- 阈值：`DT-03` 单日台阶 > 2%，`DT-05` > 1%。高股息标的（VZ、XOM 这种）单次派发就能超过 2%，**不填这一列基本必被误判**。
- 数据来源现成的：Yahoo 的 `events.dividends` 就是每股金额，按日期铺到这一列即可。

---

## 4. `spec.yaml` — 策略声明

必须显式写清「你到底做了什么」。**没写的字段不会报错，但会让对应检查跳过并把判定封顶在「存疑」**——这比报错更糟：你以为过了，其实是没验证。

| 字段 | 类型 | 默认 | 缺失/写错会怎样 |
|---|---|---|---|
| `name` | 字符串 | — | 仅用于展示 |
| `signal.date` | `T` / `T+1` / `T-2` | `T` | 与 `trade.date` 一起判 `TP-01`（同 bar 执行） |
| `signal.field` | `close` / `adj_close` / `open` | `close` | 同上 |
| `trade.date` | 同上 | `T+1` | 同上 |
| `trade.field` | `open` / `close` / `adj_open` | `open` | 同上 |
| `price.field` | `close` / `adj_close` | 有 `adj_close` 列则用它 | 见下方「价格空间」 |
| `price.basis` | `raw` / `adj` | `adj` | **没写且 prices 无 `adj_close` → `DT-01` 否决** |
| `pool.pit` | 布尔 | — | 缺 → `TP-04` 跳过并封顶 |
| `pool.definition` | 字符串 | — | 仅展示 |
| `pool.as_of` | 日期 | — | `pit:true` 且晚于回测起点 → `TP-04` 否决（假声明） |
| `cost.bp` | 数字 | — | 缺 → `AC-04b` 跳过并封顶 |
| `leverage` | 数字 | — | 缺 → `DT-04` 跳过并封顶；写成 `nan` → 否决 |
| `capital` | 数字 | 从 `equity[0]` 推断 | 推断时报告卡会标 `capital_inferred` |
| `dividends.counted` | 布尔 | `false` | `basis: adj` 却写 `true` → `AC-04a` 否决（双重计算） |
| `alignment` | `filed` / `period_end` | `filed` | `period_end` → `TP-03` 否决（偷看财报） |
| `rebalance` | 字符串 | `signal_driven` | 写 `never` 但 >5% 交易日有成交 → `TP-02` 否决（伪装买入持有） |
| `trials` | 整数 | — | 缺 → `ST-03` 警告（不封顶）；>5 组提示抬阈值 |
| `factor` | 字符串 | — | 缺 → `ST-04` 跳过（warn 层，不封顶） |
| `conclusion` | 字符串 | — | `pit:false` 时必须含「幸存者偏差」或「方向未知」，否则 `TP-04` 否决 |

**价格空间**（最容易错的地方）：`price.field` 决定用什么价估值，`trade.field` 决定用什么价成交。两者必须在同一空间：

- `price.field: close` + `trade.field: open` → 都是原始价，✅
- `price.field: adj_close` + `trade.field: adj_open` → 都是复权价，✅（需要 `adj_open` 列）
- `price.field: adj_close` + `trade.field: open` → 混空间，`AC-02` 跳过并封顶（不是否决，是「没法验证」）

### YAML 解析器的三条限制

不是完整 YAML，是个子集（工具只依赖标准库）：

1. **不支持块序列**（`- item` 换行写法），要用内联列表 `[a, b]`。
2. **值里带冒号必须加引号**：`conclusion: "名单来源: 标普600"`，否则报「疑似内联字典但缺括号」。
3. 支持嵌套 map（缩进）、内联字典 `{k: v}`、注释。

---

## 5. 一个能跑的最小例子（写完可以直接试）

四个文件，6 个交易日、1 只标的。**这份数据会被判「存疑」，封顶 `EC-01、ST-05`**——因为它太短了，不是格式错。

`trades.csv`

```csv
date,ticker,side,shares,price,cost
2024-01-03,AAA,BUY,100,100.30,5.015
```

`equity.csv`

```csv
date,equity
2024-01-02,20000.0
2024-01-03,20074.985
2024-01-04,20044.985
2024-01-05,20184.985
2024-01-08,20254.985
2024-01-09,20304.985
```

`prices/AAA.csv`

```csv
date,close,adj_close,volume,open,dividend
2024-01-02,100.00,100.00,1000000,100.20,0
2024-01-03,101.10,101.10,1000000,100.30,0
2024-01-04,100.80,100.80,1000000,101.00,0
2024-01-05,102.20,102.20,1000000,100.90,0
2024-01-08,102.90,102.90,1000000,102.00,0
2024-01-09,103.40,103.40,1000000,102.80,0
```

`spec.yaml`

```yaml
name: toy_min
signal: {date: T, field: close}
trade: {date: T+1, field: open}
price:
  field: close
  basis: raw
pool:
  pit: true
  definition: 单标的 AAA
cost:
  bp: 5.0
leverage: 1.0
capital: 20000
dividends:
  counted: false
alignment: filed
rebalance: signal_driven
trials: 1
```

跑出来的结果（实测）：

```
判定：存疑
capped：true，封顶原因：EC-01、ST-05
  EC-01  skip  hard  样本不足，3σ 审计跳过
  ST-05  skip  hard  样本仅 0.0 年（<3 年），不足以支撑任何年化结论（判定封顶）
其余 19 条 pass（AC-02 / AC-03 / AC-04b 全过）
```

为什么是存疑而不是成立：6 天撑不起年化结论（`ST-05`），样本不足 30 天连 3σ 审计都跑不了（`EC-01`）。**注意 `cap_reason` 是多码，用「、」连接**——页面上会拆开显示成两个。

### 想判「成立」需要什么

- 至少 **757 个交易日**（约 3 年）→ `ST-05` 才会 pass
- `equity.csv` 覆盖价格表的全部日期
- `prices` 有 `open`（`AC-02`）、`volume`（`DT-06`）、`adj_close`（`DT-03/05`）
- 分红标的还要 `dividend` 列

---

## 6. 从 pandas 导出的参考写法

```python
import pandas as pd

# trades: date, ticker, side, shares, price, cost
trades.to_csv("trades.csv", index=False,
              columns=["date", "ticker", "side", "shares", "price", "cost"])

# equity: 每个交易日一行
equity.reset_index()[["date", "equity"]].to_csv("equity.csv", index=False)

# prices: 每只标的一个文件，index 是日期，列名小写
for ticker, df in prices.items():
    df.index.name = "date"
    df[["close", "adj_close", "open", "volume", "dividend"]] \
      .to_csv(f"prices/{ticker}.csv", float_format="%.10g")
```

注意 `float_format`：默认精度会让复权因子的微小跳变被抹平，`DT-03/DT-05` 的判据就失效了。

---

## 7. 常见错误对照表

| 你看到的 | 原因 | 严重程度 |
|---|---|---|
| 退出码 2，`缺 xxx 列` | 表头拼错 / 列不全 | 审计没开始 |
| 退出码 2，`trades 含 prices 缺失的 ticker` | 文件名和 `ticker` 对不上 | 审计没开始 |
| 退出码 2，`prices/ 目录为空` | 行情没放进 `prices/` 子目录 | 审计没开始 |
| 不成立，`DT-01` | 没写 `price.basis`，且 prices 没有 `adj_close` | 否决 |
| 不成立，`DT-03` / `DT-05` | 复权台阶没有 `dividend` 列解释 | 否决（分红标的最常见） |
| 不成立，`AC-03` | `equity.csv` 和独立复算差 >1% | 否决（八成是计价口径或漏了成交） |
| 不成立，`AC-04b` | `cost` 和声明的 `cost.bp` 不符 | 否决 |
| 存疑，封顶 `AC-02` | `prices` 缺 `open` 列 | 封顶 |
| 存疑，封顶 `TP-04` | `spec` 没写 `pool.pit` | 封顶 |
| 存疑，封顶 `ST-05` | 样本 < 3 年 | 封顶 |
| 存疑，封顶 `EC-01` | 样本 < 30 天 | 封顶 |

---

## 8. 浏览器里的限制

| 项 | 上限 |
|---|---|
| 单个文件 | 40 MB |
| 解压后总量 | 80 MB |
| 文件数 | 3000 |
| 标的数 | 建议 ≤ 100（再多手机/低配机器可能内存不够） |

超出会在上传阶段直接报错，不会跑到一半失败。

---

## 9. 一句话

**四类文件不是格式清单，是证据清单。** `trades` 和 `equity` 是「你声称做了什么」，`prices` 是「市场实际发生了什么」，`spec` 是「你怎么定义自己的做法」。21 条检查就是在对着这三者互相验证——所以任何一处含糊（缺 `open`、缺 `dividend`、没声明杠杆），换来的都不是报错，而是「没法验证」，也就是「存疑」。
