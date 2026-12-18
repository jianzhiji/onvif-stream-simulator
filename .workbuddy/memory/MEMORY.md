# 项目长期约定 — ONVIF 拉流模拟器

## 定位
Windows 桌面工具（PySide6 + 纯 requests 手写 ONVIF SOAP + ffmpeg 子进程），
扫描/读取/拉流/统计，交付单文件 exe。工作区：`Desktop/python上位机/ONVIF扫描连接拉流显示模拟器`。

## 技术约定
- 依赖只用：PySide6、requests（+ PyInstaller 打包期）。**不引入 numpy / opencv / onvif-zeep**。
- 视频管线：ffmpeg → rawvideo bgr24 → `QImage(Format_BGR888)`，`img.bits()` + `readinto` 零拷贝；
  4 帧环形缓冲 + busy 标记；帧**绝不**作为 Qt 信号载荷（信号只做无载荷唤醒 + 合并）。
- 线程：QThread 子类阻塞读；停止 = `gen += 1` + `proc.kill()`，不做 join；回调先比对代次。
- ONVIF 三条回退是该项目的硬约束（都对应真实厂商行为）：
  1) 服务端口用 WS-Discovery 的 XAddrs，不猜端口；
  2) 先 GetSystemDateAndTime 求时钟偏移再签 Created（否则 401）；
  3) GetVideoEncoderConfigurations 失败回退 GetProfiles 内嵌配置。
- 指标口径必须写在界面 tooltip / README：首帧耗时 = 进程启动→首个完整帧；
  解码带宽是 bgr24 像素字节率，不是线上码率。

## 联调设备
- 192.168.1.92:8080 admin/admin（Tenveo UHD），主/子码流 av0/av1。
- 该机 ONVIF 上报帧率/码率不可信（1fps / 1kbps），用 ffprobe 与解码帧尺寸复核后再展示。

## 命令
- 跑界面：`python app.py`（venv: `C:/Users/myages206/.workbuddy/binaries/python/envs/default`）
- 自检：`python selftest.py` / `python selftest.py --host <ip> --user u --pass p`
- 界面自动化：`python tools/uitest.py <ip> <user> <pass>`
- 打包：`python tools/build_exe.py --selftest` → `dist/ONVIF拉流模拟器.exe`
