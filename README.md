# Money_cliker

QQ 群普通红包自动领取工具。Windows UIA 感知、卡片 `Invoke` 领取、结果弹窗回读与审计；单账号、单群、只处理可视列表底部的最新红包。

当前版本：**v1.0.0（CLI）**。GUI 在 v2 迭代。

## 环境要求

- Windows 11，桌面已登录、未锁屏；目标窗口必须可见且未被全屏应用占用。
- Python 3.11+。
- QQ NT 需以 `--force-renderer-accessibility` 启动，否则 UIA 树没有消息行。
- 测试群需打开为独立窗口，窗口标题与配置一致。

## 安装

```powershell
pip install -e .
```

不安装也可以直接运行：`python src\qqred\main.py`。

### 一键安装 / 启动（Windows）

- 双击 [start.bat](start.bat)：首次运行会自动创建 `.venv` 并安装依赖，然后显示菜单（健康检查 / 观察 / 自动）。
- 自定义镜像源：`powershell -ExecutionPolicy Bypass -File setup.ps1 -Mirror aliyun`，可选 `tuna`（默认）、`aliyun`、`ustc`、`official`。
- 脚本只安装本项目依赖，不会自动下载或安装 Python；未检测到 Python 3.11+ 时会给出下载地址。

## 配置

复制并按需修改 [config.yaml](config.yaml)。关键字段：

| 字段 | 说明 |
| --- | --- |
| `session.window_title` | 窗口标题：主窗口模式填 `QQ`，独立窗口模式填群名 |
| `session.window_mode` | `main`（主窗口内嵌聊天，默认）或 `independent`（独立群窗口） |
| `session.target_chat` | 目标群名，主窗口模式必填；启动时自动切到该会话 |
| `session.self_name` | 当前账号昵称；`skip_self: true` 时跳过自己发的红包 |
| `policy.allowed_types` | 支持 `normal`、`lucky`；默认两者，语音/专属/口令始终过滤 |
| `policy.cooldown_seconds` | 两次领取之间的最小间隔，默认 3 秒 |
| `policy.max_actions_per_hour` / `max_actions_per_day` | 频率上限，`0` 表示不限制 |
| `policy.quiet_hours` | 静默时段，格式 `HH:MM-HH:MM` |
| `policy.allow_automatic` | 自动模式总开关，默认关闭 |
| `perception.fresh_row_window` | 只处理最后 N 行，默认 3 |
| `action.scroll_to_bottom` | 列表离开底部时向下回到底部，默认关闭（`config.yaml` 已开启） |
| `action.restore_foreground` | automatic 抢占前台后，用户恢复操作时归还原窗口 |
| `action.focus_hold_seconds` | 归还后暂停抢前台的时间，默认 10 秒 |
| `action.auto_focus_idle_ms` | 用户空闲多久后才抢占前台，默认 2000ms |
| `app.data_dir` | 日志与尝试库目录，默认 `./data` |

## 使用

```powershell
# 只检查窗口与辅助功能是否可读（不产生输入）
qqred --check

# 只观察，不领取
qqred --mode observe --duration 600

# 人工确认领取：展示候选后输入 y 才动作
qqred --mode assist

# 自动领取：需要配置 allow_automatic: true 且显式指定模式
qqred --mode automatic
```

其他参数：`--approve <message_key>` 预先批准候选，`--non-interactive` 跳过未批准候选，`--once` 只扫描一次，`--debug` 输出每轮摘要，`--version`。

## 行为边界

- 只处理 `ml-item` 内、`lucky-money__` 普通红包卡片，且候选位于最后 `fresh_row_window` 行、列表在底部（`at_bottom=true`）。
- 主窗口模式启动时会从托盘恢复 QQ 并自动切到目标群；扫描在后台进行，不抢前台，只有领取动作才短暂占用前台，完成后归还。
- `automatic` 在列表离开底部时会用鼠标滚轮**向下**回到末尾（`action.scroll_to_bottom`），不向上滚动历史；上滚才能看到的红包视为错过，不重试。
- 一次候选只发一次输入；结果不明确记为 `unknown` 并暂停，等待人工核对。
- 不读取协议、不解密本地数据库、不修改 QQ 文件、不绕过验证码或风控。
- 同一会话只允许一个进程（Windows 命名互斥量）。
- 目标窗口失焦时暂停；用户 500ms 内有键鼠输入时延后抢焦点。

## 数据

- `data/events-YYYYMMDD.jsonl`：运行事件、候选、动作与耗时，正文按配置只存哈希。
- `data/attempts.sqlite3`：以 `ml-item.AutomationId` 为主键的尝试记录，用于幂等与人工复核。

## 已知限制

- `automatic` 在列表离开底部时不会自行动作，等新消息把列表推回底部；群安静时可能漏掉最后的红包。
- 消息行依赖窗口聚焦，当前版本不支持后台静默观察。
- 支持普通红包与拼手气红包；语音、专属、口令一律过滤，不主动抢。
- 未覆盖已过期样本。

## 路线图

- **v1.1**：主窗口模式、向下回到底部、自动抢前台/归还、setup 脚本、已过期样本。
- **v1.2**：拼手气红包已支持（动作同普通红包，金额随机）；语音、专属、口令继续过滤。
- **v2.0**：GUI（托盘 + 主窗口、模式切换、候选确认、冷却/上限配置、运行状态与日志查看）；便携 exe（免安装 Python）。

## 测试

```powershell
$env:PYTHONPATH='src'; python -m unittest discover -s tests
```
