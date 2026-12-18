# ONVIF 拉流模拟器

Windows 桌面工具：扫描局域网 ONVIF 相机 → 读取视频参数 → 连接拉流 → 实时统计。
暗色主题，左侧参数栏 + 中间画面，单体 exe（内置 ffmpeg，无需另装）。

![界面](assets/preview.png)

## 功能

- **设备发现**：WS-Discovery（组播 `239.255.255.250:3702`）连发 3 轮 Probe，
  取设备回包里的 `XAddrs` 作为服务地址（不同厂商端口不固定：80 / 81 / 8080 / 2000）。
- **手动添加**：填 IP（端口可留空自动探测 80/81/8080/8000/8081/2000/2020/8888）。
- **ONVIF 参数**：厂商、型号、固件、序列号、Media 服务地址；每路 Profile 的
  编码格式 / 档次 / 分辨率 / 帧率 / GOP / 码率上限 / 音轨；RTSP 取流地址（可复制，含凭据）。
- **多码流切换**：同一相机多路 Profile 下拉切换，重连并刷新参数。
- **实时统计**：首帧耗时、实测帧率、显示帧率、解码带宽、解码帧数、丢弃帧、
  运行时长、重连次数、断流时长、TCP RTT、SOAP 耗时、帧间隔抖动，附 60s 曲线。
- **自动重连**：1.5s（或 3 个帧间隔）无新帧判为断流，按 0.5→1→2→4→8→10s 退避重连，
  ±15% 抖动；LIVE 稳定后计数归零。
- **参数校验**：ffprobe 读首帧，核对真实分辨率/编码/帧率与首帧类型；解码帧尺寸再复核一次。
  不少相机 ONVIF 上报值是错的（实测某 UHD 机型把 30fps 报成 1fps、码率上限报成 1kbps），
  界面会直接标黄提示。

## 各项指标口径（重要）

| 指标 | 口径 |
|---|---|
| **首帧耗时** | ffmpeg 进程启动 → 管道读出第一个完整帧（bgr24 一帧字节读满）。含 RTSP 握手 + 等 IDR + 解码初始化 |
| 握手耗时 | 进程启动 → ffmpeg stderr 出现 `Input #0, rtsp`（DESCRIBE/SETUP/PLAY 完成） |
| 实测帧率 | 1 秒滑动窗口的解码帧率 `(n-1)/(t_last - t_first)`，来自读帧线程，与界面刷新无关 |
| 显示帧率 | 最近 1 秒实际上屏的帧数，低于实测帧率说明绘制跟不上 |
| 解码带宽 | 解码后像素字节率（bgr24），**不是线上码率**。1080p30 ≈ 1.5 Gb/s 属正常 |
| 丢弃帧 | 环形缓冲被覆盖的帧数（UI 没来得及取）。持续增长说明绘制端过慢 |
| 断流时长 | 上一个好帧 → 恢复后首个好帧的间隔，重连时累加 |
| 抖动 | 最近 30 个帧间隔的标准差 |

> 线上真实码率需要抓包（Npcap）才能拿到，本工具不做；界面只给「ONVIF 上报上限」与
> 「解码后带宽」两个可解释的量，避免把 1.5 Gb/s 误当成相机码率。

## 使用

1. 双击 `ONVIF拉流模拟器.exe`（或 `python app.py`）。
2. 「扫描局域网」；或在「手动添加」里填 IP + ONVIF 账号密码（默认 admin/admin）。
3. 点设备卡片读取参数 → 选 Profile → 「连接」。
4. 画面区：双击全屏；右键可切换「适应窗口 / 1:1 / 平滑缩放」。

## 常见问题

| 现象 | 处理 |
|---|---|
| 扫描不到设备 | 防火墙拦截组播；改用「手动添加」填 IP。跨网段/无线隔离时组播也不通 |
| 认证失败（401） | 账号密码不对，或该账号未开放 Media 权限；少数机型只认 HTTP Digest（已自动回退） |
| 参数页空白 / 显示「设备固件不支持该接口」 | 该固件不支持 `GetVideoEncoderConfigurations`，已自动回退到 `GetProfiles` 内的配置 |
| 拉流 401 | ONVIF 账号能读参数但 RTSP 认证失败的机型，需在相机 Web 端给同一账号开放 RTSP |
| 首帧很慢（>5s） | 相机 GOP 太大或 IDR 间隔长；低延迟参数已默认开启（`-fflags nobuffer -flags low_delay -probesize 100000 -analyzeduration 0`） |
| 画面撕裂/花屏 | 默认 TCP；UDP 丢包严重时不要切 UDP。分辨率和上报不一致时会自动加 `-vf scale` 兜底 |
| 提示未找到 ffmpeg | 设置环境变量 `ONVIF_FFMPEG_DIR` 指向 ffmpeg 目录，或把 `ffmpeg.exe` 放到 exe 同级 `bin/` |

## 开发

```bash
# 环境：Python 3.13 + PySide6 + requests + pyinstaller（不需要 opencv / onvif-zeep / numpy）
python app.py                      # 启动界面
python app.py --auto 192.168.1.92 --screenshot preview.png   # 自动连接并截图
python selftest.py                 # 离线自检（XML 解析 / 状态机 / 本地管线）
python selftest.py --discover      # 追加设备发现
python selftest.py --host 192.168.1.92 --user admin --pass admin --frames 20 --report r.json
python tools/uitest.py 192.168.1.92 admin admin   # 界面自动化：连流→切码流→掐断→验证重连
python tools/build_exe.py          # 打包 dist/ONVIF拉流模拟器.exe
python tools/build_exe.py --selftest               # 打包并跑 exe 自检
```

目录：

```
app.py                 入口（日志 / 崩溃栈 / splash / 自检参数）
core/models.py         设备、码流、统计 dataclass
core/tools.py          ffmpeg / ffprobe 路径三级回退
core/discovery.py      WS-Discovery
core/onvif.py          SOAP + WS-Security(digest) + Media 服务
core/probe.py          ffprobe 一次性探测（首帧类型 / 真实参数）
core/pipeline.py       ffmpeg 子进程 + rawvideo 管道 + QImage 环形槽（零拷贝）
core/metrics.py        滑窗速率、格式化
core/state.py          状态机枚举、退避、看门狗阈值
ui/theme.py            暗色配色 + QSS
ui/widgets.py          Pill / MetricCard / Section / DeviceCard / VideoView / Sparkline
ui/main_window.py      布局、信号接线、看门狗、重连、Profile 切换
selftest.py            无窗口自检
tools/                 build_exe.py / make_icon.py / uitest.py
```

### 实现要点

- **帧不走 Qt 信号**：1080p 一帧 5.9MB，走信号会让事件队列无限堆积。
  工作线程 `QImage.bits()` 直读零拷贝进 4 张预分配缓冲（环形），信号只做无载荷唤醒，
  UI 只取最新一帧并释放旧槽。
- **代次号取消**：切换设备/码流/停止只做 `gen += 1` + `kill()`，旧回调醒来发现代次不对即丢弃。
- **打包注意**：onefile 下 ffmpeg 存活会导致 `_MEIxxxx` 删不掉（每次残留 200MB），
  关闭时在 `closeEvent` 里 kill + wait；启动时清理一天前的残留。
