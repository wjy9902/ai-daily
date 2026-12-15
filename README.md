# 甲鱼AI日报

> 每日 AI 前沿技术情报，自动生成。内容由 AI 辅助创作，可能存在错误，请以原始信息为准。

🔗 **网站**: https://daily.jiayutool.cn/
📡 **RSS**: https://daily.jiayutool.cn/rss.xml
📊 **运行状态**: https://daily.jiayutool.cn/status.json

旧站 `wjy9902.github.io/ai-daily` 已于 2026-08-13 停止更新，作为归档保留，所有历史链接继续有效。
旧 RSS 不再更新，订阅请换用上面的新地址。

## 内容板块

以下数量仅供选题参考。栏目可以留空，主题集中或没有合格观点时仍可出详报。

- **今日重点（4–5 条）** — 当天最重要的模型、产品、公司与产业变化
- **值得关注（5–8 条）** — 影响明确、值得继续跟踪的进展
- **快讯（8–16 条）** — 用紧凑格式补齐工具、融资、研究和社区动态
- **编辑观点** — 只基于本期证据提炼跨新闻趋势，不做无来源推断

采集覆盖 131 个公开来源：AI 实验室与平台官方站点（含产品变更日志）、厂商 X 账号、厂商微信公众号、中英文科技媒体、Telegram 科技资讯频道、研究源和少量高信号项目发布。
编辑优先收录重要研究和实质性版本更新，避免挤占重大产品和行业新闻。

## 出刊级别

系统不会因为某个环节失败就停刊。每种失败都对应它仍然允许的最好刊期：

| 级别 | 含义 |
|---|---|
| L0 | 完整刊，包含详报，快讯和观点按需收录 |
| L1 | 缩减刊：证据不足的详报降为快讯 |
| L2A | 快讯刊，只有经筛选的快讯，没有可发布的详报 |
| L2B | 自动快讯刊：模型环节完全不可用，条目由排序直接产生 |
| L3 | 未出刊，没有可发布的候选或渲染失败，站点保留上一期 |

L3 不算产出，是被最小化的失败态。降级刊期在页面上有明确横幅，不会伪装成正常刊期。

## 内容可信度

- 每条事实和 TL;DR 都必须附上所引证据中的**原文引用**，引用只在它所声明的那一条证据里查找，不跨证据搜索。
  这收窄幻觉但不消除幻觉——引用属实不代表由它推出的结论成立，所以既有的推测性表述过滤全部保留。
- 今日重点需有第一方来源、A 级媒体报道，或有 **2 个不同可注册域**的独立佐证；同稿转载和聚合站转帖不算独立。
- 所有条目必须有可验证的发布时间，且落在 36 小时窗口内。社区提交时间不能当作发布时间。

## 技术栈

- Python 3.13 + uv，采集/聚类/评分/LLM/发布全部自建
- 渲染层为纯 Python 字符串构建，无模板引擎、无前端框架、无外部资源
- 自有服务器 + Caddy + systemd timer：每 3 小时采集一次进条目库，每日 06:30 出刊一次（北京时间）

## 本地开发

```bash
uv sync --frozen --all-groups
uv run pytest
uv run ai-daily --site-root /tmp/ai-daily-site run --date 2026-08-13 --mode dry-run
```

```bash
# 从 fixture 渲染整站预览，不调模型
uv run python scripts/render_fixture.py --fixture tests/fixtures/editorial-preview.json --site /tmp/preview
```

```bash
# 诊断每个源：抓到多少、多少条通过新鲜度、被拒的主因是什么
uv run ai-daily probe-sources
```

## 运维

- 部署现状与常用命令：[`ops/DEPLOYMENT.md`](ops/DEPLOYMENT.md)
- 灾难恢复（从零到重新出刊）：[`ops/RESTORE.md`](ops/RESTORE.md)
- 迁移设计与评审记录：[`docs/plan/SELF-HOST-MIGRATION.md`](docs/plan/SELF-HOST-MIGRATION.md)

---

Powered by 🍗 鸡胸肉
