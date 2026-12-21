# mi-fitness-merge

[![Tests](https://github.com/LilyCarry/mi-fitness-merge/actions/workflows/test.yml/badge.svg)](https://github.com/LilyCarry/mi-fitness-merge/actions/workflows/test.yml)

**Unofficial workout editor, segment merger, and GPS / FDS uploader for Xiaomi Mi Fitness CN cloud (`https://hlth.io.mi.com`).**

用于拉取、检查、合并、补传及新增小米运动健康（中国区 `hlth.io.mi.com`）运动记录与 GPS 轨迹的命令行工具包。覆盖完整扫码登录、`MiCloudSigner` 请求签名（RC4 drop-1024 + SHA1）、FDS 预签名上传/下载、AES-128-CBC 加解密以及 `gps.bin` / `record.bin` 二进制编解码。

> [!WARNING]
> 本项目为**非官方**个人工具，所涉云端接口与二进制格式属于私有实现，**官方随时可能在无任何通知的情况下更改协议、升级校验或触发账号风控**，本项目不保证长期可用。仅限本人真实历史运动数据的备份、排错与技术研究，**严禁用于刷步数、伪造记录、体测/打卡作弊或任何滥用场景**。使用前请务必阅读文末完整的[免责声明与风险警告](#免责声明与风险警告-disclaimer--risk-warning)。

## 适用场景

- **手表有心率无轨迹 / 手机有轨迹无心率**：跨设备提取 `gps.bin` 重打头部时间戳补传到手表记录，不动原心率明细与训练指标。
- **蓝牙断连导致运动被切成多段**：本地无损合并多段 `record.bin` 与 `gps.bin`，保留真实断连空档，重算概要 JSON 统计字段。
- **新增或回写完整运动记录**：按云端 3 步写入流程上传 `record.bin`、`gps.bin` 与运动概要，直接在小米运动健康 App 中渲染地图与曲线。
- **单独清空已上传的云端 GPS**：通过加密 0 字节覆写清空 `fileType=2` 对象，不影响 `record.bin` 和概要数据。

## 功能与验证状态

| 能力 | 接口 / 命令 | 状态 |
| :--- | :--- | :--- |
| 小米账号扫码登录（兼容 JSON / `Set-Cookie` / 直返 STS） | `login` (`src/mifit/auth.py`) | 已实测通过（中国区） |
| 按日期查询运动概要列表 | `list` (`POST /app/v1/data/get_sport_records_by_time`) | 已实测通过 |
| 下载运动概要与 FDS 明细（`record.bin` / `gps.bin`） | `pull` (`POST /healthapp/service/gen_download_url`) | 已实测通过 |
| 解包检查与字节级 roundtrip 校验 | `inspect` (`gps_binary.py`, `record_binary.py`) | 已实测（GPS v2、手表 `record.bin` v5 无损一致） |
| 同设备多段记录本地合并（保留断连空档，不伪造点） | `merge` (`src/mifit/merger.py`) | 单元测试通过（`avg_speed` 单位为 km/h） |
| 跨设备 GPS 补丁（重打头部时间戳贴合目标手表记录） | `patch-gps` | 已实测字节一致 |
| 仅补传 `gps.bin`（`fileType=2`）到 FDS（不动概要与 `record.bin`） | `upload --gps-only` (`POST /healthapp/service/gen_upload_url` + PUT) | 已实测通过并完成云端回读字节一致校验 |
| 单独清空已上传的 FDS GPS 对象（写入 0 字节密文） | `clear-gps` | 已实测通过并完成云端回读校验（0 字节） |
| 新增/回写完整运动记录（`record.bin` + `gps.bin` + 概要） | `upload` (`POST /app/v1/data/up_sport_records`) | 已实测通过（App 列表、地图、心率/配速/步频曲线与概要均正常渲染） |
| 手机 App 产出的 `record.bin` v8 | `record_binary.py` | 暂不支持（仅手表 v5 等已收录布局支持无损解析） |

> 注：以上“已实测”结论仅代表 `2026-12` 在中国区网关 `https://hlth.io.mi.com` 单次观察结果，不构成对未来版本、其他地区或全部设备的兼容性保证。

HTTP / JSON / 二进制线协议说明见 [docs/UPLOAD_PROTOCOL.md](docs/UPLOAD_PROTOCOL.md)。

## 安装

要求 Python >= 3.10。

```bash
git clone git@github.com:LilyCarry/mi-fitness-merge.git
cd mi-fitness-merge
python -m pip install -e .
```

不安装也可直接通过 `PYTHONPATH=src` 运行模块：

- Windows PowerShell：
  ```powershell
  $env:PYTHONPATH = "src"
  python -m mifit.cli --help
  ```
- Linux / macOS：
  ```bash
  PYTHONPATH=src python -m mifit.cli --help
  ```

## 用法

安装后直接使用 `mifit` 命令；未安装时将下面的 `mifit` 替换为 `python -m mifit.cli`（并设置 `PYTHONPATH=src`）。

### 1. 扫码登录

```bash
mifit login --timeout 240
```

- 会在 `data/login_qr.png` 生成登录二维码，请使用小米手机「设置 -> 小米账号」右上角扫一扫，或米家 / 小米商城 App 扫码确认。
- 登录完成后自动删除临时二维码文件 `data/login_qr.png`（如需保留可加 `--keep-qr`）；默认不打印完整 `login_url`（如需查看可加 `--show-url`）。
- 登录态保存在 `data/session.json`（POSIX 下自动设为 `0600` 权限，且默认**不落盘**账号级高权限 `pass_token`；如确实需要保存请显式传 `--save-pass-token`）。
- 轮询诊断仅输出 HTTP 状态码、`code`、JSON 字段名和 Cookie 名称，不打印任何凭据值。

### 2. 查询运动列表（只读）

```bash
mifit list --start 2026-11-24 --end 2026-11-26
```

时间按中国区 UTC+8 解析。输出每条记录的 `time`、`key`、`proto`、距离、时长和 `sid`。

### 3. 拉取运动概要与 FDS 二进制文件（只读）

```bash
# 拉取指定日期范围全部记录
mifit pull --start 2026-11-24 --end 2026-11-26 --out data/segments

# 仅拉取指定时间戳的记录
mifit pull --start 2026-11-24 --end 2026-11-26 --times 1795606342 1795606343 --out data/segments
```

每条记录会保存到 `data/segments/<time>_<proto>/`，包含 `summary.json`，以及（如果云端存在）`record.bin` 和 `gps.bin`。

### 4. 检查单个分段

```bash
mifit inspect data/segments/1795606342_22
```

显示概要元数据、GPS 头信息与点数、`record.bin` 是否无损解析及心率样本数量。

### 5. 场景 A：同设备断连产生多段记录，本地合并并上传

适用于同一 `sid`、同一 `proto_type` 的多段顺序运动记录：

```bash
# 1) 本地合并
mifit merge data/segments/<seg1> data/segments/<seg2> --out data/merged

# 2) dry-run 预览（默认不发写请求）
mifit upload data/merged

# 3) 确认无误后执行（先上传 FDS，再调用 up_sport_records；若目标记录已存在需显式加 --allow-overwrite，跳过交互确认加 --yes）
mifit upload data/merged --execute
```

- 可选 `--new-start-time <unix_sec>` 指定新的起始时间戳，用于隔离测试而不覆盖原记录。
- 保留真实断连间隔（不插值伪造心率或 GPS 点），对重叠时间戳去重，并重算里程、时长、配速、速度（km/h）、心率、爬升/下降、心率/配速区间等摘要字段。
- 输出 `summary.json`、`gps.bin`、`record.bin` 与 `merge_report.json`。

### 6. 场景 B：跨设备补 GPS（手表有心率无 GPS，手机有 GPS 无心率）

当蓝牙断连导致同时产生两条记录（手表一条完整指标但缺 `gps.bin`，手机一条带完整 `gps.bin`）时，不要把两段距离/时长相加，而是只将手机的 `gps.bin` 重打头部时间戳贴合到手表记录：

```bash
# 1) 本地生成并字节级校验补丁（不修改原目录；默认校验源 GPS 与目标手表时间窗重叠，否则拒绝并提示 --force-time-mismatch）
mifit patch-gps data/segments/<watch_dir> --gps-from data/segments/<phone_dir> --out data/patched_gps

# 2) dry-run 预览
mifit upload data/patched_gps --gps-only

# 3) 确认目标 sid / time / suffix / 字节数无误后执行上传（若云端已有非空 GPS 需显式加 --allow-overwrite，跳过交互确认加 --yes）
mifit upload data/patched_gps --gps-only --execute
```

`--gps-only` 只上传 `fileType=2` 的 `gps.bin` 到 FDS，不调用 `up_sport_records`，不动原手表概要和 `record.bin`，也不删除手机记录。

### 7. 清空单个云端 GPS 对象（默认 dry-run）

由于云端接口没有单独删除 FDS 对象的端点，如需撤回已上传的 `gps.bin`，可通过加密 0 字节覆写清空：

```bash
# dry-run 预览
mifit clear-gps data/patched_gps

# 确认无误后执行（交互输入 yes 确认，或显式加 --yes）
mifit clear-gps data/patched_gps --execute
```

仅覆写 `fileType=2` 对象，不动 `summary.json` 和 `record.bin`。

## 常见问题 (FAQ)

- **为什么用小米运动健康 App 扫码没反应？**
  小米运动健康 App 只识别设备配对码。账号登录二维码必须使用小米手机「设置 -> 小米账号」右上角扫一扫，或使用米家 / 小米商城 App 扫码。
- **补传或清空云端 GPS 后，App 里还是显示旧状态怎么办？**
  App 会优先读取本地缓存的非空 `gps.bin`。补传后若之前打开过无轨迹页面，划掉后台重新打开并下拉刷新即可；清空云端 GPS 后若手机仍显示旧轨迹，需要清理 App 缓存或退出重登。
- **支持哪些区域？**
  目前仅在中国区网关（`https://hlth.io.mi.com`，UTC+8）实测通过。

## 目录结构

```text
.github/workflows/
  test.yml          # GitHub Actions 单元测试工作流
src/mifit/
  auth.py           # 扫码登录、passToken 交换、直接 STS 会话与持久化
  client.py         # hlth.io.mi.com 签名请求与 FDS 上传/下载客户端
  crypto.py         # SkippedRC4、MiCloudSigner、FdsKeys、FdsAes (AES-128-CBC)
  gps_binary.py     # GPS 二进制 (v1/v2/v3) 解析与编码（v4 TGC 只读）
  record_binary.py  # 秒级明细 RECORD 二进制解析与无损分段编码
  merger.py         # 多段运动记录合并与运动概要 JSON 字段重算
  cli.py            # mifit CLI 入口
tests/              # 认证、加解密、FDS、GPS/RECORD 二进制、合并与 CLI 单元测试
docs/
  UPLOAD_PROTOCOL.md  # 云端上传与 FDS 线协议文档
```

## 运行测试

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## 免责声明与风险警告 (Disclaimer & Risk Warning)

使用、下载、修改或分发本仓库任何代码、脚本与文档，即表示你已充分阅读、理解并同意以下全部条款：

1. **非官方与商标声明**
   本项目为独立开源工具，与小米集团（Xiaomi Corporation）、小米运动健康（Mi Fitness）及其任何关联方均无任何官方关系、授权、合作或背书。文中提及的所有产品名称、品牌及商标均归其各自权利人所有。

2. **接口随时变更与可用性风险**
   本工具所涉及的云端接口路径、鉴权流程、签名算法、加密参数及二进制数据结构均为非公开私有协议。官方**随时可能在无任何事前通知的情况下修改、下线接口、调整格式或加强服务端校验**。本项目不承诺长期可用，也不保证兼容未来或全部地区、全部硬件型号及全部客户端版本。

3. **账号风控与数据损坏风险**
   - 使用非官方客户端访问或写入云端数据可能违反相关平台的服务条款与使用协议。
   - 写操作存在**数据被覆盖、统计异常、多端同步冲突、接口拒收、账号触发风控、健康数据同步受限乃至账号封禁**等风险。
   - 即使本工具默认启用 dry-run 且不自动删除记录，任何云端写入均具有潜在不可逆影响；请务必先做好本地备份、优先使用隔离时间戳验证，并自行承担操作后果。

4. **使用策略与严禁滥用（非许可附加限制）**
   > 说明：本条为本项目维护者的使用倡导、不予支持边界与免责说明，**不对 [LICENSE](LICENSE)（Apache License 2.0 Section 2）授予的开源许可构成任何附加限制**。

   本项目设计初衷仅限用于**本人真实运动数据的备份、故障排查（如蓝牙断连补轨迹/合并分段）及个人技术学习研究**。维护者明确反对且不支持将本项目用于以下用途：
   - 刷步数、批量伪造运动记录或排行榜数据；
   - 校园体测、体育打卡、企业/活动里程挑战等任何形式的作弊行为；
   - 保险理赔、商业权益兑换或任何欺诈行为；
   - 高频请求、接口压测、并发抓取、批量操作或任何影响服务端正常运行的滥用行为；
   - 剥离/洗白服务端反作弊标记（`cheat_info`）；
   - 未经明确授权访问、修改或删除他人账号数据。

5. **敏感个人信息与凭据安全（PIPL / GDPR 提示）**
   - `data/session.json`、`data/login_qr.png` 含认证凭据；其中 **`passToken` 等同于整个小米账号的控制权**（不仅限于运动健康数据），默认不落盘，严禁交给任何第三方网站、脚本或代跑服务。
   - `data/segments/`、`data/merged/`、`data/patched_gps/` 含**逐秒心率与精确 GPS 行踪轨迹**，在中国《个人信息保护法》（PIPL 第 28 条）与 EU GDPR（第 9 条）下均属**敏感个人信息**；在 GitHub Issue 或公开渠道求助时切勿粘贴或上传。
   - **默认 dry-run 与防误覆写**：`upload` 与 `clear-gps` 必须显式传 `--execute` 并完成交互确认（或 `--yes`）才会写入云端；存在既有记录或非空 GPS 时默认中止，须显式传 `--allow-overwrite`。
   - **不自动删除记录**：本工具不提供自动删除云端运动记录的 CLI 命令；如需清理重复或测试条目，请在确认无误后于 App 内自行处理。

6. **责任限制与可分割性（No Warranty / Limitation of Liability / Severability）**
   **在适用法律允许的最大范围内**，本软件按“现状（AS IS）”提供，不附带任何明示或默示担保（包括但不限于适销性、特定用途适用性及不侵权担保）。**因使用、误用、滥用、违规操作、第三方商业二次封装或修改本项目所造成的一切直接、间接、附带或衍生后果**——包括但不限于数据丢失或损坏、账号异常或封禁、平台处罚、学校/雇主/组织追责以及任何民事或行政法律纠纷——**均由使用者或对应再分发方独立承担全部责任，本项目作者及所有贡献者概不承担任何责任。** 若上述任一条款依据适用强行法（如不得免除的人身损害或故意/重大过失责任）被认定为无效或不可执行，该条款应在最小必要范围内缩减解释，其余条款仍保持完全有效（**可分割性**）。

   > **EN:** TO THE MAXIMUM EXTENT PERMITTED BY APPLICABLE LAW, THIS SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND. ALL ENDPOINTS AND BINARY FORMATS ARE UNOFFICIAL AND MAY CHANGE OR BREAK AT ANY TIME WITHOUT NOTICE. THE AUTHORS AND CONTRIBUTORS SHALL NOT BE LIABLE FOR ANY DATA LOSS, ACCOUNT SUSPENSION, PLATFORM ENFORCEMENT, ABUSE, THIRD-PARTY REPACKAGING, OR ANY OTHER DIRECT OR INDIRECT DAMAGES ARISING FROM THE USE OR MISUSE OF THIS PROJECT. IF ANY PROVISION IS HELD INVALID UNDER MANDATORY LAW, THE REMAINING PROVISIONS SHALL REMAIN IN FULL FORCE AND EFFECT.

7. **合规与安全联系**
   详见 [SECURITY.md](SECURITY.md)。如涉及安全漏洞、隐私或权利人通知，请优先通过 GitHub **Security Advisories / Private Vulnerability Reporting** 私密联系维护者；非敏感合规反馈可通过 GitHub Issues 提交。

## 参考项目与第三方声明

完整上游版权与 MIT 许可全文见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)：

- [ilyasaftr/better-mi-fitness-sync](https://github.com/ilyasaftr/better-mi-fitness-sync)
- [Mori-17/huami-health-bridge](https://github.com/Mori-17/huami-health-bridge)
- [RYAN-1201/mi-health-pro](https://github.com/RYAN-1201/mi-health-pro)

## License

本项目采用 **Apache License 2.0** 开源许可（完整条款见 [LICENSE](LICENSE)）。该协议包含**不授予商标许可（Section 6）**、**无任何担保（Section 7）**、**责任限制（Section 8）**及**下游附加担保责任隔离（Section 9）**条款，并与所参考的 MIT 开源项目兼容。
