#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
二维码登录（真实 Chrome 内核版）—— 绕开淘宝"登录环境异常"风控

纯 HTTP 扫码会被淘宝判定为异常环境（跳 login_unusual.htm），
改用本机 Chrome 走 CDP：页面里出二维码 → 用户手机淘宝扫 → 浏览器内完成登录
→ 从 CDP 直接导出全部 Cookie，无需代理、无需任何证书。

用法:
    python3 qr_browser.py start      # 打开登录页并截取二维码
    python3 qr_browser.py wait       # 轮询登录结果，成功后导出 Cookie
    python3 qr_browser.py verify     # 填写短信验证码（新设备首次登录）
    python3 qr_browser.py grab       # 已登录时直接导出 Cookie
    python3 qr_browser.py reset      # 清空浏览器 profile（换另一个账号前用）

状态: ~/.cainiao_qr_state.json   二维码: ~/.cainiao_qr.png
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.parse
import urllib.request

_LIB = os.path.expanduser("~/.cainiao_pylib")
if os.path.isdir(_LIB) and _LIB not in sys.path:
    sys.path.insert(0, _LIB)

try:
    import websocket
except ImportError:
    sys.exit("需要 websocket-client: python3 -m pip install --target ~/.cainiao_pylib websocket-client")

PORT = 9222
PROFILE = "/tmp/tbprof"
ACCOUNT_FILES = {
    "main": os.path.expanduser("~/.cainiao_cookie.txt"),
    "我": os.path.expanduser("~/.cainiao_cookie.txt"),
    "b": os.path.expanduser("~/.cainiao_cookie_b.txt"),
    "家人": os.path.expanduser("~/.cainiao_cookie_b.txt"),
}
STATE = os.path.expanduser("~/.cainiao_qr_state.json")
QR_PNG = os.path.expanduser("~/.cainiao_qr.png")
LOGIN_URL = ("https://login.taobao.com/member/login.jhtml"
             "?f=top&redirectURL=https%3A%2F%2Fwww.taobao.com%2F")
MTOP = ("https://acs.m.taobao.com/h5/mtop.cainiao.lpc.packageservice."
        "querytaobaopackagelist/1.0/?jsv=2.6.1&appKey=12574478&t=TS&sign=&"
        "api=mtop.cainiao.lpc.packageservice.querytaobaopackagelist&v=1.0&"
        "type=originaljson&dataType=json&data=%7B%7D")


def _http(path, method="GET"):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=40, suppress_origin=True)
        self.i = 0

    def send(self, method, params=None):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params or {}}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.i:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result") or {}

    def eval(self, expr, await_promise=False):
        r = self.send("Runtime.evaluate", {
            "expression": expr, "returnByValue": True,
            "awaitPromise": await_promise, "userGesture": True,
        })
        return ((r.get("result") or {}).get("value"))


def ensure_browser():
    try:
        _http("/json/version")
        return
    except Exception:
        pass
    os.system(
        'open -na "Google Chrome" --args '
        f'--remote-debugging-port={PORT} --user-data-dir={PROFILE} '
        '--no-first-run --no-default-browser-check '
        '--disable-blink-features=AutomationControlled about:blank >/dev/null 2>&1'
    )
    for _ in range(30):
        time.sleep(0.5)
        try:
            _http("/json/version")
            return
        except Exception:
            pass
    sys.exit("Chrome 调试端口没起来")


def open_login():
    ensure_browser()
    for t in _http("/json/list"):
        if t.get("type") == "page":
            try:
                _http("/json/close/" + t["id"])
            except Exception:
                pass
    t = _http("/json/new?" + urllib.parse.quote(LOGIN_URL, safe=""), method="PUT")
    return t["webSocketDebuggerUrl"]


def cmd_start(args):
    ws = open_login()
    c = CDP(ws)
    c.send("Page.enable")
    c.send("Runtime.enable")
    c.send("Emulation.setDeviceMetricsOverride",
           {"width": 900, "height": 1200, "deviceScaleFactor": 2, "mobile": False})
    try:
        c.send("Page.addScriptToEvaluateOnNewDocument", {
            "source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"})
    except Exception:
        pass
    time.sleep(6)

    box = c.eval("""JSON.stringify((()=>{
        const out=[];
        document.querySelectorAll('img,canvas,div').forEach(e=>{
            const r=e.getBoundingClientRect();
            if(r.width>150&&r.height>150&&Math.abs(r.width-r.height)<12&&r.top>40){
                out.push({x:r.x,y:r.y,w:r.width,h:r.height,
                          t:e.tagName,s:(e.src||'').slice(0,24)});
            }
        });
        return out.slice(0,8);
    })())""")
    cands = json.loads(box or "[]")
    if cands:
        canv = [o for o in cands if o.get("t") == "CANVAS"]
        b = canv[0] if canv else max(cands, key=lambda o: o["w"] * o["h"])
        print("QR_BOX:%s" % json.dumps(b))
    shot = c.send("Page.captureScreenshot", {"format": "png"})
    data = base64.b64decode(shot["data"])
    tmp = "/tmp/_qrscreen.png"
    with open(tmp, "wb") as f:
        f.write(data)
    if cands:
        try:
            from PIL import Image
            im = Image.open(tmp)
            pad = 30
            k = im.width / 900.0  # deviceScaleFactor 换算（视口 CSS 宽 900）
            box2 = (max(0, int((b["x"] - pad) * k)), max(0, int((b["y"] - pad) * k)),
                    min(im.width, int((b["x"] + b["w"] + pad) * k)),
                    min(im.height, int((b["y"] + b["h"] + pad) * k)))
            im = im.crop(box2).convert("RGB")
            if im.width < 800:
                s = 800.0 / im.width
                im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
            im.save(QR_PNG)
            print("CROP:" + str(box2))
        except Exception as e:
            print("CROP_ERR:%s" % e)
            with open(QR_PNG, "wb") as f:
                f.write(data)
    else:
        with open(QR_PNG, "wb") as f:
            f.write(data)
    os.chmod(QR_PNG, 0o600)
    url = c.eval("location.href")
    print("PAGE:%s" % (url or "")[:120])
    print("QR_PNG:" + QR_PNG)
    print("CANDIDATES:%s" % json.dumps(cands, ensure_ascii=False)[:400])
    return 0


def _cookies(c):
    allc = c.send("Network.getAllCookies")
    jar = {}
    for ck in allc.get("cookies", []):
        dom = ck.get("domain", "")
        if "taobao" not in dom and "tmall" not in dom and "alicdn" not in dom:
            continue
        name, val = ck.get("name"), ck.get("value")
        if not name or val in (None, ""):
            continue
        prev = jar.get(name)
        if prev is None or len(str(val)) >= len(str(prev[0])):
            jar[name] = (val, dom)
    return {k: v[0] for k, v in jar.items()}


def record_auth(account, count):
    """记录该账号最后一次成功访问时间（供 cainiao_mine --check 提示）"""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import cainiao_mine as cm
        cm.record_auth(account, count)
    except Exception:
        pass


def export(c, out, account=""):
    # 1) 先进淘宝站点，让 unb/cookie17/_l_g_ 等落地
    for u, wait in (("https://www.taobao.com/", 3.5),
                    ("https://i.taobao.com/my_taobao.htm", 3.5),
                    ("https://www.taobao.com/", 2.0)):
        try:
            c.send("Page.navigate", {"url": u})
        except Exception:
            pass
        time.sleep(wait)
    # 2) 让浏览器打一次 mtop，触发 _m_h5_tk 下发
    try:
        url = MTOP.replace("TS", str(int(time.time() * 1000)))
        c.eval("fetch('%s',{credentials:'include',mode:'no-cors'})" % url)
        time.sleep(2.0)
    except Exception as e:
        print("WARN_MTOP:%s" % e)
    jar = _cookies(c)
    header = "; ".join(f"{k}={v}" for k, v in jar.items())
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(header)
    print("COOKIE_FILE:" + out)
    print("COOKIE_KEYS:" + ",".join(sorted(jar.keys())))
    if "unb" not in jar:
        print("WARN_NO_UNB:1")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import cainiao_mine as cm
        rows, ret = cm.fetch_all(cm.CookieJar(header))
        if str(ret).startswith("SUCCESS"):
            print(f"VERIFY_OK:{len(rows)}")
            if account:
                record_auth(account, len(rows))
        else:
            print("VERIFY_ERR:" + str(ret))
    except Exception as e:
        print("VERIFY_EXC:%s" % e)
    return 0


def _page_ws():
    for t in _http("/json/list"):
        if t.get("type") == "page" and "taobao" in (t.get("url") or ""):
            return t["webSocketDebuggerUrl"]
    for t in _http("/json/list"):
        if t.get("type") == "page":
            return t["webSocketDebuggerUrl"]
    sys.exit("没有可用页面，先 start")


def cmd_verify(args):
    """新设备首次登录常被要求短信二次验证，用它填码提交"""
    c = CDP(_page_ws())
    c.send("Runtime.enable")
    c.send("Network.enable")
    href = c.eval("location.href") or ""
    if "identity_verify" not in href:
        print("NOT_ON_VERIFY:%s" % href[:100])
        return export(c, args.out, args.account)
    js = ("(()=>{const i=document.querySelector('#J_Phone_Checkcode');"
          "if(!i)return 'NOINPUT';i.focus();i.value=%s;"
          "i.dispatchEvent(new Event('input',{bubbles:true}));"
          "i.dispatchEvent(new Event('change',{bubbles:true}));return i.value;})()"
          % json.dumps(str(args.code)))
    print("FILL:%s" % c.eval(js))
    time.sleep(1)
    c.eval("(document.querySelector('#submitBtn')||{click(){}}).click()")
    time.sleep(6)
    href = c.eval("location.href") or ""
    print("PAGE:%s" % href[:100])
    if "identity_verify" in href:
        body = c.eval("document.body?document.body.innerText.slice(0,200):''") or ""
        print("VERIFY_FAIL:%s" % body.replace("\n", " ")[:160])
        return 2
    return export(c, args.out, args.account)


def cmd_wait(args):
    ws = _page_ws()
    c = CDP(ws)
    c.send("Runtime.enable")
    c.send("Network.enable")
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        try:
            href = c.eval("location.href") or ""
            body = c.eval("document.body?document.body.innerText.slice(0,120):''") or ""
        except Exception:
            href, body = "", ""
        unb = False
        try:
            r = c.send("Network.getCookies",
                       {"urls": ["https://www.taobao.com", "https://i.taobao.com"]})
            unb = any(x.get("name") == "unb" for x in r.get("cookies", []))
        except Exception:
            pass
        if unb and "请登录" not in body:
            print("LOGIN_OK:%s" % href[:80])
            return export(c, args.out, args.account)
        if "identity_verify" in href:
            print("SMS_VERIFY_NEEDED:%s" % body.replace("\n", " ")[:160])
            print("NEXT:python3 scripts/qr_browser.py verify %s --code <收到的验证码>"
                  % ("--account " + args.account if args.account else ""))
            return 2
        if "login_unusual" in href:
            print("BLOCKED:风控验证页")
        time.sleep(3)
    print("TIMEOUT")
    return 1


def cmd_grab(args):
    c = CDP(_page_ws())
    c.send("Runtime.enable")
    c.send("Network.enable")
    return export(c, args.out, args.account)


def cmd_reset(args):
    """切换到另一个淘宝账号前清空浏览器资料，避免沿用上一个账号的登录态"""
    try:
        c = CDP(_page_ws())
        c.send("Browser.close")
    except Exception:
        pass
    time.sleep(2)
    os.system("rm -rf %s" % PROFILE)
    print("RESET_OK:profile 已清空，可重新 start 抓另一个账号")


def cmd_relogin(args):
    """一条命令做完「复位 → 出码 → 等扫码 → 导出 Cookie → 校验」，
    卡在短信验证时停下并给出下一步命令。"""
    if args.reset:
        cmd_reset(args)
        time.sleep(1)
    rc = cmd_start(args)
    if rc not in (0, None):
        return rc
    print("QR_READY:%s" % QR_PNG)
    print("NEXT:把二维码发给用户 → 手机淘宝扫 → 手机上点「确认登录」")
    return cmd_wait(args)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("start", cmd_start), ("wait", cmd_wait),
                     ("verify", cmd_verify), ("grab", cmd_grab),
                     ("reset", cmd_reset), ("relogin", cmd_relogin)):
        p = sub.add_parser(name)
        p.add_argument("--out", default="")
        p.add_argument("--account", default="",
                       help="账号标签：main/我 或 b/家人；给了就自动决定 --out 文件")
        p.add_argument("--timeout", type=int, default=420)
        p.add_argument("--code", default="", help="verify 子命令用：短信验证码")
        p.add_argument("--reset", action="store_true",
                       help="relogin 用：先清空浏览器 profile，换账号时必加")
        p.set_defaults(func=fn)
    a = ap.parse_args()
    key = (a.account or "").strip()
    if key and key in ACCOUNT_FILES:
        a.out = ACCOUNT_FILES[key]
        if not a.account or a.account in ("main", "b"):
            a.account = {"main": "我", "b": "家人"}.get(a.account, a.account)
    if not a.out:
        a.out = os.path.expanduser("~/.cainiao_cookie_new.txt")
    sys.exit(a.func(a) or 0)


if __name__ == "__main__":
    main()
