# 订单问答与凭证防重

两个可独立运行的 Python 示例均使用模拟数据。进入任一子目录执行 `./demo_run.sh`，随后运行 `pytest -q` 验证。

## [订单问答工作台](demo-1-agent-workflow/README.md)

同一会话先查订单再追问退货，查看工具调用、政策原文和重复校验。附 n8n 工作流和 Dify Chatflow 参考文件。

| 交互演示 | 查单与追问结果 |
| --- | --- |
| ![订单问答演示](demo-1-agent-workflow/assets/demo.gif) | ![订单问答截图](demo-1-agent-workflow/assets/demo-output.png) |

## [财务凭证批处理](demo-2-finance-rpa-engine/README.md)

Ubuntu Linux dry-run 以 SQLite 账本防重，12 条样本再次执行时新增模拟提交 0 次。Windows UIA/OCR 适配器待接入远程金蝶环境联调。

| 两轮处理演示 | 首轮核对结果 |
| --- | --- |
| ![凭证批处理演示](demo-2-finance-rpa-engine/assets/demo.gif) | ![凭证核对表截图](demo-2-finance-rpa-engine/assets/demo-report.png) |
