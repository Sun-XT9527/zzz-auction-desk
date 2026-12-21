# AuctionDesk · 拍卖观察台

在 Windows 上回放《绝区零》拍卖大亨录像，识别棋盘、线索、报价与可见结算。实时观察可将提示贴在游戏窗口上方。程序只读取可见画面，所有购买和出价都由玩家操作。

**当前版本**支持本地识别、对局记录和可选云端建议。离线模式可复盘，不生成整箱估值。传统机器学习主估值仍在准备样本，尚未接管建议。

[架构与代码审查](docs/architecture.md) · [项目目标与验收条件](docs/项目规范与目标.md) · [样本清单示例](docs/export.example.json)

## 从源码启动

建议在 Windows 11、64 位 Python 3.12、PowerShell 下运行。将当前目录切换到仓库根目录。全新检出需先准备图鉴和本地配置。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m tools.prepare
.\.venv\Scripts\python.exe app.py
```

`tools.prepare` 仅在图鉴不存在时从 [Nerou2/auction-price-solver 指定版本](https://github.com/Nerou2/auction-price-solver/tree/06f729ce0f24a28b5867949737fe49e2df873a78) 下载 `auction-data-3.4.json`，按固定 SHA-256 校验后写入 `data/`。已有原文件可用 `.\.venv\Scripts\python.exe -m tools.prepare --catalog .\auction-data-3.4.json` 离线初始化。已有图鉴校验失败会停止，已有 `config/settings.json` 会保留。上游图鉴注明 Dimbreath / ZenlessData、Mero 等来源，分发许可尚未确认，仓库不附带该文件或含图鉴的二进制包。

## 使用方法

1. 先选 **回放录像**，打开 MP4、MKV、AVI、MOV 或截图。回放按顺序处理，只在本机运行。识别较慢时播放也会变慢。
2. 左侧棋盘为 12 列 × 10 行。灰格表示仅知轮廓，圆点表示轮廓不完整。灰格已计入已见格数。未显示格数是线索可以证明的下限。当前只校准了两种品类图标。
3. **对局记录** 可查看最近 100 局中的有效记录，区分实战与回放。缺失值显示为“—”。末次可见最高价、获拍者总花费和本人净收益各有独立含义。
4. 使用实时观察前请自行确认游戏对第三方辅助工具的规定。当前未确认实时使用许可。优先用录像验证，中文 16:9 新贵场是主要校准场景。

**实时观察**要求前台窗口标题与配置完全一致。建议使用窗口化或无边框，其他置顶窗口可能遮挡识别区域。默认贴窗会跟随客户区、允许鼠标穿透。切出或最小化游戏时隐藏。用任务栏返回主窗口可暂停、停止或调整透明度。关闭“贴在游戏上方”可使用独立面板。独占全屏和混合 DPI 多屏环境尚未充分验证。

## 如何看建议

| 阶段 | 面板含义 |
| --- | --- |
| 个人线索 | 固定价格购买时给出选项编号或跳过。缺少关键金额、计时或选项时等待确认。 |
| 线索拍卖 | 识别出完整三条线索后一次请求排序，每条给出期望价，表示建议最多支付的金额。可任意一条或全部不拍。按钮涨价会更新“超价”等提示，单纯涨价保留原排序。 |
| 提前抢拍 | 发起抢拍后可选择不出价。发起者、预填金额与已提交报价分别处理。 |
| 整箱终拍 | 结合可用余额、当前最高价、加价步长和剩余次数校验报价。选择放弃或建议失效时不显示下单价格。 |

画面通常需连续两帧确认。已确认的物件短暂消失后可沿用已有信息。新画面待确认时先隐藏建议，同局同阶段且关键事实一致、时限有效时才恢复。切出、暂停、跨局或关键条件改变会中断旧建议。合法返回不保证估值准确或收益改善。

## 配置与数据边界

- **默认关闭云端**。只有实时观察时手动勾选云端建议才会调用模型，按服务商规则计费。默认使用百炼 `qwen3.8-flash` 和环境变量 `DASHSCOPE_API_KEY`。请通过系统环境设置密钥，避免写入源码、配置、命令历史或日志。更换服务时只使用可信的 HTTPS 地址，密钥将发往所配置的服务。
- **发送内容**包括程序生成的对局标识、余额、计时、可用动作、已识别的线索文字、棋盘摘要、报价及此前建议。云端请求不附带截图或原始 OCR 字典。识别文字仍可能带入遮挡内容。对外发有顾虑时保持离线。
- **本地配置**由 `config/settings.example.json` 初始化。编辑 `config/settings.json` 后重启，便携版对应 `_internal/config/settings.json`。场次和入场费需与 `config/rules.json` 匹配。`max_requests` 设为 0 可阻止发起模型请求。
- **默认预算**每局最多 15 次，额度至少 5 次时保留最后 2 次给终拍。超时 8 秒，预留 1.5 秒操作，余下分析时间不足 2.5 秒不发新请求。画面有效期 1.5 秒。连接重试默认关闭。可恢复失败在重新确认同一条件后最多补发一次，重试和补发都占预算，也可能计费。
- **历史记录**位于 `%LOCALAPPDATA%\AuctionDesk\history.sqlite3`。桌面程序保存状态变化、原始识别字段和云端事件，默认不保存截图。数据库未加密，列表上限并不会自动清理历史。关停程序后再自行备份或清理。录像、日志、样本清单、数据库及本机设置应留在本地。

## 测试、回放与本机打包

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m auction.replay .\example.mp4
.\build.ps1 -Hud
.\.venv\Scripts\python.exe package.py --hud
.\tools\install_test.ps1 -Hud
```

将 `example.mp4` 替换为本机素材。命令行回放输出 `runs/*.jsonl`，其中 `request` 仅标记决策触发点。私有录像帧和标注不随仓库分发，依赖这些材料的测试会跳过。测试中的云端交互使用模拟响应。在 Git 工作区暂存更改后，可执行 `.\.venv\Scripts\python.exe -m tools.check_source` 检查提交内容。

贴窗程序生成于 `dist/HUD-0.2/AuctionDesk/AuctionDesk.exe`。保留旁边的 `_internal` 目录。解压本机便携包后也可执行 `Install.ps1` 安装到当前用户目录，可指定 `-InstallDir` 与 `-NoShortcut`。安装脚本拒绝覆盖已有目录。使用新版本前先停止旧版本，避免重复请求。生成的包包含第三方图鉴，只供本机验证，未作为 GitHub 发布物。
