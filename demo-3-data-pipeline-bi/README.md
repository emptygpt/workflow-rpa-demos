# 电迹 · 设备运行看板

导入 12 条设备日读数，哪些会触发高温告警，哪些需要退回修改？这套演示把原始行号、入库结果和图表放在同一条处理流程里。用 Python 3.12 标准库和 SQLite 处理数据，浏览器用原生 HTML、CSS、JavaScript 和 SVG 显示结果。

**本地离线公开格式示例采集器，接入客户授权数据源后替换 fetcher 适配器**。站点、设备和读数均为虚构样本。页面资源和演示台账全部随项目提供。

![Chrome 实录，依次显示初始台账、告警筛选和含错批次导入](assets/demo.gif)

## 本地启动

在仓库根目录运行以下三行。服务只监听本机，按 `Ctrl+C` 停止。

```sh
cd demo-3-data-pipeline-bi
export PYTHONDONTWRITEBYTECODE=1
python3 app.py
```

打开终端打印的地址。默认使用 `http://127.0.0.1:8765`，端口占用时自动选择空闲端口。首次启动读取 `data/public_feed.html`，共 5 个站点、8 台设备、7 天、56 条记录。

1. 点「告警」，明细显示 8 条高温记录。顶部指标和图表始终统计全库，明细随筛选条件变化。
2. 点「导入示例 CSV」，导入 `data/batch_upload.csv` 的 12 行。新增 8 条，重复 2 条，拒收 2 条。第 6 行缺站点，第 10 行用电量为负。行号包含表头。
3. 全库变为 64 条，总用电量从 5,893 增至 6,982 kWh。当前告警明细增至 11 条。搜索「北岸」再点「导出 CSV」，得到所有匹配页的 UTF-8 BOM 文件。
4. 再导入同一份文件，新增 0 条、重复 10 条、拒收 2 条。可用「上传 CSV」选择本机同格式文件。

## 数据口径

| 字段 | 约束 |
| --- | --- |
| `date` | 有效日期，固定为 `YYYY-MM-DD` |
| `device` | 1 至 32 位，以字母或数字开头，可含下划线与连字符 |
| `site` | 1 至 32 位，中英文或数字开头，可含空格、下划线与连字符 |
| `online` | 1 表示在线，0 表示离线。离线时温度和用电量均填 0 |
| `temp_c` | 整数，范围 −50 至 150 °C。在线且温度 ≥ 75 °C 时记为告警，读数照常入库 |
| `kwh` | 当天用电量，0 至 1,000,000 之间的整数 |

CSV 使用 UTF-8，可带 BOM，表头按上表顺序。表头或 CSV 语法错误会退回整批，字段错误按行拒收。`(date, device)` 是联合主键，保留首条有效记录。统计单位为设备日，告警率等于告警记录数除以全部入库记录数，包含离线日。柱状图随屏幕宽度展示最近若干采集日，站点按累计用电量降序排列。

## 模块与接入

- `src/collector.py` 中的 `LocalHtmlFixtureFetcher` 读取本地 `table#readings`。接入客户授权的公开网页或内网 API 时，实现 `BaseSourceFetcher.fetch()`，把响应映射为 `[(原始行号, 六个字符串组成的列表), ...]`。在 `app.py` 的 `make_server` 调用中传入 `fetcher=自定义实例`，即可复用校验、入库、接口和看板。测试中有替换示例。
- `src/pipeline.py` 将记录和逐行审计写入同一 SQLite 事务。`batches` 记录批次及 UTC 时间，`audit` 可追溯去重和拒收原因。`kpi`、`by_site`、`by_status`、`exceptions`、`daily` 五个 SQL 视图提供总览、排行、分布、异常与日趋势。
- `app.py` 使用 `ThreadingHTTPServer`。单个服务进程内串行提交导入批次，每次请求使用独立数据库连接。`web/` 负责状态切换、搜索分页、导入反馈和下载。

| 接口 | 用途 |
| --- | --- |
| `GET /health` | 检查数据库可读性 |
| `GET /api/summary` | 返回 `kpi`、`status`、`sites`、`alerts` 和 `daily` |
| `GET /api/records?status=alert&q=北岸&page=1&page_size=8` | 状态允许空值、`normal`、`alert`、`offline`。按站点、设备编号或日期搜索。每页 1 至 100 条，超出末页时返回末页 |
| `POST /api/import` | 提交 `text/csv`、`text/plain` 或 `application/json` 的 `{"csv":"…"}`，上限 1 MiB。返回 `inserted`、`duplicates` 和 `rejected` 行明细 |
| `GET /api/export.csv?status=alert&q=北岸` | 导出全部匹配项，末列附加派生状态 `status` |

## 复跑与核对

日常试用保存在 `out/local/`，重启沿用原库。下面的命令在本目录运行。录制使用独立临时库和临时浏览器配置，每次从初始台账开始。

```sh
./demo_run.sh
pytest -q
```

运行看板只需 Python 3.12。复录需 POSIX shell、可从 PATH 启动的 Chrome 或 Chromium、中文字体和 FFmpeg。自动化测试另需 pytest。录制脚本在本机随机端口启动服务，通过 Chrome 调试管道点击页面，依次检查筛选、导入、明细与多种宽度，再用 FFmpeg 合成三帧动图。

- `out/readings.sqlite3` 保存录制结束时的台账、审计及视图。`out/summary.json` 对应导入后的 API 汇总。`out/rejected.csv` 列出每种来源最近一批的拒收行号、设备编号和原因。
- `assets/demo-dashboard.png` 为导入前桌面截图，`assets/demo-mobile.png` 为导入后 390 像素宽的[手机截图](assets/demo-mobile.png)。
- `tests/test_pipeline_bi.py` 覆盖解析、校验、替换数据源、SQL 聚合、重跑、并发、事务回滚、真实本机 HTTP 请求及导出编码。

![初始设备运行看板，56 条设备日记录](assets/demo-dashboard.png)
