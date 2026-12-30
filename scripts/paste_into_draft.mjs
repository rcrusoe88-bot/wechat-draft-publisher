// wechat-draft-publisher / paste_into_draft.mjs
// Drive the WeChat Official Account editor with ego-browser:
//   copy-safe page -> 复制全文 -> 新建图文 -> title -> paste rich html ->
//   handle 内容结构检测 -> 保存为草稿 -> verify -> keep editor tab for the user.
//
// Usage (driver file in the current project, NOT in the skill dir):
//   import { pushToDraft } from 'file:///D:/agents-workspace/shared/skills/wechat-draft-publisher/scripts/paste_into_draft.mjs';
//   await pushToDraft({ copyPagePath: 'D:/.../公众号安全复制页.html', spaceName: 'wechat-draft-<slug>' });
//   title / subtitle default to the copy page's wx-title / wx-subtitle metas
//   (extracted from the article <header>); pass them explicitly only to override.
//   coverPath: optional local cover image -> uploaded to the account's 图片库 and
//   set as the article cover (the slot left of 摘要 in 封面和摘要).
//   ego-browser nodejs -e "await import('file:///D:/.../driver.mjs')"

import fs from 'node:fs/promises';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function toFileUrl(p) {
  const norm = String(p).replace(/\\/g, '/');
  return 'file:///' + encodeURI(norm).replace(/#/g, '%23').replace(/\?/g, '%3F');
}

function decodeEntities(s) {
  return s
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&');
}

function metaContent(pageHtml, name) {
  const m = pageHtml.match(new RegExp('<meta\\s+name="' + name + '"\\s+content="([^"]*)"'));
  return m ? decodeEntities(m[1]).trim() : '';
}

function copyHtmlFromPage(pageHtml) {
  const m = pageHtml.match(/<template id="copy-src">([\s\S]*)<\/template>/);
  if (!m) throw new Error('复制页里没有 <template id="copy-src">');
  return m[1];
}

async function bodyText(page) {
  return await page.evaluate(() => document.body.innerText);
}

async function readCover(editor) {
  return await editor.evaluate(() => {
    const prev = document.querySelector('.js_cover_preview_new');
    if (!prev || !prev.offsetParent) return { visible: false, url: '' };
    const bg = getComputedStyle(prev).backgroundImage || '';
    const m = bg.match(/url\(["']?([^"')]+)/);
    return { visible: true, url: m ? m[1] : '' };
  });
}

async function setCover(editor, coverPath, task, pollMs) {
  await editor.evaluate(() => {
    const btn = document.querySelector('#js_cover_area .js_cover_btn_area');
    if (btn) btn.click();
  });
  await sleep(600);
  const opened = await editor.evaluate(() => {
    const a = [...document.querySelectorAll('.js_imagedialog')].find((el) => el.offsetParent);
    if (!a) return false;
    a.click();
    return true;
  });
  if (!opened) {
    await task.handOff();
    throw new Error('封面区没找到「从图片库选择」入口（页面可能改版）：编辑器标签已留给用户');
  }

  let dialog = false;
  for (let t = 0; t < 20 && !dialog; t++) {
    await sleep(pollMs);
    dialog = await editor.evaluate(() =>
      [...document.querySelectorAll('.weui-desktop-dialog')].some((d) => d.offsetParent && /选择图片/.test(d.innerText)));
  }
  if (!dialog) {
    await task.handOff();
    throw new Error('「选择图片」弹窗没出现：编辑器标签已留给用户');
  }

  const before = await editor.evaluate(() => document.querySelectorAll('.weui-desktop-img-picker__item').length);
  await editor.setInputFiles('.weui-desktop-dialog .js_upload_btn_container input[type=file]', [coverPath]);

  let uploaded = false;
  for (let t = 0; t < 40 && !uploaded; t++) {
    await sleep(pollMs);
    uploaded = await editor.evaluate((n) => document.querySelectorAll('.weui-desktop-img-picker__item').length > n, before);
  }
  if (!uploaded) {
    await task.handOff();
    throw new Error('封面图上传图片库后没出现在列表里：编辑器标签已留给用户，请检查文件格式/大小后重跑');
  }

  const stem = String(coverPath).replace(/\\/g, '/').split('/').pop().replace(/\.[^.]+$/, '');
  const libSnap = await editor.snapshot({ scope: 'full_page' });
  const libLines = libSnap.split('\n');
  const hit = libLines.findIndex((l) => l.includes(stem));
  let itemRef = null;
  if (hit >= 0) {
    for (let k = hit; k >= Math.max(0, hit - 3); k--) {
      const mm = libLines[k].match(/@(\d+)/);
      if (mm) { itemRef = mm[1]; break; }
    }
  }
  if (!itemRef) {
    await task.handOff();
    throw new Error('图片库里没找到刚上传的封面图（' + stem + '）：编辑器标签已留给用户，请检查后重跑');
  }
  await editor.click('@' + itemRef);

  let nextEnabled = false;
  for (let t = 0; t < 20 && !nextEnabled; t++) {
    await sleep(pollMs);
    nextEnabled = await editor.evaluate(() => {
      const b = [...document.querySelectorAll('button')].find((x) => x.offsetParent && x.innerText.trim() === '下一步');
      return !!b && !b.className.includes('disabled') && !b.disabled;
    });
  }
  if (!nextEnabled) {
    await task.handOff();
    throw new Error('封面图选中后「下一步」没亮：编辑器标签已留给用户，请检查后重跑');
  }
  await editor.click('role:button[name="下一步"]');

  let confirmVisible = false;
  for (let t = 0; t < 20 && !confirmVisible; t++) {
    await sleep(pollMs);
    confirmVisible = await editor.evaluate(() =>
      [...document.querySelectorAll('button')].some((b) => b.offsetParent && b.innerText.trim() === '确认'));
  }
  if (!confirmVisible) {
    await task.handOff();
    throw new Error('封面裁剪页没出现「确认」：编辑器标签已留给用户，请检查后重跑');
  }
  await editor.click('role:button[name="确认"]');

  let cover = { visible: false, url: '' };
  for (let t = 0; t < 20; t++) {
    await sleep(pollMs);
    cover = await readCover(editor);
    const dlgOpen = await editor.evaluate(() =>
      [...document.querySelectorAll('.weui-desktop-dialog')].some((d) => d.offsetParent && /选择图片|编辑封面/.test(d.innerText)));
    if (cover.visible && !dlgOpen) break;
  }
  if (!cover.visible) {
    await task.handOff();
    throw new Error('点了「确认」但封面格没显示封面图：编辑器标签已留给用户，请检查后重跑');
  }
  return cover;
}

export async function pushToDraft({ copyPagePath, title, subtitle, coverPath, spaceName, pollMs = 500 } = {}) {
  if (!copyPagePath) throw new Error('pushToDraft: copyPagePath is required');
  if (coverPath) {
    try { await fs.access(coverPath); } catch (e) { throw new Error('coverPath 不存在：' + coverPath); }
  }
  const pageHtml = await fs.readFile(copyPagePath, 'utf-8');
  const copyHtml = copyHtmlFromPage(pageHtml);
  if (!title) title = metaContent(pageHtml, 'wx-title');
  if (subtitle === undefined || subtitle === null) subtitle = metaContent(pageHtml, 'wx-subtitle');
  subtitle = String(subtitle || '').trim();
  if (!title) throw new Error('pushToDraft: title is required');
  const titleLen = [...title].length;
  if (titleLen > 64) throw new Error(`标题 ${titleLen} 字，超过公众号 64 字上限`);
  const digestText = [...subtitle].slice(0, 120).join('');

  const text = copyHtml.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
  const name = spaceName || ('wechat-draft-' + Date.now());

  const task = await createTaskSpace(name);
  const page = task.page('p1');

  await page.goto(toFileUrl(copyPagePath));
  await sleep(1800);
  await page.click('#copyAll');
  await sleep(700);
  const toast = await page.evaluate(() => (document.getElementById('toast') || {}).textContent || '');
  if (!toast.includes('已复制')) {
    throw new Error('复制全文没成功（toast: ' + toast + '）：请确认复制页是用本 skill 第 1 步生成的');
  }

  await page.goto('https://mp.weixin.qq.com/');
  await sleep(2500);
  const homeUrl = await page.url();
  if (!homeUrl.includes('/cgi-bin/home')) {
    await task.handOff();
    throw new Error('公众号后台未登录或登录已过期：已把登录页留给用户，用户扫码后请重跑同一 driver');
  }

  const snap = await page.snapshot();
  const lines = snap.split('\n');
  const i = lines.findIndex((l) => l.includes('新的创作'));
  let ref = null;
  if (i >= 0) {
    for (let k = i; k < Math.min(lines.length, i + 25); k++) {
      if (/"文章"/.test(lines[k])) {
        for (let j = k; j >= Math.max(0, k - 3); j--) {
          const mm = lines[j].match(/@(\d+)/);
          if (mm) { ref = mm[1]; break; }
        }
        break;
      }
    }
  }
  if (!ref) throw new Error('没在首页找到「新的创作 → 文章」入口（页面可能改版）');
  await page.click('@' + ref);

  let editor = null;
  for (let t = 0; t < 40 && !editor; t++) {
    await sleep(pollMs);
    const pages = await task.pages();
    for (const p of pages) {
      try {
        const u = await p.url();
        if (u.includes('appmsg_edit_v2')) { editor = p; break; }
      } catch (e) { /* page not ready */ }
    }
  }
  if (!editor) throw new Error('点的不是「新建图文」或编辑器没打开（没等到 appmsg_edit_v2 页面）');

  let ready = false;
  for (let t = 0; t < 40; t++) {
    await sleep(pollMs);
    const n = await editor.evaluate(() => document.querySelectorAll('.ProseMirror').length);
    if (n >= 2) { ready = true; break; }
  }
  if (!ready) throw new Error('编辑器没准备好（找不到标题/正文 ProseMirror）');
  await sleep(800);

  await editor.click('.ProseMirror >> nth=0');
  await sleep(300);
  await editor.keyboard.insertText(title);
  await sleep(400);

  await editor.click('.ProseMirror >> nth=1');
  await sleep(400);
  const focused = await editor.evaluate(() => (document.activeElement && document.activeElement.className || '').toString());
  if (!focused.includes('ProseMirror')) throw new Error('正文区没获得焦点，粘贴中止（当前焦点: ' + focused.slice(0, 40) + '）');

  await editor.keyboard.paste({ text, html: copyHtml });
  await sleep(3000);

  let structureDialog = false;
  let widthFlagged = false;
  for (let t = 0; t < 24; t++) {
    const bt = await bodyText(editor);
    if (bt.includes('内容结构检测')) {
      structureDialog = true;
      widthFlagged = /存在溢出问题|存在风险/.test(bt);
      break;
    }
    await sleep(pollMs);
  }
  if (structureDialog) {
    let clicked = false;
    for (let t = 0; t < 12 && !clicked; t++) {
      try { await editor.click('role:button[name="继续插入"]'); clicked = true; } catch (e) { await sleep(pollMs); }
    }
    if (!clicked) {
      await task.handOff();
      throw new Error('出现「内容结构检测」但没点到「继续插入」：编辑器标签已留给用户，请检查后重跑');
    }
  }

  let stats = null;
  for (let t = 0; t < 60; t++) {
    await sleep(pollMs);
    stats = await editor.evaluate(() => {
      const pms = [...document.querySelectorAll('.ProseMirror')];
      const body = pms[pms.length - 1];
      const imgs = [...body.querySelectorAll('img')].filter((im) => im.getAttribute('src'));
      return {
        textLen: body.innerText.length,
        imgs: imgs.length,
        loaded: imgs.filter((im) => im.complete && im.naturalWidth > 0).length,
      };
    });
    if (stats.textLen > 500) break;
  }
  if (!stats || stats.textLen <= 500) {
    await task.handOff();
    throw new Error('粘贴后正文仍为空：编辑器标签已留给用户，请检查焦点/弹窗后重跑同一 driver');
  }

  let digest = { filled: false, chars: 0, note: '' };
  if (digestText) {
    const hasField = await editor.evaluate(() => !!document.getElementById('js_description'));
    if (!hasField) {
      digest.note = 'editor has no #js_description';
    } else {
      await editor.fill('#js_description', digestText);
      await sleep(400);
      const got = await editor.evaluate(() => (document.getElementById('js_description') || {}).value || '');
      if (got !== digestText) {
        await task.handOff();
        throw new Error('摘要栏写入失败（读回内容不一致）：编辑器标签已留给用户，请检查后重跑');
      }
      digest = { filled: true, chars: [...digestText].length, note: '' };
    }
  } else {
    digest.note = 'no subtitle';
  }

  let cover = { visible: false, url: '' };
  if (coverPath) {
    cover = await setCover(editor, coverPath, task, pollMs);
  }

  await editor.click('text="保存为草稿"');
  let saved = false;
  for (let t = 0; t < 40; t++) {
    await sleep(pollMs);
    const bt = await bodyText(editor);
    if (bt.includes('已保存') || bt.includes('手动保存')) { saved = true; break; }
  }

  const result = {
    spaceName: name,
    editorPage: editor.label,
    title,
    chars: stats.textLen,
    images: stats.imgs,
    imagesLoaded: stats.loaded,
    structureDialog,
    widthFlagged,
    digestFilled: digest.filled,
    digestChars: digest.chars,
    digestNote: digest.note,
    coverSet: cover.visible,
    coverUrl: cover.url,
    coverNote: coverPath ? '' : 'no cover',
    saved,
  };
  console.log(JSON.stringify(result, null, 1));

  if (!saved) {
    await task.handOff();
    throw new Error('点了「保存为草稿」但没看到保存成功（可能要求补封面或登录失效）：编辑器标签已留给用户');
  }

  await task.finish({ keep: [editor.label] });
  return result;
}
