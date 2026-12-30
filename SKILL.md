---
name: wechat-draft-publisher
description: 把已经生成的公众号 HTML（.wechat.html）自动投进微信公众号草稿箱：把会被公众号编辑器改乱的 flex/p/h/li 等排版转成安全 section/table 结构，提取文章头部的主标题/副标题自动填进公众号标题栏和摘要栏并删除正文里的旧头部标题块，把内嵌 base64 图片经公众号图床上传并换回 mmbiz.qpic.cn 链接，自动在正文最前面插入固定的品牌首图（assets/header.jpg），生成一键复制页，再用 ego-browser 在公众号后台新建图文→粘贴→「继续插入」→填标题与摘要→上传并设置封面图（coverPath）→「保存为草稿」。当用户说“把这篇放进公众号草稿箱 / 上传到公众号 / 自动保存草稿 / 粘贴到公众号格式会错位”，或刚生成完 .wechat.html 要发布时使用。不负责写文章、选图、做封面。
---

# 公众号草稿箱投递

把一篇 `.wechat.html`（`rnascript-wechat` 或任何 677px 内联样式 HTML）送进微信公众号草稿箱。分两段：

1. **确定性的部分用脚本**：结构改写 + 图片上传到公众号图床 + 生成「公众号安全复制页.html」。
2. **进后台编辑器用 ego-browser**：复制安全版全文 → 公众号后台新建图文 → 粘贴 → 「继续插入」→ 填标题 → 「保存为草稿」。

`rnascript-wechat` 只负责产出 `.wechat.html`，发布投递归本 skill，不要再把投递逻辑写回写作 skill。

## 为什么不用草稿箱 API

- 官方 `draft/add` 要求 `content` **少于 2 万字符**（https://developers.weixin.qq.com/doc/service/api/draftbox/draftmanage/api_draft_add.html ）；此类文章 HTML 常到 7 万字符上下，远超上限。
- 草稿箱接口还要求图片 URL 来自 `media/uploadimg`，并需要永久素材的 `thumb_media_id` 作封面。
- 因此只把**图片**交给官方接口（`media/uploadimg`：jpg/png、单张 <1MB、返回 `mmbiz.qpic.cn` 链接），正文则通过浏览器真实粘贴进「新建图文」再点「保存为草稿」。2026-12-30 在「信使引擎」个人未认证号上实测通过（9/9 图、9585 字、已保存）。

## 前置条件（缺哪样先处理哪样）

### 1. 凭据（一次性）

`%USERPROFILE%\.config\wechat-mp\config.json`：

```json
{"appid": "wx...", "appsecret": "..."}
```

（也可用环境变量 `WECHAT_APPID` / `WECHAT_APPSECRET`。）

- 获取位置：微信开发者平台 https://developers.weixin.qq.com/platform → 我的业务 → 公众号 → 基础信息。AppID 直接可见；**AppSecret 只能「重置」**（旧密钥立即失效、只显示一次、管理员微信扫码授权）。重置前确认没有别的系统在用旧 AppSecret；拿到后写进 config.json，**不要回显到对话或日志**。
- 同一页 **API IP 白名单**：把本机公网出口 IP 加进去（编辑 → 每行一个 → 确定 → 管理员扫码）。先跑
  `python <skill_dir>/scripts/wechat_copy_safe.py <任一篇>.wechat.html --probe`
  成功会打印 `OK: AppID ...`；返回 40164 时错误里带微信侧看到的当前 IP，加进白名单再试。家宽 IP 会变，变了照此重做。
- 已登录开发者平台时，agent 也可以用 ego-browser 自己去改白名单（基础信息 → API IP白名单 → 编辑；需要用户扫一次管理员二维码，按 ego-browser 的 handOff 规则）。

### 2. 公众号后台登录态

ego-browser（不是 Playwright / computer use）里要已登录 `mp.weixin.qq.com`。没登录就 `task.handOff()` 把二维码给用户，用户说“好了”后 `takeOverTaskSpace()` 继续。先读 ego-browser skill：`C:\Users\wsj19\.agents\skills\ego-browser\SKILL.md`（或运行 `ego-browser skill`）。

## 第 1 步：转换 + 上传图片 + 生成复制页

```powershell
python <skill_dir>/scripts/wechat_copy_safe.py "<文章目录>\<slug>.wechat.html"
```

- 输出同目录：`<slug>.wechat-safe.html`（安全结构预览版）、`公众号安全复制页.html`（带「复制全文（安全版）」按钮）。
- 看输出 JSON：
  - `"hosted": true` + `"note": "图片已上传/命中缓存 N 张"` → 后续粘贴会自动带图。
  - `hosted: false` → 没凭据或上传失败，自动回退占位图模式（逐张「复制图N」→ 公众号里选中占位文字粘贴）。原因看 `note`。
- 同图按 sha1 缓存（`image_cache_<appid>.json`），重跑不重复上传；access_token 缓存 2 小时（`token_<appid>.json`）。
- 其它参数：`--probe` 只验证凭据+白名单；`--no-upload` 强制占位图模式；`--no-header` 不插固定首图；`--out-dir`；`--config`。
- 自检（不用网络/凭据）：`python <skill_dir>/scripts/test_wechat_copy_safe.py` → 打印 `PASS`。

脚本做的事（不要改坏）：**先把文章 `<header>` 里的 `<h1>` 主标题、`<p>` 副标题取出来，整块 `<header>`（眉题、主标题、副标题、分隔条）从正文删除**，主副标题写进复制页的 `<meta name="wx-title">` / `<meta name="wx-subtitle">`，同时打进输出 JSON 的 `title` / `subtitle`；`header/main/footer/figure/div`、`p`、`h1`、`h2`、`ul/ol/li` 一律改成 `<section>`/`<table>` 并保留原内联样式；`display:flex` 行改成表格或 inline-block；空装饰 `<span>` 改成带 `&nbsp;` 的定宽定高 `<section>`；`th`→`td` 并补 `font-weight`；`text-indent:0em`；`img` 的蓝黄边框挪到外层 `section`；去注释、id/class、`data-*`、`font-family`。

### 固定首图（已内置，勿删）

- 素材：`assets/header.jpg`（1080×462，远泰生物 mRNA-LNP 服务横幅）。**每篇文章发布草稿箱时默认自动插在正文最前面**（原来的文章 `<header>` 标题块已被删除，首图就是正文第一块），不是封面图，用户在后台仍需补封面。
- 实现：第 1 步脚本把它作为第一个 `<section>` 插进正文，`<img alt="固定首图">` 宽 100% 自适应；和正文图片一样走 `media/uploadimg` 上传公众号图床（sha1 缓存，只传一次），占位图模式下也有它的占位行。
- 换图：直接覆盖 `assets/header.jpg`（同名，jpg/png 均可，<1MB）；sha1 变了会自动重新上传，重跑第 1 步即可。
- 例外：`--no-header` 跳过首图（不要主动加，用户明确说这篇不要首图时才用）。

### 封面图（用户同时上传了封面时）

- 用户同时上传 HTML + 封面图（常见 `*_cover_1584x672.png`）时，把封面图绝对路径传 `pushToDraft({..., coverPath})`；会自动上传进账号图片库并把摘要栏左侧的封面格设成这张图（流程见第 2 步第 6 条），用户不用再手工补封面。
- 封面走编辑器「图片库」上传（素材），**不是** `uploadimg` 图床接口：`uploadimg` 单张必须 <1MB，1584×672 的 PNG 常超过（实测 1.03MB 会被拒），而且封面只能从正文/图片库选。
- 没传 `coverPath` 就跳过，草稿封面为空，发表前要手工补。

## 第 2 步：用 ego-browser 粘进公众号后台并保存草稿

标题和摘要不用手填：复制页的 `wx-title` / `wx-subtitle` 会被 `pushToDraft` 自动读出来，分别填进公众号编辑器的**标题栏**和最下方的**摘要栏**（`textarea#js_description`，上限 120 字，超出截断）。

在**当前项目目录**（不要写进 skill 目录）建一个 driver `.mjs`：

```js
import { pushToDraft } from 'file:///D:/agents-workspace/shared/skills/wechat-draft-publisher/scripts/paste_into_draft.mjs';

await pushToDraft({
  copyPagePath: 'D:/Orca Workplace/.../公众号安全复制页.html',
  coverPath: 'D:/.../xxx_cover_1584x672.png',   // 用户同时给的上传封面图（可选）
  spaceName: 'wechat-draft-<slug>-<HHMM>'
});
```

`title` / `subtitle` 只在需要覆盖复制页里提取的值时才传。
用户同时给了封面图（`*cover*.png/jpg`，常见 1584×672）时把它的绝对路径传给 `coverPath`：`pushToDraft` 会在「封面和摘要」区把这张图上传到公众号图片库（素材）并选中 → 下一步 → 确认，设成文章封面（摘要栏左侧那个封面格），不用用户再手工补封面。不传 `coverPath` 就跳过封面。

运行：

```powershell
ego-browser nodejs -e "await import('file:///D:/.../driver.mjs')"
```

`pushToDraft` 依次做（已实测）：

1. 打开复制页，点「复制全文（安全版）」（剪贴板：安全结构 HTML + mmbiz 图片链接）。
2. 打开 `mp.weixin.qq.com` 首页 → 「新的创作」→「文章」→ 新标签编辑器页。
3. 填标题（`.ProseMirror` 第 0 个，来自 `wx-title`，≤64 字），点正文区（第 1 个），`keyboard.paste({text, html})` 原生富文本粘贴。
4. 等「内容结构检测」弹窗（若有）并点「继续插入」。
5. 把副标题写进摘要栏 `textarea#js_description`（来自 `wx-subtitle`；读回校验一致才继续；无副标题则跳过）。
6. 若传了 `coverPath`：点封面格 →「从图片库选择」→ 弹窗「选择图片」→ 用弹窗的上传控件上传封面文件 → 等新图出现在列表首位 → 点它 →「下一步」→「确认」（裁剪页 2.35:1 / 1:1 用默认裁切）→ 读回封面格背景图（mmbiz URL）确认生效。
7. 校验正文（字数、图片），点「保存为草稿」，等到页面出现保存证据（「已保存」/历史版本「手动保存」）。
8. `task.finish({ keep: [editorLabel] })`，编辑器标签留给用户预览；打印结果 JSON：
   `{spaceName, editorPage, title, chars, images, imagesLoaded, structureDialog, widthFlagged, digestFilled, digestChars, digestNote, coverSet, coverUrl, coverNote, saved}`。

## 第 3 步：汇报

- 草稿已保存到 公众号后台 → 内容管理 → 草稿箱（标题、字数、图片 n/n、是否出现宽度提示）。
- 标题栏已填主标题、摘要栏已填副标题（看 `digestFilled: true`）；正文里已没有原来的眉题/大标题/副标题/分隔条块。
- 首图已随正文带进草稿（正文第一张图，来自 `assets/header.jpg`）；若用了 `--no-header` 要说明。
- 封面：传了 `coverPath` 就看 `coverSet: true` + `coverUrl`（封面格已显示、草稿卡片有封面缩略图、预览页 `og:image` 一致）；没传就说“封面仍为空，需手工补”（发表必填，图仍用 `wechat-cover-design` 产出）。
- 发表前仍需人工：**文末占位**（如「往期文章标题 1/2/3」）是否已替换、**手机预览**（「内容结构检测」常把带 `min-width` 的宽表格标为宽度风险，那是设计成横向滚动的，提醒预览确认即可）。
- 编辑器标签已留在浏览器里。

## 失败与边界

| 现象 | 处理 |
|---|---|
| `--probe` 报 40164 + IP | 把报错里的 IP 加进开发者平台「API IP白名单」（管理员扫码），再跑 |
| 40013 / 40125 | AppID 错 / AppSecret 错或已被重置 → 更新 config.json |
| 48001 | 公众号没有 uploadimg 权限 → 回退占位图模式，按复制页逐张补图 |
| 40009 | 单张图 ≥1MB → 压缩后重跑 |
| 粘贴后正文没变（仍「从这里开始写正文」） | 焦点不在正文或「继续插入」没点到；模块会 handOff 并抛错，检查后重跑；不要盲重试出第二条草稿 |
| `digestFilled: false` / 摘要栏写入失败 | 编辑器改版找不到 `#js_description` 或读回不一致；模块会 handOff 并抛错，检查 DOM 后重跑；`digestNote` 会写 `editor has no #js_description` 或 `no subtitle` |
| 封面区没找到「从图片库选择」/「选择图片」弹窗没出现 | 编辑器改版；模块会 handOff 并抛错，看 `references/delivery-notes.md` 的选择器后重跑 |
| 封面图上传后列表没多出新图 | 文件格式/大小被拒或上传失败；模块会 handOff 并抛错，换 jpg/png 或压缩后重跑。1584×672 的 PNG 约 1MB 也可（封面走图片库上传，不走 uploadimg 的 1MB 限制） |
| 封面图选中后「下一步」没亮 / 没出现「确认」 | 选图点击没生效（要用快照 ref 的真实点击，不能用 CSS 点缩略图）；模块会 handOff 并抛错，检查后重跑 |
| `coverSet: true` 但草稿卡片没封面 | 用重开草稿或预览页 `og:image` 复核；不一致就手工补封面 |
| 「内容结构检测」不出现 | 直接继续（说明没有风险项） |
| 保存后没有「已保存」 | 可能要求补封面 / 登录过期；模块会 handOff 并抛错，编辑器标签留给用户 |
| 已有同名 task space | `spaceName` 换一个（默认带时间戳） |
| 没登录公众号后台 | 模块会 handOff 并抛错；用户扫码后重跑同一 driver |
| 接口配额类错误 | uploadimg 有次数限制；同图命中缓存不重复消耗；过限额就等次日或用占位图模式 |

## 不要做

- 不要把 AppSecret 打印进对话、日志或提交进任何仓库。
- 不要用 Playwright / computer use 操作公众号后台（登录态在 ego-browser 里）。
- 不要改用 `draft/add` + 截断正文：2 万字符上限会砍掉文章，样式也会被删。
- 用户未确认“旧 AppSecret 没人用”前不要擅自重置 AppSecret；重置不可逆。
- `config.json`、`token_*.json`、`image_cache_*.json` 留在 `%USERPROFILE%\.config\wechat-mp\`，不要放进文章目录或 skill 目录。

## 文件

- `assets/header.jpg` — 固定首图横幅（1080×462），第 1 步自动置顶
- `scripts/wechat_copy_safe.py` — 主副标题提取 + 删除文章头部块 + 安全结构转换 + 固定首图置顶 + 图片上传图床 + 复制页生成（`--probe` / `--no-upload` / `--no-header` / `--out-dir` / `--config`；`WECHAT_API_BASE` 可指向 mock）
- `scripts/paste_into_draft.mjs` — ego-browser「复制全文 → 新建图文 → 填标题 → 粘贴 → 继续插入 → 填摘要 → 上传并设置封面（`coverPath`）→ 保存为草稿」模块
- `scripts/test_wechat_copy_safe.py` — 无网络自检（mock token / uploadimg / 40164）
- `references/delivery-notes.md` — 接口细节、实测记录、选择器说明
