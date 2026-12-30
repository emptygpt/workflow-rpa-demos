# 订单问答、凭证防重与设备数据看板

三套 Python 示例均可独立运行，使用随附的模拟数据。打开项目查看运行步骤、样例输出和测试说明。

| 项目 | 可以验证的问题 |
| --- | --- |
| [订单问答](demo-1-agent-workflow/) | 追问退货时，系统能否沿用刚核对过的订单号？ |
| [财务凭证](demo-2-finance-rpa-engine/) | 同一批凭证跑两遍，会不会重复提交？ |
| [设备看板](demo-3-data-pipeline-bi/) | 导入一批含重复和错误的读数后，哪些行进了统计？ |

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

## [设备数据采集与 BI 看板](demo-3-data-pipeline-bi/README.md)

从本地 HTML 台账读取 56 条记录，再导入 12 行 CSV，SQLite 新增 8 条、识别 2 条重复、拒收 2 条。可按站点筛选告警并导出明细。

| 筛选告警与导入 CSV | 桌面看板 |
| --- | --- |
| ![设备看板操作演示](demo-3-data-pipeline-bi/assets/demo.gif) | ![设备看板桌面截图](demo-3-data-pipeline-bi/assets/demo-dashboard.png) |

<details>
<summary>查看手机宽度下的导入结果</summary>

![导入后手机视图](demo-3-data-pipeline-bi/assets/demo-mobile.png)

</details>

在第三个项目目录中用 Python 3.12 执行 `python3 app.py`，打开终端显示的本机地址即可试用。三个项目都可按各自说明安装依赖后运行 `./demo_run.sh` 和 `pytest -q`。
