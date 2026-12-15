# AI Daily 运维手册

## 安全前提

> **本文档描述内容与质量策略。** 部署现状见 [`../ops/DEPLOYMENT.md`](../ops/DEPLOYMENT.md)，
> 灾难恢复见 [`../ops/RESTORE.md`](../ops/RESTORE.md)。2026-08-13 起发布不再经由
> GitHub Issue 与 Pages，改为自有服务器上的 systemd timer，本文中涉及 Actions 的部分已相应更新。

本项目只读取模型密钥（当前为 `DEEPSEEK_API_KEY`、`OPENAI_API_KEY`）与站点地址配置。密钥只能进入
服务器上的 `/etc/ai-daily/env`（属主 `ai-daily`，权限 `0600`），禁止写入 `.env.example`、YAML、
测试 fixture、日志和 artifact。发布不再需要任何 GitHub 写权限。

若密钥曾进入提交、构建日志、聊天记录或公开页面，立即在供应商控制台轮换——曾经暴露过的密钥，
即使随后删除，也必须视为已泄露。

## 来源与选题门禁

- 来源分为官方、新闻、社区、研究和版本发布；官方与高质量媒体承担主要召回，研究和版本发布只作有限补充。
- 只有来源首次发布时间可验证、且落在 36 小时窗口内的内容才能进入候选；更新时间和发现时间都不能替代新闻发布时间。显式配置的官方版本/模型仓库 change-watch 可以把提交或仓库变更时间作为“更新事件”的时间，但标题和正文不得把它改写成首次发布。社区提交时间永远不能充当新闻时间，只能在精确 URL 已由另一条合格来源验证时作为热度旁证。订阅源缺失发布时间时仅回源读取文章元数据，仍无法确认就淘汰并记录在 `freshness.json`。
- 混合主题订阅源先做确定性 AI 相关性过滤，再进入聚类和模型判断。
- 同一事件在 48 小时内跨来源聚类，并按 URL 与标题对历史 45 天去重；同一安全公告的多个维护分支合并为一条。
- 全局编辑比较最多 150 个已初筛候选。候选数量少时仍可出详报。没有可发布的内容时保留上一期。
- 初筛后，优先使用 feed/API 自带的全文。对高相关和编辑选中的候选，只向各自来源配置允许的站点补抓正文，结果记录在 `article-enrichment.json`。
- 补抓、规划、长度检查和起草共用每个事件最多 5 条证据。详报的可用证据合计至少 800 个字符，每个可注册域最多计一份，排除相同或已包含的文本。`evidence-quality.json` 记录 `usable_chars`。摘要和事实的原文引用仍须分别匹配指定的证据。
- 证据不足的详报逐条尝试用合格快讯补位。传闻和缺少佐证的条目不能补为重点。无法补位时，仅将对应详报降为快讯。今日亮点取自最终有成稿的重点。
- 编辑目标为 4–5 条重点、5–8 条关注、8–16 条快讯。研究和传闻详报各建议不超过 2 条。主题数量、栏目篇数和上述比例均不影响出刊校验。观点可留空，推测、过度外推或缺少有效引用的观点会单独移除。
- 前瞻与传闻是唯一允许收录未证实消息的类目：标题、摘要和详细稿必须写明消息出处（据报道、爆料称、消息称等），不得写成已确认事实，也不得进入今日重点。
- 模型只能引用当次证据包中的 ID 和 URL。错误引用不能进入详报。来源覆盖不足会记录到状态报告。

## 本地验证

```bash
uv sync --all-groups
uv run ruff check .
uv run mypy src
uv run pyright
uv run pytest
uv run ai-daily run --date 2026-08-12 --mode dry-run
```

最后一条命令会调用云模型，但不会发布。无新密钥时只运行前三类离线检查，以及 `Collector` 的公开来源 smoke。

四模型评测：

```bash
uv run ai-daily benchmark-models --dataset tests/evals/judge-golden.json
```

评测会真实调用四个配置模型。所有 20 条必须通过 schema 和证据 ID 门禁；出现 fallback 的候选不具备晋级资格。第一名至少领先第二名 5 分才建议修改 `config/models.yaml`。

不调用模型的编辑样式预览：

```bash
uv run python scripts/render_fixture.py \
  --fixture tests/fixtures/editorial-preview.json \
  --output /tmp/ai-daily-preview.md
```

该 fixture 固定包含 17 条真实新闻，覆盖重点、关注、快讯、中文动态、研究和编辑观点；测试会检查关键新闻召回、栏目分布、证据引用和 Issue 正文大小。

## GitHub 配置

仓库 Secrets：

- `DASHSCOPE_API_KEY`
- `DASHSCOPE_BASE_URL`
- `DEEPSEEK_API_KEY`

服务器不持有任何 GitHub 写权限用于发布。它有两把 deploy key：一把只读，用于拉取本仓库；
一把可写，只绑定备份仓库 `ai-daily-site-backup`。发布本身完全是本机文件操作。

首次启用前先跑 `ai-daily run --mode dry-run`，确认产出级别与条目数合理；再 `--mode publish`。
同日重跑只允许升级，或在同级别下为原本没有详报的刊期恢复详报。

## 正式调度

采集和出刊是两个定时器（设计与理由见 `docs/plan/COLLECT-THEN-PUBLISH.md`）：

- `ai-daily-collect.timer`：00:10、03:10、06:00、09:10、12:10、15:10、18:10、21:10
  各跑一次 `ai-daily collect`，只抓源、写 `items.sqlite`，不调模型。状态在
  `status/collect.json`；`status.json` 里 `collect_stale = true` 表示 4 小时没有新一轮。
- `ai-daily.timer`：06:30 出刊，读条目库 36 小时窗口 ∪ 实时采集，调一轮模型，发布。
  07:30 检查发布状态。页面不可见时先重建，未出刊或没有详报时重试，包括历史上标记为 L1 的纯快讯刊。
- `ai-daily-papers.timer`：07:45，在日报之后。
- 发布事务共享 `.publish.lock`；日报整轮持 `.daily-run.lock`；采集持 `.collect.lock`。
  `ops/deploy.sh` 三把都拿，采集或出刊进行中不会被部署打断。

### 采集源健康统计

`status/collect.json` 反映最近一次定时采集，`status/status.json` 的 `sources` 反映出刊时的采集。
两者按源提供 `status`、`item_count`、`newest_item_at`、`latency_ms`、异常类型 `error`
和可安全展示的 `error_detail`。未知错误只显示类型。单次 `probe-sources` 可复查当前错误，不会写入历史。

- `history.consecutive_failures` 与 `last_success_at` 按保留的 30 天记录统计。全程失败时，次数是下限，最后成功时间为空。
- `history.successes_7d / attempts_7d` 为最近 168 小时的成功次数与实际尝试次数，`success_rate_7d` 是 0 到 1 的比值。
- 定时和出刊采集均计入，按完成时间计算，含当前轮。沿用采集口径，`ok`、`partial`、`not_modified` 均算成功。
  未参与的轮次不计，改地址后沿用同一源 ID 的历史。成功率衡量抓取情况，新鲜度另看 `newest_item_at` 和 36 小时窗口。

雷峰网从首页提取前 20 个不同的文章链接，按北京时间读取文章页时间和正文，再做 AI 相关性过滤。
财联社单次请求上限 60 秒，超时后等待 1 秒重试一次。超时重试与 HTTP 429、5xx 共用最多 3 次请求的额度。
重试写入服务日志，同一轮只按最终结果统计一次。其他采集源默认不重试超时。

从站点根目录查看当前失败的源，按连续失败次数降序排列。

```bash
jq '.sources | map(select(.status == "failed")) | sort_by(-.history.consecutive_failures)
    | .[] | {source, error, error_detail, history}' status/collect.json
```

### 补刊

人工指定替换已发布的刊期可使用以下命令。

```bash
ai-daily publish-artifact /www/wwwroot/ai-daily/artifacts/<date>/<run>/publication.json --replace
```

旧记录会先备份为 `published/<date>.replaced-<ts>.json`。

条目库出错时：`collect` 非零退出并记 journal；出刊退化为只用实时采集继续，`sources.json`
的 `store` 段带 `store_error`。不做自动重建，人工处理：停 `ai-daily-collect.timer`，把
`items.sqlite`、`items.sqlite-wal`、`items.sqlite-shm` 改名，下一轮采集建空库。

## 失败处理

| 现象 | 自动行为 | 人工检查 |
|---|---|---|
| 单个普通来源失败 | 记录健康状态并继续 | 检查来源是否永久迁移 |
| Tier A 覆盖低于 60% | 停止发布 | 网络、解析器、来源变更 |
| 429、连接失败、可恢复 5xx | 按显式跨 Provider 链切换 | 配额和供应商状态页 |
| 401/403、schema、参数错误 | 立即失败，不切模型 | Secret、模型名、配置版本 |
| 记录已提交、站点未更新 | `ai-daily rebuild-site`（不花钱，从 `published/` 重渲染） | `journalctl -u ai-daily` |
| 微信创建后读/写超时 | 标记 `unknown`，保留不可变请求目标 | 只运行 `wechat-reconcile`，禁止再次 create |
| 06:00 后仍不可见 | Actions 标红 | 若 30 天出现两次 runner 排队，迁移 runner |

## 回滚

停刊：`systemctl disable --now ai-daily.timer`。展示层回滚：把 `current` 软链指回上一个 release。
代码回滚：`ops/deploy.sh --rollback`。历史 Issue、旧 Pages 站点和旧 RSS 一律不删除——
旧链接已被外部引用和收录，保留它们的成本远低于断链的代价。
