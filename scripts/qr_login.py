#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
淘宝/菜鸟 扫码登录 —— 纯 HTTP 拿 Cookie，不需要代理、不需要浏览器插件

流程:
    start  生成登录二维码（PNG），把图给用户用手机淘宝「扫一扫」
    poll   查一次状态；扫码确认后自动换票、落 Cookie、校验接口
    wait   循环轮询直到成功/过期

用法:
    python3 qr_login.py start [--out ~/.cainiao_cookie.txt]
    python3 qr_login.py poll
    python3 qr_login.py wait --timeout 180

状态文件: ~/.cainiao_qr_state.json（含临时 cookie，权限 600）
二维码:   ~/.cainiao_qr.png
"""

import argparse
import json
import os
import sys
import time
import urllib.parse

# 本机依赖装在独立目录（Mac 上 user site 被禁用）
_LIB = os.path.expanduser("~/.cainiao_pylib")
if os.path.isdir(_LIB) and _LIB not in sys.path:
    sys.path.insert(0, _LIB)

try:
    import requests
except ImportError:
    sys.exit("需要 requests: python3 -m pip install --target ~/.cainiao_pylib requests")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
LOGIN = "https://login.taobao.com"
STATE = os.path.expanduser("~/.cainiao_qr_state.json")
QR_PNG = os.path.expanduser("~/.cainiao_qr.png")
COOKIE_FILE = os.path.expanduser("~/.cainiao_cookie.txt")
REFERER = LOGIN + "/member/login.jhtml"


def new_session(cookies=None):
    s = requests.Session()
    s.headers.update({
        "User-Agent": UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept": "application/json, text/plain, */*",
    })
    if cookies:
        for k, v in cookies.items():
            s.cookies.set(k, v)
    return s


def _json(r):
    try:
        body = r.json()
    except Exception:
        return {}
    return ((body.get("content") or {}).get("data")) or body.get("data") or {}


def _dump_state(s, t, ck, csrf, cookie2):
    payload = {
        "t": t, "ck": ck, "csrf": csrf, "cookie2": cookie2,
        "cookies": {c.name: c.value for c in s.cookies},
        "created_at": int(time.time()),
    }
    fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    return payload


def _load_state():
    if not os.path.exists(STATE):
        sys.exit("没有进行中的扫码会话，先运行 start")
    with open(STATE, encoding="utf-8") as f:
        return json.load(f)


def _render_png(content, path=QR_PNG):
    try:
        import qrcode
    except ImportError:
        sys.exit("需要 qrcode: python3 -m pip install --target ~/.cainiao_pylib 'qrcode[pil]'")
    img = qrcode.make(content)
    img = img.resize((560, 560))
    img.save(path)
    os.chmod(path, 0o600)
    return path


def cmd_start(args):
    s = new_session()
    s.get(REFERER, timeout=20)
    csrf = s.cookies.get("XSRF-TOKEN") or s.cookies.get("_csrf_token") or ""
    cookie2 = s.cookies.get("cookie2") or ""

    params = {
        "appName": "taobao", "fromSite": "0", "appEntrance": "web",
        "_csrf_token": csrf, "umidToken": "", "hsiz": cookie2,
        "bizParams": "", "mainPage": "false", "isMobile": "false",
        "lang": "zh_CN", "returnUrl": "", "umidTag": "SERVER", "_bx-v": "2.5.31",
    }
    r = s.get(LOGIN + "/newlogin/qrcode/generate.do", params=params,
              headers={"Referer": REFERER, "Origin": LOGIN}, timeout=20)
    data = _json(r)
    content = data.get("codeContent") or ""
    if not content:
        sys.exit("二维码生成失败: " + json.dumps(data, ensure_ascii=False)[:300])

    _dump_state(s, data.get("t"), data.get("ck"), csrf, cookie2)
    png = _render_png(content)
    print("QR_PNG:" + png)
    print("QR_CONTENT:" + content)


def _finish(s, st, data):
    """扫码确认后换取正式 Cookie"""
    hdr = {"Referer": REFERER, "Origin": LOGIN}
    token = str(data.get("token") or data.get("lgToken") or data.get("loginToken") or "")

    # 1) 跟随回调，让 Set-Cookie 落到 .taobao.com
    urls = []
    for key in ("iframeRedirectUrl", "redirectUrl", "url"):
        v = data.get(key)
        if isinstance(v, str) and v.startswith("http"):
            urls.append(v)
    for key in ("asyncUrls", "asyncUrl"):
        v = data.get(key)
        if isinstance(v, list):
            urls += [x for x in v if isinstance(x, str) and x.startswith("http")]
        elif isinstance(v, str) and v.startswith("http"):
            urls.append(v)

    # 2) 显式换票
    if token:
        try:
            s.post(LOGIN + "/newlogin/login.do",
                   params={"appName": "taobao", "fromSite": "0", "bizScene": "qrcode"},
                   data={"token": token, "appName": "taobao", "fromSite": "0",
                         "bizScene": "qrcode", "confirm": "true"},
                   headers=hdr, timeout=20)
        except Exception:
            pass

    for u in urls[:6]:
        try:
            s.get(u, headers={"Referer": REFERER}, timeout=20, allow_redirects=True)
        except Exception:
            pass

    # 3) 串一下淘宝/菜鸟站点，补齐 _m_h5_tk、unb 等
    for u in ("https://www.taobao.com", "https://i.taobao.com/my_taobao.htm",
              "https://page.cainiao.com/guoguo/app-myexpress-taobao/"):
        try:
            s.get(u, timeout=20)
        except Exception:
            pass

    jar = {c.name: c.value for c in s.cookies}
    header = "; ".join(f"{k}={v}" for k, v in jar.items() if v)
    return header, jar


def _write_cookie(header, path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(header)
    return path


def _verify(header):
    """用菜鸟接口验证登录态是否真的可用"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import cainiao_mine as cm
    except Exception as e:
        return None, f"无法加载 cainiao_mine: {e}"
    try:
        cj = cm.CookieJar(header)
        rows, ret = cm.fetch_all(cj)
    except Exception as e:
        return None, f"校验异常: {e}"
    if not str(ret).startswith("SUCCESS"):
        return None, f"接口返回 {ret}"
    return rows, None


def cmd_poll(args):
    st = _load_state()
    s = new_session(st.get("cookies"))
    csrf = st.get("csrf") or ""
    cookie2 = st.get("cookie2") or ""

    form = {
        "t": str(st.get("t") or ""), "ck": st.get("ck") or "",
        "appName": "taobao", "fromSite": "0", "appEntrance": "web",
        "_csrf_token": csrf, "umidToken": "", "hsiz": cookie2,
        "bizParams": "", "mainPage": "false", "isMobile": "false",
        "lang": "zh_CN", "returnUrl": "", "umidTag": "SERVER",
        "navlanguage": "zh-CN", "navUserAgent": UA, "navPlatform": "MacIntel",
        "isIframe": "true", "documentReferer": REFERER,
        "defaultView": "qrcode", "deviceId": s.cookies.get("cna") or "",
    }
    r = s.post(LOGIN + "/newlogin/qrcode/query.do",
               params={"appName": "taobao", "fromSite": "0", "_bx-v": "2.5.31"},
               data=form, headers={"Referer": REFERER, "Origin": LOGIN}, timeout=20)
    data = _json(r)
    status = str(data.get("qrCodeStatus") or data.get("status") or "NEW").upper()
    print("STATUS:" + status)

    if status in ("CONFIRMED", "SUCCESS", "LOGIN_SUCCESS"):
        header, jar = _finish(s, st, data)
        path = _write_cookie(header, args.out)
        print("COOKIE_FILE:" + path)
        print("COOKIE_KEYS:" + ",".join(sorted(jar.keys())))
        rows, err = _verify(header)
        if err:
            print("VERIFY_ERR:" + err)
        elif rows is not None:
            print(f"VERIFY_OK:{len(rows)}")
        return 0
    return 0


def cmd_wait(args):
    deadline = time.time() + args.timeout
    last = ""
    while time.time() < deadline:
        st = _load_state()
        s = new_session(st.get("cookies"))
        form = {
            "t": str(st.get("t") or ""), "ck": st.get("ck") or "",
            "appName": "taobao", "fromSite": "0", "appEntrance": "web",
            "_csrf_token": st.get("csrf") or "", "umidToken": "",
            "hsiz": st.get("cookie2") or "", "bizParams": "", "mainPage": "false",
            "isMobile": "false", "lang": "zh_CN", "returnUrl": "", "umidTag": "SERVER",
            "navlanguage": "zh-CN", "navUserAgent": UA, "navPlatform": "MacIntel",
            "isIframe": "true", "documentReferer": REFERER,
            "defaultView": "qrcode", "deviceId": s.cookies.get("cna") or "",
        }
        try:
            r = s.post(LOGIN + "/newlogin/qrcode/query.do",
                       params={"appName": "taobao", "fromSite": "0", "_bx-v": "2.5.31"},
                       data=form, headers={"Referer": REFERER, "Origin": LOGIN}, timeout=20)
            data = _json(r)
            status = str(data.get("qrCodeStatus") or "NEW").upper()
        except Exception as e:
            status = "ERROR:" + str(e)[:60]
        if status != last:
            print("STATUS:" + status, flush=True)
            last = status
        if status in ("CONFIRMED", "SUCCESS", "LOGIN_SUCCESS"):
            header, jar = _finish(s, st, data)
            path = _write_cookie(header, args.out)
            print("COOKIE_FILE:" + path)
            print("COOKIE_KEYS:" + ",".join(sorted(jar.keys())))
            rows, err = _verify(header)
            if err:
                print("VERIFY_ERR:" + err)
            elif rows is not None:
                print(f"VERIFY_OK:{len(rows)}")
            return 0
        if status == "EXPIRED":
            print("EXPIRED:二维码已过期，请重新 start")
            return 2
        time.sleep(3)
    print("TIMEOUT:扫码等待超时")
    return 3


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("start")
    p1.add_argument("--out", default=COOKIE_FILE)
    p1.set_defaults(func=cmd_start)
    p2 = sub.add_parser("poll")
    p2.add_argument("--out", default=COOKIE_FILE)
    p2.set_defaults(func=cmd_poll)
    p3 = sub.add_parser("wait")
    p3.add_argument("--out", default=COOKIE_FILE)
    p3.add_argument("--timeout", type=int, default=180)
    p3.set_defaults(func=cmd_wait)
    args = ap.parse_args()
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
