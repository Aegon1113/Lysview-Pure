# Lysview Pure 0.2.5

面向沃尔沃 Sensus 的有线 CarPlay 中控全屏实验版。保留原厂 CarPlay 接收链路，专注于投屏、原车界面接管和画面恢复。

**代码来源**　基于 [Lystic317/lysviewv2.0](https://github.com/Lystic317/lysviewv2.0/tree/3d4481ffd7759bb0c4a5098dffde387fb5875c3f) 的 `3d4481f`。中控全屏功能来自上游。Pure 在此基础上精简功能、调整接管和恢复逻辑，重做中文界面。上游和本项目均使用了 AI 辅助开发。

[逐文件来源与第三方署名](SOURCES.md) · [修改与修复记录](CHANGELOG.md) · [测试范围](TESTING.md) · [硬件验收清单](BENCH.md)

> [!WARNING]
> **仅供电脑和隔离台架验证，未做实车验证。** 目标为 Sensus IHU 3.2 的特定软件版本。程序会临时修改原车进程中的显示参数。非官方软件可能造成车机故障、显示中断或数据损失，异常断电、驱动阻塞或同编号应用冲突时无法保证恢复。仓库不提供车辆固件、VBF 镜像或刷写工具。请勿将源码压缩包当作车辆升级包。

## 界面

| 日出 · 06:00 至 15:59 | 黄昏 · 16:00 至次日 05:59 |
|:---:|:---:|
| <img src="https://github.com/user-attachments/assets/38eddad0-4a77-46b9-a5f6-6c02765c63fe" alt="日出全屏连接页" width="340"> | <img src="https://github.com/user-attachments/assets/e5733f7c-fb2f-403c-909c-7f8aed0c5c80" alt="黄昏全屏连接页" width="340"> |
| [查看日出原图](docs/sun-ready.png) | [查看黄昏原图](docs/dusk-ready.png) |

<details>
<summary>查看故障提示和视频停用界面</summary>

| 暂时不可用 · 可以重试 | 视频已停用 · 退出应用 |
|:---:|:---:|
| <img src="https://github.com/user-attachments/assets/deef3f3d-ff40-4170-8d94-5508ccf19f22" alt="视频暂时不可用，可重试" width="340"> | <img src="https://github.com/user-attachments/assets/0cfb2ba7-da58-4c5f-8c67-3e56e34bd5fc" alt="视频已停用，提示退出应用" width="340"> |
| [查看重试原图](docs/dusk-retry.png) | [查看停用原图](docs/dusk-locked.png) |

</details>

<img align="left" src="https://github.com/user-attachments/assets/0a9d54e8-485f-4572-bf4c-805b80caeaa0" alt="薄雾雷神之锤应用图标" width="88">

四种入口全天使用[薄雾单灯图标](docs/icon.png)。展开卡片和全屏页按车机本地时间切换双灯湖景。投屏或原车接管时暂停界面计时并清空背景图源。截图来自桌面 Qt 离屏测试。

<br clear="left">

## 相对原项目做了什么

- **中控投屏**　保留有线 CarPlay，全屏目标为 748 × 856，30 帧每秒。移除浏览器、新闻、百科、关灯游戏、视频占位入口及网页服务。不包含仪表地图输出或无线接入。
- **倒车与来电**　同时检查菜单和画面归属，在等待原车应答期间也处理接管。原车接管时让出画面和触摸，恢复前等待界面稳定。程序不直接读取挡位。
- **黑屏与闪退相关修复**　分离解码会话，丢弃旧回调和无效帧，检查图形资源与首帧绘制。画面未成功绘制时不转发触摸。区分[可重试故障](docs/dusk-retry.png)与[停用状态](docs/dusk-locked.png)。实车黑屏和闪退是否消除仍待验证。
- **恢复保护**　增加单实例和启动路径检查。保存显示参数和触摸坐标，恢复前核对原对象和上一次写入，遇到外部修改时避免覆盖。
- **声音**　移除主动激活窗口的请求，调整应用音频分类。音频由手机与原车接收端处理。Pure 没有独立音频引擎，不控制音量或麦克风。实际的音乐、导航、通话和雷达提示仍须硬件验证。

## 在电脑上构建与测试

使用 Python 3.12 和独立虚拟环境。下列命令在仓库根目录运行。依赖版本见 [requirements.txt](requirements.txt)。

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python build.py
python tests/test_page.py build/shots
python tests/test_unit.py
python tests/test_stress.py
```

构建输出位于 `build/pkg/`。桌面测试使用 Qt 6，目标车机使用 Qt 5.1。ARM 模拟器需要本机支持 Unicorn 的执行环境。发布源码上的测试结果和历史验收范围见 [TESTING.md](TESTING.md)。

## 来源与许可

应用沿用上游的 [GPL v2](LICENSE)，保留 Zephyre195 和 aaayd 的版权声明。独立的 [SPAppstore 构建工具](ihu/LICENSE.md) 使用 PolyForm Noncommercial 1.0.0，[OpenIHU SDK 文件](ihu/openihu/LICENSE) 使用 MIT。其他项目的具体贡献、相应文件和原文见 [SOURCES.md](SOURCES.md) 与 [NOTICE.txt](NOTICE.txt)。

本项目独立维护，与 Volvo Cars、Apple 及各上游项目无隶属或背书关系。不含原厂软件、Apple CarPlay 实现或 Qt 运行库。
