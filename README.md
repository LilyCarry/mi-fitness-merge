# mi-fitness-merge

[![Tests](https://github.com/LilyCarry/mi-fitness-merge/actions/workflows/test.yml/badge.svg)](https://github.com/LilyCarry/mi-fitness-merge/actions/workflows/test.yml)

**Xiaomi Mi Fitness (小米运动健康) workout editor, segment merger, and GPS / FDS uploader for CN cloud (`https://hlth.io.mi.com`).**

用于拉取、检查、合并、补传及新增小米运动健康（中国区 `hlth.io.mi.com`）运动记录与 GPS 轨迹的命令行工具包。覆盖完整扫码登录、`MiCloudSigner` 请求签名（RC4 drop-1024 + SHA1）、FDS 预签名上传/下载、AES-128-CBC 加解密以及 `gps.bin` / `record.bin` 二进制编解码。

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

- 会在 `data/login_qr.png` 生成登录二维码（同时打印 `Login URL`），请使用小米手机「设置 -> 小米账号」右上角扫一扫，或米家 / 小米商城 App 扫码确认。
- 登录态保存在 `data/session.json`（已被 `.gitignore` 忽略，请勿提交或外发）。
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

# 3) 确认无误后执行（先上传 FDS，再调用 up_sport_records）
mifit upload data/merged --execute
```

- 可选 `--new-start-time <unix_sec>` 指定新的起始时间戳，用于隔离测试而不覆盖原记录。
- 保留真实断连间隔（不插值伪造心率或 GPS 点），对重叠时间戳去重，并重算里程、时长、配速、速度（km/h）、心率、爬升/下降、心率/配速区间等摘要字段。
- 输出 `summary.json`、`gps.bin`、`record.bin` 与 `merge_report.json`。

### 6. 场景 B：跨设备补 GPS（手表有心率无 GPS，手机有 GPS 无心率）

当蓝牙断连导致同时产生两条记录（手表一条完整指标但缺 `gps.bin`，手机一条带完整 `gps.bin`）时，不要把两段距离/时长相加，而是只将手机的 `gps.bin` 重打头部时间戳贴合到手表记录：

```bash
# 1) 本地生成并字节级校验补丁（不修改原目录）
mifit patch-gps data/segments/<watch_dir> --gps-from data/segments/<phone_dir> --out data/patched_gps

# 2) dry-run 预览
mifit upload data/patched_gps --gps-only

# 3) 确认目标 sid / time / suffix / 字节数无误后执行上传
mifit upload data/patched_gps --gps-only --execute
```

`--gps-only` 只上传 `fileType=2` 的 `gps.bin` 到 FDS，不调用 `up_sport_records`，不动原手表概要和 `record.bin`，也不删除手机记录。

### 7. 清空单个云端 GPS 对象（默认 dry-run）

由于云端接口没有单独删除 FDS 对象的端点，如需撤回已上传的 `gps.bin`，可通过加密 0 字节覆写清空：

```bash
# dry-run 预览
mifit clear-gps data/patched_gps

# 确认无误后执行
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

## 安全与使用约定

- **勿提交凭据与数据**：`data/`、`session*.json`、`*.png`、`*.token`、`tools/`、`refs/` 均已在 `.gitignore` 中排除。
- **默认 dry-run**：`upload` 与 `clear-gps` 子命令必须显式传 `--execute` 才会发送写请求。
- **不自动删除**：本工具不包含自动删除云端运动记录的 CLI 命令；如需清理重复或测试记录，建议在 App 内核对无误后手动删除。
- **低频单次操作**：请仅用于个人历史数据修复与备份，避免高频请求或批量造假。

## 参考项目

协议设计与部分测试向量参考了以下 MIT 开源项目：

- [ilyasaftr/better-mi-fitness-sync](https://github.com/ilyasaftr/better-mi-fitness-sync)
- [Mori-17/huami-health-bridge](https://github.com/Mori-17/huami-health-bridge)
- [RYAN-1201/mi-health-pro](https://github.com/RYAN-1201/mi-health-pro)

## License

MIT
