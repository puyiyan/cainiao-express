# 授权与复授权（详细流程）

菜鸟查询的唯一门槛就是淘宝登录态。Cookie 只能靠真实浏览器扫码获得，纯 HTTP 扫码会被风控拦。

## 判断是否失效

```bash
python3 scripts/cainiao_mine.py --check
# 退出码 0 + OK::N           → 有效（N 是原始条目数）
# 退出码 2 + EXPIRED::原因   → 失效
```

常见失效返回：`FAIL_SYS_SESSION_EXPIRED`（会话过期）、`FAIL_SYS_TOKEN_EMPTY`（令牌为空）、`FAIL_SYS_USER_VALIDATE`（非法请求）。

有效期没有固定天数：`_m_h5_tk` 约 24 小时（脚本自动刷新），真正决定寿命的是 `cookie2` / `unb`。**改密码、在别处重新登录、点“注销全部设备”、超过一周零访问、异地/异常登录**都会立刻作废。

## 标准复授权（1–2 分钟）

```bash
# 主号（我）
python3 scripts/qr_browser.py relogin --account main

# 第二账号（家人）——必须带 --reset，避免沿用上一个账号的 profile
python3 scripts/qr_browser.py relogin --account b --reset
```

输出含义：

| 输出 | 含义 | 下一步 |
|---|---|---|
| `QR_READY:~/.cainiao_qr.png` | 二维码已生成 | 把图发给用户，手机淘宝扫 + 点确认 |
| `LOGIN_OK` + `VERIFY_OK:N` | 成功，Cookie 已写入，auth.json 已更新 | 同步到云电脑 |
| `SMS_VERIFY_NEEDED` | 新设备首次登录要短信验证 | 拿验证码跑 `verify --code` |
| `BLOCKED:风控验证页` | 跳到 `login_unusual.htm` | `--reset` 重扫；仍失败改移动网络或走 Whistle |
| `TIMEOUT` | 二维码过期或没点确认 | 重跑 relogin |

短信验证：

```bash
python3 scripts/qr_browser.py verify --account main --code <验证码>
```

页面上需先点「获取校验码」（`#J_GetCode`），15 分钟内有效。`VERIFY_FAIL` 会打印页面提示（位数不对/已过期都会在这里暴露）。

## 同步到云电脑

定时任务跑在云电脑，Cookie 不同步等于没修。三台机器文件互不相通：

1. 把本地 `~/.cainiao_cookie.txt`（或 `_b`）整段内容写到云电脑同一路径，`chmod 600`
2. 云电脑上删 `~/.cainiao_state.json` 重建基线
3. 云电脑跑 `--check` 确认 `OK::N`
4. 云电脑上跑一次 `--diff` 建新基线（否则下一轮会把全量报成变化）

Cookie 只能文本写入目标机，**永远不进 Git、不发聊天**。

## Whistle 抓包（备选）

Chrome 路线反复被风控拦时才用。需要一台与手机同网段的电脑。

1. `w2 start`（记下 8899 端口）
2. 手机 Wi-Fi 配代理指向电脑 IP:8899
3. 手机浏览器访问 `http://<电脑IP>:8899/cgi-bin/rootca` 装根证书，**并在“证书信任设置”里打开开关**（最易漏）
4. 手机浏览器打开 `https://page.cainiao.com/guoguo/app-myexpress-taobao/` 登录，看到列表即可
5. 电脑端 `python3 scripts/grab_cookie.py`（抓第二账号加 `--exclude-main --out ~/.cainiao_cookie_b.txt`）
6. 收尾：关手机代理、`w2 stop`

## 接口与签名备忘

| 项 | 值 |
|---|---|
| 列表接口 | `mtop.cainiao.lpc.packageservice.querytaobaopackagelist`，网关 `acs.m.taobao.com`，jsv 2.6.1 |
| 取件码接口 | `mtop.cainiao.lpc.packageservice.queryPdsPackageDataList`，网关 `h5api.m.taobao.com`，jsv 2.7.4，Referer `https://h5.m.taobao.com/` |
| PDS 入参 | `{"pageSize":50,"currentPage":1,"needTemporality":false,"needDynInfo":"{'needFindTemporality':true,'needAppointment':true}"}`（needDynInfo 是字符串） |
| 取码字段 | `packages[].packageStation.authCode`；驿站 `stationName` / `mobile` / `officeTime`；无码原因看 `authCode=needSms`、`canOpenBox`、`showAuthCode` |
| 签名 | `md5(token + "&" + t + "&" + appKey + "&" + data)`，token 取 `_m_h5_tk` 冒号前，appKey `12574478` |

已验证的死路（别再试）：菜鸟 App 抓包（QUIC + x-sign）、纯 HTTP 扫码、headless Chrome、acs 网关调 PDS（只回 TOKEN_EMPTY）、逐节点轨迹接口（多个猜名全部 `FAIL_SYS_API_NOT_FOUNDED`）。
