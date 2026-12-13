# cainiao-express

按手机号查询名下全部快递包裹 —— 不用输单号。

基于菜鸟 H5「我的快递」的 mtop 接口实现，一路拿到全量列表（含快递公司、运单号、物流状态、商品标题），再二次调 PDS 接口补上**驿站取件码**。默认输出按驿站聚合，去驿站照着清单拿件。

## 为什么是菜鸟

快递查询服务商（快递100、快递鸟等）只提供「单号 → 轨迹」，没有「手机号 → 单号」这一层。知道手机号就能倒推出所有在途包裹的能力，只存在于电商平台和菜鸟手里，因为它们能看到下单时填写的收件手机号。

菜鸟 App 的接口走 QUIC + `x-sign`，无法抓包复刻；但它的 H5 页面用的是公开的 mtop 签名算法，所以本工具走 H5 通道。

## 安装

```bash
git clone <repo-url> ~/.doubao/skills/cainiao-express
# 或者直接复制到你的技能目录
```

查询脚本只需 Python 3.8+ 标准库；扫码授权脚本额外需要 `websocket-client`（`qrcode` 仅在纯 HTTP 备用流程里用到）。

## 使用

```bash
python3 scripts/cainiao_mine.py                     # 待取件按驿站汇总 + 派送中 + 在途
python3 scripts/cainiao_mine.py --track <运单号>     # 单件详情：驿站/取件码/快递员电话/异常原因
python3 scripts/cainiao_mine.py --pending           # 只看未签收
python3 scripts/cainiao_mine.py --all               # 连物流异常一起看（默认整条隐藏）
python3 scripts/cainiao_mine.py --json              # 结构化输出
python3 scripts/cainiao_mine.py --no-code           # 跳过取件码查询（快约 2 秒）
python3 scripts/cainiao_mine.py --check             # 校验登录态 + 每账号条数 + 权限告警
python3 scripts/cainiao_mine.py --diff --quiet      # 只报变化、无变化零输出（挂定时任务）
```

输出示例：

```
待取件 3 件（1 个驿站，3 个取件码）

▌XX 驿站（000-0000-0000 · 周一至周日09:00–21:00）
  5-1-xxxx   中通快递 YDxxxxxxxxxx  [家人] 驿站直投
  7-2-xxxx   中通快递 YDxxxxxxxxxx  [家人] 商品简称
  10-2-xxxx  中通快递 YDxxxxxxxxxx  [家人] 商品简称
  ⚠ 最早一件已在站 4 天，驿站通常保管 3–5 天，尽快去取
```

- 同一驿站合并成一段，取件码按数字序（5-1 / 7-2 / 10-2）
- 到站 ≥3 天自动加保管期提醒
- 拿不到数字码时给降级提示：`needSms`（需在菜鸟 App 内短信验证）、`openBox`（柜机/门禁凭身份码）
- `驿站直投` 是快递员直投、淘宝列表里没有的「非淘包裹」，已按运单号补入
- 物流异常默认不显示（`--all` 才展开并给退回原因）；异常件若已有有效取件码仍会展示

## 多账号

接口是账号级聚合，不接收手机号参数。

| 情况 | 做法 |
|---|---|
| 同一淘宝账号下加绑手机号 | 菜鸟 App → 我的 → 设置 → 手机号管理，加完即生效 |
| 家人是另一个淘宝账号 | 单独扫一份 Cookie |

账号清单写在 `~/.cainiao_accounts.json`：

```json
{"accounts": [
  {"name": "我",   "cookie_file": "~/.cainiao_cookie.txt"},
  {"name": "家人", "cookie_file": "~/.cainiao_cookie_b.txt"}
]}
```

没有该文件时退回读默认两份 Cookie。查询多账号并行、按「单号+快递公司」去重。

## 授权

推荐扫码，1–2 分钟，**不需要代理、不需要装证书**。走本机真实 Chrome（CDP），因为纯 HTTP 扫码会被淘宝风控判「登录环境异常」：

```bash
# 一条命令：复位 → 出码 → 等扫码 → 导出 Cookie → 校验
python3 scripts/qr_browser.py relogin --account main
# 第二个账号（家人淘宝号）必须带 --reset，避免沿用上一个账号的 profile
python3 scripts/qr_browser.py relogin --account b --reset
```

输出 `QR_READY:~/.cainiao_qr.png` 后手机淘宝扫码并点「确认登录」；成功打印 `LOGIN_OK` + `VERIFY_OK:N`，Cookie 以 600 权限写入对应文件，并更新 `~/.cainiao_auth.json`。

被要求短信验证时打印 `SMS_VERIFY_NEEDED`，拿验证码：

```bash
python3 scripts/qr_browser.py verify --account main --code <验证码>
```

分步模式仍可用：`start` → `wait` → `grab`，`reset` 清浏览器 profile。

依赖（一次性）：

```bash
python3 -m pip install --target ~/.cainiao_pylib websocket-client
```

备选：本机跑着 Whistle 时，手机登录后可以一条命令换 Cookie：

```bash
python3 scripts/grab_cookie.py
```

Cookie 寿命没有固定天数：改密码、在别处重新登录、长期零访问、异地异常登录都会立刻作废。

## 运维

- `~/.cainiao_state.json`：`--diff` 快照，删掉即重建基线
- `~/.cainiao_auth.json`：每账号最后一次成功访问时间，久未通时 `--check` 会提示
- `~/.cainiao_run.log`：JSONL 运行日志（模式/耗时/账号条数/失败原因），排查「昨天为什么没推」先看它

挂定时任务用 `python3 scripts/cainiao_mine.py --diff --quiet`。多机部署时每台机器各需一份脚本与 Cookie，复授权后同步 Cookie 并删掉目标机的 state 重建基线。

原理、复授权细节、故障排查见 [SKILL.md](./SKILL.md) 与 `references/`。

## 已知边界

- 京东自营、部分拼多多直营件不进菜鸟，查不到
- 淘宝开启「订单号码保护」时个别件不带手机号推送
- 逐节点轨迹接口未公开（App 端加密），`--track` 给的是接口全部可用字段 + 最后一条物流描述
- 只能读，不做下单、改地址、预约取件

## 免责声明

- 本工具仅供个人查询自己的包裹使用，请勿用于批量抓取或商业用途
- 接口为第三方非公开接口，可能随时变更或失效
- Cookie 等同于账号登录态，请仅保存在本机，不要提交到仓库或分享

## License

MIT
