# 排错与运维

## 排查顺序

1. `python3 scripts/cainiao_mine.py --check` —— 先分清是登录态问题还是数据问题
2. 看 `~/.cainiao_run.log` 最后一行 —— 包含模式、耗时、账号条数、失败原因
3. 看 stderr 有没有 `PERM_WARN`（Cookie 权限不是 600）、`取件码获取失败`、`登录态异常`

## 故障表

| 现象 | 原因 | 处理 |
|---|---|---|
| `EXPIRED::FAIL_SYS_SESSION_EXPIRED` | Cookie 所属登录态被作废（别处重新登录/改密码/长期不用） | `qr_browser.py relogin --account main`（第二账号用 `--account b`） |
| `EXPIRED::FAIL_SYS_TOKEN_EMPTY` | `_m_h5_tk` 缺失或过期 | 脚本会重签一次；仍失败说明登录态整体失效，重扫 |
| 待取件没显示取件码 | 驿站 `needSms`（要短信验证）或柜机/门禁站 | 输出里已有降级提示；数字码需在菜鸟 App 内验证一次后重查 |
| 待取件件数比 App 少 | 快递员直投驿站的「非淘包裹」不在淘宝列表 | 已在代码里按 PDS 补入并标 `驿站直投`；仍缺则看 PDS 是否分页没取全 |
| `--track` 查不到单号 | 不属于本账号、或该件没推送到菜鸟 | 换对应账号；京东自营/部分拼多多直营件本来不进菜鸟 |
| 输出里没有「物流异常」 | 默认隐藏（用户要求） | 加 `--all` 看，会附退回/异常原因 |
| 取件码获取失败（stderr） | PDS 接口被限流或网关异常 | 主列表不受影响；稍后重跑，或 `--no-code` 先看状态 |
| 云端任务一次报十几条“状态变化” | 云端基线是旧的 | 删云端 `~/.cainiao_state.json`，重跑 `--diff` 建基线 |
| 云端任务天天报 `EXPIRED::` | Cookie 没同步到云电脑 | 按 references/auth.md「同步到云电脑」三步 |
| `PERM_WARN::... 权限为 644` | Cookie 文件权限过宽 | `chmod 600 ~/.cainiao_cookie*.txt` |
| 首次 `--diff` 输出「已建立基线快照」 | 正常 | 这是首跑，只建基线不报变化 |
| 加了新账号后 `--diff` 刷屏 | 新账号的件全是“新包裹” | 属正常；先删 state 再跑一次 |

## 扫码相关

| 现象 | 处理 |
|---|---|
| 二维码扫了提示失效 | 超过 2–3 分钟，重跑 `relogin` |
| 扫完一直 `SCANNED` | 手机上没点「确认登录」 |
| 扫完仍「亲，请登录」、无 `unb` | Chrome 被识别为自动化；`--reset` 后重来，别用 headless |
| `login_unusual.htm` | 风控页；`--reset` 重扫，换移动网络，最后才用 Whistle |
| 二维码只剩半截 | 用 `qr_browser.py` 自带裁剪（按 deviceScaleFactor 换算），别手改坐标 |

## 日常运维要点

- 两台机器各一份脚本、Cookie、快照、日志；改动脚本要两边都同步，并用 `md5` 或 `wc -c` 核对一致
- 改代码前先备份到 `/tmp`，改完至少跑 `--check` + 一次普通查询
- 定时任务用 `--diff --quiet`；`--quiet` 只在无变化时压掉输出，有变化照常打印
- 日志会缓慢增长，可定期截断：`: > ~/.cainiao_run.log`
- 想让某个账号的件不参与合并，把它从 `~/.cainiao_accounts.json` 里去掉即可，不用改代码
