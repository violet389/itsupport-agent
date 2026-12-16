# DeskFlow · 企业 IT 服务台智能体

[![Tests](https://github.com/violet389/deskflow-agent/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/violet389/deskflow-agent/actions/workflows/tests.yml)

**先查手册，再按需转人工。** 让员工在一个页面完成问题描述、信息补充、查阅建议和工单确认。模型只参与信息提取，写入由服务端单独控制。

[自动化测试](.github/workflows/tests.yml) · [工作流](workflow.py) · [检索器](search.py) · [事务与 API](app.py) · [场景测试](tests/test_desk.py) · [评测明细](evaluation.json)

## 本地运行

Python 3.10+，建议使用独立虚拟环境。默认离线，内置虚构的 IT 手册和本地 SQLite 工单库。

```bash
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

打开 [服务台](http://127.0.0.1:8000) 或 [API 文档](http://127.0.0.1:8000/docs)。无需前端构建，无需密钥。

### 试一张工单

| 你的操作 | 服务台响应 | 此时已建单 |
| --- | --- | ---: |
| 点击「投影仪无法连接」 | 追问会议室与设备型号 | 0 |
| 点击「填入示例信息」 | 返回 AV-01 手册的操作建议 | 0 |
| 点击「仍未解决，转人工」 | 展示包含设备和问题描述的草稿 | 0 |
| 点击「确认提交」 | 生成工单号 | 1 |
| 网络超时，重发同一确认请求 | 返回原工单号并标记重放 | 1 |

也可以试试「申请安装 Visio」，补充「用途=绘制流程图」，再取消。已取消的草稿不能继续提交。

## 为什么把对话和提交分开

```mermaid
flowchart LR
    A[POST /chat] --> B[Route]
    B --> C{Fields complete?}
    C -->|No| D[Ask for details]
    D --> A
    C -->|Yes| E[BM25 + FAISS]
    E --> F[Guide with source]
    F -->|Unresolved| G[Draft]
    C -->|Software request| G
    G -->|Cancel| H[Closed]
    G -->|Human approval| I[POST /confirm]
    I --> J[SQLite transaction]
```

- **路由与追问**　LangGraph 根据意图选择必填字段。支持投影、打印、网络、音频和软件申请。一个会话对应一项请求，切换问题时请新建对话。
- **检索与引用**　对中文字符、双字组合和英文单词分词。BM25 与 FAISS 余弦相似度分别排序，用倒数排名融合，再按主题筛选。返回手册原文与文档编号。默认向量是哈希词项特征，不具备深层语义理解能力。可通过 `Search(encoder=...)` 注入批量编码器。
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

- 15 项测试覆盖检索、跨会话隔离、用户取消、并发确认、旧版本、模型超时与虚构字段过滤。5 个并发确认请求仅插入一条记录，其余 4 次返回同一编号。
- [12 条手写查询](evaluate.py) 在 6 篇内置手册中首位命中 12 条。查询与手册共享关键词，规模小，结果只用于回归检查。可在 [evaluation.json](evaluation.json) 逐条复核。

## 可选模型与部署边界

设置环境变量 `DESK_LLM=1`、`AGENT_BASE_URL`（含 API 前缀）、`AGENT_MODEL`、`AGENT_API_KEY`，重启后可用兼容 Chat Completions 的 JSON 输出接口提取意图和字段。只接受原消息中出现的字段值。模型接口不可用时回退到本地规则。开启后会向配置的服务发送消息和主题，请仅使用允许外发的演示数据。

`DESK_DB` 可更换数据库路径。默认使用当前目录的 desk.db。此项目用于本地演示，未接入公司账号、真实 ITSM 或外部通知。会话 ID 是随机凭据，不能替代生产环境的身份验证。请勿输入真实隐私信息或直接暴露到公网。

## 持续集成

每次推送或发起拉取请求时，[GitHub Actions](https://github.com/violet389/deskflow-agent/actions/workflows/tests.yml) 在 Ubuntu 上分别使用 Python 3.10 和 3.12 运行测试。测试覆盖知识库检索、服务台对话、取消和并发确认。测试无需模型密钥，工作流只有仓库内容读取权限。
