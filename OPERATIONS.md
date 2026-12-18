# 服务台运行与验收

[自主决策](decision.py) · [坐席工具](advisory.py) · [公开数据](public_cases.py) · [访问控制](access.py) · [并发演练](evaluate_operations.py)

## 1. 本地重放

在 Python 3.10 或 3.12 虚拟环境内运行。SQLite 需启用 FTS5。默认不加载新模型、不发送工单。以下命令覆盖本地同名评测报告，请使用干净的工作副本。

```bash
python -m pip install -r requirements.txt
python -m pytest -q
python public_cases.py .models --download --build
python evaluate_triage.py --data .models/tickets --download --output .models/queue.json
python evaluate_operations.py --public .models
```

Windows 下遇到 FAISS 控制台初始化问题，可用 `python -c "import faiss,pytest; raise SystemExit(pytest.main(['-q']))"`。可选界面检查需要 Playwright 和 Edge，运行 `python browser_demo.py --channel msedge`。

### 本地模型

本次使用 [Qwen2.5-1.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9) 和 [llama.cpp b13435](https://github.com/ggml-org/llama.cpp/releases/tag/b13435)。将模型文件保存到 .models，核对 SHA-256 为 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`。先在单独终端启动服务，保持仅本机监听。

```bash
llama-server --host 127.0.0.1 --port 8089 -m .models/qwen2.5-1.5b-instruct-q4_k_m.gguf -c 4096 -np 1 -t 4 --no-webui
```

```bash
python evaluate_decisions.py
python evaluate_decisions.py --recovery
python evaluate_decisions.py --retry
python evaluate_decisions.py --auto
python evaluate_operations.py --public .models --local
```

在 PowerShell 中启用两个 API 入口。

```powershell
$env:DESK_LLM='0'
$env:DESK_LOCAL_AGENT='auto'
$env:DESK_PUBLIC_DIR='.models'
$env:DESK_TICKETS_DIR='.models/tickets'
python -m uvicorn app:app --host 127.0.0.1
```

`/chat` 和 `/team` 走中文工单流程。输入「打印机脱机 位置=三楼 编号=P7」后，模型在有限动作集合内选择查公告、检索、重写查询、引用手册、追问或建议转人工。可用 `DESK_INCIDENTS_FILE=incidents.demo.json` 接入示例公告。每步更新观察结果，最多 5 步，最多两路本地并发，等待预算耗尽或模型输出非法时退回本地规划。只有已核验的手册原文会作为操作建议返回。字段校验、用户确认、工单提交、任务拆分仍由程序负责。启用本地模型不会自动关闭旧的远端字段抽取，请显式设置 DESK_LLM=0。

`POST /assist` 是单独的只读坐席接口。下面的示例只查询公开问题和可选队列。传入与 UCI 数据相同编码的 context 才会评估转派风险，模型提前停止时仍执行风险检查。未知枚举或缺失值返回 unknown。两个数据集没有共同的工单主键，组合请求只用于接口演练。

```json
{"text":"Ubuntu wifi adapter not working after upgrade"}
```

### 什么时候调用模型

默认不启用模型。设置 DESK_LOCAL_AGENT=auto 时，程序对短暂检索异常最多原样重试一次，仍无法取得证据时让本机模型决定改写、追问或建议人工介入。投影方式不清时直接追问。设为 recovery 则省略新增的原样重试。设为 1 则整个手册规划过程由本机模型选择动作。三种模式下 /assist 均可让模型编排坐席工具。没有模型服务时会回退，并记录在 trace 中。

以下是同一批合成任务的对照。35 个开发案例中包含 5 次主动注入的首次检索故障，另 14 个补充案例没有注入故障。任务验收检查目标手册及步骤、公告或追问后的无线投屏手册，不衡量用户现场是否恢复。为隔离规划器，固定为轻量检索，禁用远端 API 和神经重排。耗时来自本机的一次顺序执行，包括接口开销，硬件和并行任务会影响结果。

| 策略与逐题记录 | 开发任务 | 故障恢复 | 补充任务 | 开发组模型调用 | 开发组总 Token | 开发组 P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [基础流程](auto-results.json) | 32/35 | 2/5 | 14/14 | 0 | 0 | 34 ms |
| [每一步都由模型规划](decision-results.json) | 29/35 | 5/5 | 9/14 | 115 | 25,254 | 7,483 ms |
| [按需模型恢复](recovery-results.json) | 35/35 | 5/5 | 14/14 | 6 | 1,422 | 3,972 ms |
| [只重试一次](retry-results.json) | 35/35 | 5/5 | 14/14 | 0 | 0 | 34 ms |
| [自动策略](auto-results.json) | 35/35 | 5/5 | 14/14 | 0 | 0 | 32 ms |

按需模型只接管了 3 个任务。简单重试也能覆盖这些瞬时故障，本组没有证明模型优于重试。全程规划对部分音频和投影描述重复追问。[第一轮](decision-v1-results.json) 的任务结果用于修改重试约束和否定纠正，基础流程也同步调整。补充组随后用于比较策略，因此两组均不作为独立盲测。公开检索集和时间切分的工单评测另列。

[坐席接口实测](operations-results.json) 使用两条合成问题和同一条公开字段样本。英文 WiFi 问题查到了相似问题，中文外接显示器问题在模型改写后仍无相似结果。公开索引以英文为主，空结果不能当作故障不存在。

## 2. 真实数据与评测边界

[公开数据报告](public-results.json) 按原始文件 SHA-256 校验输入。报告不包含问题正文、工单文本或访问凭据。

- [Ask Ubuntu Question Dataset](https://github.com/taolei87/askubuntu) 来自历史社区问答，参考 Lei 等人的 [NAACL 2016 论文](https://arxiv.org/abs/1512.05726)。本地全文索引有 167,765 个问题。使用作者 test.txt 的 200 个查询，按照作者口径排除候选中没有正例的 14 个。对原候选按标题词重叠与 BM25 排位重排，Hit@3 从 146/186 到 155/186。另以标题从全库搜索，排除查询自身，初排 94/186，重排 101/186，API 过滤无词重叠结果后 100/186。全库之外的未标注匹配无法计分。仅返回来源链接，不把公开帖子当作已审核的解决方案。中文手册仍有 6 篇。
- [UCI Incident management process enriched event log](https://archive.ics.uci.edu/dataset/498/incident+management+process+enriched+event+log) 来自 IT 企业的 ServiceNow 审计记录。按 24,918 个事件编号聚合，排除首次记录已转派、已结束或无关闭时间的事件。首次日志时刻的 80% 分位作为分界，分界之前结束的 16,041 单训练，分界之后新出现的 4,620 单测试，跨界未结单不进入训练。特征仅用首次记录的类别、子类、联系渠道、影响、紧急性和分派组。标签来自后续转派计数。时间为数据集原始时间，未校正时区。
- 训练分数的第 80 百分位确定阈值。测试集中 1,775 单发生转派，AUROC 0.7092，平均精度 0.6423。原始模型标记 828 单，625 单实际转派。上线接口另拒绝 225 单未知输入，最终标记 727 单，576 单实际转派，精确率 79.23%，召回率 32.45%。只建议复核，不能据此自动改派或认定转派有误。新企业需重新映射编码和训练。
- [Zenodo 七队列数据](https://zenodo.org/records/7648117) 沿用独立训练的工单分类器。若未设置 DESK_TICKETS_DIR 则没有队列工具。

## 3. 身份、反馈与投递

默认模式供单机演示。配置 DESK_ACCESS_FILE 时，文件是 JSON 对象，键为高熵随机令牌的 SHA-256 小写十六进制摘要，值示例为 `{"subject":"org/alice","role":"user"}`。令牌至少 32 个字符，使用安全随机生成器，通过独立的密钥管理渠道分发，配置文件存放在仓库之外。重启服务加载变更。通过网页输入或在请求中设置 Authorization Bearer。开启鉴权后旧匿名会话不再可访问。

| 角色 | 权限 |
| --- | --- |
| user | 本人会话、工单、设备记忆、手册评价 |
| operator | 同 user，另可使用 /assist 与 /triage |
| auditor | 只读聚合 /metrics |

系统按组织和账号标识绑定会话。设备信息还需 X-Device-Key。点击「记住设备与故障标签」后，点击「记为有效」或「记为无效」。下次明确选择相同已存设备时会读取最近一次结果，避免重复推荐失败手册。结果按设备与手册覆盖，最多有效 30 天。清除记忆同时清除结果，保留工单。共享浏览器请勿开启设备记忆。设备效果未细分到具体故障根因。

默认 worker 只投递本地模拟库。只有显式指定 `python worker.py --gateway` 才启用对外写入。需要给 worker 独立提供 DESK_ITSM_URL 和 DESK_ITSM_TOKEN。网关必须支持 HTTPS POST、Bearer 认证和 Idempotency-Key，且对相同事件号持久去重。成功返回 200 或 201，JSON 中的 event 应与请求幂等键相同，receipt 为 1 至 80 个字母、数字、下划线或连字符。系统仅发送已确认工单的类型、描述、字段、手册编号和反馈。切换网关前先隔离演示库，检查存量待投递事件。禁止将真实工单发送到未经审批的端点。

[并发报告](operations-results.json) 通过 FastAPI TestClient、临时 SQLite 和模拟 HTTP 接收端执行。8 个线程并发确认，64 个独立账号各重复 4 次，验证每人仅一张工单。另有 64 次越权确认，均被拒绝。模拟首次接收成功但回执丢失，128 次请求只新增 64 条接收记录。这里只测本地事务与接口契约，未接真实 ITSM。

## 4. 部署边界

本版本适合隔离环境试点。接入真实员工前仍需企业 SSO、TLS 终止、凭据轮换、访问审计、数据保留和删除策略、外部工单脱敏与真实测试租户联调。SQLite 和进程内并发限制只在单机验证过。未验证多实例高可用、灾备、跨节点限流或生产负载。公开数据模型启动时会重新拟合，建议单独准备模型服务后再做扩容。
