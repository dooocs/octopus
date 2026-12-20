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

- **X 动态**：`05:45` 至次日 `00:45` 每小时 45 分（领先 `feed_collect.yml` 整点运行 15 分钟）。
- **X 日报**：`00:10`（领先 `daily_sources.yml` `00:40` 运行 30 分钟）。
- **Instagram 运动日常**：`08:00`（领先 `fitness_photos.yml` `08:17` 运行 17 分钟）。

## 离线检查

```bash
python3 -m unittest discover tests
node --test tests/x_latest.test.mjs
```

SQL 断言在 `tests/sql/x_local.sql`，在 Verify 工作流的隔离 PostgreSQL 中执行。
