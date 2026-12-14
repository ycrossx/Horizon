# Horizon 架构定型、双模式导出与服务器部署交接文档

- **交接日期**：2026-12-14
- **当前分支**：`feat/three-domain-preclassify`（领先 `main` 2 个提交，未推送远端）
- **当前阶段**：核心链路（获取 → 本地预分类 → 降噪与预去重 → 打分/语义去重/配额 → 富化/汇总/静态网页归档）已定型并验证通过；已同步至局域网服务器 `192.168.1.100`，待在服务器完成依赖启动、局域网网页暴露、WeChat 扫码登录与每日定时任务。

---

## 一、整条流水线与核心设计

```
获取信息 (7类源, 48个启用)
  → 跨源 URL 去重 + HTML/反爬/付费墙噪声清洗 (src/processing/content.py)
  → 本地三域确定性预分类 (0 AI 费用, src/processing/pre_classifier.py)
  → 本地标题相似度预去重 (0 AI 费用, src/processing/pre_dedup.py, 阈值 0.65)
  ├── [--mode api (默认)]
  │     → AI 打分 (deepseek-chat, analysis_max_chars=1500, head-middle-tail)
  │     → 评分阈值过滤 (新闻 7.0 / 博客 4.0)
  │     → AI 语义主题去重 (读取 profiles/dedup.md + JSON 修复重试 + 本地兜底)
  │     → 板块配额截断 (digest: 总计 25 条 = 金融 8 + 科技 10 + 政治 7)
  │     → AI 深度富化 (专有名词规范 + 清除正文 tool-x-y 内部引用泄漏)
  │     → 保存 Markdown (data/summaries/horizon-YYYY-MM-DD-zh.md)
  │     → 自动生成静态 HTML 归档 (data/archive/index.html + 单期页)
  │     → 推送交付 (WeChat / Email / Webhook)
  └── [--mode agent (0 API 费用)]
        → 导出两级分类独立网页 (output/items-YYYYMMDD-HHMMSS.html)
        → 导出原始数据 (output/items-YYYYMMDD-HHMMSS.jsonl)
        → 导出本地 Agent 指令包 (output/agent-prompt-YYYYMMDD-HHMMSS.md)
        → 交给 Gemini / Codex 生成 data/summaries/horizon-YYYY-MM-DD-zh.md
        → 运行 python -m src.archive_html 并入 data/archive/ 历史归档
```

---

## 二、本次新增与优化清单

### 1. 代码与规则改动
- **Token 压缩与采样优化**：[profiles/finance-news/profile.json](file:///e:/workspace/Horizon/profiles/finance-news/profile.json)、[profiles/politics-news/profile.json](file:///e:/workspace/Horizon/profiles/politics-news/profile.json)、[profiles/tech-news/profile.json](file:///e:/workspace/Horizon/profiles/tech-news/profile.json) 将 `analysis_max_chars` 调整为 `1500`，采样策略改为 `head-middle-tail`。
- **噪声过滤与本地预去重**：
  - [src/processing/content.py](file:///e:/workspace/Horizon/src/processing/content.py) 新增 `is_noise_content()`，清理 Cloudflare 反爬页及纯付费墙正文。
  - 新增 [src/processing/pre_dedup.py](file:///e:/workspace/Horizon/src/processing/pre_dedup.py)（入 AI 前本地标题相似度预去重）。
- **语义去重外置与兜底**：
  - 新增可编辑规则文件 [profiles/dedup.md](file:///e:/workspace/Horizon/profiles/dedup.md)，明确要求合并同一事件（同一场听证会/发布会/决议）的不同媒体与角度报道。
  - [src/ai/prompting/deduplication.py](file:///e:/workspace/Horizon/src/ai/prompting/deduplication.py) 新增 `load_topic_dedup_system()`，[src/orchestrator.py](file:///e:/workspace/Horizon/src/orchestrator.py) 接入优先加载 + JSON 解析失败重试 + 本地标题去重兜底。
- **富化质量修复**：
  - [src/ai/prompting/enrichment.py](file:///e:/workspace/Horizon/src/ai/prompting/enrichment.py) 增加中文专有名词标准译名约束与禁止正文输出 `tool-x-y` 约束。
  - [src/ai/enricher.py](file:///e:/workspace/Horizon/src/ai/enricher.py) 新增 `_strip_inline_tool_refs()` 后处理兜底清除残留 `tool-x-y` 引用。
- **静态归档网页生成器（局域网离线可用）**：
  - 新增 [src/archive_html.py](file:///e:/workspace/Horizon/src/archive_html.py) 并接入主流程，每次运行自动更新 `data/archive/index.html`（跨期全文关键词检索 + 日期倒序）与 `data/archive/horizon-YYYY-MM-DD-<lang>.html`（单期独立页 + 页内搜索 + 板块跳转 + 上下期导航）。
  - [.gitignore](file:///e:/workspace/Horizon/.gitignore) 新增忽略 `data/archive/`。
- **双模式运行（API / 本地 Agent）**：
  - 新增 [src/agent_export.py](file:///e:/workspace/Horizon/src/agent_export.py)，[src/main.py](file:///e:/workspace/Horizon/src/main.py) 新增 `--mode {api,agent}`（默认 `api`）。
- **清理**：已删除根目录散落临时文件 `tg.xml`。

### 2. 本地配置更新（[data/config.json](file:///e:/workspace/Horizon/data/config.json)，不在 Git 中）
- `digest` 板块配额：`group_by: "profile"`、`max_items: 25`（金融 `8` / 科技新闻+博客 `10` / 政治 `7`）。
- `CNBC Top News` 调整为 `category: "news"`、`profile: ["finance-news", "politics-news"]`，由本地关键词规则自动在金融与政治间分流。

### 3. Prompt 可定制位置一览
- 金融评分与摘要：[profiles/finance-news/analysis.md](file:///e:/workspace/Horizon/profiles/finance-news/analysis.md)、[profiles/finance-news/enrichment.md](file:///e:/workspace/Horizon/profiles/finance-news/enrichment.md)
- 科技评分与摘要：[profiles/tech-news/analysis.md](file:///e:/workspace/Horizon/profiles/tech-news/analysis.md)、[profiles/tech-news/enrichment.md](file:///e:/workspace/Horizon/profiles/tech-news/enrichment.md)
- 政治评分与摘要：[profiles/politics-news/analysis.md](file:///e:/workspace/Horizon/profiles/politics-news/analysis.md)、[profiles/politics-news/enrichment.md](file:///e:/workspace/Horizon/profiles/politics-news/enrichment.md)
- 同事件去重策略：[profiles/dedup.md](file:///e:/workspace/Horizon/profiles/dedup.md)

---

## 三、当前信息源盘点（48 个启用 / 2 个关闭）

| 领域 | 数量 | 主要来源 | 备注 |
| :--- | :---: | :--- | :--- |
| **全球金融** | 11 | CNBC（5 个频道，其中 Top News 支持金融/政治自动分流）、BBC Business、Guardian Business、France 24 Business、NPR Economy、DW Business、ECB Press | 全部 RSS；CNBC 5 频道有一定重叠，后续可按需精简 |
| **全球前沿科技** | 29 | GitHub Trending、Hacker News、Reddit（5 板块 + 1 用户）、Telegram（`@solidot`, `@zaihuapd`）、GDELT、Google News、AI 实验室与博主 RSS（10 个）、科技媒体 RSS（7 个，含量子位/InfoQ） | 仅 Reddit 依赖 `.env` 中 `REDDIT_SESSION` |
| **全球政治** | 8 | Guardian World、BBC World News、DW Top、France 24 World、NPR World、Politico Europe、Al Jazeera English、Foreign Affairs | 全部 RSS |
| **已关闭** | 2 | Twitter / X（风控风险）、OpenBB（免费新闻 API 受限） | — |

> 修改信息源只需编辑 `data/config.json`（开关 `enabled` 或增删条目），无需改代码；修改后可用 `python -m src.main --mode agent` 零 API 费用验证。

---

## 四、测试与验证记录

- `tests/test_agent_export_and_dedup.py`、`tests/test_archive_html.py`、`tests/test_content_sanitization.py`、`tests/test_pre_dedup.py`、`tests/test_pre_classifier.py`、`tests/test_balanced_digest.py`：**37 passed**。
- `data/config.json` 已通过 `Config` Pydantic Schema 校验。
- 已用 `data/summaries/horizon-2026-12-04-zh.md` 实测生成 `data/archive/index.html`（44 KB）与 `data/archive/horizon-2026-12-04-zh.html`（116 KB）。

---

## 五、目标服务器（`192.168.1.100` / `ssh my-server`）评估与状态

- **硬件**：Intel i7-4790（4C8T）、23 GiB 内存（21 GiB 可用）、1.8 TB 磁盘（1.4 TB 可用）、**无独显**（不部署本地大模型，走 `deepseek-chat` API 最划算，日均成本约 ¥0.1–¥0.5 `[GUESS]`）。
- **网络与代理**：本机运行 `mihomo`（`*:7890`，`allow-lan: true`）。经 `http://127.0.0.1:7890` 实测 DeepSeek API、GitHub Trending、Google News 搜索 RSS、BBC、CNBC、Telegram 全部返回 HTTP 200（Reddit 返回 403，需靠 `.env` 的 `REDDIT_SESSION` + Playwright）。
- **部署路径**：`/home/yexin/Horizon`（检出分支 `feat/three-domain-preclassify`，服务器版 `data/config.json` 中 `network.proxy` 已切换为 `http://127.0.0.1:7890`）。

---

## 六、后续待办（新会话或下一阶段）

1. **在 `192.168.1.100` 完成运行环境初始化**：安装依赖（Docker 镜像或 `uv`/venv + Playwright Chromium）并试跑一次 `--mode agent` 验证全源抓取。
2. **启用 WeChat 推送**：在服务器 `data/config.json` 中开启 `wechat.enabled: true`，执行微信 CLI 扫码登录并保存 `data/wechat_session.json`。
3. **启动局域网静态归档网页服务**：用 Nginx（或 Docker `nginx:alpine`）挂载 `/home/yexin/Horizon/data/archive` 到固定端口（如 `http://192.168.1.100:8088`），局域网手机/电脑随时查阅与检索历史日报。
4. **配置每日定时任务**：通过 `cron` 或 `systemd timer` 设定每日清晨（如 `06:30`）运行 `--mode api` 自动生成日报、更新归档网页并推送微信。
