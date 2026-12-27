# 本机采集（X 与 Instagram）

Mac 本机采集进程将一次查询的候选与覆盖范围作为完整窗口上传到 Supabase `octp_x.windows`。Octopus 云端工作流直接读取这些本机窗口，负责筛选、OSS 媒体归档、写入正式观察记录、翻译加工与发布。已彻底移除第三方付费渠道 `twitterapi.io`。

## 覆盖范围

- **X 动态与日报**（`twitter_feed`、`twitter_twscrape`）：通过本机 Ego Lite 浏览器读取最新检索结果与作者自回复线程（图片和视频封面转存 OSS），仅消费本机上传的已验证窗口，不再调用任何第三方 X API。
- **Instagram 运动日常**（`fitness_photos`）：通过本机无第三方依赖的 Python 3.12 直接拉取已启用 Instagram 博主的公开主页与原帖图集，上传完整窗口后由 `Fitness photos` 工作流统一转存 OSS、翻译并发布（未命中本机窗口的 Naver/Ameba/Sina 仍由云端直接采集）。

## 启用顺序

1. 使用可信管理员连接在目标 Supabase 依次执行：
   - `supabase/migrations/20261216181704_x_local_windows.sql`
   - `supabase/migrations/20261220050000_local_instagram_windows.sql`
2. 在 UTC+8 的 Mac 上安装 Ego Lite 和 Python 3.12，并确保 Ego Lite 已登录 X 账号。
3. 在仓库根目录运行 `python3 -m scripts.install_x_local stage --limit 60`（首次安装需传入 `SUPABASE_ANON_KEY`），将本机程序与无依赖契约复制到 `~/Library/Application Support/OctopusX/app` 并写入 LaunchAgent。
4. 首次安装时将输出中的 64 位设备摘要登记到 `octp_x.devices`：

```sql
insert into octp_x.devices(digest) values ('<64位小写十六进制摘要>') on conflict do nothing;
```

5. 运行 `python3 -m scripts.install_x_local activate` 验证计划并激活定时任务。手动补抓可运行：

```bash
python3 -m scripts.x_local_agent --schedule feed --limit 60
python3 -m scripts.x_local_agent --schedule instagram --limit 60
python3 -m scripts.x_local_agent --schedule daily --limit 60
```

## 调度时间（北京时间）

- **05:00（`morning`）**：Mac 依次执行 Instagram 运动日常 → X 动态（83 博主）→ X 日报（关键词与单账号）；若凌晨盒盖休眠错过 05:00，当天首次开盖唤醒时自动补跑 `morning`。
- **09:00 / 12:00 / 21:00（`feed`）**：Mac 执行 X 动态（每天合计 4 个时段：05:00、09:00、12:00、21:00）。
- **GitHub Actions 消费**：
  - `fitness_photos.yml`：05:20 消费 05:00 的 Instagram 窗口（窗口有效期 12 小时）。
  - `feed_collect.yml`：05:30、09:30、12:30、21:30 消费本机 X 动态窗口并翻译发布（空档期游标 11 小时内无新窗口时静默跳过）。
  - `daily_sources.yml`：00:40 消费最近 24 小时内的 X 日报窗口。

## 离线检查

```bash
python3 -m unittest discover tests
node --test tests/x_latest.test.mjs
```

SQL 断言在 `tests/sql/x_local.sql`，在 Verify 工作流的隔离 PostgreSQL 中执行。
