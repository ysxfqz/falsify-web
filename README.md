# falsify · 报告卡

> 在线版：https://ysxfqz.github.io/falsify-web/

把回测产出交给 `falsify`，拿到一张「证据链成不成立」的报告卡。

**纯静态站点**：没有服务器、没有数据库、没有构建链。计算发生在**你的浏览器里**——`falsify.py` 被编译成 WebAssembly 在本页跑，文件不上传、不需要账号。三个文件拖到 GitHub Pages 就能给所有人用。

## 用起来

1. 打开页面（本地双击 `index.html` 也行，部署后就是网址）
2. 把回测目录拖进去，或点「选择文件夹」/「上传 zip」
3. 出报告卡：三态判定、封顶原因、VETO 明细、21 条检查
4. 想给别人看，点「复制分享链接」

输入是 falsify 的四类文件：

```
trades.csv            date, ticker, side, shares, price, cost
equity.csv            date, equity
prices/<TICKER>.csv   date, close（可选 adj_close / open / adj_open / volume / dividend）
spec.yaml             pool.pit · leverage · cost.bp
```

## 它是怎么在浏览器里跑的

```
Pyodide 314.0.8  →  CPython 3.14.2  →  pandas 3.0.2 / numpy 2.4.6
                         ↑
               py/falsify.py（原样，一字未改）
```

- 首次使用时才下载运行时（约 **17MB**），之后走浏览器缓存
- 文件写进浏览器内存里的一个临时目录，跑完 `rmtree` 掉
- 调用的是 `falsify.main(['run', dir, '--json'])`——和命令行**同一个入口**，退出码、报告卡、错误文案全都一样
- 页面不复刻任何检查逻辑，所以不存在「网页版和 CLI 版结论不一致」

实测（1440×900、Chrome、网络正常）：

| 输入 | 首次（含 17MB 下载） | 缓存后 |
|---|---|---|
| SPY 单标的（4 文件） | 10.1s | ~4s |
| 12 票等权（15 文件，zip） | — | 6.9s |

## 关于版本差异（必读）

浏览器里的 pandas 是 **3.0.2**，项目 `requirements.txt` 钉的是 **3.1.1**。两者判定与 21 条 status 完全一致，但**消息里的浮点末位会差**：

| 检查 | 项目 venv（pandas 3.1.1） | 浏览器（pandas 3.0.2） |
|---|---|---|
| AC-03 | 最大偏差 `0.00e+00` | `4.64e-16` |
| EC-01 | 两表完全一致 | 两表一致（差 t=0.00） |

所以「本次运行」那条横条会把 `pandas / python` 版本打出来。**要完全复现，请用项目自己的 venv 跑 CLI**；浏览器版是「同一个工具、同一套判据、几乎同一个环境」。

## 分享链接

报告卡压进 URL 的 `#` 后面（gzip + base64url），约 2.5KB：

```
https://你的站点/#r=1.H4sIAAAAAAAAE-1YbU9bRxb...
```

- `#` 后面的内容不会发给任何服务器
- 编码时把 `dir` 从绝对路径换成本身目录名，链接里没有你的本机路径
- 链接包含：目录名、初始资金、ticker/日期、全部检查消息与数字；**不包含**原始行情与成交

## 部署

```
仓库根目录/
  index.html  app.js  engine.js  styles.css
  py/falsify.py            ← 被审计的那份工具，原样 vendored
  samples/…                ← 五份真实 payload，作示例
```

GitHub Pages 选 `main` + `/` 即可。都是相对路径，放子目录也能跑。走 Jekyll 的话加个空的 `.nojekyll`。

### 换 CDN 镜像

运行时默认从 jsdelivr 取。如果访问不畅，改 `index.html` 里的：

```html
<meta name="pyodide-url" content="https://cdn.jsdelivr.net/pyodide/v314.0.8/full/" />
```

换成任何同版本的 Pyodide 镜像（末尾必须带 `/full/`）。也可以把这套文件自托管——一共约 17MB，`pyodide.mjs` + `pyodide.asm.wasm` + `python_stdlib.zip` + 四个 wheel。

## 可选：本机服务（更快，但不是必须）

```bash
python3 serve.py      # → http://127.0.0.1:8765
```

页面检测到这个服务时，会改用它本机的 venv 跑（pandas 3.1.1，和 CLI 完全一致）。没有服务时自动回退到浏览器内计算。服务只监听 `127.0.0.1`，用完就关。

## 文件

| 文件 | 作用 |
|---|---|
| `FORMAT.md` | 输入格式说明：四类文件的每一列、spec 字段、最小例子、常见错误 |
| `index.html` | 外壳 + Pyodide 镜像配置 |
| `app.js` | 渲染、校验、上传流程、分享链接 |
| `engine.js` | Pyodide 加载与运行（浏览器内引擎） |
| `serve.py` | 可选：本地服务（静态 + `/api/audit`） |
| `py/falsify.py` | vendored 的 falsify CLI，与 `~/projects/falsify/falsify.py` 逐字节相同 |
| `py/falsify.embed.js` | `file://` 兜底副本（`tools/embed.py` 生成） |
| `samples/` | 五份真实 payload + 兜底镜像（`dir` 已从绝对路径改成目录名，公开仓库不留本机路径） |
| `tools/embed.py` | 重新生成两个兜底副本 |

## 设计上的几条硬规矩

- **不打分**：没有总分、雷达、星级、进度环。判定只有三态，颜色只承载语义。
- **「成立」用钢蓝 `#5E9DC0`，不用绿**；「成立 ≠ 能赚钱」写在判定下方和页脚。
- **存疑**把 `cap_reason` 抽成琥珀色卡片，支持多码；有 veto 时不渲染封顶，并明说 `capped` 恒为 false。
- **21 条固定顺序**，只按 layer 分组；加载时校验 21 条且码序一致，不合约就拒绝渲染。
- **`detail` 按 code 特判**，未知结构折叠不展示；数字照原样。

## 已知限制

- 首次要下载 17MB，**离线不可用**（除非自托管运行时）。
- 大输入（几百只票）在手机/低配机器上可能内存不够——本地 CLI 没有这个问题。
- 分享链接靠 `#`，不能生成短链，也不能统计被看了几次；聊天软件可能截断超长链接。
- 没有历史对比、没有账号、没有排行榜——每次打开都是独立一份卡。
