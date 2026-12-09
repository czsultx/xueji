# 学迹（XueJi）2.0 · 离线本地视频资料库与跨端伴侣

独立 Windows 桌面视频资料库与内置播放器，为多块硬盘中的视频建立**完全离线可用的本机目录存档**，并内置**局域网手机共享**与 **Android 原生 LibVLC 客户端**。启动、浏览、搜索和整理全部只读写本机 SQLite 数据库，绝不自动扫盘或修改原视频。

---

## 核心特性（2.0.0）

- **现代桌面界面（WebView2）**：支持浅色 / 深色主题切换、卡片/列表双视图、继续观看（Continue Watching）、收藏分层/平铺切换、文件夹滚动记忆、右键上下文菜单与批量操作；支持 `--classic` 参数随时回退经典 Tkinter 界面。
- **离线优先与原盘保护**：资料盘拔出后依然可完整浏览目录树、查看封面、搜索、打标签、写笔记、维护专题与喝牛奶记录；支持换盘符（编辑资料源根目录）与单视频重新定位；导出备份强制写入资料源外的独占新 `.xueji` 文件。
- **独立进程内置播放器（libmpv）**：支持硬/软解、倍速、音轨与内嵌/外挂字幕切换、**A–B 片段循环**、**独立片段标记**、实时画面设封面、独立多行备注、断点续播与全屏悬浮控制栏；播放窗口在独立子进程运行并绑定 Windows Job Object，主进程退出自动回收。
- **🥛 牛奶记录 & 年度热力图**：记录观看时的时间点、备注与补录日期，按年/月筛选、查看年度日历热力图、每日趋势与视频排行，支持记录编辑、删除与一键跳转对应播放时刻。
- **同目录重复视频查重**：按整秒/毫秒精确度扫描同目录等时长视频（支持不同分辨率对比或同分辨率检测、勾选保留最大/最小分辨率、批量移入回收站并二次防篡改校验）。
- **📱 内置局域网共享 + Android 伴侣端**：
  - PC 主界面左下角「📱 手机连接」一键开启局域网 HTTP 共享（优先 `8080` 端口 + 8 位配对码 + 二维码 + UDP `41888` 局域网自动发现），无需另开辅助程序。
  - Android 原生 APK（`mobile/XueJi-Android.apk`）支持自动发现电脑、深色模式同步、LibVLC HTTP Range 断点续传与缓存、A–B 片段循环、片段标记、笔记/学习状态编辑、牛奶补录、画中画（PiP）与耳机拔出自动暂停。
- **✨ 离线 AI 实时字幕与双语翻译（可选，默认关闭）**：
  - 三级独立开关（全局总开关默认关闭 → 单视频播放按需开关 → 手机端独立授权开关），关闭状态下 **0 显存占用、0 后台常驻进程、0 启动开销**；支持空闲自动卸载显存。
  - 原视频全程只读：通过 `ffmpeg.exe` 内存管道按滚动窗口提取音频，结合可选 `faster-whisper`（支持 NVIDIA CUDA 与无独显 CPU INT8）及 `llama.cpp`（GGUF）/ 本机 OpenAI 兼容服务生成双语字幕，压缩缓存至本机 SQLite（Schema v12），支持 PC `libmpv` 实时双语 ASS 叠加、后台全片预生成、局域网 Web 与 Android 原生双语叠加，以及 `.srt` / `.vtt` 安全导出。

---

## 快速运行

- **日常启动**：直接双击根目录的 [`run.cmd`](run.cmd)（优先秒开 `dist\XueJi\XueJi.exe`，未打包时自动回退源码 `.build\venv\Scripts\pythonw.exe main.py`）。
- **命令行常用参数**：
  ```powershell
  # 指定自定义资料库目录（默认 %LOCALAPPDATA%\XueJi\library.sqlite3）
  .\dist\XueJi\XueJi.exe --data-dir C:\MyCatalog

  # 启动经典 Tkinter 界面
  .\dist\XueJi\XueJi.exe --classic

  # 运行完全隔离的端到端自检（不触碰真实资料库）
  .\dist\XueJi\XueJi.exe --smoke-test --report smoke.json
  ```

---

## 常用操作说明

1. **添加与更新资料源**：点击左侧「＋ 添加资料源」选择目录并手动扫描；之后拔出硬盘仍可离线浏览。目录内容变动后接入硬盘点击「手动更新」；若仅盘符变动（如 `E:\` 改 `F:\`），编辑资料源根目录即可保留全部标签、笔记、封面与播放进度。
2. **文件操作与安全边界**：右键视频或文件夹支持复制、剪切、粘贴（实际操作磁盘文件，同名自动重命名），“仅移出存档”只删数据库记录不删原文件；查重删除与右键移入回收站均走 Windows 回收站且进行文件指纹二次校验。
3. **数据与备份**：
   - 默认数据库：`%LOCALAPPDATA%\XueJi\library.sqlite3`（WAL 模式）。
   - 独立片段标记副本：`%LOCALAPPDATA%\XueJi\video-configs\library\<config_id>.json`。
   - 导出/恢复 `.xueji` 备份包含全部资料源、目录、标签、笔记、学习状态、喜欢、专题、缩略图、播放进度、片段标记与牛奶记录（**不含视频文件**）；恢复前自动停稳后台任务并生成 `before-restore-*.xueji` 安全副本。

---

## 开发、测试与全端编译

完整的 Windows 10/11 (x64) 从零环境搭建（Python 3.12 venv、FFmpeg、libmpv、便携 OpenJDK 17、Android API 35、LibVLC 3.7.8）请参阅 **[`BUILD_ENV.md`](BUILD_ENV.md)**。

常用命令（在仓库根目录的 PowerShell 中执行）：

```powershell
# 运行字节码检查与全量单元测试
.build\venv\Scripts\python.exe -m compileall -q xueji mobile tools tests main.py
.build\venv\Scripts\python.exe -m unittest discover -s tests -v

# 运行隔离自检（覆盖桌面 2.0 HTTP/安全/共享/播放子进程 + 经典 Tk）
.build\venv\Scripts\python.exe main.py --smoke-test

# 打包 PC 桌面端（--onedir 秒开版；加 -OneFile 生成单文件版，加 -Clean 强制清理缓存）
powershell -ExecutionPolicy Bypass -File build.ps1

# 打包 Android APK（默认 arm64-v8a；加 -AllAbis 同时打入 armeabi-v7a）
powershell -ExecutionPolicy Bypass -File mobile\build-apk.ps1
```

---

## 项目结构

| 目录 / 文件 | 说明 |
|---|---|
| `main.py` | 主入口（默认 WebView2 桌面端，支持 `--classic`、`--player-worker`、`--smoke-test`） |
| `xueji/web_desktop.py`、`xueji/desktop_ui/` | 2.0 桌面端本机认证 HTTP 后端、Worker/共享管理与 WebView2 前端 |
| `xueji/store.py`、`xueji/backup.py`、`xueji/catalog_service.py` | SQLite WAL 资料库（Schema v12，含压缩字幕缓存表）、安全备份恢复与共享查询/缓存池 |
| `xueji/subtitles.py`、`xueji/subtitle_backends.py`、`xueji/subtitle_codec.py` | 可选离线 AI 实时字幕调度器、ASR/翻译后端适配器与 zlib 字幕编解码/SRT/VTT/ASS 导出 |
| `xueji/player.py`、`xueji/player_worker.py`、`xueji/mpv_engine.py` | 独立进程 libmpv 播放器、A–B 循环与片段标记 |
| `xueji/scanner.py`、`xueji/thumbnails.py`、`xueji/file_ops.py`、`xueji/duplicates.py` | 显式目录扫描、MediaInfo 并发解析、FFmpeg 缩略图、安全文件移动与查重 |
| `mobile/share.py`、`mobile/catalog.py`、`mobile/*.html` | 局域网 HTTP 共享服务、UDP 41888 自动发现与移动端 Web UI |
| `mobile/*.java`、`mobile/build-apk.ps1` | Android 原生客户端（WebView + LibVLC 播放器）与离线 APK 构建脚本 |
| `tools/`、`tests/`、`docs/` | 合成基准测试、独立查重报表、图标生成、自动化测试套件与验证记录 |

第三方组件授权与声明位于 `third_party/`（`FFmpeg`、`imageio-ffmpeg`、`mpv/libmpv`、`LibVLC`、`MediaInfo`、`faster-whisper`、`llama.cpp`）。源码仓库不包含任何原视频、个人资料库、模型权重、备份或签名密钥。
