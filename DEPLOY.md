# 发布到公网（GitHub Pages）

目标：拿到一个能发给任何人的网址，对方打开就能拖数据、跑审计、看报告。

## 1. 建仓库（30 秒，只有你能做）

打开 https://github.com/new

- Repository name：`falsify-web`
- 可见性：**Public**
- 不要勾 "Add a README file"（本地已经有了）

点 Create repository，页面会给你一个地址，形如：

```
git@github.com:<你的用户名>/falsify-web.git
```

## 2. 推上去

在本目录执行（把地址换成你刚才那个）：

```bash
git remote add origin git@github.com:<你的用户名>/falsify-web.git
git push -u origin main
```

第一次 push 会要求认证。没有配 SSH key 的话，用 HTTPS 地址更省事：

```bash
git remote set-url origin https://github.com/<你的用户名>/falsify-web.git
git push -u origin main
```

GitHub 会弹浏览器让你登录，或者让你填 Personal Access Token（Settings → Developer settings → Tokens，勾 `repo`）。

## 3. 打开 Pages

仓库页 → **Settings** → 左侧 **Pages**

- Source：**Deploy from a branch**
- Branch：`main`，目录 `/ (root)`
- 点 **Save**

等 30 秒～2 分钟，页面顶部会出现：

```
Your site is live at https://<你的用户名>.github.io/falsify-web/
```

这个就是你要分享的网址。

## 4. 验证

用手机或别人的浏览器打开一次，确认：

1. 首屏能出来（说明静态文件都推上去了）
2. 拖一个回测目录进去，点「开始审计」
3. 第一次会下载约 17MB 运行时，看到进度文案并最终出报告

如果第 3 步卡住，多半是 CDN 被墙——见下面「换镜像」。

## 换 Pyodide 镜像

`index.html` 里这一行：

```html
<meta name="pyodide-url" content="https://cdn.jsdelivr.net/pyodide/v314.0.8/full/" />
```

换成任何同版本的镜像即可（末尾必须带 `/full/`）。也可以把这 17MB 自托管进仓库：

```
vendor/pyodide/pyodide.mjs
vendor/pyodide/pyodide.asm.wasm
vendor/pyodide/python_stdlib.zip
vendor/pyodide/pyodide-lock.json
vendor/pyodide/pandas-3.0.2-cp314-cp314-pyemscripten_2026_0_wasm32.whl
vendor/pyodide/numpy-2.4.6-cp314-cp314-pyemscripten_2026_0_wasm32.whl
vendor/pyodide/python_dateutil-2.9.0.post0-py2.py3-none-any.whl
vendor/pyodide/pytz-2025.2-py2.py3-none-any.whl
```

然后把 meta 改成 `content="vendor/pyodide/"`。注意 GitHub 单文件上限 100MB，这些都不超。

## 常见问题

**打开是 404**：Pages 还没构建完，或者 Branch 选错了。去 Settings → Pages 看状态。

**样式/脚本 404**：GitHub Pages 的路径区分大小写。确认文件名和 `index.html` 里的引用完全一致（`app.js` 不是 `App.js`）。

**页面出来了但审计报错**：打开浏览器控制台，看是不是 Pyodide 下载失败（网络）。换镜像或自托管。

**`file://` 双击能用吗**：能。运行时从 CDN 取，`py/falsify.py` 有内嵌兜底副本。

## 不想用 GitHub 的替代

- **Netlify Drop**：把整个目录拖到 https://app.netlify.com/drop ，几十秒出 URL，长期用要登录。
- **Cloudflare Pages**：连 Git 仓库，推送自动部署。
- 两者都要求 https，这点和 Pages 一样。
