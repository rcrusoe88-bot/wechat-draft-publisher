# 交付与技术细节（wechat-draft-publisher）

## 公众号接口

- `access_token`：`GET https://api.weixin.qq.com/cgi-bin/token?grant_type=client_credential&appid=...&secret=...`（7200s；脚本缓存并提前 5 分钟刷新，40001/42001 强制刷新重试一次）。
- 上传图文内图片：`POST https://api.weixin.qq.com/cgi-bin/media/uploadimg?access_token=...`，multipart 字段名 `media`；仅 jpg/png、单张 <1MB；返回 `{"url":"http://mmbiz.qpic.cn/..."}`。不占素材库名额。
- 新建草稿 `POST /cgi-bin/draft/add`：`content` 必须 **少于 2 万字符**、图片 URL 必须来自 uploadimg、需要封面 `thumb_media_id`（永久素材）。本流程 HTML 约 7 万字符，**不走**该接口。
- IP 白名单：非白名单调用返回 `40164`，`errmsg` 里带出口 IP（脚本会打印并提示）。
- 本地文件：`%USERPROFILE%\.config\wechat-mp\config.json`（appid/appsecret）；`token_<appid>.json`；`image_cache_<appid>.json`（sha1→url，保留最近 300 条）。

## 实测记录（2026-12-30，信使引擎公众号 wx5692d36f314205fd，个人未认证号）

- `media/uploadimg` 在该未认证个人号上可用；9 张图上传成功并写回 mmbiz 链接。
- 固定首图：`assets/header.jpg`（1080×462 远泰生物横幅）由第 1 步默认插在正文第一个 `<section>`，比正文的 header 眉题还靠前；base64 内嵌后与正文图片同一套 uploadimg 上传 + sha1 缓存；`--no-header` 可跳过。
- 主标题/副标题：第 1 步从文章 `<header>` 取 `<h1>`、`<p>` 写进复制页 `<meta name="wx-title|wx-subtitle">`，并把整块 `<header>`（眉题/大标题/副标题/分隔条）从正文删除；`pushToDraft` 读 meta 填标题栏（`.ProseMirror` 第 0 个）和摘要栏（`textarea#js_description`，上限 120 字），`title`/`subtitle` 参数只在覆盖时传。
- 端到端实测（2026-12-30，测试草稿已删除）：`pushToDraft` 返回 `digestFilled: true, digestChars: 13, images: 1, saved: true`；重新打开草稿预览页核对 `og:title` = 主标题、`meta[name=description]` = 副标题、正文仅 1 张首图（1080×462）、`PUNK 微排` 与旧标题文字均不在正文。
- 封面（2026-12-30 实测，测试草稿已删除）：`pushToDraft({..., coverPath})` 走编辑器「封面和摘要」的封面格 →「从图片库选择」→「选择图片」弹窗里用上传控件传本地文件（进的是账号图片库/素材，不是 uploadimg 图床接口——uploadimg 单张 <1MB，用户那张 1584×672 PNG 是 1.03MB，走 uploadimg 会 40009）→ 新图出现在列表首位 → 点它 →「下一步」→「确认」（裁剪页 2.35:1 / 1:1 默认裁切）→ 封面格显示该图。返回 `coverSet: true, coverUrl: https://mmbiz.qpic.cn/sz_mmbiz_jpg/...`；草稿箱卡片出现封面缩略图、草稿预览页 `og:image` 与 `coverUrl` 完全一致。
- 复制页剪贴板 HTML 76,765 字符：9 个 `mmbiz.qpic.cn` img、无 base64 / flex / p / 占位符。
- ego-browser 路径：复制页 `#copyAll` → `mp.weixin.qq.com` 首页「新的创作 → 文章」→ 新标签编辑器（URL 含 `appmsg_edit_v2`）→ 标题 `.ProseMirror nth=0` → 正文 `.ProseMirror nth=1` → `keyboard.paste({text, html})` → 「内容结构检测」弹窗（3 个宽表格被标 width 风险）→ `role:button[name="继续插入"]` → 正文 14,593 字符 / 编辑字数 9,585 / 9 张图加载成功（编辑器另有 9 个空 src 的 `ProseMirror-separator` img）→ `text="保存为草稿"` → 页面出现「已保存」+ 历史版本「手动保存」。
- 保存后草稿出现在 公众号后台 → 内容管理 → 草稿箱；封面为空（发表前必须补）；文末「往期文章标题 1/2/3」为占位需替换。

## DOM 选择器（2026-12 版公众号编辑器；改版时按实际页面调整）

- 首页：snapshot 的「新的创作」段落里找带 `"文章"` 的行，往上 1–3 行取 `@N` ref 点击。
- 编辑器页：`.ProseMirror` 共 2 个 —— 第 0 个标题，第 1 个正文。
- 摘要栏：`textarea#js_description`（`name=digest`，`max-length=120`，在「封面和摘要」设置区的 `#js_description_area` 里）；该 textarea 被上层 div 挡住点不到（`page.click` 超时），用 `page.fill('#js_description', text)` 直接写，读回 `.value` 校验即可，实测保存后摘要生效。
- 封面格：`#js_cover_area .js_cover_btn_area`（空封面时显示「拖拽或选择封面」）→ 可见的 `.js_imagedialog`（「从图片库选择」）→ `.weui-desktop-dialog` 文案「选择图片」→ 弹窗内上传控件 `.weui-desktop-dialog .js_upload_btn_container input[type=file]`（`page.setInputFiles` 传本地封面）→ 等 `.weui-desktop-img-picker__item` 数量变多（新图排第一）→ 用 `page.snapshot({scope:'full_page'})` 找第一项的 `clickable @N` 再 `page.click('@N')`（直接 CSS 点缩略图不生效、该项的 `.click()` 也不选中）→ `role:button[name="下一步"]`（变亮后才能点）→ `role:button[name="确认"]` → 封面生效后 `.js_cover_preview_new` 可见且 `background-image` 是 `mmbiz.qpic.cn` 地址（`getComputedStyle` 读回）。
- 「内容结构检测」按钮：`role:button[name="继续插入"]`。
- 保存按钮：`text="保存为草稿"`；成功证据：页面文本出现「已保存」或「手动保存」。
- 结束：`task.finish({ keep: [editorPageLabel] })`，编辑器标签留给用户。

## 排错速查

- 40164 → 白名单加 IP（管理员扫码）。
- 40013 → AppID 不对；40125 → AppSecret 不对/已重置。
- 48001 → 无 uploadimg 权限，回退占位图模式。
- 40009 → 图片 ≥1MB，压缩源图。
- 粘贴没反应 → 正文区未聚焦（`.ProseMirror` 第 1 个没有 `ProseMirror-focused`）；重新点击后再粘贴。
- 出现「内容结构检测」→ 等弹窗渲染完再点「继续插入」（`role:button[name="继续插入"]`）。
- 没看到「已保存」→ 检查是否弹出了封面/其他要求，或登录失效。
