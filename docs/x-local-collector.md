# X 本机采集

Mac 将一次查询的候选和覆盖范围作为一个窗口提交。Octopus 仍负责筛选、OSS 归档、写入正式观察记录、任务收据和游标。仅 `twitter_feed`、`twitter_twscrape` 读取窗口，媒体历史回填任务保持独立。

## 启用顺序

1. 使用可信管理员连接在目标 Supabase 执行 `supabase/migrations/20261216181704_x_local_windows.sql`。只在该实例执行。不要把数据库管理员密钥写到 Mac 客户端或公开工作流。
2. 在 UTC+8 的 Mac 上安装 Ego Lite 和 Python 3.12，使用已获准的登录会话。先确认使用范围符合 [X 自动化规则](https://help.x.com/en/rules-and-policies/x-automation)。脚本只读取已显示的公开内容，验证、限流或登录失效时会暂停，需要本人处理。
3. 给安装命令提供该项目公开的 `SUPABASE_ANON_KEY` 环境变量，在仓库根目录运行 `python3 -m scripts.install_x_local stage --limit 1`。它在当前用户的 `~/Library/Application Support/OctopusX` 中创建仅本人可读的随机设备凭据、独立程序副本和暂停标志，并生成 LaunchAgent。输出仅为设备摘要。更新源代码后需重新 stage。
4. 在该实例的管理控制台登记上述随机设备凭据的 SHA-256 摘要。仅使用摘要，不能粘贴凭据本身。

```sql
insert into octp_x.devices(digest) values ('<64位小写十六进制摘要>') on conflict do nothing;
```

5. 用 `python3 -m scripts.x_local_agent --schedule feed --dry-run` 验证读取计划。手动试采需管理员登记后解除本机暂停。执行 `python3 -m scripts.install_x_local activate` 检查计划并加载本用户的定时任务。执行 `python3 -m scripts.x_local_agent --schedule feed --limit 1` 只采一组并写入真实收件表。确认最新窗口的时间、条数和作者后，才将 Octopus 仓库变量 `OCTP_X_LOCAL` 设为 `1`。未启用该变量时，云端继续使用原有来源。
6. 日志 `X local` 显示有效覆盖的账号、关键词和本机结果数量，`twitter_feed window` 显示付费请求数。API 凭据只在确有缺口时加载。核对正式观察记录、游标和下游处理。连续观察后按需要调高每轮查询组数，重新 stage 和 activate。上限控制的是组数，每组至多 10 个账号或 1 个关键词，可能涉及多次网页操作。

## 调度和失败边界

- 北京时间 05:50 至次日 00:50 的每个 50 分采集动态，00:10 采集日报。开机登录后由 LaunchAgent 按系统时区运行。迟到唤醒只在窄时间段内执行。休眠、关机、退出登录或超时会留下缺口。云端按原有计划执行，动态只认 25 分钟内的新窗口，日报只认当天 90 分钟内的新窗口。动态的本机截止时间通常比云端早约 10 分钟，下一轮从真实截止时间带重叠回看。
- 动态保留原创和作者自己的连续回复。分组使用 Latest 检索，必须读到早于窗口起点的帖子，或页面明确报告无结果。空页面、顺序异常、分页到顶、正文折叠未能展开都不能当作完整。搜索索引仍可能遗漏，需与原数据源做抽样对照。视频需要保留原有归档时，该账号交给云端。正文缺失的单个账号同样不计入覆盖。日报关键词仍回看完整配置周期。
- 云端只承认同一配置版本、同一截止时间的完整结果。相同窗口重复提交幂等，来源名单改变会使旧窗口失效。只有缺失目标发起 TwitterAPI.io 查询。若数据库查询本身失败，任务报错，保留游标，不盲目付费。关闭开关可以紧急恢复原云端路径。翻译、图片归档和发布仍走原流程。
- 断网后已完成的窗口保留在 SQLite，下次计划执行优先重传。85 分钟后本地待发项过期，云端过期窗口不再参与判断，提交时清理 72 小时之前的记录。本机日志位于安装目录下的 `agent.log`、`errors.log`。收到登录或限制提示后，先处理浏览器中的提示，确认允许继续再激活。若 Cloudflare/GitHub 派发停摆，Mac 只能写候选，不能单独发布。
- 暂停本机运行可执行 `python3 -m scripts.install_x_local pause`。将 GitHub 变量改为 `0` 可让后续任务停止读取窗口。要撤销设备，在管理员连接中将对应 `octp_x.devices.enabled` 设为 false。不要通过删除正式观察记录来回退。

## 离线检查

```bash
python3 -m unittest discover tests
node --test tests/x_latest.test.mjs
```

SQL 断言在 `tests/sql/x_local.sql`，只在隔离库中执行，依赖 Verify 工作流前面的来源和博主配置测试数据。
