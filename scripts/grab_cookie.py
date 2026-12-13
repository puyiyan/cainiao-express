#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 Whistle 抓包记录中提取淘宝/菜鸟登录 Cookie

适用场景：
    扫码登录被风控拦住、或想抓其它接口时，用 Whistle 兜底；
    抓完一键换 Cookie，不必手工复制一长串字符串。

前置：
    - Whistle 正在运行（默认 127.0.0.1:8899）
    - 手机已装并信任 Whistle 根证书
    - 手机 Wi-Fi 代理指向本机 8899
    - 已在手机浏览器完成淘宝/菜鸟登录并打开过一次「我的快递」页

用法：
    python3 grab_cookie.py              # 抓取并写入主号文件
    python3 grab_cookie.py --dry-run    # 只看结果，不写入
    python3 grab_cookie.py --exclude-main --out ~/.cainiao_cookie_b.txt   # 抓第二账号
    python3 grab_cookie.py --port 8899
"""

import argparse
import json
import os
import re
import sys
import urllib.request

CLIENTID = os.path.expanduser("~/.WhistleAppData/.whistle/.clientid")
COOKIE_FILE = os.path.expanduser("~/.cainiao_cookie.txt")

# 登录态必备的几个字段，缺任何一个都说明不是登录后的请求
REQUIRED = ["_m_h5_tk", "unb", "cookie2"]


def fetch_records(port, count=3000):
    try:
        with open(CLIENTID, "r", encoding="utf-8") as f:
            cid = f.read().strip()
    except Exception:
        print("找不到 Whistle clientId，Whistle 可能没启动。", file=sys.stderr)
        sys.exit(1)

    url = f"http://127.0.0.1:{port}/cgi-bin/get-data?count={count}"
    req = urllib.request.Request(url, headers={"x-whistle-client-id": cid})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:
        print(f"读取 Whistle 数据失败：{e}", file=sys.stderr)
        sys.exit(1)
    return (d.get("data") or {}).get("data") or {}


def cookie_unb(ck):
    m = re.search(r"(?:^|;\s*)unb=(\d+)", ck or "")
    return m.group(1) if m else ""


def pick_best(records, exclude_unb=None):
    best = None
    for _, v in records.items():
        url = v.get("url", "")
        if not any(h in url for h in ("taobao", "cainiao", "tmall")):
            continue
        ck = (v.get("req") or {}).get("headers", {}).get("cookie", "")
        if not ck or not all(k in ck for k in REQUIRED):
            continue
        if exclude_unb and cookie_unb(ck) == exclude_unb:
            continue
        if best is None or len(ck) > len(best):
            best = ck
    return best


def main():
    ap = argparse.ArgumentParser(description="从 Whistle 提取菜鸟登录 Cookie")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--dry-run", action="store_true", help="只显示结果不写入")
    ap.add_argument("--out", default=COOKIE_FILE, help="写入的 Cookie 文件路径（默认主号文件）")
    ap.add_argument("--exclude-main", action="store_true",
                    help="排除主号 unb，只挑另一个账号的登录请求（抓第二个账号时用）")
    args = ap.parse_args()

    records = fetch_records(args.port)
    print(f"Whistle 记录数：{len(records)}")

    exclude_unb = None
    if args.exclude_main and os.path.exists(COOKIE_FILE):
        try:
            with open(COOKIE_FILE, "r", encoding="utf-8") as f:
                exclude_unb = cookie_unb(f.read().strip())
        except Exception:
            exclude_unb = None
        print(f"主号 unb：{exclude_unb or '未取到'}，将跳过该账号的请求")

    cookie = pick_best(records, exclude_unb=exclude_unb)
    if not cookie:
        print("没找到含登录态的请求。请确认：")
        print("  1. 手机代理已开启并指向本机")
        print("  2. 已在浏览器完成淘宝登录")
        print("  3. 登录后又打开过一次「我的快递」页")
        sys.exit(2)

    fields = [kv.split("=", 1)[0].strip() for kv in cookie.split(";") if "=" in kv]
    print(f"命中 Cookie 长度：{len(cookie)}，字段数：{len(fields)}")

    if args.dry_run:
        print("字段：", ", ".join(fields))
        print("（--dry-run 模式，未写入）")
        return

    with open(args.out, "w", encoding="utf-8") as f:
        f.write(cookie)
    os.chmod(args.out, 0o600)
    print(f"已写入 {args.out}（权限 600）")
    print(f"该账号 unb：{cookie_unb(cookie) or '未知'}")
    print("下一步建议运行：python3 cainiao_mine.py --check")


if __name__ == "__main__":
    main()
