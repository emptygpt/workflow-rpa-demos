# 订单问答工作台

![订单查询、追问、重复拦截与金额校验的实跑画面](assets/demo.gif)

客服问「这单能退货吗？」时，系统沿用当前会话上一次核对通过的订单号，重新查表并引用本地售后政策。遇到重复行或金额不符时，返回待核对原因，隐藏有争议的明细。样本和政策均为演示数据。

[高清截图](assets/demo-output.png) · [七次请求与响应](out/result.json) · [对话记录](out/demo-transcript.txt) · [审计日志](out/run.log)

## 本地复现

在本目录使用 Python 3.10+ 和 Bash。核心服务仅用标准库。测试依赖 pytest 和 PyYAML。安装了 Chrome 或 Chromium 时脚本自动更新 PNG，中文截图需中文字体。GIF 是浏览器交互截图回放。

```bash
python3 -m pip install -r requirements.txt
./demo_run.sh
pytest -q
```

持续演示用 `python3 app.py`，在浏览器打开 `http://127.0.0.1:18761/`。点击「查询订单」再点「追问退货」，右侧可查看记忆来源、工具命中数量、知识库条款与订单 JSON。点击「新会话」后直接追问可复现缺参拦截。

```mermaid
flowchart LR
    A[问题与会话编号] --> B[提取或沿用订单号]
    B --> C[CSV 查询工具]
    C --> D{唯一记录且金额相符}
    D -->|通过| E[检索 Markdown 条款]
    D -->|异常| F[返回核对提示]
    B -->|缺参| F
    E --> G[结构化答复与审计]
    F --> G
```

## 接口与判断依据

`GET /health` 用于探活。以下两次 `POST /query` 复用同一会话。

```bash
curl -s http://127.0.0.1:18761/query -H 'Content-Type: application/json' -d '{"session_id":"desk","question":"查订单 SO-1042"}'
curl -s http://127.0.0.1:18761/query -H 'Content-Type: application/json' -d '{"session_id":"desk","question":"这单怎么退货？"}'
```

- `session_id` 支持 1 至 80 位字母、数字、下划线和连字符。单进程保留最近 1024 个成功会话，重启后清空。新单号查询失败会清掉旧订单上下文。
- 合法 JSON 的业务结果使用 `valid`、`status` 判断。`trace` 显示执行步骤，`trace_id` 可关联逐行 JSON 审计。脚本用临时端口重放样例，覆盖结果和对话文件，日志追加写入，截图请求也会记入日志。
- `data/kb_policies.md` 中每个二级标题是一组关键词。默认用本地规则匹配，金额用 Decimal 核对。可向 `Workflow(client=..., model=...)` 注入兼容 `chat.completions.create` 的客户端，只在关键词未命中时选择已有标题。订单明细和校验结论由本地工具给出。

## 导入工作流

1. **n8n**　同机启动 Python 服务。在工作流菜单用 Import from File 导入 [工作流 JSON](workflows/n8n-order-agent-workflow.json)。打开 Webhook 的测试监听，把上面的请求地址换成节点显示的测试 URL。第二轮再开启监听并沿用同一个会话。HTTP Tool Call 查询本地接口，Validation Guard 按 `valid` 分流，正常返回 200，需核对返回 422。已在本地 n8n 2.48.6 导入并实测两个分支。
2. **Dify**　在工作室导入 [Chatflow DSL](workflows/dify-order-agent-dsl.yml)。用 `data/kb_policies.md` 创建知识库，在「检索售后政策」中绑定该库并配置检索。代码节点把会话编号、问题编码为 JSON，HTTP 节点调用订单服务，Answer 展示工具响应和检索摘录。已检查 YAML、节点连线并在本地执行代码节点，平台导入及检索待目标实例验证。
3. 示例服务默认只监听本机回环地址。容器部署需将 HTTP 节点 URL 改为运行端可访问的内网服务地址，并在受控网络中提供对应接口。

## 实测

![订单查询与退货追问的实跑截图](assets/demo-output.png)

[n8n 本地导入与执行记录](out/n8n-executions.json) 收录两轮共 10 次 Webhook 调用。文件包含导入工作流的版本号、原始 JSON 的 SHA-256、节点执行顺序、分支、响应与对应的 API 审计时间。执行 1 和 2 展示同会话查单和追问，3 至 5 分别拦截重复、无匹配和缺单号，6 至 10 为第二轮。响应码取自实际命中的响应节点配置。该文件是历史快照，日常本地演示只重放 Python 接口。

Ubuntu 上 `pytest -q` 通过 15 项。七条 HTTP 样例中，3 次成功，另有查无此单、重复订单、缺失单号和金额异常各 1 次。`SO-1042` 的两件商品单价 149.00 元，合计 298.00 元。`SO-1045` 标价合计 98.00 元，表内总额为 89.00 元，触发拦截。
