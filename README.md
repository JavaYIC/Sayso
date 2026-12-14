# Sayso

把话说到光标上。Sayso 是一款 Windows 语音输入工具，支持口述润色、选中文字翻译和上下文回复。

## 下载与使用

1. 在 Windows 10 或 11（x64）上下载并打开 [Sayso.exe](https://github.com/JavaYIC/Sayso/releases/latest/download/Sayso.exe)。界面依赖 Microsoft Edge WebView2 Runtime。
2. 在「设置 → OpenAI」填入自己的 API 密钥，点击「测试连接」。要用 DeepSeek 润色或划词翻译，可以在「设置 → DeepSeek」配置对应的密钥。连接成功后，从下拉菜单选择账号可用的模型。
3. 把光标放在目标输入框，按一下右 `Alt` 开始口述，再按一下结束。录音时按 `Esc` 可取消。无法自动填入时，屏幕下方会显示一条简短预览，可以复制全文。

从 1.2 起，Sayso 会在运行时检查 GitHub Releases。出现「升级并重启」后，点击即可下载并校验新版，在原路径更新 `Sayso.exe` 并重新打开。请使用文件名 `Sayso.exe`，并放在当前用户可写的目录。

仍在使用 1.0 或 1.1 时，可先下载 [新版 Sayso.exe](https://github.com/JavaYIC/Sayso/releases/latest/download/Sayso.exe)，退出 Sayso 后替换原文件一次。

## 默认快捷键

Sayso 运行时，以下快捷键可在其他应用里使用。可在「设置 → 快捷键」更改。

| 操作 | 快捷键 |
| --- | --- |
| 口述 | 右 `Alt` |
| 切换上下文回复模式 | 长按口述快捷键，移动鼠标选中一个方向，再松开 |
| 翻译 | 右 `Alt` + 左 `Ctrl`。有选区时弹出翻译窗，无选区时开始录音，录音时再按结束 |
| 随便问 | 右 `Alt` + `Space` |
| 上下文回复 | 右 `Alt` + `R` |

## 功能

- **口述**支持单次录音最多五分钟，提供简单润色、正规润色和大文豪模式。简单润色修正明显错字和口误，清理无意义的语气词。正规润色可按内容分段或列清单。大文豪模式使用更有文采的表达。
- **听写词典**保存人名、术语和专有拼写。口述自动填入后，在同一个受支持的输入框里修改错词，Sayso 可把正确写法收录到「自动添加」。在词典中按 `Ctrl+F` 搜索，编辑时按 `Esc` 取消。最近一次自动添加或移除可撤销。
- **录音时暂停音乐**通过 Windows 媒体控制暂停正在播放的音乐。结束或取消录音后，恢复本次暂停的播放。
- **划词翻译**在小窗显示原文和译文，可用 Windows 已安装的语音朗读原文。它的翻译服务与模型独立设置，可让口述走 DeepSeek、划词翻译走 GPT。
- **上下文回复**可提取光标上方的消息、鼠标所在文本块或当前窗口可见文字。虚线框可帮助确认识别范围，弹窗显示识别原文和回复草稿。正常、恋爱和对线三种模式的提示词可在设置中修改。
- **语音对照**用同一段录音查看原始转写、直接由音频生成的润色稿、以及先转写再润色的结果。也可以让 GPT 和 DeepSeek 按同一份原始转写生成润色稿，并比较耗时。
- **首页**按天记录使用情况，显示口述字数、时长、活跃天数及连续使用记录。聚焦热图后，上下键按天移动，左右键按周移动，`Home` 和 `End` 跳到当前范围的首日和末日。
- **系统托盘**显示 Sayso 鹦鹉图标。关闭主窗口后，快捷键仍可用。双击图标重新打开窗口，右键选择「退出 Sayso」结束应用。

## 模型与数据

录音会发送给 OpenAI 转写或直接处理。口述选用 DeepSeek 时，DeepSeek 接收转写后的文字。划词翻译把选中的文字发送给所选服务。上下文回复在 Windows 本地提取文字，把选出的文本发送给回复模型。API 请求会占用你在对应服务的额度。

API 密钥通过 Windows 数据保护机制加密保存在本机。使用热图统计和词典保存在本机。纠错检测在本机进行，词条会作为拼写提示随语音处理请求发给所用的模型服务。

检查更新会请求 GitHub 的公开发布信息。点击升级后才下载程序文件。

## 从源码构建

需要 Windows x64、Python 3.13 x64、.NET Framework 4.8 和 Windows 10 或 11 SDK。在仓库根目录打开 PowerShell，执行以下命令。

```powershell
python -m pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File scripts/test.ps1
powershell -ExecutionPolicy Bypass -File scripts/build.ps1
```

生成的程序位于 `dist/Sayso.exe`，公开版本号从 `VERSION` 读取。

| 目录 | 内容 |
| --- | --- |
| `src/sayso/` | Python 主程序、Windows 桌面窗口和 API 调用 |
| `src/sayso/web/` | 界面、样式和图标 |
| `src/sayso/native/` | Windows C# 原生组件 |
| `scripts/` | 构建与测试入口 |
| `tests/` | 服务测试、界面回归测试和 Windows 桥接类型声明 |

发布记录见 [CHANGELOG.md](CHANGELOG.md)。第三方组件的许可和署名见 [THIRD-PARTY.txt](THIRD-PARTY.txt)。

### 其他本地检查

构建环境可另装 Ruff 和 mypy。界面测试需要 Node.js、Playwright 和 Chromium，使用临时演示服务、合成录音与隔离存储，无需 API 密钥。

```powershell
python -m ruff check src scripts tests
python -m mypy
node tests/ui_smoke.cjs
powershell -NoProfile -Sta -File tests/native_context.ps1
./build/native/ChatContext.exe --self-test
```

如需指定测试解释器或浏览器，可在当前终端设置 `SAYSO_PYTHON` 或 `SAYSO_CHROMIUM`。最后两项需先完成 Windows 构建，分别检查文字分组与回复窗口布局，以及 Windows 对合成图片的识别。开发时如只需查看页面，使用 `python src/sayso/server.py --no-window --port 0 --fixture` 打开临时演示服务。桌面会话校验仅用于打包版内置窗口，请勿对外转发调试端口。

### 发布新版

更新 `VERSION` 和 `CHANGELOG.md`，运行测试并重新构建。发布者在持有现有 Windows DPAPI 签名密钥的账号下生成签名清单。签名工具额外需要 `cryptography`。

```powershell
python -m pip install cryptography
python scripts/sign_update.py --key '本机签名密钥文件路径'
```

创建与 `VERSION` 一致的 Git 标签（例如 `v1.1`）。在发布草稿中上传同一次构建的 `dist/Sayso.exe` 和 `dist/Sayso.update.json`，核对后再发布为最新的正式版本。签名密钥保存在发布者本机。
