# mi-fitness-merge

用于拉取、检查、本地合并及向小米运动健康（Mi Fitness，中国区 `https://hlth.io.mi.com`）补传运动明细与 GPS 轨迹的命令行工具包。

基于中国区运动健康云端线协议与 MIT 开源参考实现，覆盖完整扫码登录、`MiCloudSigner` 请求签名（RC4 drop-1024 + SHA1）、FDS 预签名上传/下载、AES-128-CBC 加解密以及 `gps.bin` / `record.bin` 二进制编解码。

## 功能与验证状态

| 能力 | 接口 / 模块 | 状态 |
| :--- | :--- | :--- |
| 小米账号扫码登录（兼容 JSON / `Set-Cookie` / 直返 STS） | `login` (`src/mifit/auth.py`) | 已实测通过（中国区） |
| 按日期查询运动概要列表 | `list` (`POST /app/v1/data/get_sport_records_by_time`) | 已实测通过 |
| 下载运动概要与 FDS 明细（`record.bin` / `gps.bin`） | `pull` (`POST /healthapp/service/gen_download_url`) | 已实测通过 |
| 解包检查与字节级 roundtrip 校验 | `inspect` (`gps_binary.py`, `record_binary.py`) | 已实测（GPS v2、手表 `record.bin` v5 无损一致） |
| 同设备多段记录本地合并（保留断连空档，不伪造点） | `merge` (`src/mifit/merger.py`) | 单元测试通过（`avg_speed` 单位为 km/h） |
| 跨设备 GPS 补丁（如将手机记录的 `gps.bin` 重打头部时间戳贴合手表记录） | `patch-gps` | 逻辑已封装并实测字节一致 |
| 仅补传 `gps.bin`（`fileType=2`）到 FDS（不动概要与 `record.bin`） | `upload --gps-only` (`POST /healthapp/service/gen_upload_url` + PUT) | 已实测通过并完成云端回读字节一致校验 |
| 清空已上传的 FDS GPS 对象（写入 0 字节密文） | `upload_sport_file(..., b"")` | 已实测通过（App 端若已缓存需清缓存） |
| 新增/覆盖运动概要记录 | `upload` (`POST /app/v1/data/up_sport_records`) | 已按线协议实现，待实测 |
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

- 会在 `data/login_qr.png` 生成登录二维码（同时打印 `Login URL`），使用小米手机「设置 -> 小米账号」右上角扫一扫，或米家 / 小米商城 App 扫码确认。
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

### 5. 场景 A：同设备断连产生多段记录，本地合并

适用于同一 `sid`、同一 `proto_type` 的多段顺序运动记录：

```bash
mifit merge data/segments/<seg1> data/segments/<seg2> --out data/merged
```

- 可选 `--new-start-time <unix_sec>` 指定新的起始时间戳，用于隔离测试而不覆盖原记录。
- 保留真实断连间隔（不插值伪造心率或 GPS 点），对重叠时间戳去重，并重算里程、时长、配速、速度（km/h）、心率、爬升/下降、心率/配速区间等摘要字段。
- 输出 `summary.json`、`gps.bin`、`record.bin` 与 `merge_report.json`。

### 6. 场景 B：手表有心率无 GPS、手机有 GPS 无心率，跨设备补轨迹

当蓝牙断连导致同时产生两条记录（手表一条完整指标但缺 `gps.bin`，手机一条带完整 `gps.bin`）时，不要把两段距离/时长相加，而是只将手机的 `gps.bin` 重打头部时间戳贴合到手表记录：

```bash
# 1) 本地生成并字节级校验补丁（不修改原目录）
mifit patch-gps data/segments/<watch_dir> --gps-from data/segments/<phone_dir> --out data/patched_gps

# 2) 仅做 dry-run 预览（默认不发写请求）
mifit upload data/patched_gps --gps-only

# 3) 确认目标 sid / time / suffix / 字节数无误后执行上传
mifit upload data/patched_gps --gps-only --execute
```

`--gps-only` 只上传 `fileType=2` 的 `gps.bin` 到 FDS，不调用 `up_sport_records`，不动原手表概要和 `record.bin`，也不删除手机记录。

### 7. 上传完整合并记录（默认 dry-run）

```bash
# 先预览计划
mifit upload data/merged

# 确认无误后执行（先上传 FDS，再调用 up_sport_records）
mifit upload data/merged --execute
```

## 目录结构

```text
src/mifit/
  auth.py           # 扫码登录、passToken 交换、直接 STS 会话与持久化
  client.py         # hlth.io.mi.com 签名请求与 FDS 上传/下载客户端
  crypto.py         # SkippedRC4、MiCloudSigner、FdsKeys、FdsAes (AES-128-CBC)
  gps_binary.py     # GPS 二进制 (v1/v2/v3) 解析与编码（v4 TGC 只读）
  record_binary.py  # 秒级明细 RECORD 二进制解析与无损分段编码
  merger.py         # 多段运动记录合并与运动概要 JSON 字段重算
  cli.py            # mifit CLI 入口
tests/              # 认证、加解密、FDS、GPS/RECORD 二进制、合并单元测试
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
- **默认 dry-run**：`upload` 子命令必须显式传 `--execute` 才会发送写请求。
- **不自动删除**：本工具不包含自动删除云端运动记录的 CLI 命令；如需清理重复分段，建议在 App 内核对无误后手动删除。
- **低频单次操作**：请仅用于个人历史数据修复与备份，避免高频请求或批量造假。

## 参考项目

协议设计与部分测试向量参考了以下 MIT 开源项目：

- [ilyasaftr/better-mi-fitness-sync](https://github.com/ilyasaftr/better-mi-fitness-sync)
- [Mori-17/huami-health-bridge](https://github.com/Mori-17/huami-health-bridge)
- [RYAN-1201/mi-health-pro](https://github.com/RYAN-1201/mi-health-pro)

## License

MIT
