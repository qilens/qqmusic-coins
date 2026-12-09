# QQ 音乐金币任务自动化

Windows 下通过 ADB + RapidOCR（支持 DirectML GPU 加速）在安卓真机或模拟器上自动完成 QQ 音乐「福利 · 赚金币」里的浏览、看视频等任务。全程白名单点击，识别不确定就停止。

## 直接运行（推荐）

前往 [Releases](https://github.com/qilens/qqmusic-coins/releases) 下载 `CoinDesk-v2.0.0-win64.zip`，解压后直接双击 `CoinDesk.exe` 即可打开桌面控制台（内置 Python、RapidOCR 模型与 `adb.exe`，无需另配环境）。

## 源码运行

环境要求：Windows 10/11、Python 3.10+、已开启 USB 调试的设备或模拟器（实测 1080×1920 / 1260×2800）。adb 已随仓库提供，无需另装。

```powershell
git clone https://github.com/qilens/qqmusic-coins.git
cd qqmusic-coins
python -m pip install -r requirements.txt
```

打开 QQ 音乐并停在金币中心顶部，然后二选一：

- 双击 `start.cmd`：图形控制台，可暂停/继续/结束，默认不限轮数和时长
- 命令行：`powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1 -Minutes 180`

同时连接多台设备时自动优先模拟器；需要固定设备时在 `browse_coins.py` 后加 `--serial emulator-5554`。首次运行若被 PowerShell 拦截，用上面的 `-ExecutionPolicy Bypass` 写法即可。

## 文件说明

| 文件 | 作用 |
| --- | --- |
| `browse_coins.py` | 主流程：选任务、浏览、确认奖励、处理弹窗、异常自愈 |
| `qqmusic_adb.py` | ADB 封装、截图、Windows OCR、页面检查 |
| `control.py` | 暂停/结束用的线程安全运行控制 |
| `gui.py` | 桌面控制台逻辑 |
| `gui.ps1` / `start.cmd` | 启动控制台 |
| `run.ps1` | 命令行入口，可指定轮数和分钟数 |
| `ocr.ps1` | 调用 Windows OCR |
| `tasks.json` | `qqmusic_adb.py` 的步骤配置（仅“进入看视频”示例） |
| `test_*.py` | 回归测试，直接 `python test_xxx.py` 运行 |
| `tools/platform-tools` | Android 官方 adb |

## 安全边界

- 只点击白名单：看视频、领金币、了解详情、放弃福利、关闭叉号。
- 绝不点击：下载、安装、开通、支付、购买、充值、授权、同意、领取礼包、投保、办理、兑换。
- 模拟器里广告的“立即下载”可以点（不会真正下载）；页面提示“恭喜已获得奖励”后只点叉号退出。
- 手机号验证、滑块等验证一律停下交人工，不尝试绕过。
- 页面陌生、按钮颜色不对、找不到关闭叉号时停止而不是猜。

## 运行产物

每次运行生成 `artifacts/run-日期-时间/`：`run.log`、`results.json`、奖励截图、`latest.png`。这些文件可能包含账号和广告信息，分享前请检查。

## 已知限制

- 广告和任务样式经常变化，新样式可能需要适配。
- 页面余额读数可能滞后，实际到账以最终余额为准。
- 仅适配上面列出的分辨率与 QQ 音乐版本。
