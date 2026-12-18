# ITSupport Agent · 企业 IT 智能服务助手

## 本地模型、真实工单和可靠性验证

[运行方法与评测口径](OPERATIONS.md) · [模型规划](decision.py) · [只读坐席接口](advisory.py) · [公开数据报告](public-results.json) · [并发与投递](operations-results.json)

**什么时候值得让大模型介入？** 在 35 个合成开发任务里，全程使用 Qwen2.5-1.5B 规划完成 29 个。改为只在检索失败时调用，完成 35 个，模型请求从 115 次降到 6 次。增加原样重试的对照同样完成 35 个。因此推荐先重试短暂异常，证据仍然不足再交给模型。设置 `DESK_LOCAL_AGENT=auto` 启用，默认关闭。[五组对照与额外 14 个任务](OPERATIONS.md#什么时候调用模型)

- 坐席可检索 **167,765 个 Ask Ubuntu 历史问题**。用 186 个有正例的标注查询做全库检索，返回的前三个链接中有正确匹配的查询共 100 个。链接只供参考。
- 从 ServiceNow 事件日志评估转派风险。时间留出的 **4,620 张工单**中，接口建议复核 727 张，其中 576 张随后转派，召回率 32.45%。该模型只能辅助分诊。
- 增加角色鉴权、会话归属校验、手册效果反馈与 HTTPS 工单网关适配。8 线程演练中，256 次确认生成 64 张工单，模拟回执丢失后仍仅 64 条接收记录。尚未接入真实企业租户。

## 端到端验收

[八条连接方式对照](tests/test_modes.py) 覆盖明确连接、否定纠正、单纯排除与同时提及两种模式。规划器仅在证据支持单一模式时引用对应手册。设置下方的模型目录后，运行 `python -m pytest tests/test_modes.py -q` 可复测带神经重排的路径。Windows 下若 pytest 捕获输出时 FAISS 初始化失败，可使用 `python -c "import faiss,pytest; raise SystemExit(pytest.main(['tests/test_modes.py','-q']))"`。

[并行分派与重规划](team.py) · [自适应检索](adaptive.py) · [记忆](memory.py) · [评测明细](support-results.json)

在虚拟环境中运行以下 PowerShell 命令。两个模型都按固定版本校验 SHA-256。默认使用轻量检索，两个模型目录均配置后才会启动神经重排。

```powershell
python -m pip install -r requirements.txt -r requirements-semantic.txt
python semantic.py .models/bge
python adaptive.py .models/rerank
$env:DESK_BGE_DIR='.models/bge'
$env:DESK_RERANK_DIR='.models/rerank'
python evaluate_support.py
python -m uvicorn app:app --host 127.0.0.1
```

向 /team 提交「打印机离线 位置=A 编号=P1；办公网断网 位置=B；申请 Visio 用途=绘图」。主管按子句分派检索、诊断和工单分支。分支共享受限子图，隔离上下文，汇总前校验工单字段来源与引用原文。异常子任务单独回退至本地规划一次。证据被篡改时直接拒绝。提交需另行确认，MCP 只读。

按症状改写查询，融合 BM25、BGE 和 RRF，再用 [Cross-Encoder](https://huggingface.co/Xenova/bge-reranker-base) 联合编码查询与候选手册。低分时补查一次，证据仍不足或投影方式不明时追问。在同一组 18 条开发查询中，加入连接方式约束后，首位命中从 17 条变为 18 条。该组参与了调试，不代表线上准确率。另有 12 个合成 API 任务，最终动作匹配 12 项，任务完成 12 项。动作含引用、公告、追问、收集字段及拟单。任务还核对原文、追问结果和重复确认。未使用外部大模型，不能视为模型选工具准确率。回归测试请在未设置模型变量的新终端运行 `python -m pytest -q`。

可选追踪通过 `python -m pip install -r requirements-tracing.txt` 安装。显式配置 DESK_LANGFUSE=1 和 LANGFUSE_BASE_URL、LANGFUSE_PUBLIC_KEY、LANGFUSE_SECRET_KEY 后才启用。仅记录阶段白名单、耗时和引用数，阶段为完成后回放，实际总耗时见 ms。只连接受信服务，不提交密钥。

[![Tests](https://github.com/violet389/itsupport-agent/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/violet389/itsupport-agent/actions/workflows/tests.yml)

**先查手册，再按需转人工。** 让员工在一个页面完成问题描述、信息补充、查阅建议和工单确认。可选模型参与字段提取和只读工具选择，工单写入由用户单独确认。

[自动化测试](.github/workflows/tests.yml) · [工作流](workflow.py) · [检索器](search.py) · [事务与 API](app.py) · [场景测试](tests/test_desk.py) · [评测明细](evaluation.json)

**同样是断网，为什么两个地点得到不同答复？**　[工具规划与故障恢复](#按现场信息选择工具) · [七步演示记录](plan-results.json) · [规划器源码](planner.py)

**哪类工单最容易被分错？**　[657 条公开工单的对照与复核策略](#公开工单分派) · [按类别查看误派](triage-results.json) · [本地分类器](triage.py)

**“文件卡在队列里”应该交给谁？**　[分派逻辑](routing.py) · [38 条开发样例](routing-results.json) · [20 条补充样例与误派分析](challenge-results.json)

**一条消息有三项需求怎么办？**　[多 Agent 编排](team.py) · [分派对照](team-results.json) · [并行与隔离测试](tests/test_team.py)

**确认后的工单去了哪里？**　[投递机制](delivery.py) · [回执丢失演练](delivery-results.json) · [并发与恢复测试](tests/test_delivery.py)

**检索与模型实测**　[30 条查询 × 3 种检索策略](retrieval-results.json) · [接近分数时的追问测试](tests/test_clarify.py) · [GLM 请求记录](live-results.json)

**工作流细节**　[跨会话设备记忆](memory.py) · [提示词与上下文](prompts.py) · [受限工具调用](toolbox.py) · [MCP 服务](desk_mcp.py) · [集成测试](tests/test_agent.py)

![三项请求并行分派后，分别查看手册和核对工单](team-demo.png)

## 本地运行

Python 3.10+，建议使用独立虚拟环境。默认离线，内置虚构的 IT 手册和本地 SQLite 工单库。

```bash
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

打开 [服务台](http://127.0.0.1:8000) 或 [API 文档](http://127.0.0.1:8000/docs)。无需前端构建，无需密钥。

若要演示完整投递流程，在同一个目录打开第二个终端运行 `python worker.py`。也可以直接运行 `docker compose up --build` 一起启动服务和投递进程。只启动 API 也可建单，确认后的工单会排队等待投递。

## 按现场信息选择工具

向多事项入口发送 `办公网断网 位置=东楼；办公网断网 位置=西楼`。东楼有生效中的模拟故障公告，助手直接给出公告编号。西楼的公告已经过期，助手继续查阅 NET-01。两项请求分别保留现场信息，仍需用户选择转人工并确认后才能提交。

安装依赖后执行 `python evaluate_plan.py`。脚本用临时数据库和虚构公告，通过 FastAPI 测试客户端复跑七条记录，关闭外部模型。也可在 PowerShell 启动网页演示。

```powershell
$env:DESK_PLANNER="1"
$env:DESK_INCIDENTS_FILE="incidents.demo.json"
$env:DESK_LLM="0"
python -m uvicorn app:app
```

| 现场情况 | 可观察的决策 |
| --- | --- |
| 公告生效 | 按服务、位置和时间匹配，直接显示编号 |
| 公告过期或读取失败 | 继续检索，读取失败会单独记录 |
| 投影方式不清楚 | 追问有线或无线，用户选择后限制可引用的手册 |
| 首次检索失败 | 有明确线索时，使用预设术语重查一次 |
| 没有新证据 | 不重复推荐看过的手册，提示用户补充信息或转人工 |

`DESK_PLANNER=1` 启用此流程，默认仍走原路径。公告源是可选的本地 JSON 快照，格式见 [模拟公告](incidents.demo.json)。文件最大 64 KiB，起止时间为 Unix 秒，包含开始时刻、排除结束时刻。仅检查用户所在位置的对应服务。更换数据时请使用独立文件，勿提交内部公告。

**执行边界**　每次最多五步。程序先做必要的区域公告核对，再按已有证据构造可选动作。离线模式使用固定策略，模型模式每步只允许返回一个已列出的动作。模型看到本项问题、选项、检索状态和候选标题，不能指定文件路径、发明手册正文或提交工单。越权、重复动作或服务超时会切换为本地策略。通过页面运行记录和 `GET /metrics` 查看失败与恢复。

**DeepSeek 接入**　按 [官方文档](https://api-docs.deepseek.com/zh-cn/) 在本地环境配置 `DEEPSEEK_API_KEY`，另设 `AGENT_PROVIDER=deepseek`、`DESK_PLANNER=1`、`DESK_LLM=1`。多事项专员额外需要 `DESK_TEAM_LLM=1`。适配器固定使用官方地址和 `deepseek-flash`，禁用思考模式，使用 JSON 输出。每个分支每轮至多一次字段提取和三次规划请求。真实调用可能收费，只发送允许外发的内容。这里的接口测试使用模拟响应，七条演示使用离线策略。

[复现脚本](evaluate_plan.py) · [恢复与权限测试](tests/test_planner.py) · [完整轨迹](plan-results.json)

## 公开工单分派

客服收到英文工单 “I need access to a shared folder on the file server.”，应优先转给谁？可选的 `POST /triage` 在本地给出 `Fileservice` 建议，并返回排名前两位的队列与分数差。输入 `???` 时返回 `review`，队列为空。接口只做建议，不调用大模型、不写工单，也不会触发投递。原有中文对话和多事项处理继续使用自己的分类体系。

### 复现与试用

先安装 `requirements.txt`。下列命令在仓库根目录运行。首次下载仅请求四份指定的 CSV 并校验 SHA-256。已有文件可省略 `--download`。

```bash
python evaluate_triage.py --download
# macOS / Linux
DESK_TICKETS_DIR=.models/tickets python -m uvicorn app:app
```

PowerShell 可在运行 `python -m uvicorn app:app` 前执行 `$env:DESK_TICKETS_DIR=".models/tickets"`。打开 http://127.0.0.1:8000/docs 试用 `POST /triage`，请求体示例为 `{"text":"Outlook cannot connect to my Office 365 mailbox."}`。每个服务进程启动时只读取训练集并重新训练，未设置目录时接口返回 503，其余功能可用。

### 对照结果

| 测试范围 | 仅词特征准确率 | 词与字符特征准确率 | 两种方法的宏平均 F1 | 给出建议 | 建议正确率 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原测试集 657 条 | 80.97% | 82.95% | 0.7749 → 0.7999 | 578 / 657 | 513 / 578 · 88.75% |
| 未见且去重的 520 条 | 76.73% | 79.23% | 0.7249 → 0.7529 | 441 / 520 | 380 / 441 · 86.17% |

- **分派方法**　两组都使用按类别加权的一对其余逻辑回归。基线用词级 TF-IDF，改进版拼接词内 3 至 5 字符片段的 TF-IDF。前两列准确率要求每条都预测，末列只计算给出建议的样本。原测试集有 79 条转人工，另有 65 条建议错误。
- **复核规则**　按规范化文本将 1,572 条训练工单分成五折，重复文本留在同一折。每折独立拟合词表与分类器。对折外预测以 0.05 为步长，选择至少保留 50 条且准确率达到 85% 的最小分差，本次为 0.10。无可用特征或分差太小就转人工。分差不能解释为正确概率。
- **数据重复**　按 ID 对齐文本与标签。统一大小写、折叠空白后，训练集与测试集有 33 种文本重合。第二行剔除这些文本，每种剩余文本保留第一次出现的记录。EOL 类在第二行没有样本，宏平均 F1 只对实际出现的类别计算。两行的类别分布不同，仍可能含相似模板。
- **主要失误**　原测试集 49 条 Active Directory 工单中有 18 条被判成 Support general。建议保留人工确认。该数据集的七类队列与中文服务台的五个领域不同，表中成绩仅适用于这个独立分派任务。

数据来自 Leonardo Santiago Benitez Pereira 的 [Classification of IT Support Tickets，v2](https://zenodo.org/records/7648117)，采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。在原始划分上增加文本规范化、去重子集和本项目的聚合指标。仓库不含工单文本与训练权重。

[读取与校验](ticket_data.py) · [复现实验](evaluate_triage.py) · [混淆矩阵](triage-results.json) · [接口和拒答测试](tests/test_triage.py)

## 一次处理多项需求

在网页点击「试用多项报修」，或勾选「多项协作」，用分号分隔 1 至 4 项需求。例子如下。

> 投影仪黑屏 会议室=A301 型号=PX8；打印机离线；申请安装 Visio 用途=绘图

投影专员查阅 AV-01，打印专员追问位置和编号，软件专员起草申请。点击上方事项卡片继续处理。每项都有独立的会话、版本和确认凭据，确认软件申请不会提交打印工单。卡片状态保留在当前网页，新对话或刷新会清除切换入口。

```mermaid
flowchart LR
  A[POST /team] --> B[Supervisor 拆分与分派]
  B --> C[投影专员]
  B --> D[打印专员]
  B --> E[软件专员]
  C --> F[核验字段和引用]
  D --> F
  E --> F
  F --> G[按原顺序返回独立会话]
  G --> H[继续对话或逐项人工确认]
```

- [分派器](team.py)通过 LangGraph Send 并行调用同一个服务子图的独立实例。每个实例仅接收序号、当前分句和服务类别。五个领域共享流程实现，各自使用对应的字段表、主题和手册过滤条件。网络与会议音频也可单独分派。
- 首轮不读取设备偏好。核验器检查字段来源、手册主题、原文与草稿类型。同一分句包含多个领域或无法识别时提示拆分。单项失败不阻断其他事项。初始分派不写工单。
- `POST /team` 接收 `{"text":"打印机离线；申请安装 Visio"}`。响应的 `items[].state` 可直接用于现有 `/chat`、`/draft` 和 `/confirm`。无法处理的分句返回 error，不发放会话。
- 默认使用本地规则、检索与状态图。要让专员调用模型，需要同时设置 `DESK_LLM=1`、`DESK_TEAM_LLM=1` 并配置服务凭据。一次批次最多 4 个并行分支，未启用规划时，每项首轮最多 1 次字段提取和 1 次手册选择。只发送允许外发的样例。协作模式的模型边界使用模拟响应测试。

### 比较分派效果

执行 `python evaluate_team.py`，使用默认哈希检索。逐条对照 [14 条手写样例](team-results.json) 的首轮服务类别列表，类别、顺序、重复项与需要澄清的位置都要匹配。

| 处理方式 | 整条完全匹配 |
| --- | ---: |
| 原始单会话直接读整条消息 | 2/14 |
| 使用相同分句规则，逐项运行原流程 | 11/14 |
| 加入设备与现象匹配，分派至限定领域的专员并核验 | 14/14 |

第一行一次只能返回一个主题。第二行控制了拆句的影响。第三行还引入了领域词表和歧义处理，因此差异不能单独归因于并行执行。之前遗漏的“会议室外接屏幕不亮；文件卡在队列里”现在分给投影和打印专员。这里统计首轮路由，不衡量实际故障解决率。

### 单项纠错与语义分派

勾选「多项协作」后，尝试发送“投影仪黑屏且打印机离线；申请安装 Visio 用途=绘图”。第一项出现两个领域，系统会先询问。把这项改成“会议室外接屏幕不亮；文件卡在队列里”，点击「重新分派」。原有软件草稿保持不变。两个新事项分别补充设备信息后，引用 AV-01 和 PR-01。[浏览器演练](browser_demo.py)覆盖了这个流程和原草稿的后续确认。

只重新提交待澄清或处理失败的事项。前端用 `capacity` 传递剩余名额，服务端在调用专员与创建会话前校验上限。展开「查看运行记录」可见分派依据，语义分派还显示相似度和领先幅度。

1. 同时检查领域词和“设备或任务 + 现象”组合。多个领域冲突时先澄清。查询扩展词只用于检索，原问题和字段保持不变。
2. 启用 BGE 后，无明确规则命中时比较各领域全部手册中的最高余弦相似度。第一名须达到 0.56，且领先其他领域至少 0.05。软件类还要求有软件相关文字证据。
3. 遇到审批、差旅等业务用语，且缺少明确服务关键词时，暂停自动分派。例如审批队列不等于打印队列。

| 路由方式 | 开发集正确分派 | 补充集正确分派 | 补充集不应直接分派却误派 |
| --- | ---: | ---: | ---: |
| 原有关键词 | 1/18 | 5/15 | 1/5 |
| 关键词与现象组合 | 14/18 | 8/15 | 0/5 |
| 加入 BGE，尚未补充冲突规则 | — | 11/15 | 2/5 |
| 加入 BGE 和冲突规则 | 18/18 | 11/15 | 0/5 |

开发集复用 18 条口语检索问题，另含 20 条无关或混合请求，三种开发集配置均未误派这些请求。补充集由另外 20 条自建样例组成。首次运行把“差旅申请一直卡在审批队列里”派给打印专员，并把网络与软件的混合请求只派给软件专员。针对这些错误更新后，仍有 4 条有效请求需要补充信息，包括“右下角的小地球图标一直没消失”。两组数据都参与过开发，不能据此估计线上准确率。

```bash
python evaluate_routing.py
# 安装下文的语义依赖并下载模型后，可复现完整对照
python evaluate_routing.py --bge .models/bge --out routing-results.json
python evaluate_routing.py --bge .models/bge --challenge --out challenge-results.json
```

### 试一张工单

[查看修改草稿与取得模拟回执的界面](demo.png)

| 你的操作 | 服务台响应 | 此时已建单 |
| --- | --- | ---: |
| 点击「投影仪无法连接」 | 追问会议室与设备型号 | 0 |
| 点击「填入示例信息」 | 返回 AV-01 手册的操作建议 | 0 |
| 点击「仍未解决，转人工」 | 展示包含设备和问题描述的草稿 | 0 |
| 点击「修改字段」，更改会议室，更新草稿 | 原确认凭据失效，等待重新核对 | 0 |
| 点击「确认提交」 | 生成工单号，并在同一事务写入投递任务 | 1 |
| 投递进程运行时点击「刷新回执」 | 查看模拟服务台返回的 DEMO 编号 | 1 |
| 网络超时，重发同一确认请求 | 返回原工单号并标记重放 | 1 |

也可以试试「申请安装 Visio」，补充「用途=绘制流程图」，再取消。已取消的草稿不能继续提交。

### 如果下游已经收件，回执却丢失了

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as API 与本地数据库
    participant W as 投递进程
    participant D as 模拟服务台
    U->>A: 核对最新草稿并确认
    A->>A: 同一事务保存工单、发件箱任务和会话状态
    A-->>U: 本地工单号
    W->>A: 领取任务，获得 30 秒租约
    W->>D: 以事件 ID 投递
    D--xW: 已保存，回执丢失
    W->>A: 租约到期后重新领取
    W->>D: 用同一事件 ID 再次投递
    D-->>W: 返回已有编号
    W->>A: 按租约更新回执
    U->>A: 刷新回执
    A-->>U: 已接收和下游编号
```

执行 `python evaluate_delivery.py` 在两份临时 SQLite 数据库中复现。脚本使用虚拟时间推进租约，不必等待 30 秒。[实测结果](delivery-results.json)显示，草稿更新后旧请求得到 HTTP 409，5 次并发确认返回 1 个本地工单号，4 次为重放。模拟下游收件后进程中断，首次投递和一次重试共写入 1 条下游记录。迟到的旧回执无法覆盖新结果。

| 环节 | 实现 |
| --- | --- |
| 修订 | `PATCH /draft` 同时校验会话、版本和确认凭据。只能修改已有字段，保存后换发凭据。原始问题描述保留，以新字段为准。 |
| 建单 | `POST /confirm` 在同一 SQLite 事务写工单和发件箱。任一写入失败则整笔回滚。 |
| 领取 | [投递进程](worker.py)在短事务中领取任务，释放数据库写锁后投递。进程失联后其他进程可重新领取。 |
| 失败恢复 | 普通失败按 2、4、8、16 秒退避。第 5 次仍失败进入 dead 状态。操作员排除故障后可运行 `python worker.py --requeue 1` 重新排队编号 1，保留原事件 ID。 |
| 查询 | `POST /ticket` 与确认使用相同的会话和请求凭据。返回状态、尝试次数和回执。历史工单标记为 local_only，不自动补发。 |

本地演示用独立的 `desk.receiver.db` 模拟接收方。它按事件 ID 去重，不接入真实企业系统。发件箱允许重复投递，接入其他接收方时需要对方支持相同的幂等约定。演示数据库均可能保留问题描述，请只使用虚构数据。

### 演示跨会话记忆

保留最近三轮，移出窗口的轮次汇总为阶段计数、字段名和已读手册。开启 BGE 后先按访问凭据摘要和有效期过滤，再做语义召回。只展示同一服务的建议，点击确认才使用字段。设备凭据尚未绑定企业账号。

1. 点击「打印机离线」，填入示例位置和编号。看到操作建议后点击「记住设备与故障标签」。
2. 新建对话，再次选择打印机。页面会显示之前保存的设备，点击「使用已存设备」才会填入。新输入的字段优先。会话只保存建议摘要，确认时校验身份、设备字段和故障标签，写入前在事务内复核授权。建议变更、删除或过期时返回 409，重新预览后再确认。
3. 点击「清除记忆」，新开会话验证不会继续推荐。设备偏好与工单、会话记录分开存储。清除偏好不会删除后两者。

| 范围 | 保存的数据 | 使用方式 |
| --- | --- | --- |
| 当前会话 | 问题、已核对的字段、阶段、已读手册和最近 3 条用户消息片段 | 按会话版本更新，提取提示词最多接收前两条各 120 字符及当前输入 |
| 跨会话偏好 | 每类设备的最近字段和最多 24 条历史设备及故障标签，不保存软件用途 | 主动保存后保留 30 天，读取时清理。浏览器持有访问凭据，SQLite 存储凭据摘要 |
| 工单 | 故障、已查手册编号与确认时的字段 | 同一请求重复确认返回同一个工单号 |

浏览器端使用本地存储，任何持有该凭据的客户端都可读取或清除对应偏好。不要在共享终端开启。设备偏好的过期机制不作用于原始会话和工单。

## 为什么把对话和提交分开

```mermaid
flowchart LR
    A[POST /chat] --> B[Route]
    B --> C{Fields complete?}
    C -->|No| D[Ask for details]
    D --> A
    C -->|Yes| E[BM25 + FAISS]
    E --> F[Guide with source]
    F -->|New symptoms| E
    F -->|Unresolved| G[Draft]
    C -->|Software request| G
    G -->|Cancel| H[Closed]
    G -->|Human approval| I[POST /confirm]
    I --> J[SQLite transaction]
```

- **路由与追问**　LangGraph 根据意图选择必填字段。支持投影、打印、网络、音频和软件申请。单会话对应一项请求。多项协作会为各项创建独立会话。
- **检索与引用**　对中文字符、双字组合和英文单词分词。BM25 与 FAISS 余弦相似度分别排序，用倒数排名融合，再按主题筛选。返回手册原文与文档编号。补查时将最初的问题与最新症状一起检索，排除本会话已读手册。若证据耗尽，建议转人工。默认向量是哈希词项特征，不具备深层语义理解能力。可通过 `Search(encoder=...)` 注入批量编码器。
- **明确授权**　只有 `POST /confirm` 能写入工单。服务端从数据库读取草稿，拒绝失效或跨会话请求。对话更新带版本号，过期请求返回 HTTP 409。
- **重试保护**　确认接口先在 SQLite 写事务内查询已有工单，再检查草稿状态并写入。会话与请求号各有唯一约束。确认请求重试返回原编号。

## 接口示例

```python
import httpx

url = "http://127.0.0.1:8000"
s = httpx.post(url + "/chat", json={"text": "申请安装 Visio 用途=绘图"}).json()
print(s["draft"])  # 给操作人查看，等待确认
if input("提交？[y/N] ") == "y":
    body = {"session": s["session"], "request": s["draft"]["request"]}
    print(httpx.post(url + "/confirm", json=body).json())
```

多轮对话请在下一次 `/chat` 携带前一次的 session、version 和新的 text。

## 测试与结果

```bash
python -m pytest -q
python evaluate.py
```

可选的[浏览器检查](browser_demo.py)使用临时数据库和本地 API。安装 Playwright 后执行 `python browser_demo.py --channel msedge`，或安装 Chromium 后省略 channel。脚本会实际点击修改、确认、刷新与取消，覆盖桌面和 390 像素宽度的交互。

- 63 项测试覆盖检索、跨会话隔离、用户取消、并发确认、旧版本、模型超时与虚构字段过滤。5 个并发确认请求仅插入一条记录，其余 4 次返回同一编号。
- [12 条手写查询](evaluate.py) 在 6 篇内置手册中首位命中 12 条。查询与手册共享关键词，规模小，结果只用于回归检查。可在 [evaluation.json](evaluation.json) 逐条复核。

## 口语描述能否找到手册

6 篇内置手册，按标题与关键词建索引。原有 12 条查询大多直接包含关键词，因此另写了 [18 条口语描述](paraphrases.json)，每篇手册 3 条。保持文档和查询不变，只切换检索策略。

| 检索方式 | 原始首位命中 | 口语首位命中 | 口语 MRR@3 |
| --- | ---: | ---: | ---: |
| BM25 + 哈希向量 + RRF | 12/12 | 11/18 | 0.7593 |
| BM25 + BGE + RRF | 12/12 | 12/18 | 0.8241 |
| BM25 + BGE + 分数重排 | 12/12 | 16/18 | 0.9444 |

[逐条排名](retrieval-results.json)包含未命中样例。MRR@3 对前三名内的正确手册取排名倒数，未进入前三记零。重排使用 80% 余弦分数和 20% 归一化 RRF 分数。阈值和权重在这组开发样例上选择，结果仅描述小型知识库的排序表现，未测生产工单解决率。

**从错例到追问**　“接上视频线后墙上什么也没有”和“不接线想把手机画面传到电视上，列表是空的”都把正确手册排在第二。BGE 模式下，首次查到两份投影手册且分差小于 0.015 时，助手会先问连接方式。两条样例分别选择有线、无线后会引用 AV-01、AV-02。上表保留追问前的结果。

### 本地复现

```bash
python -m pip install -r requirements-semantic.txt
python semantic.py .models/bge
python benchmark.py .models/bge
```

下载脚本固定[中文 BGE 的 ONNX 版本](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)，下载和加载时校验 SHA-256。使用 CPU 推理，最多 128 个 token，取首位置向量并做 L2 归一化。测试环境为 ONNX Runtime 1.23.2 和 tokenizers 0.23.3。

运行服务前设置 `DESK_BGE_DIR=.models/bge` 即可切换，PowerShell 使用 `$env:DESK_BGE_DIR=".models/bge"`。查看 `GET /health` 的 encoder 字段确认。未配置时保留轻量离线版本，显式配置但文件损坏时拒绝启动。

## 工具与服务集成

`python desk_mcp.py` 启动标准输入输出 MCP 服务，适用于支持 stdio 的客户端。将 command 指向虚拟环境的 Python，将 args 设置为 desk_mcp.py 的绝对路径。无 HTTP 端口，不加载工单数据库。测试会启动真实子进程，执行协议握手、枚举和调用。

| 工具 | 输入 | 边界 |
| --- | --- | --- |
| `search_guides` | query | 最多返回 3 篇公开演示手册 |
| `read_guide` | doc_id | 只按内置编号读手册，不能访问会话或提交工单 |

网页服务直接调用共享检索器，不需要额外运行 MCP。未启用规划的模型模式中，`cite_guide` 使用 Chat Completions 的函数调用协议。程序只接受 1 次调用且编号必须来自当前候选集，允许模型选择 NONE。非法工具名、未知编号或超时回退至本地排序，正文始终来自手册。模型没有提交权限。

### 容器启动

```bash
docker build -t itsupport .
docker run --rm -p 127.0.0.1:8000:8000 -v itsupport-data:/data itsupport
```

也可以用 `docker compose up --build` 启动默认离线版，仅绑定本机端口，数据库保存在命名卷。通过 `GET /metrics` 查看本进程成功处理的会话轮数、模型与工具回退次数、澄清、建单和重放次数，以及最近 256 次成功对话处理的 P95 毫秒数。统计不存文本和会话 ID，进程重启后清零。

通过 `GET /health` 检查 SQLite 读取和提示词版本。接口 diagnostics 包含处理耗时、上下文长度和模型开关。保存设备时向 `POST /memory` 发送当前 session 和 version，后续请求使用返回的 key 设置 `X-Device-Key`。通过 `DELETE /memory` 清除这个凭据对应的偏好。

## 可选模型与部署边界

设置环境变量 `DESK_LLM=1`、`AGENT_BASE_URL`（含 API 前缀）、`AGENT_MODEL`、`AGENT_API_KEY`，重启后可用兼容 Chat Completions 的 JSON 输出接口提取意图和字段。只接受原消息中出现的字段值。模型接口不可用时回退到本地规则。开启后会向配置的服务发送当前消息、有限历史片段、主题和候选手册。未启用规划时，工具选择要求服务支持 tools 与 tool_choice，测试采用模拟服务响应，请仅使用允许外发的演示数据。

配置上述模型环境后，`python live_eval.py extract` 和 `python live_eval.py cite` 分别发送一次固定示例，请求上限各为 500 和 100 个生成 token，不会创建工单。[本次实测](live-results.json)中，GLM-4.7-Flash 正确提取会议室和型号，手册引用请求返回 HTTP 429。GLM-4.5-Flash 通过 cite_guide 选中 AV-01。自动化回归仍使用模拟响应，无需访问外部模型。

`DESK_DB` 可更换数据库路径。默认使用当前目录的 desk.db。此项目用于本地演示，未接入公司账号、真实 ITSM 或外部通知。会话 ID 是随机凭据，不能替代生产环境的身份验证。请勿输入真实隐私信息或直接暴露到公网。

## 工程参考

参考 [LangMem](https://github.com/langchain-ai/langmem) 对工作记忆和持久信息的区分、[Deep Agents](https://github.com/langchain-ai/deepagents) 的上下文管理思路。MCP 接口使用 [官方 Python SDK](https://github.com/modelcontextprotocol/python-sdk)。演示选择显式保存有限设备字段，便于检查数据生命周期。

## 持续集成

每次推送或发起拉取请求时，[GitHub Actions](https://github.com/violet389/itsupport-agent/actions/workflows/tests.yml) 在 Ubuntu 上分别使用 Python 3.10 和 3.12 运行测试。测试覆盖知识库检索、服务台对话、取消和并发确认。测试无需模型密钥，工作流只有仓库内容读取权限。
