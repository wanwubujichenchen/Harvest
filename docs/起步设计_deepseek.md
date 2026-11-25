# 起步设计

| 项目 | 内容 |
| --- | --- |
| 目标 | 自动识别指定 QQ 群的未领取红包并完成领取 |
| 阶段 | M0 可行性验证 |
| 验证环境 | Windows，QQ NT 9.9.33.51802，应用目录 9.9.37-54395，显示缩放 125% |
| 文档版本 | v0.1 |

## 1. 文档定位

本文档定义 MVP 的技术路线、模块边界、运行流程和验收标准，作为后续实现的依据。文档不包含完整实现代码，不覆盖多群调度、协议直抢和账号风控对抗。验证结论发生变化时，先修订本文档，再修改代码。

## 2. 结论摘要

主路线定为 UIA 感知加 SendInput 执行，视觉方案作为兜底。运行形态为单群、独立聊天窗口、桌面解锁、QQ 带 `--force-renderer-accessibility` 启动。CDP 与 Node Inspector 已验证不可用，协议直抢和内存读取不进入本期范围。

红包卡片、开按钮和结果弹窗的具体 UIA 结构尚未取证，是 M0-2 的阻塞项。若卡片无法通过 UIA 定位，卡片定位切换为视觉，其余环节保持 UIA。

## 3. 需求与边界

### 3.1 功能需求

1. 监控一个指定 QQ 群。
2. 识别新出现的未领取红包卡片。
3. 自动完成点击卡片、点击“开”、读取结果和关闭弹窗。
4. 跳过已领取、已领完、已过期、专属、口令、画图、接龙红包。
5. 提供启停开关、干跑模式、日志和统计。
6. 异常时暂停并提示，不进行无限重试。

### 3.2 运行约束

1. 桌面必须解锁，QQ 窗口必须可见，不能最小化。
2. 目标群必须作为独立聊天窗口打开，位置和大小固定。
3. QQ 必须以 `--force-renderer-accessibility` 启动。默认启动方式下 UIA 树只有窗口骨架。
4. 同一时刻只处理一个红包，扫描与执行串行。
5. 当前显示缩放为 125%，坐标换算按实际 DPI 处理。

### 3.3 本期不做

1. 协议直抢、内存读取、本地数据库解密。
2. 多群同时监控。
3. 绕过 QQ 风控、验证码或安全校验。
4. 修改 QQ 安装文件。

## 4. 环境核查结论

本节回答当前 QQ 版本支持哪些自动化入口。

| 验证项 | 结果 | 影响 |
| --- | --- | --- |
| 版本与内核 | 启动器 9.9.33.51802，应用目录 9.9.37-54395，Electron，窗口类 `Chrome_WidgetWin_1` | 可按 Chromium 可访问性树设计 |
| 默认 UIA 树 | 仅 9 个 Pane，无消息文本 | 默认启动方式无法读取聊天内容 |
| 开启辅助功能后的 UIA 树 | 登录后主窗口 464 个节点，暴露群列表、会话预览、消息文本、发送者、按钮和屏幕坐标 | UIA 主路线成立 |
| CDP 端口 | 未监听 9222 | CDP 路线不可用 |
| Node Inspector | 未监听 9229 | 主进程调试路线不可用 |
| QQ 内部端口 | 4001、4301、4310、5283、9210；9210 返回 JWT 鉴权失败 | 属于内部接口，本项目不使用 |
| 显示缩放 | 渲染进程带 `--device-scale-factor=1.25` | 视觉坐标需按 DPI 换算 |
| 进程生命周期 | 验证环境中由终端直接启动的 QQ 会在命令结束时被回收，计划任务启动可长期运行 | 只影响验证方式，产品使用 CreateProcess 启动 QQ |

补充结论：

1. UIA 树中消息列表容器类为 `ml-area v-list-area list-wrap chat-msg-area__vlist`，当前窗口尺寸下屏幕区域为 `[385,115,1530,642]`。
2. 消息列表包含屏幕外的历史消息，坐标可能为负数。扫描时必须按可视区域过滤。
3. 当前 UIA 树中唯一的“红包”节点位于工具栏，是发红包按钮，不是收到的红包卡片。红包卡片结构需要单独取证。
4. 启动器版本与应用目录版本不一致，说明启动器只负责拉起，实际页面由 `versions` 目录加载。QQ 更新后必须重新验证辅助功能参数。

## 5. 路线选择

本节回答为什么选择 UIA 而不是其他路线。

| 路线 | 状态 | 原因 |
| --- | --- | --- |
| UIA 感知加 SendInput 执行 | 采用 | UIA 可读文本与坐标，点击仍是真实输入，账号风险低于协议直抢 |
| 纯视觉 | 兜底 | 无 UIA 时可用，需要模板、OCR 和 DPI 适配 |
| CDP | 排除 | 调试端口未开放，启动参数被 QQ 忽略 |
| 旁路监听加 UI 执行 | 暂缓 | 需要额外账号和进程，单群场景收益低 |
| 协议直抢 | 排除 | 账号风险高，接口随版本失效 |
| 内存或本地库读取 | 排除 | 复杂度高，维护成本高 |

M0 之前的设计以纯视觉为基线。CDP 验证失败后，主路线改为 UIA 优先，视觉保留为兜底。这个调整不改变状态机、策略和配置，只替换感知适配器。

## 6. 总体架构

本节回答系统由哪些部分组成，边界在哪里。

架构采用端口与适配器模式。端口即稳定的能力接口，适配器即具体实现。感知和执行可以替换，决策核心不依赖具体技术。

```mermaid
flowchart LR
    QQ["QQ NT 独立群窗口"] --> P["感知适配器<br/>UIA 优先，视觉兜底"]
    P --> C["候选模型"]
    C --> D["策略与状态机"]
    D --> A["执行适配器<br/>SendInput 或 UIA Invoke"]
    A --> QQ
    A --> R["结果回读"]
    R --> L["日志与统计"]
    K["控制面<br/>配置、热键、托盘"] --> D
```

### 6.1 分层职责

1. 感知适配器：定位独立群窗口，确保消息列表在底部，扫描可视消息，输出红包候选。
2. 决策核心：过滤候选，维护去重与冷却，推进状态机。
3. 执行适配器：激活窗口，点击红包卡片，处理弹窗，回读结果。
4. 控制面：读取配置，提供启停、干跑、热键和托盘状态。
5. 基础设施：日志、失败截图、异常恢复、单实例锁。

### 6.2 模块清单

| 模块 | 职责 | 实现建议 |
| --- | --- | --- |
| WindowLocator | 按群名和窗口类定位独立聊天窗口，检查可见性与最小化状态 | Win32 枚举顶层窗口 |
| UiaPerception | 读取消息列表子树，输出可见红包候选 | `uiautomation` |
| VisionPerception | UIA 失效时用截图定位卡片 | `dxcam`、OpenCV、Windows OCR |
| CandidateTracker | 生成去重键，维护已尝试集合与 TTL | 内存表加日志 |
| PolicyEngine | 白名单、类型跳过、冷却、频率、静默时段 | 纯函数加配置 |
| GrabStateMachine | 串行推进单次领取流程，处理超时和失败分支 | 显式状态枚举 |
| WindowsActuator | 激活窗口，点击卡片和按钮 | ctypes 调用 SendInput |
| ResultReader | 读取结果弹窗文本，解析金额或失败原因 | UIA 文本，必要时 OCR |
| ConfigStore | 加载和校验 YAML 配置 | `pydantic` 或手写校验 |
| TrayApp | 启停、状态展示、热键 | PySide6 |
| JsonlLogger | 记录每次尝试和关键事件 | 标准库 `logging` 加 JSON 格式 |

### 6.3 端口定义

```python
from typing import Protocol


class PerceptionPort(Protocol):
    """感知端口：负责环境检查和红包候选扫描。"""

    def health_check(self) -> "HealthStatus":
        """检查窗口、UIA、消息列表和桌面状态，返回可读的健康结果。"""
        ...

    def scan(self) -> list["RedPacketCandidate"]:
        """扫描当前可视区域，返回按时间从新到旧排序的候选。"""
        ...


class ActionPort(Protocol):
    """执行端口：对单个候选执行领取，并返回结构化结果。"""

    def grab(self, candidate: "RedPacketCandidate") -> "GrabResult":
        """完成点击卡片、点击开、回读结果和关闭弹窗。"""
        ...
```

端口只描述能力，不暴露 UIA、OpenCV 或 Win32 细节。视觉兜底实现同一个 `PerceptionPort`，状态机无需感知差异。

## 7. 数据模型

本节回答系统在运行过程中传递哪些数据。

```python
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum


class CardState(Enum):
    """红包卡片状态。"""

    UNOPENED = "unopened"  # 未领取，可以尝试
    OPENED = "opened"  # 自己已经领取
    FINISHED = "finished"  # 已被领完
    EXPIRED = "expired"  # 已过期
    UNKNOWN = "unknown"  # 无法判定，默认不点击


class CardType(Enum):
    """红包类型。"""

    NORMAL = "normal"
    EXCLUSIVE = "exclusive"  # 专属红包
    PASSWORD = "password"  # 口令红包
    DRAW = "draw"  # 画图红包
    CHAIN = "chain"  # 接龙红包
    UNKNOWN = "unknown"


@dataclass
class RedPacketCandidate:
    """一个待处理的红包候选。"""

    group_name: str  # 目标群名称
    message_key: str  # 去重键，由发送者、时间和卡片文本生成
    sender: str  # 发送者昵称
    card_bbox: tuple[int, int, int, int]  # 屏幕坐标，左、上、宽、高
    state: CardState  # 卡片状态
    card_type: CardType  # 红包类型
    detected_at: datetime  # 首次发现时间
    confidence: float  # 0 到 1，UIA 精确命中时为 1


@dataclass
class GrabResult:
    """一次领取尝试的结果。"""

    status: str  # success、already_taken、expired 等
    amount: Decimal | None  # 成功时的金额
    raw_text: str  # 弹窗原文，便于复盘
    latency_ms: int  # 从点击卡片到回读完成的耗时
```

字段以 M0-2 的取证结果为准，后续允许增补，不允许绕过状态机直接传原始 UIA 元素。

## 8. 运行流程

### 8.1 启动与健康检查

1. 获取单实例锁，防止重复启动。
2. 加载并校验配置。
3. 按群名和窗口类定位独立聊天窗口。
4. 校验窗口可见、未最小化、UIA 节点数高于阈值。
5. 校验消息列表存在，并滚动到底部。
6. 校验桌面未锁屏。
7. 任一项失败进入暂停状态，每 5 秒重试，不执行任何点击。

UIA 节点数阈值用于识别辅助功能参数未生效的情况。默认阈值为 100，低于阈值时提示用户重新启动 QQ。

### 8.2 扫描循环

1. 扫描间隔默认 150 毫秒，可配置。
2. 只读取消息列表子树和可视区域，不遍历整个窗口。
3. 过滤自己的消息、非红包消息、已完成状态和被禁类型。
4. 候选按时间从新到旧排序。
5. 每轮最多取一个候选进入执行，避免并发点击。
6. 没有候选时直接进入下一轮，不写日志。

### 8.3 单次领取状态机

```mermaid
stateDiagram-v2
    [*] --> 健康检查
    健康检查 --> 扫描: 通过
    健康检查 --> 暂停: 失败
    扫描 --> 候选确认: 发现红包
    扫描 --> 扫描: 无候选
    候选确认 --> 激活窗口: 状态仍为未领取
    候选确认 --> 扫描: 状态变化
    激活窗口 --> 点击红包: 窗口置前
    点击红包 --> 等待弹窗: 已点击
    等待弹窗 --> 点击开: 弹窗出现
    等待弹窗 --> 清理: 超时
    点击开 --> 回读结果: 已点击
    回读结果 --> 清理: 成功或失败
    清理 --> 冷却
    冷却 --> 扫描
    暂停 --> 健康检查: 定时重试
```

失败分支按下表处理，所有分支都有明确出口，不进入无限重试。

| 失败点 | 判定 | 处理 |
| --- | --- | --- |
| 健康检查 | 窗口不存在、UIA 为空、桌面锁定 | 暂停并提示，每 5 秒重试 |
| 候选确认 | 卡片消失或状态变化 | 丢弃候选，回到扫描 |
| 激活窗口 | 置前超时 | 重试 3 次，仍失败则暂停 |
| 点击红包 | 1.5 秒内没有弹窗 | 重新确认卡片后补点 1 次，仍失败则记录 `popup_timeout` |
| 点击开 | 找不到开按钮 | 尝试模板匹配，仍失败则按 ESC 并记录 `click_missed` |
| 回读结果 | 2 秒内没有结果文本 | 记录 `unknown`，保存截图 |
| 清理 | 弹窗未关闭 | 按 ESC 两次，必要时点击关闭按钮 |

### 8.4 结果回读

| 弹窗文本 | 状态 | 后续动作 |
| --- | --- | --- |
| 已存入余额，含金额 | `success` | 记录金额，关闭弹窗 |
| 手慢了，红包已被领完 | `already_taken` | 关闭弹窗，候选加入去重集合 |
| 该红包已过期 | `expired` | 关闭弹窗，候选加入去重集合 |
| 该红包为专属红包 | `exclusive` | 关闭弹窗，类型加入跳过规则 |
| 需要输入口令 | `password_required` | 关闭弹窗，类型加入跳过规则 |
| 网络异常或加载失败 | `network_error` | 关闭弹窗，冷却后允许再次扫描 |
| 无匹配文本 | `unknown` | 保存截图，停止该候选 |

金额解析使用正则 `(\d+(\.\d{1,2})?)\s*元`。UIA 无法读取金额时，对弹窗金额区域做 OCR。

## 9. 检测设计

### 9.1 候选定位

1. 在消息列表子树内查找文本包含“红包”“领取”“已领完”的元素。
2. 从文本节点向上寻找具有卡片尺寸的祖先容器，作为点击目标。
3. 只保留与消息列表可视区域相交的候选。
4. 工具栏的发红包按钮位于消息列表子树之外，天然被排除。
5. M0-2 确认卡片类名后，优先使用类名精确匹配，文本匹配作为降级。

候选定位不依赖 OCR，UIA 的 `BoundingRectangle` 直接提供屏幕坐标。

### 9.2 状态判定

1. 文本包含“已领取”判定为 `OPENED`。
2. 文本包含“已领完”或“已被领完”判定为 `FINISHED`。
3. 文本包含“已过期”判定为 `EXPIRED`。
4. 无上述标记时判定为 `UNOPENED`，并用卡片小图的饱和度做二次校验。
5. 饱和度异常或无法判定时判定为 `UNKNOWN`，不点击。

### 9.3 去重与冷却

1. 去重键由群名、发送者、消息时间和卡片文本哈希组成。
2. 已尝试的键进入 TTL 集合，默认保留 10 分钟。
3. 全局冷却默认 3 秒，单个候选最多尝试 1 次。
4. 冷却期间继续扫描，但不点击。
5. 程序重启后去重集合从日志恢复，避免重复点击历史红包。

### 9.4 视觉兜底

1. 仅在 UIA 无法定位卡片或弹窗时启用。
2. 使用 dxcam 截取固定窗口区域，HSV 红掩膜加连通域定位候选。
3. 模板匹配确认卡片，Windows OCR 读取文本。
4. 视觉坐标按实际 DPI 换算，程序启动时设置 Per-Monitor V2 DPI 感知。
5. 视觉适配器实现同一个 `PerceptionPort`，不改变状态机。

## 10. 执行设计

### 10.1 窗口激活

1. 通过窗口句柄恢复窗口并置前。
2. `SetForegroundWindow` 受前台锁限制，必要时附加输入线程或模拟 Alt 键。
3. 激活后等待 80 至 150 毫秒，再重新读取卡片坐标。
4. 窗口位置发生变化时直接重新扫描，不复用旧坐标。

### 10.2 点击

1. 点击坐标取卡片矩形的中心区域，加入小范围随机偏移。
2. 使用 SendInput 产生真实鼠标事件。
3. 点击前用 UIA 的 `ElementFromPoint` 检查该坐标下的元素仍位于目标卡片矩形内，并且属于消息列表子树。
4. 校验失败时丢弃候选，重新扫描。
5. 不做盲点，不使用上一帧坐标。

### 10.3 弹窗处理

1. 点击后等待 300 至 600 毫秒，检测新出现的 UIA 子树或弹窗文本。
2. 通过名称“开”或对应类名定位按钮。
3. 优先使用 UIA Invoke，失败则点击按钮矩形中心。
4. 结果出现后读取文本，关闭弹窗，回到扫描。
5. 弹窗超时先按一次 ESC，再重新扫描，不连续点击。

### 10.4 串行原则

单群场景采用单线程主循环，扫描、点击和回读串行执行。窗口焦点和弹窗是全局资源，并发操作会互相破坏。多群场景再引入工作线程和全局执行锁，本期不实现。

## 11. 配置设计

```yaml
# QQ 进程与窗口设置
qq:
  exe_path: "C:\\Program Files\\Tencent\\QQNT\\QQ.exe"                     # QQ 主程序路径
  launch_flag: "--force-renderer-accessibility"  # 开启可访问性树的启动参数
  window_title: "目标群名称"                      # 独立聊天窗口标题
  window_class: "Chrome_WidgetWin_1"             # QQ NT 顶层窗口类名
  require_detached_window: true                  # 未找到独立窗口时暂停

# 目标群与过滤规则
group:
  name: "目标群名称"                             # 只监控这一个群
  skip_types: ["专属", "口令", "画图", "接龙"]    # 默认跳过的红包类型
  skip_senders: []                               # 额外跳过的发送者

# 决策策略
policy:
  dry_run: true                                  # 干跑模式，只识别不点击
  cooldown_seconds: 3                            # 两次尝试之间的最小间隔
  max_attempts_per_hour: 30                      # 每小时最多尝试次数
  quiet_hours: ["23:30-07:30"]                   # 静默时段，不执行点击
  candidate_ttl_minutes: 10                      # 去重键保留时长

# 感知设置
perception:
  poll_interval_ms: 150                          # 扫描间隔
  visible_only: true                             # 只处理可视区域内的候选
  uia_node_threshold: 100                        # UIA 节点数低于该值时暂停
  enable_vision_fallback: false                  # 是否启用视觉兜底

# 执行设置
action:
  activate_timeout_ms: 1000                      # 窗口置前超时
  popup_timeout_ms: 1500                         # 点击红包后等待弹窗的时间
  result_timeout_ms: 2000                        # 点击开后等待结果的时间
  click_offset_ratio: 0.25                       # 点击位置的随机偏移比例
  max_click_retry: 1                             # 单个候选最多补点次数

# 日志设置
logging:
  dir: "logs"                                    # 日志目录
  keep_days: 14                                  # 日志保留天数
  screenshot_on_failure: true                    # 失败时保存截图
```

配置在启动时加载并校验。`dry_run` 默认为 `true`，首次调试只识别不点击。修改配置后允许热加载，但涉及窗口和群名的字段需要重启。

## 12. 日志与观测

日志采用 JSONL，每行一条记录。一次成功尝试的示例如下。

```json
{
  "ts": "2026-11-24T12:00:00+08:00",
  "group": "目标群名称",
  "sender": "发送者昵称",
  "message_key": "hash",
  "card_bbox": [385, 600, 260, 96],
  "state": "unopened",
  "decision": "allow",
  "action": "click_open",
  "result": "success",
  "amount": "0.01",
  "latency_ms": 860,
  "error": null,
  "screenshot": "logs/screenshots/20261124/120000_123.png"
}
```

需要统计的指标：

1. 扫描次数与平均扫描耗时。
2. 候选数量与过滤原因分布。
3. 尝试次数、成功次数、失败原因分布。
4. 从发现到点击完成的延迟分布。
5. UIA 节点数与健康检查失败次数。

失败截图只保存在本地，按天分目录，默认保留 14 天。截图包含聊天内容，不对外上传。

## 13. 风险与对策

| 风险 | 概率 | 影响 | 对策 |
| --- | --- | --- | --- |
| QQ 更新后忽略辅助功能参数 | 中 | UIA 全部失效 | 启动自检节点数，保留视觉兜底，必要时锁定版本 |
| 红包卡片未暴露为 UIA 元素 | 中 | 无法定位卡片 | 卡片定位切换为视觉，点击与回读仍用 UIA |
| 独立窗口不是独立顶层窗口 | 中 | 窗口定位策略需调整 | M0-2 验证，主窗口标签切换只作为降级 |
| DPI 或窗口移动导致坐标偏差 | 中 | 点错位置 | 设置 Per-Monitor V2，点击前 `ElementFromPoint` 校验，每次重新取坐标 |
| 抢焦点影响正常使用 | 高 | 体验差 | 单群、专用窗口、可暂停，后续考虑虚拟机 |
| 锁屏、最小化、虚拟桌面切换 | 高 | 停止工作 | 健康检查检测并暂停，不盲目点击 |
| UIA 轮询开销大 | 中 | CPU 占用高 | 只扫描消息列表子树，降低频率，后续改事件驱动 |
| 弹窗结构随版本变化 | 中 | 无法点开 | UIA 加模板双通道，保留版本适配层 |
| 账号被限制 | 低到中 | 账号风险 | 仅测试群、低频、不碰协议接口、遵守群规则 |
| 消息列表虚拟化导致漏检 | 中 | 漏抢 | 只处理可视区，确保滚动到底部，必要时滚动补扫 |

## 14. 里程碑与验收

| 阶段 | 状态 | 交付物 | 验收标准 |
| --- | --- | --- | --- |
| M0-1 路线验证 | 完成 | 环境核查记录 | CDP 与 Node Inspector 有否定结论，UIA 可读主窗口 |
| M0-2 红包结构取证 | 进行中 | 红包卡片、开按钮、结果弹窗的 UIA 结构记录 | 能稳定定位未领取、已领取、已领完三种状态的红包卡片，开按钮可点击 |
| M0-3 独立窗口验证 | 未开始 | 独立窗口句柄与 UIA 树记录 | 能按群名定位独立窗口，坐标稳定 |
| M1 感知闭环 | 未开始 | 扫描器与调试画框 | 100 条样本误报为零，漏报低于 5% |
| M2 执行闭环 | 未开始 | 点击与回读流程 | 20 个测试红包成功率高于 90%，单次低于 1.5 秒 |
| M3 稳定性 | 未开始 | 去重、冷却、异常恢复 | 连续 2 小时无重复点击、无卡死 |
| M4 产品化 | 未开始 | 托盘、配置、热键、日志 | 不重启进程可改配置，启停可控 |

## 15. 待确认事项

1. 目标群名称，测试红包的来源与时间。
2. 独立聊天窗口是否生成独立的顶层窗口句柄和独立 UIA 树。
3. 红包卡片、开按钮和结果弹窗在 UIA 中的类名、名称与状态文本。
4. 最终启动方式：快捷方式带参数、托盘程序拉起 QQ，还是计划任务。
5. 是否接受程序运行时抢焦点，是否需要虚拟机方案。
6. 是否使用小号发送测试红包，避免影响真实群成员。

## 16. 附录：M0 复现命令

### 16.1 以辅助功能参数启动 QQ

验证环境中，终端直接启动的 QQ 会在命令结束时被回收。使用计划任务可以让进程脱离当前会话。

```powershell
# 创建交互式计划任务，以辅助功能参数启动 QQ
$action = New-ScheduledTaskAction -Execute 'C:\Program Files\Tencent\QQNT\QQ.exe' -Argument '--force-renderer-accessibility'
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'QQAccessibilityTest' -Action $action -Principal $principal -Force
Start-ScheduledTask -TaskName 'QQAccessibilityTest'
```

验证结束后删除任务：

```powershell
Unregister-ScheduledTask -TaskName 'QQAccessibilityTest' -Confirm:$false
```

产品实现不依赖计划任务，使用 CreateProcess 启动 QQ 并检查 UIA 节点数。

### 16.2 CDP 与 Node Inspector 验证

```powershell
# 带调试参数启动 QQ 后执行，预期无响应
curl.exe -s http://127.0.0.1:9222/json/version
curl.exe -s http://127.0.0.1:9229/json/list
```

实测结果：两个端口均未监听，CDP 与 Node Inspector 不可用。

### 16.3 UIA 树枚举

```powershell
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

# 找到有主窗口的 QQ 进程
$p = Get-Process QQ | Where-Object { $_.MainWindowTitle } | Select-Object -First 1

# 按进程号定位顶层窗口
$root = [System.Windows.Automation.AutomationElement]::RootElement
$cond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty,
    [int]$p.Id
)
$win = $root.FindFirst([System.Windows.Automation.TreeScope]::Children, $cond)

# 枚举全部后代节点
$els = $win.FindAll(
    [System.Windows.Automation.TreeScope]::Descendants,
    [System.Windows.Automation.Condition]::TrueCondition
)

# 输出控件类型、类名、名称和屏幕坐标
foreach ($e in $els) {
    $c = $e.Current
    $r = $c.BoundingRectangle
    "{0}`t{1}`t{2}`t[{3},{4},{5},{6}]" -f `
        $c.ControlType.ProgrammaticName, $c.ClassName, $c.Name,
        [int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height
}
```
