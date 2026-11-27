# HongBao Hunter · 红包猎手

QQ 群红包自动领取工具。Windows UIA 感知、卡片 `Invoke` 领取、结果弹窗回读与审计；支持普通与拼手气红包，语音/专属/口令一律过滤。单账号、多群，只处理可视列表底部的最新红包。

当前版本：**v3.4.0（PLUS_UI 聚焦布局、统计表增强）**。用户把目标群拖成独立聊天窗口后，程序自动枚举并逐群扫描；同时保留主窗口旧模式供 CLI 使用。WebView2 桌面壳、托盘、配置表单、QQ 路径检测与带参启动、运行日志、统计、定时调度与 Windows 任务计划、工业风皮肤、PLUS_UI、日志目录选择、仓库/联系入口、便携 exe。

## 环境要求

- Windows 11，桌面已登录、未锁屏；目标窗口必须可见且未被全屏应用占用。
- Python 3.11+。
- QQ NT 需以 `--force-renderer-accessibility` 启动，否则 UIA 树没有消息行。
- 默认使用独立群窗口模式（`window_mode: independent_windows`）：在 QQ 中把目标群拖出为独立聊天窗口，程序会自动识别，无需填写群号或群名。窗口可以最小化，扫描不抢前台；领取动作后会把前台还给原窗口并恢复最小化。
- GUI 依赖 WebView2 Runtime；Windows 11 已内置，Windows 10 如缺失需安装 Microsoft Edge WebView2 Runtime。

## 安装

```powershell
pip install -e ".[webui]"
```

不安装也可以直接运行 CLI：`python src\qqred\main.py`；GUI：`python src\qqred\webui\app.py`。

### 一键安装 / 启动（Windows）

- 双击 [start.bat](start.bat)：首次运行会自动创建 `.venv` 并安装依赖，然后显示菜单（图形界面 / 健康检查 / 观察 / 自动）。
- 自定义镜像源：`powershell -ExecutionPolicy Bypass -File setup.ps1 -Mirror aliyun`，可选 `tuna`（默认）、`aliyun`、`ustc`、`official`。
- 脚本只安装本项目依赖，不会自动下载或安装 Python；未检测到 Python 3.11+ 时会给出下载地址。

## 图形界面

```powershell
qqred-gui
# 或
python -m qqred.webui.app
```

- 前端为本地 HTML/CSS/JS，由 pywebview + WebView2 套壳；关闭窗口会隐藏到托盘。退出程序在“设置 → 日志与入口”中，会按确认设置执行，可选择最小化到托盘、退出程序，并可同时关闭 QQ；支持“以后不再提醒”。
- 首次运行弹出环境检查：QQ 路径、QQ 运行状态、辅助功能参数、WebView2、数据目录；系统组件安装在系统默认位置，关闭弹窗不会启动。
- 启动时检测 QQ：未运行则以 `--force-renderer-accessibility` 启动；已运行但未带参数时弹窗询问并重启 QQ。
- 主窗口包含运行状态、开始/停止、运行日志与配置页；配置读写与运行控制通过本地 JS API 完成。
- 配置页的“检测到的群窗口”会实时列出已识别到的独立群窗口；在 QQ 中拖出目标群即自动加入，关闭窗口即自动移除。运行前若一个都没有，会提示先拖出群窗口。
- 启动失败时不会强制切换页面，提示会显示在顶部“开始”按钮下方，当前标签页保持不变。
- “统计”页支持本次/总计两个口径，展示成功次数、累计收益、扫描次数、累计时长，并按群列出可排序、可筛选、可拖动列宽的明细表；数据来自 `attempts.sqlite3` 的 schema v3 运行与尝试记录。
- “运行日志”页支持按群名/关键词与领取/自动/错误级别筛选，并可导出当前可见日志为 txt。
- 界面固定为自动领取；只观察/人工确认仅保留给 CLI 诊断使用。
- 配置页修改后自动保存并立即用于下一次运行，无需点击“保存配置”；自动保存会重写 `config.yaml`（注释不保留）。
- 可勾选“每次开始运行时自动清空控制台”；只清空界面日志，不删除磁盘 JSONL。
- 配置页可设置 QQ 路径、我的昵称、红包类型、冷却、每小时/每日上限、静默时段、最后 N 行、滚回底部、前台归还以及退出弹窗；目标群通过独立窗口自动识别，不再需要配置。
- “设置”页配置定时运行：勾选周一至周日、填写多个 `HH:MM-HH:MM` 时间段（支持跨天，如 `23:30-07:30`），可选择区间结束后自动停止。程序运行期间由托盘内调度线程执行；点击“注册/更新任务计划”后，应用退出时也会由 Windows 任务计划在区间开始静默拉起。
- “设置”页可开启开机自启（HKCU Run），并可选在开机自启时同时拉起 QQ（带辅助功能参数）；源码运行不会写入注册表或任务计划，需使用打包后的 exe。
- 定时启动失败（QQ 未运行、未登录、未带辅助功能参数、没有群窗口）会写在控制台并在设置页显示状态；QQ 启动中会自动重试，其他原因按间隔重试，不会在每个区间反复重启已失败的运行。
- 手动启动的运行不会被调度器停止；手动停止后，本时间段内调度器也不再介入。
- 界面采用固定的浅色工业风基础皮肤：纸色面板、墨色命令栏、单一琥珀色强调（当前位置/可操作/需注意）、细线分隔、切角按钮与等宽数字；红色只用于删除，状态与错误改用琥珀色块。
- 不再保留页内重复命令栏；版本号、运行图标放入系统标题栏，标题栏使用深色，图标为红包与狙击镜重合的简笔图案。
- 标准布局下五张概览卡等宽、同字号；群窗口卡片默认显示第一个群名，多群时显示“全部 N ▾”，点开后可滚动查看全部群与扫描状态，长群名悬浮显示完整名称；只有一个群时标签自动隐藏。“最近扫描”采用同样的单行省略与悬浮提示。
- “设置 → 页面布局”可切换 **PLUS_UI · 聚焦**：左侧放大“本次成功”卡片作为开始/停止卡，右侧 2×2 展示运行状态、定时、群窗口与最近扫描；切换需要重启应用。PLUS_UI 中点击大卡片启动/停止，运行中悬浮会变为“停止”，移开后恢复统计文字，并带文字故障切换与工业粒子效果。
- 界面不显示“模式”标签；GUI 固定为自动领取，CLI 仍保留只观察/人工确认用于诊断。标准布局中运行中的“开始”按钮为斜纹禁用态，“停止”成为主要操作。
- “设置”页的“日志与入口”可修改运行日志目录（留空则与数据目录相同）、打开日志目录、打开仓库、联系我们（GitHub Issues）以及退出程序。日志目录下一次运行生效，不迁移旧日志。
- 配置页和设置页的卡片使用独立的浅灰标题带，卡片主体为纸色；标题带与页面背景区分，不再出现顶部区域与背景同色的视觉歧义。
- 深色皮肤暂未开放；基础皮肤先以固定浅色交付，后续再评估对应的深色方案。

### 便携 exe

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

输出 `dist\HongBaoHunter.exe`（单文件，无需安装 Python）。首次运行会在 exe 同目录生成 `config.yaml`；数据写入同目录 `data\`。将 exe 与 `config.yaml` 放在同一目录即可便携使用。任务计划与开机自启只对打包版生效；注册任务计划时使用当前 exe 路径，移动 exe 后需重新注册。

### 视觉与资源

- 基础皮肤为固定浅色工业风：琥珀色强调、暖纸色面板、紧凑密度、直角与细线分隔；切角只用于可点击控件，不用于普通面板。
- 拉丁字母与数字使用自托管的 Saira（可变字重/宽度），中文回退到 Microsoft YaHei；Saira 以 SIL OFL 1.1 分发，许可证见 `src\qqred\webui\frontend\fonts\Saira-OFL.txt`。
- 深色方案尚未加入；当前即使系统为深色，界面也保持浅色，待基础皮肤稳定后再实现对应的深色版本。

## 配置

复制并按需修改 [config.yaml](config.yaml)。关键字段：

| 字段 | 说明 |
| --- | --- |
| `session.window_mode` | `independent_windows`（默认，自动识别用户拖出的群独立窗口）、`independent`（旧版指定单个窗口标题）或 `main`（主窗口内嵌聊天，旧版） |
| `session.window_title` | 仅旧版 `main` / `independent` 模式使用；`independent_windows` 不需要 |
| `session.target_chat` | 仅旧版 `main` 模式使用；`independent_windows` 不需要，也不再保存群名列表 |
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
| `session.id` | 会话标识，用于单实例与日志 |
| `platform.qq_path` | QQ.exe 路径；留空自动检测，可在配置页修改 |
| `app.onboarded` | 首次运行环境检查是否已完成 |
| `ui.exit_prompt_enabled` | 是否显示退出确认弹窗 |
| `ui.exit_prompt_text` | 退出弹窗文案，可在配置页修改 |
| `ui.exit_default_action` | 关闭“以后不再提醒”后的默认动作：`quit` 或 `tray` |
| `ui.exit_close_qq` | 退出程序时是否同时关闭 QQ |
| `ui.clear_log_on_run` | 每次开始运行时自动清空界面控制台 |
| `ui.repo_url` | 仓库地址，设置页“打开仓库/联系我们”使用 |
| `ui.layout` | `standard`（默认）或 `plus`（PLUS_UI 聚焦布局）；切换后需重启应用 |
| `logging.dir` | 运行日志目录；留空表示与 `app.data_dir` 相同，相对路径按配置文件所在目录解析 |
| `schedule.enabled` | 是否启用定时运行；由 GUI 设置页维护 |
| `schedule.days` | 运行日，1=周一 … 7=周日 |
| `schedule.ranges` | 时间段列表，格式 `HH:MM-HH:MM`，可跨天；按开始日归属 |
| `schedule.stop_outside` | 时间段结束后是否停止由定时启动的运行，默认 `true` |
| `startup.enabled` | 开机自启（写入 HKCU Run），仅打包版生效 |
| `startup.launch_qq` | 开机自启时是否同时拉起 QQ |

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

GUI 额外参数：`--autostart` 由开机自启或任务计划调用，静默启动到托盘并按计划执行；已有实例时直接退出，不再弹窗。

## 行为边界

- 只处理 `ml-item` 内、`lucky-money__` 红包卡片（普通/拼手气），且候选位于最后 `fresh_row_window` 行、列表在底部（`at_bottom=true`）。
- 独立群窗口模式会顺序扫描所有已识别窗口（实测每群约 120–250ms/轮）；扫描不抢前台，只有领取动作会短暂占用前台，完成后归还原前台并恢复窗口原有的最小化状态。
- 主窗口旧模式启动时会从托盘恢复 QQ 并自动切到目标群；`automatic` 在主窗口列表中离开底部时会用鼠标滚轮**向下**回到末尾（`action.scroll_to_bottom`），不向上滚动历史；上滚才能看到的红包视为错过，不重试。
- 独立群窗口如果本身已向上滚动，程序不会用鼠标滚轮干预；配置页会以橙色显示“未在底部 · 自动模式会跳过”，请把群窗口保持在最新消息处。
- 运行中每 5 秒检查 QQ 进程与辅助功能参数；QQ 退出或未带参时停止本次运行并提示，恢复 QQ 后需重新点击开始。
- 定时运行按本地时间判断，跨天区间归属开始日；应用运行时由内置调度线程执行，应用退出后由任务计划在区间开始拉起。QQ 中断等运行期错误不会在同一时间段内被自动重启。
- 一次候选只发一次输入；结果不明确记为 `unknown` 并暂停，等待人工核对。
- 不读取协议、不解密本地数据库、不修改 QQ 文件、不绕过验证码或风控。
- 同一会话只允许一个进程（Windows 命名互斥量）。
- 独立群窗口可在后台/最小化扫描；用户有键鼠输入时不会抢占前台。

## 数据

- `data/events-YYYYMMDD.jsonl`：运行事件、候选、动作与耗时；多群事件带 `group_name`，正文按配置只存哈希。定时调度的进入/启动/失败/停止事件也会写入，`run_id` 为 `scheduler`。日志目录可通过 `logging.dir` 或设置页修改；`attempts.sqlite3` 始终保存在数据目录。
- `data/attempts.sqlite3`：schema v3。`runs` 记录每次运行的起止、模式、状态与扫描次数；`attempts` 以消息去重键为主键，带 `run_id`、`group_name`、`account`、`occurred_at`、`finished_at`，用于幂等、统计与人工复核。
- v1 旧尝试记录会在首次打开时归档；本机测试数据已备份为 `data/attempts.sqlite3.bak-*` 与 `data/attempts-legacy-*.jsonl`，不参与新统计。

## 已知限制

- 主窗口旧模式后台扫描在高负载桌面上延迟会升高（实测 p95 约 2 秒）；建议使用独立群窗口自动识别。
- 支持普通红包与拼手气红包；语音、专属、口令一律过滤，不主动抢。
- 未覆盖已过期样本。

## 路线图

- **v1.1**：主窗口模式、向下回到底部、自动抢前台/归还、setup 脚本（已完成）。
- **v1.2**：拼手气红包支持（已完成）。
- **v2.0**：托盘 + 主窗口 GUI、配置表单与群列表发现、日志/状态、便携 exe（已完成）。
- **v2.1**：前端切换为 Web（本地 HTML/CSS/JS）+ pywebview/WebView2 桌面壳，移除 PySide6（已完成）。
- **v3.0**：品牌改为 HongBao Hunter；首次运行环境检查、QQ 路径检测/带参启动、启动前 QQ 重启确认（已完成）。
- **v3.1**：取消群号/群名列表；自动识别用户拖出的独立群窗口，多群顺序扫描、后台领取与前台归还；schema v2 运行/尝试记录、四统计视图、日志筛选与导出（已完成）。
- **v3.2**：周计划定时运行、多时间段与跨天、托盘内调度、Windows 任务计划拉起、开机自启与 QQ 连锁启动（已完成）。
- **v3.3**：工业风基础皮肤、日志目录选择与打开、仓库/联系我们入口（已完成）。
- **v3.4**：移除重复命令栏并以系统标题栏承载版本与图标；红包+狙击镜新图标；PLUS_UI 聚焦布局、大卡片故障文字与粒子动效；统计表排序/筛选/列宽调整，累计收益/扫描次数/累计时长与 schema v3（已完成）。
- **v3.5**：公开渠道（检查更新/日志提交上传）、稳定性验收与发布（计划中）。

## 测试

```powershell
$env:PYTHONPATH='src'; python -m unittest discover -s tests
```
