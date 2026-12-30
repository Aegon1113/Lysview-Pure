# 代码来源与第三方署名

Pure 0.2.5 的直接基线为 [Lystic317/lysviewv2.0](https://github.com/Lystic317/lysviewv2.0/tree/3d4481ffd7759bb0c4a5098dffde387fb5875c3f)，完整提交为 `3d4481ffd7759bb0c4a5098dffde387fb5875c3f`。上游标注的应用作者包括 Zephyre195 与 aaayd。这里区分直接取用的基线、基线内嵌的第三方文件和接口研究参考，避免把较早作者的工作归到 Pure 名下。

Pure 版本修改日期为 2026-12-28 至 2026-12-30。改动过的程序文件在开头标有原链接、变更和日期。下表给出对应的上游版本，文件内原有的更早来源注释一并保留。主要功能差异见[更新记录](CHANGELOG.md)。

## 0.2.18 补充

[恢复测试入口](tests/check_recovery.py)及其[四套测试](tests/recovery/)由 Pure 项目补充，运行现有 ARM 程序与模拟测试环境。渲染、会话、窗口、触摸和诊断修改沿用下列上游代码与许可。

## 0.2.17 补充

[连续倒车首帧](tests/check_camera_first_frame.py)、[静止布局恢复](tests/check_static_return.py)和[图形中断恢复](tests/check_redraw.py)由 Pure 项目新增，复用本仓库已有的 ARM 程序测试环境。静止布局中的跨周期用例单独模拟 16 位计时回绕。测试限制见 [TESTING.md](TESTING.md)。

## 更早来源与适用范围

| 来源 | 本仓库内的位置与具体用途 |
|---|---|
| [Lysview 原始说明](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/NOTICE.txt) | 继承有线 CarPlay 画面接收、全屏尺寸、触摸、Qt 外壳、构建与模拟测试基础。应用沿用 [GPL v2](LICENSE)，原作者的版权声明见 [NOTICE.txt](NOTICE.txt) |
| [aaayd 的 SPAppstore-Repo](https://github.com/aaayd/SPAppstore-Repo/tree/beta) · SensusAuto 0.1.0-beta 与 SensusMirror 0.2.2-beta | 根据 Lysview 原始署名，SensusAuto 提供视频解码和绘制基础，见 [video.c](view/video.c)、[screen.c](view/screen.c)。SensusMirror 提供 [日志](view/log.c) 和 [H.264 解析](view/h264.c)。[ARM 测试](tests/test_unit.py) 里的系统与解码器替身源于 SensusAuto 的 tests/emulate.py。上述文件经 Lysview 引入 |
| [aaayd 的 SPAppstore](https://github.com/aaayd/SPAppstore) | [启动](view/main.cpp)和[窗口交接](view/shell.cpp)继承自 Lysview 的应用层。独立构建辅助工具 [manifest.py](ihu/manifest.py)、[toolchain.py](ihu/toolchain.py) 和 [libc](ihu/libc/) 另按 [PolyForm Noncommercial 1.0.0](ihu/LICENSE.md) 保留，限非商业用途 |
| [X119 和 OpenIHU 贡献者](https://github.com/x119/OpenIHU/tree/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk) | [ihu/openihu](ihu/openihu/) 经上游引入，含进程入口、运行时、CE 声明、导入表及构建工具。按 [MIT](ihu/openihu/LICENSE) 分发。已将代码、规格和许可证与 SDK 的 86e343f 逐文件核对。目录内的 [README](ihu/openihu/README.md) 是上游集成说明。原项目另将全屏可行性与物理尺寸参考归功于 OpenIHU |
| [Saki / sls13n 的 sensus-sdk](https://github.com/sls13n/sensus-sdk/blob/ec6be7fa19724318706916e598eed149b718aa90/include/reconstructed/qivisystemui.h) | [qt_min.h](view/qt_min.h) 中的 HMI 名称与结构、[shell.cpp](view/shell.cpp) 的窗口状态交接研究。按上游注释列作接口参考，未把整个 SDK 引入 |
| [sls13n 的 sensus-capture](https://github.com/sls13n/sensus-capture) | [shell.cpp](view/shell.cpp) 中收起卡片时注册名称和图标的方式参考了该项目。[MIT 原文](https://github.com/sls13n/sensus-capture/blob/7f85571170c18db58e0f37efc630838496bdd68f/LICENSE)已保留在 [NOTICE.txt](NOTICE.txt) |

Required Notice: Copyright (c) 2026 aaayd (https://github.com/aaayd)

## 0.2.6 参考实现

[CarPlay Full 0.5.1](https://github.com/nis057489/Sensus_Fullscreen_Carplay/tree/81d508be6bb0748cdb5a423283f75166843d1a45) 对应的 [CarPlay Core](https://github.com/nis057489/Sensus-CarPlay-Core/tree/cfc112a080e8433a178b9aaf8fbda6e5094c952a) 由 nis057489 发布，按 GPL v2 保留来源。参考 core/shared.c 的原生像素缓冲区接口、core/screen.c 的 NV12 采样和卡片裁剪、core/video.c 的解码缓冲区借用方式。Pure 的 [direct.h](view/direct.h)、[screen.c](view/screen.c) 和 [video.c](view/video.c) 使用逐帧导入、同步释放和原纹理上传回退。窗口和触摸策略由 Pure 实现。

新增 [桌面着色器校验](tests/check_gles.py) 使用本机 ANGLE 和合成图，不依赖原厂程序。未引入上游 VBF 脚本。

## Pure 新增内容

- [界面恢复测试](tests/recovery_ui.py)、[启动专项](tests/check_startup.py)及其[场景](tests/startup_cases.py)沿用本仓库的模拟环境。[会话报告](tools/session_report.py)和[报告测试](tests/check_sessions.py)用于本地日志整理。

- Pure 新增[窗口切换与计时器测试](tests/check_layout.py)及其[用例](tests/layout_cases.py)、[解码重开测试](tests/check_decoder.py)、[日志写入测试](tests/check_log_io.py)，都使用随仓库提供的 ARM 测试环境。
- [故障场景](tests/stress_cases.py)和[压力测试入口](tests/test_stress.py)由 Pure 增加，复用上表中的 ARM 模拟环境。构建和测试依赖由 [requirements.txt](requirements.txt) 固定，通过包管理器安装。
- [薄雾单灯](assets/A1-mist.png)、[日出双灯](assets/B1-sunrise.png)和[黄昏双灯](assets/B1-sunset.png)是为 Pure 生成的设计图。视觉灵感来自沃尔沃 S60 日行灯和 [macOS 太浩湖晨昏壁纸](https://basicappleguy.com/basicappleblog/dynamic-tahoe-wallpapers) 的配色。未打包 Apple 原壁纸或原车照片。[docs](docs/) 中的等待、重试和停用页面来自 0.2.15 桌面 Qt 实际渲染。
- [硬件清单](BENCH.md)、[测试记录](TESTING.md)、本文件和[更新记录](CHANGELOG.md)为 Pure 整理。旧网页组件关联的 stb_image、Mozilla 证书列表及 USB 打包参考 vbf-usb-pack 已随对应功能移除。它们的原始鸣谢可在[上游 README](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/README.md)核对。

## 逐文件对照

“仅加署名”表示相对 Lysview 基线只新增来源注释。“原样保留”表示文件字节一致。第三方目录沿用原有文件和许可，便于核验。

| 本仓库文件 | 处理方式 | 固定版本链接 |
|---|---|---|
| [.gitignore](.gitignore) | 调整 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/.gitignore) |
| [LICENSE](LICENSE) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/LICENSE) |
| [NOTICE.txt](NOTICE.txt) | 调整 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/NOTICE.txt) |
| [README.md](README.md) | 重写 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/README.md) |
| [app.conf](app.conf) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/app.conf) |
| [build.py](build.py) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/build.py) |
| [ihu/LICENSE.md](ihu/LICENSE.md) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/LICENSE.md) |
| [ihu/libc/stdlib.h](ihu/libc/stdlib.h) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/libc/stdlib.h) |
| [ihu/libc/string.h](ihu/libc/string.h) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/libc/string.h) |
| [ihu/manifest.py](ihu/manifest.py) | 改用显式 UTF-16LE、BOM 和 CRLF，应用状态设为 Release | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/manifest.py) |
| [ihu/openihu/LICENSE](ihu/openihu/LICENSE) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/LICENSE) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/LICENSE) |
| [ihu/openihu/README.md](ihu/openihu/README.md) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/README.md) |
| [ihu/openihu/crt/crt0.c](ihu/openihu/crt/crt0.c) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/crt/crt0.c) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/crt/crt0.c) |
| [ihu/openihu/crt/entry.s](ihu/openihu/crt/entry.s) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/crt/entry.s) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/crt/entry.s) |
| [ihu/openihu/crt/ihulib.c](ihu/openihu/crt/ihulib.c) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/crt/ihulib.c) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/crt/ihulib.c) |
| [ihu/openihu/include/ihu/ce.h](ihu/openihu/include/ihu/ce.h) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/include/ihu/ce.h) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/include/ihu/ce.h) |
| [ihu/openihu/include/ihu/ihu.h](ihu/openihu/include/ihu/ihu.h) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/include/ihu/ihu.h) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/include/ihu/ihu.h) |
| [ihu/openihu/spec/coredll.spec](ihu/openihu/spec/coredll.spec) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/spec/coredll.spec) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/spec/coredll.spec) |
| [ihu/openihu/tools/ihu-cefix.py](ihu/openihu/tools/ihu-cefix.py) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/tools/ihu-cefix.py) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/tools/ihu-cefix.py) |
| [ihu/openihu/tools/ihu-manifest.py](ihu/openihu/tools/ihu-manifest.py) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/openihu/tools/ihu-manifest.py) · [SDK 原件](https://github.com/x119/OpenIHU/blob/86e343f82b2eb9caf185333b2bb8203b89286e3e/sdk/tools/ihu-manifest.py) |
| [ihu/toolchain.py](ihu/toolchain.py) | 原样保留 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/ihu/toolchain.py) |
| [qml/Key.qml](qml/Key.qml) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/qml/Key.qml) |
| [qml/Theme.js](qml/Theme.js) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/qml/Theme.js) |
| [qml/main.qml](qml/main.qml) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/qml/main.qml) |
| [tests/test_page.py](tests/test_page.py) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/tests/test_page.py) |
| [tests/test_unit.py](tests/test_unit.py) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/tests/test_unit.py) |
| [view/args.h](view/args.h) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/args.h) |
| [view/carplay.c](view/carplay.c) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/carplay.c) |
| [view/coredll_more.spec](view/coredll_more.spec) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/coredll_more.spec) |
| [view/h264.c](view/h264.c) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/h264.c) |
| [view/h264.h](view/h264.h) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/h264.h) |
| [view/log.c](view/log.c) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/log.c) |
| [view/main.cpp](view/main.cpp) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/main.cpp) |
| [view/qt.imports](view/qt.imports) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/qt.imports) |
| [view/qt_min.h](view/qt_min.h) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/qt_min.h) |
| [view/screen.c](view/screen.c) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/screen.c) |
| [view/shell.cpp](view/shell.cpp) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/shell.cpp) |
| [view/unit.h](view/unit.h) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/unit.h) |
| [view/util.c](view/util.c) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/util.c) |
| [view/util.h](view/util.h) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/util.h) |
| [view/video.c](view/video.c) | 修改 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/video.c) |
| [view/view.h](view/view.h) | 仅加署名 | [Lysview 原件](https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/view.h) |
