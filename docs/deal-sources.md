# 逐站采集优惠信息

## 运行范围

`Deal Sources` 单独运行。定时任务在默认分支按北京时间每天 07:17 触发，读取启用且未归档的 `deals_*` 配置。保留原先 46 条配置、编号和开关，兼容其 `ai_blog` 类型。每个来源校验 `source.source_tag` 为 `优惠信息`，有 `metadata.catalog_id` 时还要与站点编号一致。一个来源配置错误只会令这个来源失败。

定时任务写原始观察记录及运行日志，不会触发日报发布。原来的 `Daily Sources` 仍按 `collection_schedule=daily` 选择来源。优惠来源无需加入这个分组。手动运行 `Deal Sources` 时，`only` 留空会检查全部启用的优惠来源，填写完整来源名可单独重跑，多个来源之间用英文逗号。手动运行默认关闭 `write_supabase`。

本地运行需要现有的 Supabase 环境配置。在仓库根目录执行以下命令，仅查询配置和请求公开入口，不写数据库。

```bash
python -m scripts.collect_deals --only deals_smzdm,deals_manmanbuy
```

要将结果写到所选数据库，在命令后添加 `--write-supabase`。写入前确认目标环境。只保留原始候选，`context_content.deal.verified` 为 `false`。价格、满减门槛、地区和日期以网页能提供的字段为准，发布前仍需确认实时库存、资格及结算价格。

## 单站故障处理

- [目录](../crawler/sources/deals/__init__.py)将来源名映射到编号。每个来源在 [sites](../crawler/sources/deals/sites/) 下有独立模块，声明公开入口域名、可选的公开数据接口和解析规则。只在该站子进程里导入。
- [调度器](../crawler/runtime/deals.py)默认最多并发 4 站。每站独立发请求、解析、校验、入库和记录任务。子进程只接收该站参数和必要环境变量，下载和解析合计最多 35 秒。Linux 下每个子进程虚拟内存上限 512 MiB。响应体默认上限 4 MiB，个别站点单独调整。
- 遇到拒绝访问、验证码、限流时结束本站任务。仅显式设置重试次数的站点会对超时或部分网关错误做有限重试。无需付费采集服务或模型。
- 部分失败时，保留其他站点写入，批次记为 `partial`，Actions 显示警告。所有站点失败时任务返回非零状态。读取配置、创建批次和最终汇总仍依赖共享的数据库服务。

## 根据错误定位源码

在 Actions 摘要里查来源名和 HTTP 状态。下载保存 7 天的 `deal-diagnostics`，或查看本地 `outputs/deals/diagnostics.jsonl`。每行对应一个来源。开启写入时，批次的 `octp_scrape_runs.summary.sites` 留存逐站结果，失败任务的 `octp_scrape_tasks.error_logs` 留存该站诊断。创建任务或更新日志失败时优先查看 JSONL。

先按 `sub_source_type` 找到记录，用 `module` 定位文件，再看 `stage`、`code`、`hint`。有响应时还可查看 `http_status`、`bytes`，解析异常可能包含 `selector`、`counts`、`exception` 或 `frames`。诊断中不保存整页响应、Cookie 或请求凭据。

| 结果或错误 | 排查方向 |
| --- | --- |
| `candidates` / `no_offers` | 已识别页面。查看匹配量、过期量、过滤量和候选数 |
| `access_denied` / `challenge` / `rate_limited` | 检查访问许可、公开订阅或限流要求，避免反复请求 |
| `dynamic_page` / `layout_changed` / `missing_fields` | 对照该站 HTML、公开数据接口、选择器及必填字段 |
| `timeout` / `wall_timeout` / `worker_exit` | 区分网络超时、总耗时上限和进程异常退出 |
| `parser_error` / `worker_error` | 根据异常类、文件和行号检查数据格式或模块导入 |
| `create_task_error` / `sink_error` / `update_task_error` | 分别检查任务创建、原始库写入、任务状态更新 |

修复时更新对应站点模块和最小样本。先运行离线测试，再用上面的只读命令单站复测。

```bash
python -m unittest discover tests -p 'test_deal*.py'
```
