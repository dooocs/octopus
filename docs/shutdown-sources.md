# 逐站采集产品关闭与停服线索

## 运行范围

`Shutdown Sources`（`.github/workflows/shutdown_sources.yml`）独立运行，与 `Deal Sources` 和 `Daily Sources` 完全隔离。它覆盖全品类互联网产品与服务停服（消费 App、游戏、国内大厂业务、AI / SaaS、开发者工具与智能硬件），并同时捕获：

1. **今日正式关停**（`effective_date == today`）：结构化停服档案或官方公告的正式停服生效日；
2. **今日新宣布停服**（`announced_date == today`）：媒体、社区或官方变更日志发布的新停服/弃用公告（附带倒计时与迁移信息）。

内置 12 个公开来源（`SD01`–`SD12`）：

- 结构化停服档案：`shutdowns_killedbyai`、`shutdowns_killedbyai_upcoming`、`shutdowns_killedbygoogle`、`shutdowns_killedbymicrosoft`
- 国内科技/游戏/应用媒体：`shutdowns_ithome`、`shutdowns_36kr`、`shutdowns_sspai`
- 官方与社区线索：`shutdowns_github_changelog`、`shutdowns_v2ex`、`shutdowns_hn`
- 全球消费科技与创业媒体：`shutdowns_theverge`、`shutdowns_techcrunch`

当 Supabase `octp_scraper_configs` 中已通过 `supabase/migrations/20261224120000_shutdown_sources.sql` 写入 `shutdowns_*` 配置时，运行时优先读取数据库开关；在本地只读预览或尚未执行迁移时，自动回退至内置默认来源清单。

## 本地运行与测试

只读预览（不写数据库，输出诊断与原始候选 JSONL）：

```bash
python -m scripts.collect_shutdowns --only shutdowns_killedbyai,shutdowns_ithome
```

写入 Supabase 观测表（记录 `octp_scrape_runs`、`octp_scrape_tasks` 与 `octp_raw_item_observations`，`extra.source_tag = "产品关闭"`）：

```bash
python -m scripts.collect_shutdowns --write-supabase
```

离线单元测试：

```bash
python -m unittest discover tests -p 'test_shutdown*.py'
```

## 隔离与安全边界

- 每个站点解析器都在独立子进程（`crawler.sources.shutdowns.worker`）运行，不继承任何数据库或模型密钥，单站超时上限 35 秒，Linux 虚拟内存上限 512 MiB，单次响应体上限 4 MiB。
- 严格校验 `https://` 与预期主机名，禁止跨主机重定向，遇限流/验证码/拒绝访问立即终止本站任务并写入受控诊断。
- 原始观测只保存标准化 `content` 与 `context_content.shutdown`（`verified: false`），不混入爬虫重试堆栈或内部调试态；正式核验、跨源去重与两级 LLM 原文引证分析由 `dooocs/ahaIndexSync` 独立完成。
