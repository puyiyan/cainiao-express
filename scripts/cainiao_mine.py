#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
菜鸟「我的快递」查询 —— 手机号维度，无需输入单号

原理:
    调用菜鸟 H5 的 mtop 接口 mtop.cainiao.lpc.packageservice.querytaobaopackagelist
    （H5 版 mtop 签名算法公开: sign = md5(token & t & appKey & data)）
    取件码走另一套 PDS 接口 queryPdsPackageDataList（h5api 网关 + jsv 2.7.4）

前置:
    一个已登录淘宝/菜鸟的 Cookie，写入 ~/.cainiao_cookie.txt
    （扫码获取：scripts/qr_browser.py relogin）

多账号:
    ~/.cainiao_accounts.json  {"accounts":[{"name":"我","cookie_file":"~/.cainiao_cookie.txt"},
                                             {"name":"家人","cookie_file":"~/.cainiao_cookie_b.txt"}]}
    没有这个文件时，退回读 ~/.cainiao_cookie.txt + ~/.cainiao_cookie_b.txt

用法:
    python3 cainiao_mine.py                 # 待取件按驿站汇总 + 派送中 + 在途
    python3 cainiao_mine.py --track <运单号> # 单件详情
    python3 cainiao_mine.py --check         # 只校验登录态
    python3 cainiao_mine.py --diff --quiet  # 定时任务：只报变化
"""

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import SimpleCookie

APPKEY = "12574478"
API = "mtop.cainiao.lpc.packageservice.querytaobaopackagelist"
# 取件码走另一套网关（h5api + jsv 2.7.4），acs 网关对该接口只回 TOKEN_EMPTY
PDS_API = "mtop.cainiao.lpc.packageservice.queryPdsPackageDataList"
PDS_HOST = "h5api.m.taobao.com"
PDS_JSV = "2.7.4"
PDS_REFERER = "https://h5.m.taobao.com/"
V = "1.0"
HOST = "acs.m.taobao.com"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
REFERER = "https://page.cainiao.com/guoguo/app-myexpress-taobao/"

COOKIE_FILE = os.path.expanduser("~/.cainiao_cookie.txt")
COOKIE_FILE_B = os.path.expanduser("~/.cainiao_cookie_b.txt")
DEFAULT_COOKIE_FILES = COOKIE_FILE + "," + COOKIE_FILE_B
STATE_FILE = os.path.expanduser("~/.cainiao_state.json")
ACCOUNTS_FILE = os.path.expanduser("~/.cainiao_accounts.json")
AUTH_FILE = os.path.expanduser("~/.cainiao_auth.json")
LOG_FILE = os.path.expanduser("~/.cainiao_run.log")

STATUS_TEXT = {
    "SIGN": "已签收",
    "SEND": "派送中",
    "SENDING": "派送中",
    "TRANSIT": "运输中",
    "TRANSPORT": "运输中",
    "ACCEPT": "已揽收",
    "GOT": "已揽收",
    "CREATE": "已下单",
    "STATION": "到站/待取",
    "AGENT_SIGN": "待取件",
    "RESEND": "转投",
    "RETURN": "退回",
    "FAIL": "派送异常",
    "FAILED": "物流异常",
}

# 这些状态的件默认不在列表里出现（用户要求：物流异常全部不显示）
ABNORMAL_STATUS = {"FAILED", "FAIL", "RETURN"}
PICKUP_STATUS = {"AGENT_SIGN", "STATION"}

# 驿站取件码缺失时的降级提示
CODE_STATE_TEXT = {
    "ok": "",
    "needSms": "驿站要求短信验证，需在菜鸟 App 内验证一次才出码",
    "openBox": "柜机/门禁站，无数字码：到站用 App 扫码或凭身份码开箱",
    "none": "该驿站暂未返回取件码",
}


class CookieJar:
    """极简 cookie 容器，负责合并 Set-Cookie"""

    def __init__(self, raw=""):
        self.data = {}
        if raw:
            for kv in raw.split(";"):
                kv = kv.strip()
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    self.data[k.strip()] = v.strip()

    def update_from_response(self, resp):
        for sc in resp.headers.get_all("Set-Cookie") or []:
            c = SimpleCookie()
            try:
                c.load(sc)
            except Exception:
                continue
            for k, morsel in c.items():
                self.data[k] = morsel.value

    def to_header(self):
        return "; ".join(f"{k}={v}" for k, v in self.data.items())


def call_api(jar, api, payload, host=HOST, jsv="2.6.1",
             referer=REFERER, tries=3):
    """通用 mtop 调用。换网关时首次多为 TOKEN_EMPTY，会自动重签重试。"""
    last = {}
    for attempt in range(tries):
        token = jar.data.get("_m_h5_tk", "").split("_")[0]
        t = str(int(time.time() * 1000))
        data_str = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        sign = hashlib.md5(f"{token}&{t}&{APPKEY}&{data_str}".encode("utf-8")).hexdigest()

        qs = urllib.parse.urlencode({
            "jsv": jsv, "appKey": APPKEY, "t": t, "sign": sign,
            "api": api, "v": V, "type": "originaljson", "dataType": "json",
            "data": data_str,
        })
        url = f"https://{host}/h5/{api.lower()}/{V}/?{qs}"
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Referer": referer,
            "Cookie": jar.to_header(),
            "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                raw = r.read().decode("utf-8", "ignore")
                jar.update_from_response(r)
            last = json.loads(raw)
        except Exception as e:
            # 本地网络异常（如 TLS 握手超时）先重试，避免一次抖动被误判为登录失效
            last = {"ret": ["FAIL_LOCAL::" + str(e)]}
            time.sleep(0.7)
            continue

        ret = (last.get("ret") or [""])[0]
        if ret.startswith("SUCCESS"):
            return last, ret
        # 令牌类失败：用响应里下发的新 token 重试
        tk = (last.get("data") or {}).get("_m_h5_tk")
        if tk:
            jar.data["_m_h5_tk"] = tk
        if not ("TOKEN" in ret or "SESSION" in ret or "令牌" in ret):
            return last, ret
        time.sleep(0.7)
    return last, (last.get("ret") or [""])[0]


def call_mtop(jar, payload, retry_on_token=True):
    return call_api(jar, API, payload)


def fetch_all(jar, page_size=20, max_pages=10):
    packages = []
    page = 1
    total_page = 1
    while page <= min(total_page, max_pages):
        payload = {
            "appName": "MYEXPRESS",
            "needTemporality": "false",
            "currentPage": str(page),
            "pageSize": str(page_size),
        }
        d, ret = call_mtop(jar, payload)
        if not ret.startswith("SUCCESS"):
            return packages, ret
        data = d.get("data") or {}
        packages.extend(data.get("packages") or [])
        try:
            total_page = int(data.get("totalPage") or 1)
        except Exception:
            total_page = 1
        page += 1
        time.sleep(0.4)
    return packages, "SUCCESS"


def body_of(d):
    """PDS 接口有时把列表包在 data.data 里"""
    data = d.get("data") or {}
    inner = data.get("data")
    return inner if isinstance(inner, dict) else data


def fetch_station_info(jar, page_size=50, max_pages=10):
    """从 PDS 接口取驿站信息 → {运单号大写: {code, code_state, station, tel, hours, ...}}

    code 为空时不一定代表没有驿站：needSms / 柜机 / 门禁站只给身份码，
    用 code_state 记录原因，展示层据此给降级提示。
    """
    out = {}
    page = 1
    while page <= max_pages:
        payload = {
            "pageSize": page_size,
            "currentPage": page,
            "needTemporality": False,
            "needDynInfo": "{'needFindTemporality':true,'needAppointment':true}",
        }
        d, ret = call_api(jar, PDS_API, payload, host=PDS_HOST,
                          jsv=PDS_JSV, referer=PDS_REFERER)
        if not ret.startswith("SUCCESS"):
            break
        body = body_of(d)
        pkgs = body.get("packages") or []
        if not pkgs:
            break
        for p in pkgs:
            st = p.get("packageStation") or {}
            mail = (p.get("mailNo") or "").upper()
            if not mail:
                continue
            raw_code = (st.get("authCode") or "").strip()
            state = "ok"
            code = raw_code
            if raw_code in ("", "needSms", "needCode"):
                code = ""
                if raw_code in ("needSms", "needCode"):
                    state = "needSms"
                elif st.get("canOpenBox") or st.get("showAuthCode") is False:
                    state = "openBox"
                else:
                    state = "none" if st else "none"
            out[mail] = {
                "code": code,
                "code_state": state,
                "station": st.get("stationName") or "",
                "tel": st.get("mobile") or "",
                "hours": st.get("officeTime") or "",
                "qr_url": st.get("fetchPackUrl") or "",
                "open_box": bool(st.get("canOpenBox")),
                # 下面几项用来补「非淘包裹」：它们不进淘宝列表，但确实在驿站待取
                "status": p.get("logisticsStatus") or "",
                "company": p.get("partnerName") or "",
                "detail": p.get("lastLogisticDetail") or "",
                "time": p.get("deliveryDate") or p.get("logisticsGmtModified") or "",
            }
        try:
            total = int(body.get("totalPage") or 0)
        except Exception:
            total = 0
        if (total and page >= total) or len(pkgs) < page_size:
            break
        page += 1
        time.sleep(0.4)
    return out


def account_label(path):
    base = os.path.basename(path)
    if base in (".cainiao_cookie.txt", "cainiao_cookie.txt"):
        return "我"
    tag = base
    for p in (".cainiao_cookie_", "cainiao_cookie_", ".cainiao_cookie", "cainiao_cookie"):
        if p in tag:
            tag = tag.split(p, 1)[1]
            break
    tag = tag.replace(".txt", "").strip("._") or "B"
    return tag.upper()


def _read_accounts_config():
    """返回 [(name, path)]；没有配置文件时返回 None"""
    if not os.path.exists(ACCOUNTS_FILE):
        return None
    try:
        with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        return None
    out = []
    for a in cfg.get("accounts") or []:
        p = os.path.expanduser((a.get("cookie_file") or "").strip())
        if p:
            out.append((a.get("name") or account_label(p), p))
    return out or None


def load_accounts(args):
    """返回 [(label, CookieJar, path), ...]，支持多账号合并"""
    if args.cookie:
        return [("我", CookieJar(args.cookie), "<inline>")]
    if args.cookie_file:
        pairs = [(account_label(f.strip()), os.path.expanduser(f.strip()))
                 for f in args.cookie_file.split(",") if f.strip()]
    else:
        pairs = _read_accounts_config() or [
            (account_label(COOKIE_FILE), COOKIE_FILE),
            (account_label(COOKIE_FILE_B), COOKIE_FILE_B),
        ]
    out = []
    for name, path in pairs:
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = fh.read().strip()
        except Exception:
            continue
        if not raw:
            continue
        out.append((name, CookieJar(raw), path))
    return out


# ---------- 运行日志 / 凭据时间戳 ----------

def log_run(mode, summary, elapsed):
    """把每次运行的结果写一行到 ~/.cainiao_run.log，方便事后排查"""
    try:
        line = json.dumps({
            "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mode": mode,
            "elapsed": round(elapsed, 1),
            "summary": summary,
        }, ensure_ascii=False)
        fd = os.open(LOG_FILE, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _load_auth():
    try:
        with open(AUTH_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def record_auth(label, count):
    """记录某账号最后一次成功访问的时间，用于判断「多久没通了」"""
    data = _load_auth()
    data[label] = {"last_ok": time.strftime("%Y-%m-%d %H:%M:%S"), "count": count}
    tmp = AUTH_FILE + ".tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, AUTH_FILE)
    except Exception:
        pass


def auth_age_days(label):
    rec = _load_auth().get(label) or {}
    ts = rec.get("last_ok") or ""
    if not ts:
        return None
    try:
        t = time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S"))
    except Exception:
        return None
    return (time.time() - t) / 86400.0


CRED_RENEW_DAYS = 5.0   # 实测：浏览器导出的会话 Cookie 约 5 天被服务端回收
CRED_WARN_DAYS = 4.0    # 到第 4 天就提示重扫，留出缓冲


def cred_age_days(path):
    """Cookie 文件的修改时间 ≈ 上次扫码授权的时刻"""
    try:
        return (time.time() - os.stat(path).st_mtime) / 86400.0
    except Exception:
        return None


def credential_note(accounts):
    """凭据寿命提示：日报末尾附一行，快到期时加警告"""
    parts, warns = [], []
    for label, _jar, path in accounts:
        if path == "<inline>":
            continue
        age = cred_age_days(path)
        if age is None:
            continue
        parts.append(f"{label} {age:.1f} 天")
        if age >= CRED_WARN_DAYS:
            warns.append(label)
    if not parts:
        return None
    line = "凭据：" + " / ".join(parts)
    if warns:
        line += f"\n⚠ {'、'.join(warns)} 的登录态已用 {CRED_WARN_DAYS:.0f} 天以上，约 {CRED_RENEW_DAYS:.0f} 天会失效，建议尽快重扫"
    return line


def perm_warn(path):
    """Cookie 文件权限不是 600 时给一行提醒"""
    try:
        mode = os.stat(path).st_mode & 0o777
    except Exception:
        return None
    if mode != 0o600:
        return f"PERM_WARN::{path} 权限为 {oct(mode)[2:]}，建议 chmod 600"
    return None


# ---------- 数据整形 ----------

def norm(p):
    status = p.get("logisticsStatus") or ""
    items = p.get("packageItem") or []
    title = ""
    if items and isinstance(items, list):
        title = items[0].get("itemTitle") or ""
    return {
        "mailNo": p.get("mailNo") or "",
        "company": p.get("partnerName") or p.get("cpName") or "",
        "status": status,
        "status_text": STATUS_TEXT.get(status, status or "未知"),
        "title": title,
        "latest": p.get("logisticsStatusDesc") or p.get("statusDesc") or "",
        "detail": p.get("lastLogisticDetail") or "",
        "update_time": p.get("logisticsGmtModified") or p.get("gmtModified") or "",
        "cp_code": p.get("cpCode") or p.get("partnerCode") or "",
        "account": p.get("_account") or "",
        "postman": p.get("postmanMobile") or "",
        "pickup_code": "",
        "code_state": "",
        "station": "",
        "station_tel": "",
        "station_hours": "",
        "station_qr": "",
        "station_in_time": "",
        "consign_time": p.get("consignDate") or "",
        "signed_time": p.get("signedDate") or "",
    }


def pkg_key(r):
    return (r["mailNo"] or "") + "|" + (r["company"] or "")


def tag_of(r, multi):
    """多账号时在行首标注归属；单账号不标注"""
    if not multi:
        return ""
    a = r.get("account") or ""
    return f"[{a}] " if a else ""


def days_since(ts):
    if not ts:
        return None
    try:
        t = time.mktime(time.strptime(ts[:19], "%Y-%m-%d %H:%M:%S"))
    except Exception:
        return None
    return (time.time() - t) / 86400.0


def load_state():
    if not os.path.exists(STATE_FILE):
        return {"packages": []}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"packages": []}


def save_state(rows):
    """原子写入快照，权限 600"""
    data = {
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "packages": [dict(r, key=pkg_key(r)) for r in rows],
    }
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE_FILE)


def diff_rows(rows, prev):
    seen = {p.get("key"): p for p in (prev.get("packages") or [])}
    new_rows, changed = [], []
    for r in rows:
        old = seen.get(pkg_key(r))
        if old is None:
            new_rows.append(r)
        elif old.get("status") != r["status"]:
            changed.append((r, old.get("status_text") or old.get("status") or "未知"))
    return new_rows, changed


# ---------- 输出 ----------

def short_title(t, n=22):
    t = (t or "").strip()
    return (t[:n] + "…") if len(t) > n else t


def code_sort_key(code):
    """取件码形如 5-1-xxxx，按数字排序而不是字符串排序"""
    parts = []
    for seg in (code or "").split("-"):
        parts.append((0, int(seg)) if seg.isdigit() else (1, seg))
    return parts


def print_pickup_sections(rows, multi):
    """待取件按驿站汇总：同一驿站一段，一次拿完"""
    pickup = [r for r in rows if r["status"] in PICKUP_STATUS]
    if not pickup:
        return
    by_station = {}
    no_station = []
    for r in pickup:
        st = (r.get("station") or "").strip()
        if st:
            by_station.setdefault(st, []).append(r)
        else:
            no_station.append(r)

    total_codes = sum(1 for r in pickup if r.get("pickup_code"))
    head = f"\n待取件 {len(pickup)} 件"
    if by_station:
        head += f"（{len(by_station)} 个驿站，{total_codes} 个取件码）"
    print(head)

    for st, group in sorted(by_station.items(), key=lambda kv: -len(kv[1])):
        tel = next((r.get("station_tel") for r in group if r.get("station_tel")), "")
        hours = next((r.get("station_hours") for r in group if r.get("station_hours")), "")
        meta = " · ".join(x for x in (tel, hours) if x)
        print(f"\n▌{st}" + (f"（{meta}）" if meta else ""))
        group.sort(key=lambda r: (0 if r.get("pickup_code") else 1,
                                  code_sort_key(r.get("pickup_code"))))
        width = max([len(r.get("pickup_code") or "") for r in group] + [3])
        for r in group:
            code = r.get("pickup_code") or ""
            label = code.ljust(width) if code else "无码".ljust(width)
            extra = []
            if multi and r.get("account"):
                extra.append(f"[{r['account']}]")
            if r["status_text"].endswith("直投"):
                extra.append("驿站直投")
            if r.get("title"):
                extra.append(short_title(r["title"]))
            print(f"  {label}  {r['company']} {r['mailNo']}  " + " ".join(extra))
        # 保管期提醒：驿站一般保管 3–5 天，超时退件
        ages = [days_since(r.get("station_in_time") or r.get("update_time")) for r in group]
        ages = [a for a in ages if a is not None]
        if ages:
            d = int(max(ages))
            if d >= 3:
                print(f"  ⚠ 最早一件已在站 {d} 天，驿站通常保管 3–5 天，尽快去取")
            elif d >= 1:
                print(f"  最早一件到站 {d} 天")
        hints = [CODE_STATE_TEXT.get(r.get("code_state") or "", "") for r in group]
        hints = [h for h in hints if h]
        for h in sorted(set(hints)):
            print(f"  提示：{h}")

    if no_station:
        print(f"\n待取件（无驿站信息）{len(no_station)} 件")
        for r in no_station:
            code = r.get("pickup_code") or ""
            print(f"  · {tag_of(r, multi)}{r['company']} {r['mailNo']} [{r['status_text']}]"
                  + (f"  取件码 {code}" if code else ""))
            if r.get("title"):
                print(f"    商品：{short_title(r['title'], 40)}")


def print_transit_sections(rows, multi):
    """派送中 / 在途 / 异常 分区"""
    sending = [r for r in rows if r["status"] in ("SEND", "SENDING")]
    transit = [r for r in rows if r["status"] in ("TRANSIT", "TRANSPORT", "ACCEPT", "GOT", "CREATE", "RESEND")]
    abnormal = [r for r in rows if r["status"] in ABNORMAL_STATUS]

    if sending:
        print(f"\n派送中 {len(sending)} 件")
        for r in sending:
            line = f"  · {tag_of(r, multi)}{r['company']} {r['mailNo']}"
            if r.get("postman"):
                line += f"  快递员 {r['postman']}"
            print(line)
            if r.get("latest") and r["latest"] != r["status_text"]:
                print(f"    {r['latest'][:60]}")
            if r.get("title"):
                print(f"    商品：{short_title(r['title'], 40)}")

    if transit:
        print(f"\n在途 {len(transit)} 件")
        for r in transit:
            print(f"  · {tag_of(r, multi)}{r['company']} {r['mailNo']} [{r['status_text']}]"
                  + (f"  {short_title(r['title'], 20)}" if r.get("title") else ""))

    if abnormal:
        print(f"\n物流异常 {len(abnormal)} 件")
        for r in abnormal:
            line = f"  · {tag_of(r, multi)}{r['company']} {r['mailNo']} [{r['status_text']}]"
            print(line)
            reason = (r.get("detail") or r.get("latest") or "").strip()
            if reason:
                print(f"    原因：{reason[:70]}")
            if r.get("pickup_code"):
                print(f"    取件码 {r['pickup_code']}（该件实际已到站，可凭码取）")


def print_track(r, multi):
    print(f"单号 {r['mailNo']}  {r['company']}  [{r['status_text']}]")
    if r.get("account"):
        print(f"归属：[{r['account']}]")
    if r.get("title"):
        print(f"商品：{r['title']}")
    if r.get("consign_time"):
        print(f"揽收：{r['consign_time']}")
    if r.get("station_in_time"):
        label = "到站" if r["status"] in PICKUP_STATUS else "到站/派送"
        print(f"{label}：{r['station_in_time']}")
    if r.get("update_time"):
        print(f"更新：{r['update_time']}")
    if r.get("signed_time"):
        print(f"签收：{r['signed_time']}")
    if r.get("pickup_code"):
        print(f"取件码：{r['pickup_code']}")
    if r.get("station"):
        meta = " · ".join(x for x in (r.get("station_tel"), r.get("station_hours")) if x)
        print(f"驿站：{r['station']}" + (f"（{meta}）" if meta else ""))
    if r.get("postman"):
        print(f"快递员：{r['postman']}")
    if r.get("detail"):
        print(f"最新：{r['detail']}")
    print("说明：菜鸟详情页的逐节点轨迹接口未公开（App 端加密），此处为接口能拿到的全部字段")


def main():
    ap = argparse.ArgumentParser(description="菜鸟我的快递查询（按手机号）")
    ap.add_argument("--cookie", help="淘宝/菜鸟 Cookie 字符串")
    ap.add_argument("--cookie-file", default=None,
                    help="Cookie 文件路径；多个用英文逗号分隔（默认读 ~/.cainiao_accounts.json，"
                         "没有则读主号与 b 号）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--pending", action="store_true", help="只看未签收")
    ap.add_argument("--page-size", type=int, default=20)
    ap.add_argument("--check", action="store_true",
                    help="只校验登录态是否有效；有效输出 OK，失效输出 EXPIRED（退出码 2）")
    ap.add_argument("--diff", action="store_true",
                    help="只输出与上次快照相比的新包裹和状态变化")
    ap.add_argument("--quiet", action="store_true",
                    help="配合 --diff 使用：无变化时不输出任何内容")
    ap.add_argument("--all", action="store_true",
                    help="连物流异常件一起显示（默认隐藏）")
    ap.add_argument("--no-code", action="store_true",
                    help="跳过取件码查询（更快，但待取件不显示取件码）")
    ap.add_argument("--signed", action="store_true",
                    help="额外显示最近已签收的包裹（默认只看待取件和在途）")
    ap.add_argument("--track", default="", metavar="单号",
                    help="只查这一个单号：状态、驿站、取件码、快递员、最后一条物流描述")
    args = ap.parse_args()

    t0 = time.time()
    accounts = load_accounts(args)
    if not accounts:
        print(f"缺少 Cookie。请先把登录后的 Cookie 写入 {COOKIE_FILE}", file=sys.stderr)
        print("获取方式：python3 scripts/qr_browser.py relogin --account main", file=sys.stderr)
        sys.exit(1)

    for _, _, path in accounts:
        w = perm_warn(path) if path != "<inline>" else None
        if w:
            print(w, file=sys.stderr)

    packages = []
    ret = "SUCCESS"
    failed = []
    station_info = {}
    per_account = []
    for label, jar, _path in accounts:
        pkgs, r = fetch_all(jar, page_size=args.page_size)
        if not r.startswith("SUCCESS"):
            failed.append((label, r))
            if len(accounts) == 1:
                ret = r
            continue
        per_account.append((label, len(pkgs)))
        for p in pkgs:
            p = dict(p)
            p["_account"] = label
            packages.append(p)
        # 取件码：失败只提示，不影响主列表
        if not args.no_code and not args.check:
            try:
                got = fetch_station_info(jar)
                for _v in got.values():
                    _v["account"] = label
                station_info.update(got)
            except Exception as e:
                print(f"[{label}] 取件码获取失败：{e}", file=sys.stderr)

    for label, r in failed:
        print(f"[{label}] 登录态异常：{r}", file=sys.stderr)
    if failed and len(failed) == len(accounts):
        ret = failed[0][1]

    if args.check:
        mode = "check"
        if not ret.startswith("SUCCESS"):
            print(f"EXPIRED::{ret}")
            log_run(mode, {"ret": ret, "failed": [l for l, _ in failed]}, time.time() - t0)
            sys.exit(2)
        for label, n in per_account:
            record_auth(label, n)
        if args.quiet:
            # 早间静默检测：一切正常时不产生任何输出
            log_run(mode, {"ret": ret, "accounts": per_account}, time.time() - t0)
            sys.exit(0)
        print(f"OK::{len(packages)}")
        for label, n in per_account:
            print(f"  {label}: {n} 条", file=sys.stderr)
        log_run(mode, {"ret": ret, "accounts": per_account}, time.time() - t0)
        sys.exit(0)

    if args.track:
        rows_all = [norm(p) for p in packages]
        for r in rows_all:
            info = station_info.get((r["mailNo"] or "").upper())
            if info:
                r["pickup_code"] = info["code"]
                r["code_state"] = info["code_state"]
                r["station"] = info["station"]
                r["station_tel"] = info["tel"]
                r["station_hours"] = info["hours"]
                r["station_in_time"] = info["time"]
        want = args.track.strip().upper()
        hit = next((r for r in rows_all if r["mailNo"].upper() == want), None)
        if not hit:
            print(f"没有查到单号 {args.track}")
            print("可能原因：不属于本账号名下、或该件没有推送到菜鸟")
            log_run("track", {"miss": want}, time.time() - t0)
            sys.exit(3)
        print_track(hit, len(accounts) > 1)
        log_run("track", {"hit": want, "status": hit["status"]}, time.time() - t0)
        return

    if not packages:
        if args.json:
            print(json.dumps({"ret": ret, "packages": []}, ensure_ascii=False, indent=2))
        else:
            if ret.startswith("SUCCESS"):
                print("当前没有查到包裹。")
            else:
                print(f"接口返回：{ret}")
                print("若提示登录/会话失效，说明 Cookie 已过期：python3 scripts/qr_browser.py relogin --account main")
        log_run("query", {"ret": ret, "n": 0}, time.time() - t0)
        sys.exit(0)

    rows = [norm(p) for p in packages]

    # 贴上取件码 / 驿站信息
    for r in rows:
        info = station_info.get((r["mailNo"] or "").upper())
        if info:
            r["pickup_code"] = info["code"]
            r["code_state"] = info["code_state"]
            r["station"] = info["station"]
            r["station_tel"] = info["tel"]
            r["station_hours"] = info["hours"]
            r["station_qr"] = info["qr_url"]
            r["station_in_time"] = info["time"]

    # 物流异常件默认整条不展示；但若已经拿到有效取件码，说明实际可去取，保留
    if not args.all:
        rows = [r for r in rows
                if r["status"] not in ABNORMAL_STATUS or r.get("pickup_code")]

    # 补「非淘包裹」：快递员直投驿站、或来自其他平台的件不进淘宝列表，
    # 但只要在驿站待取就必须让用户看到，否则会漏件。
    if station_info and not args.no_code:
        known = {(r["mailNo"] or "").upper() for r in rows}
        for mail, info in station_info.items():
            if mail in known or info.get("status") != "AGENT_SIGN":
                continue
            rows.append({
                "mailNo": mail,
                "company": info.get("company") or "",
                "status": "AGENT_SIGN",
                "status_text": "待取件·驿站直投",
                "title": "",
                "latest": info.get("detail") or "",
                "update_time": info.get("time") or "",
                "cp_code": "",
                "account": info.get("account") or "",
                "postman": "",
                "pickup_code": info.get("code") or "",
                "code_state": info.get("code_state") or "",
                "station": info.get("station") or "",
                "station_tel": info.get("tel") or "",
                "station_hours": info.get("hours") or "",
                "station_qr": info.get("qr_url") or "",
                "station_in_time": info.get("time") or "",
                "consign_time": "",
                "signed_time": "",
            })
    # 按单号去重；同一包裹出现在多个账号时合并账号标签
    merged = {}
    deduped = []
    for r in rows:
        key = pkg_key(r)
        if key in merged:
            prev = merged[key]
            have = (prev.get("account") or "").split(",")
            if r["account"] and r["account"] not in have:
                prev["account"] = (prev.get("account", "") + "," + r["account"]).strip(",")
            if not prev.get("pickup_code") and r.get("pickup_code"):
                prev["pickup_code"] = r["pickup_code"]
                prev["code_state"] = r.get("code_state") or ""
                prev["station"] = r.get("station") or ""
                prev["station_tel"] = r.get("station_tel") or ""
                prev["station_hours"] = r.get("station_hours") or ""
            continue
        merged[key] = r
        deduped.append(r)
    rows = deduped
    multi = len(accounts) > 1

    if args.diff:
        first_run = not os.path.exists(STATE_FILE)
        prev = load_state()
        new_rows, changed = diff_rows(rows, prev)
        save_state(rows)
        for label, n in per_account:
            record_auth(label, n)
        if first_run:
            print(f"已建立基线快照（{len(rows)} 件），下次开始只报变化")
            log_run("diff", {"baseline": len(rows)}, time.time() - t0)
            return
        if not new_rows and not changed:
            if not args.quiet:
                print("无新动态")
            log_run("diff", {"new": 0, "changed": 0}, time.time() - t0)
            return
        if args.json:
            print(json.dumps({
                "new": new_rows,
                "changed": [{"package": r, "from": old} for r, old in changed],
            }, ensure_ascii=False, indent=2))
            return
        for r in new_rows:
            code = r.get("pickup_code") or ""
            print(f"新包裹  {tag_of(r, multi)}{r['company']} {r['mailNo']}  [{r['status_text']}]"
                  + (f"  取件码 {code}" if code else ""))
            if r["title"]:
                print(f"   商品：{short_title(r['title'], 40)}")
            if r.get("station"):
                print(f"   驿站：{r['station']}")
        for r, old in changed:
            print(f"状态变化  {tag_of(r, multi)}{r['company']} {r['mailNo']}  {old} → {r['status_text']}"
                  + (f"  取件码 {r['pickup_code']}" if r.get("pickup_code") else ""))
        note = credential_note(accounts)
        if note:
            print(note)
        log_run("diff", {"new": len(new_rows), "changed": len(changed)}, time.time() - t0)
        return

    if args.pending:
        rows = [r for r in rows if r["status"] != "SIGN"]

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return

    signed = [r for r in rows if r["status"] == "SIGN"]
    signed.sort(key=lambda r: r["update_time"], reverse=True)
    body = [r for r in rows if r["status"] != "SIGN"]

    print_pickup_sections(body, multi)
    print_transit_sections(body if args.all else
                           [r for r in body if r["status"] not in ABNORMAL_STATUS], multi)

    if not body:
        print("\n当前没有待取件和在途的包裹")

    # 已签收默认不展示，--signed 才看
    if args.signed and not args.pending and signed:
        print(f"\n已签收（{len(signed)} 件，显示最近 5 件）")
        for r in signed[:5]:
            print(f"  · {tag_of(r, multi)}{r['company']} {r['mailNo']}  {(r.get('signed_time') or r['update_time'])[:10]}")

    log_run("query", {"n": len(rows), "accounts": per_account,
                      "pickup": sum(1 for r in rows if r["status"] in PICKUP_STATUS)},
            time.time() - t0)


if __name__ == "__main__":
    main()
