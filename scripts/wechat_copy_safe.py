#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Make a rendered .wechat.html safe to paste into the WeChat Official Account editor.

Why: the mp.weixin.qq.com editor mangles the structure produced by the renderer:
  - flex/grid containers -> misaligned columns (section::before/::after ghosts)
  - <p>/<h1>/<h2>/<ul>/<ol>/<li>/<header>/<figure>/<div> get default styles injected
  - empty decorative <span> nodes are deleted by ProseMirror
  - base64 <img> data URIs are stripped on paste

What this script does:
  1. rewrites the article into <section>/<table> only (inline styles kept)
  2. pulls the main title / subtitle out of the article's <header> block
     (they belong in the editor's title + digest fields) and removes that
     block from the body; the copy page carries them as wx-title / wx-subtitle
  3. prepends the fixed header banner (assets/header.jpg) as the first block
     unless --no-header is given
  4. (with WeChat credentials) uploads every embedded base64 image through
     cgi-bin/media/uploadimg and writes the returned mmbiz.qpic.cn URLs back
  5. emits a one-click "安全复制页" whose 复制全文 puts clean rich text on the
     clipboard (and, when uploaded, images that the editor accepts)

Without credentials (or with --no-upload) it still emits the safe copy page,
using labelled image placeholders + per-image "copy image" buttons instead.

Credentials: %USERPROFILE%\\.config\\wechat-mp\\config.json
  {"appid": "wx...", "appsecret": "..."}
or env vars WECHAT_APPID / WECHAT_APPSECRET. `--probe` only checks token+IP.

Usage:
  python wechat_copy_safe.py <article.wechat.html>
  python wechat_copy_safe.py <article.wechat.html> --probe
  python wechat_copy_safe.py <article.wechat.html> --no-upload
  python wechat_copy_safe.py <article.wechat.html> --no-header
"""
from __future__ import annotations

import base64
import copy
import hashlib
import html
import json
import os
import re
import sys
import time
from collections import OrderedDict
from pathlib import Path

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

NBSP = "\u00a0"
BAD_TAGS = {
    "header", "main", "footer", "figure", "figcaption", "article", "aside", "nav",
    "div", "p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li",
    "blockquote", "style", "script", "link", "iframe", "thead", "tbody",
}
def api_base() -> str:
    return os.environ.get("WECHAT_API_BASE", "https://api.weixin.qq.com").rstrip("/")


def config_dir() -> Path:
    return Path(os.environ.get("WECHAT_MP_CONFIG_DIR", Path.home() / ".config" / "wechat-mp"))


def config_path() -> Path:
    return config_dir() / "config.json"


HEADER_IMAGE = Path(__file__).resolve().parent.parent / "assets" / "header.jpg"


# --------------------------------------------------------------------------- #
# style helpers
# --------------------------------------------------------------------------- #
def parse_style(style: str) -> "OrderedDict[str, str]":
    out: "OrderedDict[str, str]" = OrderedDict()
    for part in (style or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def dump_style(d: "OrderedDict[str, str]") -> str:
    return ";".join(f"{k}:{v}" for k, v in d.items() if v != "") + (";" if d else "")


def new_tag(soup, name, style=None, text=None):
    t = soup.new_tag(name)
    if style:
        t["style"] = style
    if text is not None:
        t.append(NavigableString(text))
    return t


# --------------------------------------------------------------------------- #
# structure rewriting
# --------------------------------------------------------------------------- #
def fix_heading_h2(soup, h2):
    span = soup.new_tag("span")
    span["style"] = h2.get("style", "")
    for child in list(h2.contents):
        span.append(child.extract())
    sec = soup.new_tag("section")
    sec["style"] = "margin:0;text-indent:0em;"
    sec.append(span)
    h2.replace_with(sec)


def fix_paragraph(p):
    p.name = "section"
    d = parse_style(p.get("style"))
    d.setdefault("text-indent", "0em")
    p["style"] = dump_style(d)


def bar_section(soup, width, height, bg):
    return new_tag(soup, "section",
        style=(f"width:{width}px;height:{height}px;background:{bg};"
               "font-size:0;line-height:0;overflow:hidden;"), text=NBSP)


def bar_td(soup, inner, td_extra=""):
    td = soup.new_tag("td")
    td["style"] = ("padding:0;border:none;vertical-align:middle;"
                   "background-color:transparent;" + td_extra)
    td.append(inner)
    return td


def spacer_td(soup, width):
    return bar_td(soup, new_tag(soup, "section",
        style=f"width:{width}px;height:0;font-size:0;line-height:0;", text=NBSP),
        td_extra=f"width:{width}px;")


def flex_bar_row_to_table(soup, el):
    st = parse_style(el.get("style"))
    table = soup.new_tag("table")
    table["style"] = ("width:100%;max-width:100%;border-collapse:collapse;border:0 none;"
                      "padding:0;background-color:transparent;table-layout:auto;"
                      f"margin:0;margin-top:{st.get('margin-top', '0')};")
    tr = soup.new_tag("tr")
    tr.append(bar_td(soup, bar_section(soup, 72, 5, "#ffd400"), "width:72px;"))
    tr.append(spacer_td(soup, 4))
    tr.append(bar_td(soup, bar_section(soup, 14, 5, "#1554c0"), "width:14px;"))
    tr.append(spacer_td(soup, 4))
    line = new_tag(soup, "section",
        style="height:1px;background:#dce6f5;font-size:0;line-height:0;overflow:hidden;",
        text=NBSP)
    tr.append(bar_td(soup, line))
    table.append(tr)
    el.replace_with(table)


def flex_divider_to_table(soup, el, kids):
    st = parse_style(el.get("style"))
    widths = []
    for k in kids:
        d = parse_style(k.get("style"))
        m = re.match(r"(\d+)px", d.get("width", ""))
        widths.append(int(m.group(1)) if m else 12)
    total = sum(widths) + 4 * (len(kids) - 1)
    table = soup.new_tag("table")
    table["style"] = (f"width:{total}px;border-collapse:collapse;border:0 none;padding:0;"
                      "background-color:transparent;table-layout:fixed;"
                      f"margin:{st.get('margin-top', '0')} auto 0;")
    tr = soup.new_tag("tr")
    for i, k in enumerate(kids):
        d = parse_style(k.get("style"))
        w = widths[i]
        h = int(re.match(r"(\d+)px", d.get("height", "3px")).group(1))
        bg = d.get("background", "#1554c0")
        if i:
            tr.append(spacer_td(soup, 4))
        tr.append(bar_td(soup, bar_section(soup, w, h, bg), f"width:{w}px;"))
    table.append(tr)
    el.replace_with(table)


def flex_text_row_to_inline(soup, el, kids):
    st = parse_style(el.get("style"))
    for k in ("display", "align-items", "gap"):
        st.pop(k, None)
    el["style"] = dump_style(st)
    for i, k in enumerate(kids):
        d = parse_style(k.get("style"))
        d.setdefault("display", "inline-block")
        d["vertical-align"] = "middle"
        if i < len(kids) - 1:
            d["margin-right"] = "9px"
        k["style"] = dump_style(d)


def convert_list(soup, lst):
    ordered = lst.name == "ol"
    table = soup.new_tag("table")
    table["style"] = ("width:100%;max-width:100%;border-collapse:collapse;border:0 none;"
                      "margin:22px 0;padding:0;background-color:transparent;table-layout:auto;")
    for li in lst.find_all("li", recursive=False):
        spans = li.find_all("span", recursive=False)
        badge, text = spans[0], spans[1]
        tr = soup.new_tag("tr")
        td_badge = soup.new_tag("td")
        if ordered:
            td_badge["style"] = ("width:28px;padding:7px 0 0 0;vertical-align:top;"
                                 "border:none;background-color:transparent;text-indent:0em;")
            td_badge.append(badge.extract())
        else:
            td_badge["style"] = ("width:9px;padding:7px 0 0 0;vertical-align:top;"
                                 "border:none;background-color:transparent;text-indent:0em;")
            bd = parse_style(badge.get("style"))
            td_badge.append(new_tag(soup, "section",
                style=(f"width:{bd.get('width', '9px')};height:{bd.get('height', '9px')};"
                       f"margin-top:{bd.get('margin-top', '0')};"
                       f"background:{bd.get('background', '#1554c0')};"
                       "font-size:0;line-height:0;overflow:hidden;"), text=NBSP))
        tr.append(td_badge)
        td_text = soup.new_tag("td")
        td_text["style"] = ("padding:7px 0 7px 11px;vertical-align:top;border:none;"
                            "background-color:transparent;text-indent:0em;text-align:left;"
                            "font-size:16px;line-height:1.82;color:#171717;")
        td_text.append(text.extract())
        tr.append(td_text)
        table.append(tr)
    lst.replace_with(table)


def transform_article(soup):
    body = soup.body
    for c in list(body.find_all(string=lambda s: isinstance(s, Comment))):
        c.extract()

    for h2 in list(body.find_all("h2")):
        fix_heading_h2(soup, h2)
    for h1 in list(body.find_all("h1")):
        h1.name = "section"
        d = parse_style(h1.get("style"))
        d.setdefault("text-indent", "0em")
        h1["style"] = dump_style(d)
    for p in list(body.find_all("p")):
        fix_paragraph(p)
    for lst in list(body.find_all(["ul", "ol"])):
        convert_list(soup, lst)
    for name in ("header", "main", "footer", "figure", "figcaption", "div"):
        for t in list(body.find_all(name)):
            t.name = "section"

    for el in list(body.find_all(style=lambda s: s and "display:flex" in s)):
        kids = [c for c in el.children if isinstance(c, Tag)]
        if any("flex:1" in (k.get("style") or "") for k in kids):
            flex_bar_row_to_table(soup, el)
        elif kids and all((not k.get_text(strip=True)) and "background" in (k.get("style") or "")
                          for k in kids):
            flex_divider_to_table(soup, el, kids)
        else:
            flex_text_row_to_inline(soup, el, kids)

    for th in list(body.find_all("th")):
        d = parse_style(th.get("style"))
        d.setdefault("font-weight", "700")
        d.setdefault("text-align", "left")
        d.setdefault("text-indent", "0em")
        th["style"] = dump_style(d)
        th.name = "td"

    for td in body.find_all("td"):
        d = parse_style(td.get("style"))
        d.setdefault("text-indent", "0em")
        td["style"] = dump_style(d)

    for img in list(body.find_all("img")):
        if img.get("data-qr-code") == "true":
            img["data-img-kind"] = "qr"
            continue
        d = parse_style(img.get("style"))
        border = d.get("border")
        border_bottom = d.get("border-bottom")
        d.pop("border", None)
        d.pop("border-bottom", None)
        img["style"] = dump_style(d)
        img["data-img-kind"] = "figure"
        wrapper = soup.new_tag("section")
        wrapper["style"] = (f"border:{border};border-bottom:{border_bottom};"
                            "box-sizing:border-box;line-height:0;overflow:hidden;")
        img.replace_with(wrapper)
        wrapper.append(img)

    for t in body.find_all(True):
        for attr in list(t.attrs):
            if attr in ("id", "class") or (attr.startswith("data-") and attr != "data-img-kind"):
                del t[attr]

    root = soup.new_tag("section")
    root["style"] = ("max-width:677px;margin:0 auto;padding:0;background:#ffffff;color:#171717;"
                     "line-height:1.85;font-size:16px;text-indent:0em;text-align:left;")
    for child in list(body.contents):
        if isinstance(child, Tag) or (isinstance(child, NavigableString) and child.strip()):
            root.append(child.extract())
    body.append(root)
    return root


def extract_header(soup):
    """Pull title/subtitle out of the article <header> and drop that block."""
    body = soup.body
    wx_title, wx_subtitle = "", ""
    header = body.find("header") if body else None
    if header is not None:
        h1 = header.find("h1")
        if h1 is not None:
            wx_title = h1.get_text(" ", strip=True)
        p = header.find("p")
        if p is not None:
            wx_subtitle = p.get_text(" ", strip=True)
        header.decompose()
    if not wx_title and body is not None:
        h1 = body.find("h1")
        if h1 is not None:
            wx_title = h1.get_text(" ", strip=True)
    return wx_title, wx_subtitle


def prepend_header(soup, root, header_path=HEADER_IMAGE):
    """Insert the fixed brand banner as the first block of the article."""
    header_path = Path(header_path)
    if not header_path.exists():
        return False
    mime = "image/png" if header_path.suffix.lower() == ".png" else "image/jpeg"
    b64 = base64.b64encode(header_path.read_bytes()).decode("ascii")
    wrap = soup.new_tag("section")
    wrap["style"] = "margin:0 0 16px;box-sizing:border-box;line-height:0;overflow:hidden;"
    img = soup.new_tag("img")
    img["src"] = f"data:{mime};base64,{b64}"
    img["alt"] = "固定首图"
    img["data-img-kind"] = "figure"
    img["style"] = "display:block;width:100%;max-width:100%;height:auto;"
    wrap.append(img)
    root.insert(0, wrap)
    return True


def validate(root, copy_mode=False, label=""):
    html = str(root)
    squash = html.replace(" ", "")
    assert "display:flex" not in squash and "display:grid" not in squash, label + ": flex/grid left"
    for t in root.find_all(True):
        assert t.name not in BAD_TAGS, f"{label}: forbidden tag <{t.name}>"
        assert "class" not in t.attrs and "id" not in t.attrs, f"{label}: class/id left"
    for sp in root.find_all("span"):
        if not sp.get_text().strip() and not sp.find("img") and not sp.find("svg"):
            raise AssertionError(f"{label}: empty span {str(sp)[:120]}")
    assert "<!--" not in html, label + ": comment left"
    assert "font-family" not in html, label + ": font-family left"
    if copy_mode and not root.find("img"):
        assert "base64" not in html and "data:image" not in html, label + ": base64 image left"


# --------------------------------------------------------------------------- #
# WeChat API
# --------------------------------------------------------------------------- #
class WeChatError(RuntimeError):
    pass


def load_config(path: Path | None = None):
    appid = os.environ.get("WECHAT_APPID", "").strip()
    secret = os.environ.get("WECHAT_APPSECRET", "").strip()
    cfg_path = path or config_path()
    if (not appid or not secret) and cfg_path.exists():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        appid = appid or str(cfg.get("appid", "")).strip()
        secret = secret or str(cfg.get("appsecret", "")).strip()
    return appid, secret


def token_cache_path(appid):
    return config_dir() / f"token_{appid}.json"


def image_cache_path(appid):
    return config_dir() / f"image_cache_{appid}.json"


def friendly_error(errcode, errmsg):
    ip = re.search(r"\d+\.\d+\.\d+\.\d+", errmsg or "")
    if errcode == 40164 or "not in whitelist" in (errmsg or ""):
        hint = f"（当前公网 IP：{ip.group(0)}）" if ip else ""
        return (f"IP 不在公众号白名单{hint}：到 公众号后台 → 设置与开发 → 基本配置 → IP白名单 添加后重试")
    if errcode == 40013:
        return "AppID 无效：请核对 公众号后台 → 设置与开发 → 基本配置 的 AppID"
    if errcode == 40125:
        return "AppSecret 无效（可能被重置过）：请到公众号后台重置后更新 config.json"
    if errcode == 48001:
        return "该公众号没有此接口权限（api unauthorized）"
    if errcode == 40009:
        return "图片大小超限（uploadimg 要求单张 <1MB）"
    return f"WeChat API 错误 {errcode}: {errmsg}"


_CREDENTIAL_PARAM_RE = re.compile(r"\b(secret|access_token)=[^&\s'\")\]]+")


def redact(text) -> str:
    return _CREDENTIAL_PARAM_RE.sub(r"\1=***", str(text))


def wechat_get(path, params, timeout=30):
    import requests
    try:
        r = requests.get(api_base() + path, params=params, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        raise WeChatError(f"WeChat 请求失败：{redact(exc)}") from None


def get_access_token(appid, secret, force=False):
    cache = token_cache_path(appid)
    if not force and cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("appid") == appid and data.get("expires_at", 0) > time.time() + 300:
                return data["access_token"]
        except Exception:
            pass
    j = wechat_get("/cgi-bin/token",
                   {"grant_type": "client_credential", "appid": appid, "secret": secret})
    if j.get("errcode"):
        raise WeChatError(friendly_error(j.get("errcode"), j.get("errmsg")))
    token = j["access_token"]
    config_dir().mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({
        "appid": appid, "access_token": token,
        "expires_at": int(time.time()) + int(j.get("expires_in", 7200)),
    }), encoding="utf-8")
    return token


def guess_mime(data: bytes):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    return "image/jpeg", "jpg"


def upload_image_bytes(token, data: bytes):
    import requests
    mime, ext = guess_mime(data)
    try:
        r = requests.post(
            api_base() + "/cgi-bin/media/uploadimg",
            params={"access_token": token},
            files={"media": (f"img.{ext}", data, mime)},
            timeout=60,
        )
        r.raise_for_status()
        j = r.json()
    except Exception as exc:
        raise WeChatError(f"uploadimg 请求失败：{redact(exc)}") from None
    if j.get("errcode"):
        raise WeChatError(friendly_error(j.get("errcode"), j.get("errmsg")))
    url = j.get("url")
    if not url:
        raise WeChatError(f"uploadimg 返回异常：{j}")
    return url


def load_image_cache(appid):
    p = image_cache_path(appid)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_image_cache(appid, cache):
    config_dir().mkdir(parents=True, exist_ok=True)
    items = sorted(cache.items(), key=lambda kv: kv[1].get("ts", 0))[-300:]
    image_cache_path(appid).write_text(json.dumps(dict(items), ensure_ascii=False), encoding="utf-8")


def decode_data_uri(src):
    m = re.match(r"data:(image/[\w.+-]+);base64,(.+)$", src or "", re.S)
    if not m:
        return None
    return m.group(1), base64.b64decode(m.group(2))


def upload_article_images(root, appid, secret, log=print):
    """Replace base64 img src with WeChat-hosted URLs. Returns (changed, failed)."""
    imgs = root.find_all("img")
    pending = []
    for img in imgs:
        src = img.get("src", "")
        if "mmbiz.qpic.cn" in src or src.startswith("https://mmbiz"):
            continue
        dec = decode_data_uri(src)
        if not dec:
            pending.append((img, src, None))
        else:
            pending.append((img, src, dec[1]))
    if not pending:
        return len(imgs), 0
    token = get_access_token(appid, secret)
    cache = load_image_cache(appid)
    changed, failed = 0, 0
    for img, src, data in pending:
        if data is None:
            failed += 1
            log(f"[warn] 非 base64 图片，跳过：{src[:80]}")
            continue
        sha = hashlib.sha1(data).hexdigest()
        entry = cache.get(sha)
        if entry and entry.get("url"):
            img["src"] = entry["url"]
            changed += 1
            continue
        try:
            url = upload_image_bytes(token, data)
        except WeChatError as exc:
            msg = str(exc)
            if "40001" in msg or "42001" in msg or "invalid credential" in msg.lower():
                token = get_access_token(appid, secret, force=True)
                try:
                    url = upload_image_bytes(token, data)
                except WeChatError as exc2:
                    failed += 1
                    log(f"[fail] 上传失败：{exc2}")
                    continue
            else:
                failed += 1
                log(f"[fail] 上传失败：{msg}")
                continue
        cache[sha] = {"url": url, "ts": int(time.time()), "bytes": len(data)}
        img["src"] = url
        changed += 1
        log(f"[ok] 已上传 {img.get('alt', '')[:18] or 'image'} -> {url[:72]}...")
    save_image_cache(appid, cache)
    return changed, failed


# --------------------------------------------------------------------------- #
# copy versions & page
# --------------------------------------------------------------------------- #
def make_placeholder_version(soup, root):
    clone = copy.deepcopy(root)
    for img in clone.find_all("img"):
        alt = img.get("alt", "")
        label = alt.split("：")[0] if "：" in alt else (alt or "图片")
        if img.get("data-img-kind") == "qr":
            ph = new_tag(soup, "section",
                style="margin:0 auto;width:144px;text-align:center;font-size:12px;"
                      "line-height:1.6;color:#8a93a3;", text="［二维码位］粘贴")
            img.replace_with(ph)
        else:
            wrapper = img.parent
            style = wrapper.get("style", "").replace("line-height:0;", "") if wrapper else ""
            ph = new_tag(soup, "section", style=style +
                "text-align:center;font-size:13px;line-height:1.8;color:#8a93a3;",
                text=f"［{label} 图片位］复制本页图片后，选中本行文字按 Ctrl+V 粘贴")
            if wrapper is not None and wrapper.name == "section" and wrapper.find("img"):
                wrapper.replace_with(ph)
            else:
                img.replace_with(ph)
    for t in clone.find_all(True):
        t.attrs.pop("data-img-kind", None)
    return clone


PAGE_CSS = """
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; }
  body { background: #eef2f8; color: #171717; font-family: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif; }
  .studio-bar { position: sticky; top: 0; z-index: 99; background: #10233f; color: #fff; padding: 14px 18px; box-shadow: 0 2px 10px rgba(0,0,0,.18); }
  .studio-bar h1 { margin: 0 0 6px; font-size: 17px; letter-spacing: .02em; }
  .studio-bar p { margin: 0 0 10px; font-size: 13px; line-height: 1.7; color: #cfe0f5; }
  .studio-bar b { color: #ffd400; }
  .studio-bar button { border: 0; border-radius: 8px; padding: 10px 16px; font-size: 14px; font-weight: 700; cursor: pointer; background: #ffd400; color: #10233f; }
  .tip { max-width: 677px; margin: 14px auto 6px; padding: 0 14px; font-size: 12.5px; line-height: 1.7; color: #4b5563; }
  .stage-wrap { max-width: 677px; margin: 0 auto 40px; background: #ffffff; padding: 0 0 30px; box-shadow: 0 2px 18px rgba(20,40,70,.10); }
  .img-copy { position: absolute; top: 8px; right: 8px; z-index: 9; border: 0; border-radius: 6px; padding: 6px 10px; font-size: 12px; font-weight: 700; cursor: pointer; background: #10233f; color: #ffd400; opacity: .92; }
  .toast { position: fixed; left: 50%; bottom: 26px; transform: translateX(-50%); background: #10233f; color: #fff; padding: 10px 18px; border-radius: 999px; font-size: 13px; z-index: 999; display: none; }
"""

PAGE_JS = r"""
(function () {
  const stage = document.getElementById('stage');
  const tpl = document.getElementById('copy-src');
  const toastEl = document.getElementById('toast');
  let toastTimer = null;
  function toast(msg) {
    toastEl.textContent = msg;
    toastEl.style.display = 'block';
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastEl.style.display = 'none'; }, 2800);
  }
  function copyRichText() {
    const html = tpl.innerHTML.trim();
    const text = tpl.textContent.replace(/\s+/g, ' ').trim();
    let handled = false;
    const onCopy = function (e) {
      e.clipboardData.setData('text/html', html);
      e.clipboardData.setData('text/plain', text);
      e.preventDefault();
      handled = true;
    };
    document.addEventListener('copy', onCopy, true);
    const sentinel = document.getElementById('copy-sentinel');
    const sel = window.getSelection();
    sel.removeAllRanges();
    const range = document.createRange();
    range.selectNodeContents(sentinel);
    sel.addRange(range);
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
    sel.removeAllRanges();
    document.removeEventListener('copy', onCopy, true);
    if (!ok || !handled) {
      if (navigator.clipboard && window.ClipboardItem) {
        return navigator.clipboard.write([new ClipboardItem({
          'text/html': new Blob([html], { type: 'text/html' }),
          'text/plain': new Blob([text], { type: 'text/plain' })
        })]).then(function () { toast('已复制全文（安全版）'); });
      }
      return Promise.reject(new Error('copy failed'));
    }
    toast('已复制全文（安全版）→ 去公众号正文 Ctrl+V');
    return Promise.resolve();
  }
  document.getElementById('copyAll').addEventListener('click', function () {
    copyRichText().catch(function () {
      toast('复制失败：请换用 Edge/Chrome 打开本页再试');
    });
  });
  function blobToPng(blob) {
    return new Promise(function (resolve, reject) {
      const img = new Image();
      const url = URL.createObjectURL(blob);
      img.onload = function () {
        const canvas = document.createElement('canvas');
        canvas.width = img.naturalWidth; canvas.height = img.naturalHeight;
        canvas.getContext('2d').drawImage(img, 0, 0);
        URL.revokeObjectURL(url);
        canvas.toBlob(function (png) { png ? resolve(png) : reject(new Error('canvas')); }, 'image/png');
      };
      img.onerror = function () { URL.revokeObjectURL(url); reject(new Error('decode')); };
      img.src = url;
    });
  }
  function copyImage(img, label, btn) {
    fetch(img.src).then(function (r) { return r.blob(); })
      .then(blobToPng)
      .then(function (png) { return navigator.clipboard.write([new ClipboardItem({ 'image/png': png })]); })
      .then(function () {
        btn.textContent = '已复制 ' + label + ' ✓';
        toast('已复制 ' + label + '：去公众号选中占位文字后 Ctrl+V');
      })
      .catch(function () { toast('自动复制没成功：请在该图片上右键 → “复制图片”'); });
  }
  stage.querySelectorAll('img').forEach(function (img, idx) {
    const alt = img.getAttribute('alt') || '图片';
    const label = (img.getAttribute('data-img-kind') === 'qr' || alt.indexOf('二维码') >= 0)
      ? '二维码'
      : (alt.indexOf('：') > 0 ? alt.split('：')[0] : ('图' + (idx + 1)));
    const host = img.parentElement;
    if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'img-copy';
    btn.textContent = '复制' + label;
    btn.addEventListener('click', function (e) {
      e.preventDefault(); e.stopPropagation(); copyImage(img, label, btn);
    });
    host.appendChild(btn);
  });
})();
"""

PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="wx-title" content="{wx_title}" />
<meta name="wx-subtitle" content="{wx_subtitle}" />
<title>{title}</title>
<style>{css}</style>
</head>
<body>
<div class="studio-bar">
  <h1>{bar_title}</h1>
  <p>{bar_steps}</p>
  <button id="copyAll" type="button">复制全文（安全版）</button>
</div>
<div class="tip">{tip}</div>
<div class="stage-wrap"><div id="stage">{preview}</div></div>
<div id="copy-sentinel" style="position:fixed;left:-9999px;top:0;opacity:0;font-size:1px;">x</div>
<template id="copy-src">{copy_html}</template>
<div id="toast" class="toast"></div>
<script>{js}</script>
</body>
</html>
"""

HOSTED_STEPS = (
    "<b>第 1 步</b> 点「复制全文（安全版）」，到公众号后台正文里 Ctrl+V ——图片已托管到你的公众号图床，会跟着一起过去。<br />"
    "<b>第 2 步</b> 手机预览确认后发布。若个别图片没带过去，点本页图片右上角的<b>复制图N</b>，"
    "再到公众号里选中占位行（或原图片位置）Ctrl+V 即可。"
)
HOSTED_TIP = "下面就是复制后的样子；所有图片已换成微信图床 URL（mmbiz.qpic.cn），粘贴后无需再逐张补图。"
PLACEHOLDER_STEPS = (
    "<b>第 1 步</b> 点「复制全文（安全版）」，到公众号后台正文里 Ctrl+V。<br />"
    "<b>第 2 步</b> 公众号里原来的图片位置会留下「［图N 图片位］」占位行：回到本页点对应图片右上角的<b>复制图N</b>，"
    "再到公众号里选中那行占位文字，Ctrl+V，图片就会替换进去（蓝黄边框还在）。<br />"
    "<b>第 3 步</b> 底部二维码同样处理：本页点「复制二维码」→ 公众号里选中二维码占位行 → Ctrl+V。"
)
PLACEHOLDER_TIP = "下面就是复制后的样子（图片是本页预览；粘贴进公众号后按上面步骤补图）。全文已把公众号会弄乱的 flex 布局、空色块、p/h/li 标签改成安全写法。"


def build_page(title, preview, copy_html, hosted: bool, wx_title: str = "", wx_subtitle: str = ""):
    return PAGE_TEMPLATE.format(
        title=f"公众号安全复制页 · {title}",
        wx_title=html.escape(wx_title, quote=True),
        wx_subtitle=html.escape(wx_subtitle, quote=True),
        css=PAGE_CSS,
        bar_title="公众号安全复制页 · 粘贴到公众号后台不再错位",
        bar_steps=HOSTED_STEPS if hosted else PLACEHOLDER_STEPS,
        tip=HOSTED_TIP if hosted else PLACEHOLDER_TIP,
        preview=str(preview),
        copy_html=str(copy_html),
        js=PAGE_JS,
    )


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="生成公众号安全复制页（可选上传图片到公众号图床）")
    ap.add_argument("input")
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--config", default=None, help="config.json path")
    ap.add_argument("--no-upload", action="store_true", help="skip WeChat image upload")
    ap.add_argument("--no-header", action="store_true", help="do not prepend the fixed header image")
    ap.add_argument("--probe", action="store_true", help="only check AppID/AppSecret/IP whitelist")
    args = ap.parse_args(argv)

    src = Path(args.input).expanduser().resolve()
    if not src.exists():
        print(f"找不到文件：{src}")
        return 2

    appid, secret = load_config(Path(args.config) if args.config else None)

    if args.probe:
        if not appid or not secret:
            print("缺少 AppID/AppSecret：" + str(config_path()))
            return 2
        try:
            get_access_token(appid, secret)
        except WeChatError as exc:
            print("FAIL:", exc)
            return 1
        print(f"OK: AppID {appid[:8]}… 凭据与 IP 白名单均可用")
        return 0

    raw = src.read_text(encoding="utf-8")
    soup = BeautifulSoup(raw, "lxml")
    title = (soup.title.get_text() if soup.title else "").strip() or "公众号安全复制页"
    wx_title, wx_subtitle = extract_header(soup)
    root = transform_article(soup)
    header_added = False if args.no_header else prepend_header(soup, root)

    hosted = False
    upload_note = "未执行图片上传"
    if args.no_upload:
        upload_note = "已按 --no-upload 跳过上传"
    elif not appid or not secret:
        upload_note = f"未找到凭据（{config_path()}），使用占位图模式"
    else:
        try:
            changed, failed = upload_article_images(root, appid, secret)
            if failed:
                upload_note = f"上传失败 {failed} 张，回退占位图模式（请查看上面的失败原因）"
            else:
                hosted = True
                upload_note = f"图片已上传/命中缓存 {changed} 张"
        except WeChatError as exc:
            upload_note = f"上传失败，回退占位图模式：{exc}"
        except Exception as exc:  # network etc.
            upload_note = f"上传异常，回退占位图模式：{redact(exc)}"

    validate(root, copy_mode=False, label="preview")
    if hosted:
        preview_root = root
        copy_root = root
        validate(copy_root, copy_mode=True, label="copy")
    else:
        preview_root = root
        copy_root = make_placeholder_version(soup, root)
        validate(copy_root, copy_mode=True, label="copy")

    outdir = Path(args.out_dir).expanduser().resolve() if args.out_dir else src.parent
    safe_name = src.name.replace(".wechat.html", ".wechat-safe.html")
    if safe_name == src.name:
        safe_name = src.stem + ".wechat-safe.html"
    safe_html = (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8" />\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
        f'<title>{title}</title>\n</head>\n'
        '<body style="max-width:677px;margin:0 auto;padding:0;background:#ffffff;">\n'
        f'{str(preview_root)}\n</body>\n</html>\n'
    )
    (outdir / safe_name).write_text(safe_html, encoding="utf-8")
    page = build_page(title, preview_root, copy_root, hosted, wx_title, wx_subtitle)
    (outdir / "公众号安全复制页.html").write_text(page, encoding="utf-8")

    print(json.dumps({
        "hosted": hosted,
        "note": upload_note,
        "title": wx_title,
        "subtitle": wx_subtitle,
        "header": header_added,
        "images": len(preview_root.find_all("img")),
        "preview": str(outdir / safe_name),
        "copy_page": str(outdir / "公众号安全复制页.html"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
