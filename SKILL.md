---
name: cainiao-express
description: 按手机号查询名下全部快递包裹（菜鸟数据源），无需输入任何单号。当用户问「我的快递到哪了」「有几个包裹在路上」「今天有什么快递要到」「有哪些快递还没取」「某个单号到哪了」或需要包裹到件/取件码提醒时使用。依赖菜鸟登录态 Cookie，失效时用 qr_browser.py relogin 扫码复授权。
---

# 菜鸟「我的快递」——按手机号查全量包裹

## 快速开始

脚本在 `scripts/` 下，Cookie 在 `~/.cainiao_cookie.txt`（主号）与 `~/.cainiao_cookie_b.txt`（第二账号）。

```bash
# 1) 看当前要拿的件（默认输出：待取件按驿站汇总 → 派送中 → 在途）
python3 scripts/cainiao_mine.py

# 2) 查某一件的全部信息（状态/驿站/取件码/快递员/最后一条物流描述）
python3 scripts/cainiao_mine.py --track <运单号>

# 3) 只校验登录态（有效 OK::N，失效 EXPIRED::原因 + 退出码 2）
python3 scripts/cainiao_mine.py --check

# 4) 定时任务用：只报变化，无变化零输出
python3 scripts/cainiao_mine.py --diff --quiet
```

其他开关：`--json` 结构化输出、`--pending` 只看未签收、`--all` 连物流异常一起看、`--signed` 补看最近已签收、`--no-code` 跳过取件码查询（快约 2 秒）、`--check --quiet` 只报失效不报正常（给早间检测用）。

## 输出怎么读

**待取件按驿站汇总**——同一驿站一段，直接照着走一趟：

```
待取件 3 件（1 个驿站，3 个取件码）

▌XX 驿站（000-0000-0000 · 周一至周日09:00–21:00）
  5-1-xxxx   中通快递 YDxxxxxxxxxx  [家人] 驿站直投
  7-2-xxxx   中通快递 YDxxxxxxxxxx  [家人] 商品简称
  10-2-xxxx  中通快递 YDxxxxxxxxxx  [家人] 商品简称
  ⚠ 最早一件已在站 4 天，驿站通常保管 3–5 天，尽快去取
```

- 取件码按数字排序（5-1 / 7-2 / 10-2），多账号时行尾标 `[我]` / `[家人]`
- **保管期提醒**：到站 ≥3 天自动加一行警告（驿站超时退件）
- `驿站直投` = 快递员直投、淘宝列表里没有的「非淘包裹」，已按运单号补入（不补会漏件）
- **拿不到数字码时给降级提示**：`needSms`（驿站要短信验证，需在菜鸟 App 内验证一次）、`openBox`（柜机/门禁，到站扫码或凭身份码）

**派送中**单独一节，带快递员电话；**在途**压成一行一件；**物流异常**默认整条不显示（用户要求），`--all` 才展开并给退回/异常原因——但异常件若已拿到有效取件码，说明实际能取，仍会展示。

**取件码来源**：列表接口 `querytaobaopackagelist` 自身不含取件码，需二次调 PDS 接口 `queryPdsPackageDataList`（h5api 网关、jsv 2.7.4、首请求必返 TOKEN_EMPTY 后重签重试）。细节见 `references/troubleshooting.md`。

## 授权：扫码（本机 Chrome，无需代理）

```bash
# 一条命令串起「复位 → 出码 → 等扫码 → 导出 Cookie → 校验」
python3 scripts/qr_browser.py relogin --account main        # 我（~/.cainiao_cookie.txt）
python3 scripts/qr_browser.py relogin --account b --reset   # 家人（~/.cainiao_cookie_b.txt）
```

流程要点：

1. `relogin` 输出 `QR_READY:~/.cainiao_qr.png`，把这张图发给用户
2. 手机**淘宝 App**「扫一扫」→ 手机上再点一次「确认登录」（只扫不点会停在 SCANNED 后过期）
3. 输出 `LOGIN_OK` + `VERIFY_OK:N` 即成功，Cookie 自动写入对应文件（600）并更新 `~/.cainiao_auth.json`
4. 被要求短信验证时输出 `SMS_VERIFY_NEEDED`，拿到验证码后：
   `python3 scripts/qr_browser.py verify --account main --code <码>`

换账号必须先 `--reset` 清空 `/tmp/tbprof`，否则会沿用上一个账号的登录态。二维码 2–3 分钟过期，过期重跑 `relogin`。

## 多手机号 / 多账号

接口是**账号级聚合**，不接收手机号参数，返回当前淘宝账号在菜鸟绑定的全部收件手机号。

| 情况 | 做法 |
|---|---|
| 同一淘宝账号下加绑手机号 | 在菜鸟 App → 我的 → 设置 → 手机号管理 添加，不用改脚本、不用重新授权 |
| 家人是另一个淘宝账号 | 单独扫一份 Cookie：`relogin --account <名字>` |

账号清单在 `~/.cainiao_accounts.json`，加账号只改这个文件：

```json
{"accounts": [
  {"name": "我",   "cookie_file": "~/.cainiao_cookie.txt"},
  {"name": "家人", "cookie_file": "~/.cainiao_cookie_b.txt"}
]}
```

没有这个文件时自动退回读默认两份 Cookie，文件名里的后缀会当标签（`[B]`）。查询时多账号并行合并、按「单号 + 快递公司」去重，同一件出现在两个账号时标签合并成 `[我,家人]`。

## 增量检查与定时任务

- 快照 `~/.cainiao_state.json`（600）：首跑 `--diff` 只建基线不报变化，之后只报「新包裹」和「状态变化」
- `--diff --quiet` 无变化零输出，适合挂定时任务（当前：每天 18:10，云电脑）
- **日报末尾自带凭据寿命**：`凭据：我 2.1 天 / 家人 0.3 天`；某账号超过 4 天会追加一行重扫警告。寿命按 Cookie 文件修改时间算，重扫后自动归零
- **早间静默检测**：`python3 scripts/cainiao_mine.py --check --quiet` —— 正常时零输出（退出码 0），失效时输出 `EXPIRED::原因`（退出码 2）。当前：每天 08:00 跑，只在掉线时打扰
- 运行日志 `~/.cainiao_run.log`：每行 JSON，记录模式、耗时、账号条数、待取件数；排查「昨天为什么没推」先看它
- `~/.cainiao_auth.json`：每账号最后一次成功访问时间；`--check` 会据此判断多久没通

**实测寿命**：浏览器扫码导出的会话 Cookie 大约 5 天被服务端回收（不是网络问题，也不是云电脑 IP 变化——失效后在家庭宽带测同样报 Session 过期）。根因是会话缺少 `sdkSilent` 续期链，只能靠一次性登录票支撑。所以重扫要按 4~5 天为周期预防

**云电脑与 Mac mini Home 是两台独立机器，各需一份脚本 + Cookie**：

| 项 | 云电脑（定时任务跑这里） | Mac mini Home（扫码、手动查） |
|---|---|---|
| 脚本 | `/home/user/.../.user_skills/cainiao-express/scripts/` | `~/Library/Application Support/Doubao/Default/.../scripts/` |
| Cookie / 快照 | `/home/user/.cainiao_*` | `~/.cainiao_*` |

复授权后必须同步 Cookie 到云电脑，并删除云端 `~/.cainiao_state.json` 重建基线（不删会一次报十几条“状态变化”）。

## 已知边界

- 京东自营、部分拼多多直营件不进菜鸟，查不到
- 淘宝「订单号码保护」开启时个别件不带手机号推送；在淘宝隐私设置里关闭后再下单可解决
- `needSms` 驿站、柜机/门禁站没有数字取件码，只能凭身份码（已在输出里给提示）
- **逐节点轨迹拿不到**：菜鸟详情页轨迹接口未公开（App 端加密），`--track` 给的是接口全部可用字段 + 最后一条物流描述；要逐节点得看菜鸟 App
- 只能读，不做下单、改地址、预约取件

## 隐私

- Cookie、二维码是登录凭证：权限 600，绝不进 Git、不进聊天记录
- 脚本不收集上传任何数据；输出里的手机号/地址已由接口脱敏

详细流程见 `references/auth.md`（复授权、跨机同步、Whistle 备选），排错见 `references/troubleshooting.md`。
