# 学迹（XueJi）Windows 本地环境配置与全端编译指南

> 本文档面向 **Windows 10/11 (x64)** 新电脑环境（以及 AI 编程助手自动化执行），用于在一台全新机器上从零配齐 **PC 桌面端（WebView2 + libmpv）**、**电脑手机连接端** 与 **Android 原生 APK** 的全部运行和编译依赖，并将所有第三方环境隔离在 `.build\`（已 gitignore）内，不污染系统全局环境。

---

## 0. 目标产出与预期 `.build\` 目录结构

编译完成后会生成 3 个成品（均在 `.gitignore` 中，不入 Git 仓库）：

| 成品 | 路径 | 生成脚本 |
|---|---|---|
| PC 桌面端（WebView2 + libmpv + FFmpeg + 内置局域网共享，`--onedir` 秒开） | `dist\XueJi\XueJi.exe` | `powershell -ExecutionPolicy Bypass -File build.ps1` |
| 电脑手机连接端（可选独立小工具） | `dist\XueJi-Android-Link-2.0.0.exe` | `powershell -ExecutionPolicy Bypass -File mobile\build-link.ps1` |
| Android 原生客户端（LibVLC，`2.0.0`） | `mobile\XueJi-Android.apk` | `powershell -ExecutionPolicy Bypass -File mobile\build-apk.ps1` |

全部环境就绪后，项目根目录下的 `.build\` 应满足以下关键文件全部存在：

```text
.build\
├─ venv\Scripts\python.exe                  # Python 3.12 虚拟环境（含 requirements.txt 全部依赖）
├─ tcl\tcl8.6\init.tcl                      # 本地 Tcl/Tk 副本（可选，沙箱/受限环境下必须）
├─ tcl\tk8.6\tk.tcl
├─ ffmpeg.exe                               # 由 imageio-ffmpeg 复制，build.ps1 也会自动复制
├─ libmpv\libmpv-2.dll                      # 官方 LGPL libmpv x64 动态库
├─ jdk\bin\javac.exe                        # 便携版 OpenJDK 17（也可改用系统 JAVA_HOME）
└─ android\
   ├─ platform\android-35\android.jar       # Android API 35 SDK
   ├─ build-tools\35.0.1\                   # 含 aapt2.exe, d8.bat, zipalign.exe, apksigner.bat
   ├─ libvlc\                               # 解压自 libvlc-all-3.7.8.aar（含 classes.jar, res\, assets\, jni\）
   └─ xueji-mobile.jks                      # 首次编译 APK 时由 build-apk.ps1 自动生成（或从旧电脑拷入）
```

---

## 1. 系统前置条件

1. **Windows 10 / 11 (x64)**
2. **Python 3.12 (x64)**（安装时务必勾选 **Tcl/Tk and IDLE** 和 **Add python.exe to PATH**）
   - 检查命令：`python --version`（应为 `3.12.x`）
3. **Microsoft Edge WebView2 Runtime**（Windows 11 默认自带，Windows 10 若缺失可从微软官网安装 Evergreen Standalone Installer）
   - 检查命令：
     ```powershell
     Get-ItemProperty -Path 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'HKCU:\Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}' -ErrorAction SilentlyContinue | Select-Object pv, name
     ```
4. **网络说明（如有代理）**：如果访问 GitHub / Google / Maven 需要代理（例如本地代理 `127.0.0.1:7897`），在 PowerShell 提前设置：
   ```powershell
   $env:HTTP_PROXY = 'http://127.0.0.1:7897'
   $env:HTTPS_PROXY = 'http://127.0.0.1:7897'
   ```
   Git 推送大包若遇 HTTP 代理断连，可改用 SOCKS5：
   ```powershell
   git -c http.proxy=socks5h://127.0.0.1:7897 push origin main
   ```

---

## 2. 配置 Python 虚拟环境与桌面依赖（PC + 手机连接端）

在仓库根目录执行（兼容 Windows PowerShell 5.1）：

```powershell
New-Item -ItemType Directory -Force -Path .build\downloads, .build\libmpv, .build\tcl | Out-Null

# 1. 创建独立 Python 3.12 虚拟环境并安装全部依赖
python -m venv .build\venv
.build\venv\Scripts\python.exe -m pip install --upgrade pip
.build\venv\Scripts\python.exe -m pip install -r requirements.txt
```

> `requirements.txt` 包含：`pymediainfo==7.0.1`、`send2trash==2.2.0`、`pywin32==312`、`qrcode==8.2`、`imageio-ffmpeg==0.6.0`、`pywebview==6.2.1`、`pyinstaller==6.22.3`。

```powershell
# 2. 复制一份 Tcl/Tk 到 .build\tcl（避免受限目录/沙箱运行 Tk 测试或播放器报错）
$pyBase = (& .build\venv\Scripts\python.exe -c "import sys; print(sys.base_prefix)").Trim()
Copy-Item -Path (Join-Path $pyBase 'tcl\tcl8.6') -Destination '.build\tcl\tcl8.6' -Recurse -Force
Copy-Item -Path (Join-Path $pyBase 'tcl\tk8.6') -Destination '.build\tcl\tk8.6' -Recurse -Force

# 3. 提取 ffmpeg.exe 到 .build\ffmpeg.exe
$ff = (& .build\venv\Scripts\python.exe -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())").Trim()
Copy-Item -LiteralPath $ff -Destination '.build\ffmpeg.exe' -Force

# 4. 下载并解压官方 LGPL libmpv (Windows x64) 到 .build\libmpv\libmpv-2.dll
Invoke-WebRequest 'https://github.com/mpv-player/mpv/releases/download/git-release/libmpv-v0.41.0-dev-g178242c75-36442984706-x86_64-w64-mingw32-lgpl.zip' -OutFile '.build\downloads\libmpv.zip'
Expand-Archive -Path '.build\downloads\libmpv.zip' -DestinationPath '.build\libmpv' -Force
# 若解压后在子目录中，将 libmpv-2.dll 提升到 .build\libmpv\ 根下：
$mpvDll = Get-ChildItem '.build\libmpv' -Recurse -Filter 'libmpv-2.dll' | Select-Object -First 1
if ($mpvDll -and $mpvDll.DirectoryName -ne (Resolve-Path '.build\libmpv').Path) {
    Copy-Item -LiteralPath $mpvDll.FullName -Destination '.build\libmpv\libmpv-2.dll' -Force
}
```

---

## 3. 配置 Android APK 编译环境（便携 JDK 17 + Android API 35 + LibVLC 3.7.8）

如果本机未安装 JDK 17+，或希望全部隔离在 `.build\` 中，按以下步骤执行：

```powershell
New-Item -ItemType Directory -Force -Path .build\downloads, .build\android\platform, .build\android\build-tools, .build\android\libvlc | Out-Null

# 1. 下载便携版 Eclipse Temurin OpenJDK 17 到 .build\jdk
Invoke-WebRequest 'https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse' -OutFile '.build\downloads\jdk17.zip'
Expand-Archive -Path '.build\downloads\jdk17.zip' -DestinationPath '.build\downloads\jdk-extract' -Force
$jdkRoot = Get-ChildItem '.build\downloads\jdk-extract' -Directory | Select-Object -First 1
if (Test-Path '.build\jdk') { Remove-Item '.build\jdk' -Recurse -Force }
Move-Item -LiteralPath $jdkRoot.FullName -Destination '.build\jdk'

# 2. 下载 Android SDK Platform 35 (android.jar)
Invoke-WebRequest 'https://dl.google.com/android/repository/platform-35_r02.zip' -OutFile '.build\downloads\platform-35.zip'
Expand-Archive -Path '.build\downloads\platform-35.zip' -DestinationPath '.build\downloads\platform-extract' -Force
$platRoot = Get-ChildItem '.build\downloads\platform-extract' -Directory | Select-Object -First 1
if (Test-Path '.build\android\platform\android-35') { Remove-Item '.build\android\platform\android-35' -Recurse -Force }
Move-Item -LiteralPath $platRoot.FullName -Destination '.build\android\platform\android-35'

# 3. 下载 Android Build-Tools 35.0.1 (Windows)
Invoke-WebRequest 'https://dl.google.com/android/repository/build-tools_r35.0.1_windows.zip' -OutFile '.build\downloads\build-tools-35.0.1.zip'
Expand-Archive -Path '.build\downloads\build-tools-35.0.1.zip' -DestinationPath '.build\downloads\bt-extract' -Force
$btRoot = Get-ChildItem '.build\downloads\bt-extract' -Directory | Select-Object -First 1
if (Test-Path '.build\android\build-tools\35.0.1') { Remove-Item '.build\android\build-tools\35.0.1' -Recurse -Force }
Move-Item -LiteralPath $btRoot.FullName -Destination '.build\android\build-tools\35.0.1'

# 4. 下载并解压 LibVLC Android 3.7.8 (.aar 本质为 zip)
Invoke-WebRequest 'https://repo1.maven.org/maven2/org/videolan/android/libvlc-all/3.7.8/libvlc-all-3.7.8.aar' -OutFile '.build\downloads\libvlc-all-3.7.8.zip'
if (Test-Path '.build\android\libvlc') { Remove-Item '.build\android\libvlc' -Recurse -Force }
Expand-Archive -Path '.build\downloads\libvlc-all-3.7.8.zip' -DestinationPath '.build\android\libvlc' -Force

# 5. 清理临时下载缓存（可选）
Remove-Item '.build\downloads' -Recurse -Force -ErrorAction SilentlyContinue
```

> **签名密钥提醒**：首次运行 `mobile\build-apk.ps1` 时，如果 `.build\android\xueji-mobile.jks` 不存在，脚本会自动生成一把新的本地签名密钥并把随机密码保存到 `.build\android\keystore.pass`。若已从旧电脑拷入 `.build\android\xueji-mobile.jks`，请务必同时配置环境变量 `$env:XUEJI_APK_KEYSTORE_PASS` 或将密码写入 `.build\android\keystore.pass`（脚本不再内置默认弱密码）。如果手机上之前装过**另一台电脑**签名的 `XueJi-Android.apk`，覆盖安装会报签名不一致，**先卸载旧版再装新版**即可。

---

## 4. 环境自检（逐项核验）

```powershell
@(
  '.build\venv\Scripts\python.exe',
  '.build\ffmpeg.exe',
  '.build\libmpv\libmpv-2.dll',
  '.build\jdk\bin\javac.exe',
  '.build\android\platform\android-35\android.jar',
  '.build\android\build-tools\35.0.1\aapt2.exe',
  '.build\android\build-tools\35.0.1\d8.bat',
  '.build\android\build-tools\35.0.1\zipalign.exe',
  '.build\android\build-tools\35.0.1\apksigner.bat',
  '.build\android\libvlc\classes.jar'
) | ForEach-Object { [PSCustomObject]@{ Path = $_; Exists = (Test-Path $_) } } | Format-Table -AutoSize
```

全部为 `True` 即表示环境就绪。

---

## 5. 运行测试与编译全部三端成品

### 5.1 运行全量单元测试

```powershell
if (Test-Path '.build\tcl\tcl8.6') { $env:TCL_LIBRARY = (Resolve-Path '.build\tcl\tcl8.6').Path }
if (Test-Path '.build\tcl\tk8.6')  { $env:TK_LIBRARY  = (Resolve-Path '.build\tcl\tk8.6').Path }
.build\venv\Scripts\python.exe -m compileall -q xueji mobile tools tests main.py
.build\venv\Scripts\python.exe -m unittest discover -s tests -v
```

### 5.2 编译 PC 桌面端（`dist\XueJi\XueJi.exe` 目录版，秒开）

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

> 默认使用增量 `--onedir` 目录版，双击 `run.cmd` 无需解压临时目录即可 0.5 秒内瞬开（加 `-Clean` 强制清缓存重编，加 `-OneFile` 打单文件版）。若刚跑完单元测试，可加 `-SkipTests` 跳过重复单测直接打包：`powershell -ExecutionPolicy Bypass -File build.ps1 -SkipTests`。

成品独立自检（不触碰真实资料库）：

```powershell
Remove-Item -LiteralPath .build\smoke-packaged.json -ErrorAction SilentlyContinue
$p = Start-Process -FilePath (Resolve-Path 'dist\XueJi\XueJi.exe') -ArgumentList '--smoke-test','--report',(Join-Path (Get-Location) '.build\smoke-packaged.json') -Wait -PassThru
Write-Output "EXIT=$($p.ExitCode)"
Get-Content '.build\smoke-packaged.json'
Remove-Item '.build\smoke-packaged.json' -ErrorAction SilentlyContinue
```

预期输出：`EXIT=0` 且 `"ok": true`。

### 5.3 编译电脑手机连接端（`dist\XueJi-Android-Link-<版本>.exe`）

```powershell
powershell -ExecutionPolicy Bypass -File mobile\build-link.ps1
```

### 5.4 编译 Android 客户端（`mobile\XueJi-Android.apk`）

```powershell
# 默认仅打包现代手机常用的 arm64-v8a（体积更小）；如需同时兼容旧 32 位设备可加 -AllAbis
powershell -ExecutionPolicy Bypass -File mobile\build-apk.ps1
```

预期末尾输出 `Built successfully: ...\mobile\XueJi-Android.apk` 且 `apksigner verify` 通过。

---

## 6. 日常启动

- **推荐**：直接双击根目录的 `run.cmd`（优先秒开 `dist\XueJi\XueJi.exe`，未打包时自动回退到 `.build\venv\Scripts\pythonw.exe main.py`）。
- **手机连接**：PC 主界面左下角「📱 手机连接」已内置局域网共享（二维码 + 优先固定 `8080` 端口 + UDP `41888` 局域网自动发现），无需再单开独立连接工具。
- **源码直接运行**：`.build\venv\Scripts\python.exe main.py`（加 `--classic` 可临时切回经典 Tkinter 界面）。
- **默认本机资料库位置**：`%LOCALAPPDATA%\XueJi\library.sqlite3`（可用 `--data-dir <路径>` 指定其他目录）。

---

## 7. 可选：离线 AI 实时字幕与双语翻译环境

> **零负担原则**：该模块默认**完全关闭**（`enabled: false`），不打包进 `XueJi.exe`，不安装 PyTorch，也不强依赖独立显卡。未安装以下可选依赖时，学迹全部基础功能与测试 100% 正常运行。

模型默认统一存放在 `%LOCALAPPDATA%\XueJi\models\`（可在桌面端左下角「✨ AI 字幕」中自定义路径），原视频盘**全程只读**。

### 7.1 方案 A：无独显笔记本（CPU 轻量开发 / 离线验证）

仅安装轻量 CTranslate2 推理引擎即可在 CPU（INT8）跑通真实离线识别：

```powershell
.build\venv\Scripts\python.exe -m pip install faster-whisper
```

- 推荐配置：设备选 `cpu`（或 `auto`），Whisper 模型选 `base` 或 `small`，翻译后端选 `none`（仅原文识别）或接入本机 `Ollama` / `LM Studio`（`http://127.0.0.1:11434/v1`）。
- 未下载模型前，也可直接运行 `.build\venv\Scripts\python.exe -m unittest tests.test_subtitles -v` 验证全链路（内置 `MockAsrBackend` + `MockTranslator` + 真实 FFmpeg 内存管道）。

### 7.2 方案 B：NVIDIA 独立显卡主力机（推荐 RTX 4070 Super / 12 GB 显存）

1. **语音识别（ASR：Whisper `large-v3-turbo`）**：

   ```powershell
   .build\venv\Scripts\python.exe -m pip install faster-whisper nvidia-cublas-cu12 nvidia-cudnn-cu12
   ```

   - 将 Hugging Face 上的 `Systran/faster-whisper-large-v3-turbo`（CTranslate2 格式）放入 `%LOCALAPPDATA%\XueJi\models\whisper\faster-whisper-large-v3-turbo\`（或联网首次启用时由 `faster-whisper` 自动下载至模型目录，之后完全断网运行）。
   - RTX 4070 Super 上 `float16` / `int8_float16` 显存占用约 `2.5~3.2 GB`，10 秒音频识别耗时 `< 0.5 秒`。

2. **离线双语翻译（`llama-server.exe` + GGUF Q4_K_M）**：

   - 从 [llama.cpp Releases](https://github.com/ggml-org/llama.cpp/releases) 下载 Windows CUDA 预编译包，将 `llama-server.exe` 与随附的 `*.dll` 解压到 `%LOCALAPPDATA%\XueJi\models\bin\`（或在「✨ AI 字幕」设置中选择其路径）。
   - 下载任意 4B–8B 量化翻译模型（推荐 `Qwen2.5-7B-Instruct-Q4_K_M.gguf` 或 `HY-MT` GGUF，约 `4.5 GB`），放入 `%LOCALAPPDATA%\XueJi\models\llm\` 并在设置中选择该 `.gguf` 文件。
   - 翻译后端选 `llama_server`，学迹会在真正开启字幕时按需拉起本机回环进程并绑定 Windows Job Object；视频停止或空闲超时（默认 180 秒）后自动终止子进程并 100% 释放显存。

3. **也可复用本机 Ollama / LM Studio**：
   - 若本机已运行 Ollama，翻译后端选择 `openai_compat`，地址填 `http://127.0.0.1:11434/v1`、模型填 `qwen2.5:7b` 即可零额外配置接入（出于安全默认仅允许本机回环地址）。
