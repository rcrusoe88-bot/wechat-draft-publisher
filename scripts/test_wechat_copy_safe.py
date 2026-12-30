#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-check for wechat_copy_safe.py (no network, no pytest).

Run: python scripts/test_wechat_copy_safe.py
Covers: structure rewrite invariants, placeholder mode, mocked media/uploadimg
upload + URL write-back, and the 40164 IP-whitelist error message.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bs4 import BeautifulSoup  # noqa: E402

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

FIXTURE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>测试文章</title></head>
<body data-theme="punk" style="max-width:677px;margin:0 auto;padding:0;background:#ffffff;color:#171717;line-height:1.85;">
<header style="padding:0 22px 30px;background:#ffffff;"><div style="display:flex;align-items:center;gap:9px;padding:22px 0 18px;"><span style="display:inline-block;padding:4px 9px;border-radius:999px;background:#ffd400;font-size:12px;font-weight:700;color:#1554c0;">PUNK 微排</span><span style="font-size:11px;font-weight:700;color:#5f6673;">PRACTICAL LAYOUT</span></div><h1 style="margin:0;font-size:29px;line-height:1.42;font-weight:800;color:#1554c0;">测试主标题</h1><p style="margin:12px 0 0;font-size:15px;line-height:1.7;color:#5f6673;">测试副标题</p><div style="display:flex;align-items:center;gap:4px;margin-top:26px;"><span style="display:block;width:72px;height:5px;background:#ffd400;"></span><span style="display:block;width:14px;height:5px;background:#1554c0;"></span><span style="display:block;flex:1;height:1px;background:#dce6f5;"></span></div></header>
<main style="padding:10px 26px 34px;">
<p style="margin:0 0 18px;font-size:16px;line-height:1.9;text-align:justify;color:#222222;">正文第一段。</p>
<section style="margin:46px 0 20px;text-align:center;"><p style="margin:0 0 7px;font-size:12px;font-weight:700;color:#1554c0;">PART 01</p><h2 style="display:inline-block;margin:0;padding-bottom:8px;border-bottom:5px solid #ffd400;font-size:23px;line-height:1.45;font-weight:800;color:#1554c0;">小节标题</h2><div style="display:flex;justify-content:center;gap:4px;margin-top:12px;"><span style="display:block;width:70px;height:3px;background:#1554c0;"></span><span style="display:block;width:12px;height:3px;background:#ffd400;"></span></div></section>
<ul style="margin:22px 0;padding:0;list-style-type:none;"><li style="display:flex;align-items:flex-start;gap:11px;margin:0;padding:7px 0;font-size:16px;line-height:1.82;color:#171717;"><span style="display:block;width:9px;height:9px;margin-top:8px;background:#1554c0;"></span><span style="min-width:0;">列表项一</span></li><li style="display:flex;align-items:flex-start;gap:11px;margin:0;padding:7px 0;font-size:16px;line-height:1.82;color:#171717;"><span style="display:block;width:9px;height:9px;margin-top:8px;background:#1554c0;"></span><span style="min-width:0;">列表项二</span></li></ul>
<ol style="margin:22px 0;padding:0;list-style-type:none;"><li style="display:flex;align-items:flex-start;gap:11px;margin:0;padding:7px 0;font-size:16px;line-height:1.82;color:#171717;"><span style="display:block;min-width:28px;height:26px;line-height:26px;border-radius:5px;background:#1554c0;text-align:center;font-size:13px;font-weight:700;color:#ffffff;">1</span><span style="min-width:0;">参考条目</span></li></ol>
<div style="margin:28px 0;max-width:100%;overflow-x:auto;border:1px solid #dce6f5;"><table style="width:100%;min-width:480px;border-collapse:collapse;table-layout:auto;"><tr><th style="padding:11px 12px;text-align:left;">项目</th><th style="padding:11px 12px;text-align:left;">数值</th></tr><tr><td style="padding:11px 12px;">A</td><td style="padding:11px 12px;">1</td></tr></table></div>
<figure style="margin:28px 0;"><img src="data:image/png;base64,{img1}" alt="图1：示例图" style="display:block;width:100%;max-width:100%;height:auto;border:2px solid #1554c0;border-bottom:6px solid #ffd400;box-sizing:border-box;" /><p style="margin:9px 0 0;font-size:13px;line-height:1.6;text-align:center;color:#5f6673;">图1：示例图</p></figure>
<p style="margin:0 0 18px;font-size:16px;line-height:1.9;text-align:justify;color:#222222;">结尾段。</p>
</main>
<footer style="padding:36px 22px 42px;background:#ffffff;"><!-- comment --><img data-qr-code="true" src="data:image/png;base64,{img2}" alt="公众号二维码" style="display:block;width:144px;height:144px;margin:18px auto 0;object-fit:contain;" /></footer>
</body></html>"""


def make_fixture(path: Path):
    b64 = base64.b64encode(PNG).decode()
    path.write_text(FIXTURE.format(img1=b64, img2=b64), encoding="utf-8")


class MockHandler(BaseHTTPRequestHandler):
    uploads = []
    token_calls = []

    def log_message(self, *args):
        pass

    def _send(self, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.token_calls.append(self.path)
        if "appid=wxbad" in self.path:
            self._send({"errcode": 40164, "errmsg": "invalid ip 203.0.113.9, not in whitelist hint"})
        elif "/cgi-bin/token" in self.path:
            self._send({"access_token": "MOCKTOKEN", "expires_in": 7200})
        else:
            self._send({"errcode": 404, "errmsg": "unknown"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        MockHandler.uploads.append({"path": self.path, "ctype": self.headers.get("Content-Type", ""), "body": body})
        n = len(MockHandler.uploads)
        self._send({"url": f"https://mmbiz.qpic.cn/mock/upload{n}.png"})


def check(cond, msg, failures):
    if not cond:
        failures.append(msg)


def main() -> int:
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="wxcopy_"))
    os.environ["WECHAT_MP_CONFIG_DIR"] = str(tmp / "cfg")
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    os.environ.pop("WECHAT_APPID", None)
    os.environ.pop("WECHAT_APPSECRET", None)

    server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["WECHAT_API_BASE"] = f"http://127.0.0.1:{server.server_address[1]}"

    import contextlib
    import io as _io
    import wechat_copy_safe as w

    def run(args):
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = w.main(args)
        return rc, buf.getvalue()

    src = tmp / "demo.wechat.html"
    make_fixture(src)

    # 1) placeholder mode (no credentials)
    rc, out = run([str(src)])
    check(rc == 0, "placeholder mode: main() returned non-zero", failures)
    page = (tmp / "公众号安全复制页.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(page, "lxml")
    check(soup.find("meta", attrs={"name": "wx-title"})["content"] == "测试主标题", "wx-title meta missing", failures)
    check(soup.find("meta", attrs={"name": "wx-subtitle"})["content"] == "测试副标题", "wx-subtitle meta missing", failures)
    tpl = soup.find("template", id="copy-src")
    copy_html = tpl.decode_contents()
    for gone in ("测试主标题", "测试副标题", "PUNK 微排"):
        check(gone not in copy_html, f"article header block text {gone} left in copy html", failures)
    check("base64" not in copy_html, "placeholder copy html still has base64", failures)
    check("图1 图片位" in copy_html and "二维码位" in copy_html, "placeholder labels missing", failures)
    check("固定首图 图片位" in copy_html, "fixed header placeholder missing", failures)
    check("display:flex" not in copy_html, "flex left after rewrite", failures)
    for bad in ("<p", "<ul", "<ol", "<li", "<h1", "<h2", "<header", "<footer", "<figure", "<div"):
        check(bad not in copy_html, f"forbidden tag {bad} left in copy html", failures)
    safe = (tmp / "demo.wechat-safe.html").read_text(encoding="utf-8")
    safe_soup = BeautifulSoup(safe, "lxml")
    check(len(safe_soup.find_all("img")) == 3, "preview lost an image", failures)
    check(safe_soup.find("img").get("alt") == "固定首图", "header is not the first block", failures)
    src_soup = BeautifulSoup(FIXTURE.format(img1="", img2=""), "lxml")
    src_soup.body.find("header").decompose()
    text_src = re.sub(r"\s+", "", src_soup.body.get_text())
    text_safe = re.sub(r"\s+", "", safe_soup.body.get_text())
    check(text_src == text_safe, "visible text changed by rewrite", failures)
    check('"title": "测试主标题"' in out, "title not reported: " + out[-300:], failures)
    check('"subtitle": "测试副标题"' in out, "subtitle not reported: " + out[-300:], failures)

    # 2) hosted mode with mocked API
    (tmp / "cfg").mkdir(parents=True, exist_ok=True)
    (tmp / "cfg" / "config.json").write_text(
        json.dumps({"appid": "wxmock000000000001", "appsecret": "secretmock"}), encoding="utf-8")
    rc, out = run([str(src)])
    check(rc == 0, "hosted mode: main() returned non-zero", failures)
    check('"hosted": true' in out, "hosted mode not reported: " + out[-300:], failures)
    check('"header": true' in out, "header not reported: " + out[-300:], failures)
    check(len(MockHandler.uploads) == 2, f"expected 2 upload calls, got {len(MockHandler.uploads)}", failures)
    check(MockHandler.uploads and b"\xff\xd8\xff" in MockHandler.uploads[0]["body"],
          "first upload should be the JPEG header banner", failures)
    check(len(MockHandler.uploads) > 1 and b"PNG" in MockHandler.uploads[1]["body"],
          "upload body has no image", failures)
    check("multipart/form-data" in (MockHandler.uploads[0]["ctype"] if MockHandler.uploads else ""),
          "upload is not multipart", failures)
    page2 = (tmp / "公众号安全复制页.html").read_text(encoding="utf-8")
    tpl2 = BeautifulSoup(page2, "lxml").find("template", id="copy-src").decode_contents()
    check("mmbiz.qpic.cn/mock" in tpl2, "hosted URL missing from copy html", failures)
    check("base64" not in tpl2, "base64 left in hosted copy html", failures)
    check(tpl2.count("<img") == 3, "hosted copy html should keep 3 img tags", failures)
    check(BeautifulSoup(tpl2, "lxml").find("img").get("alt") == "固定首图",
          "header is not first in hosted copy html", failures)
    check("图片位" not in tpl2, "hosted copy html still has placeholders", failures)

    # cache hit: no second upload call
    rc, out = run([str(src)])
    check(len(MockHandler.uploads) == 2, "image cache miss caused a second upload", failures)

    # --no-header: back to the two article images
    rc, out = run([str(src), "--no-header"])
    check(rc == 0 and '"header": false' in out, "--no-header not honoured: " + out[-200:], failures)
    tpl3 = BeautifulSoup((tmp / "公众号安全复制页.html").read_text(encoding="utf-8"),
                         "lxml").find("template", id="copy-src").decode_contents()
    check(tpl3.count("<img") == 2, "--no-header should keep 2 img tags", failures)

    # 3) probe: IP whitelist error surfaced with IP
    (tmp / "cfg" / "config.json").write_text(
        json.dumps({"appid": "wxbad0000000000001", "appsecret": "secretmock"}), encoding="utf-8")
    rc, out = run([str(src), "--probe"])
    check(rc == 1, "probe should fail for 40164", failures)
    check("203.0.113.9" in out and "白名单" in out, "40164 message missing ip/hint: " + out, failures)

    # 4) error text must never carry the secret or access_token back to the console
    sample = "url: /cgi-bin/token?appid=wx1&secret=abc123&x=1 ; upload?access_token=tok999"
    red = w.redact(sample)
    check("abc123" not in red and "tok999" not in red, "redact left a credential in error text: " + red, failures)
    check("secret=***" in red and "access_token=***" in red, "redact did not mask query params: " + red, failures)

    server.shutdown()
    if failures:
        print("FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("PASS: rewrite, placeholder mode, mocked upload, cache, 40164 hint")
    return 0


if __name__ == "__main__":
    sys.exit(main())
