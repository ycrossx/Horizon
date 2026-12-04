# Horizon 信息源打通与抓取调优交接文档

- **交接日期**：2026-12-04
- **当前阶段**：已完成信息源全链路打通与原始抓取正文优化（跳过 AI 阶段），待进入 **AI 聚合与 Profile 规则定制阶段**。

---

## 一、当前各信息源状态总览

最新一次零账号风险全源实测（`--dump-items --hours 72`，共 **187 条**）产物：
- HTML 预览：[items-20261204-102624.html](file:///E:/workspace/Horizon/output/items-20261204-102624.html)
- JSONL 数据：[items-20261204-102624.jsonl](file:///E:/workspace/Horizon/output/items-20261204-102624.jsonl)

| 信息源 | 当前状态 | 72h 实测条数 | 说明 |
| :--- | :--- | :---: | :--- |
| **GitHub** | ✅ 已启用 | 16 | 已改造为仅抓取 `https://github.com/trending`（daily），并发提取仓库 README 前 2000 字符作为详细介绍 |
| **Hacker News** | ✅ 已启用 | 14 | 已接入 `TrafilaturaExtractor` 并发提取外链文章正文，输出为「正文 + Top Comments」 |
| **RSS Feeds** | ✅ 已启用 | 67 | 共 13 个源（含 Simon Willison、vLLM Blog、Sean Goedecke、CNBC Finance、量子位、InfoQ 中文，以及新增的 Interconnects、Karpathy、Sam Altman、OpenAI News、Google DeepMind、Anthropic Engineering/News），全部开启 `content_extractor: "trafilatura"`；HTML 预览中已隐藏冗长的 `tags` 标签 |
| **Reddit** | ✅ 已启用 | 30 | 5 个板块均设为 `sort: "new"`（`LocalLLaMA`、`MachineLearning`、`AI_Agents`、`singularity`、`artificial`）+ `u/iamthatis`；通过 `.env` 的 `REDDIT_SESSION` + Playwright 访问 `old.reddit.com` 绕过未登录风控，并对非自帖外链接入 `TrafilaturaExtractor` 正文提取 |
| **Telegram** | ✅ 已启用 | 20 | 精简为高信噪比频道 `@solidot`(10) + `@zaihuapd`(10)；已剔除 `@sspai`、`@tnews365`、`@NewlearnerChannel` |
| **GDELT** | ✅ 已启用 | 25 | 已增加 HTTP 429 退避重试（默认等待 6 秒，最多重试 2 次） |
| **Google News** | ✅ 已启用 | 15 | 已通过 Playwright 解码 `news.google.com/rss/articles/...` 真实跳转 URL 并用 `trafilatura` 提取原文正文（`max_results: 15`） |
| **Twitter / X** | ⏸️ 已关闭 | - | Playwright 模式已修复（透传 `config.network.proxy`、补充 `data/x_cookies_1.json`、重写 `_extract_dom_tweets` 兼容 X 新版 DOM + Snowflake ID 时间解码），实测可抓取；因单主号 Cookie 扫描存在风控风险，用户确认先设为 `enabled: false`，改由 RSS 追踪相关研究者与实验室 |
| **OpenBB** | ⏸️ 已关闭 | - | 已安装 `openbb` 等可选依赖，但实测 `yfinance` 上游接口报错不可用，且 `Tiingo`（`TIINGO_TOKEN`）与 `FMP`（`FMP_API_KEY`）免费档均限制 News API 访问权限，用户确认设为 `enabled: false` |

---

## 二、代码与环境改动清单（未执行 `git commit`）

### 代码改动
- [src/models.py](file:///E:/workspace/Horizon/src/models.py)：`GitHubSourceConfig` 新增 `trending` 支持字段（`language`、`since`、`fetch_limit`）。
- [src/scrapers/github.py](file:///E:/workspace/Horizon/src/scrapers/github.py)：新增 `_fetch_trending` 与 `_enrich_trending_readmes`。
- [src/scrapers/hackernews.py](file:///E:/workspace/Horizon/src/scrapers/hackernews.py)：新增 `_fetch_article_text`（`TrafilaturaExtractor` 提取外链正文）。
- [src/scrapers/reddit.py](file:///E:/workspace/Horizon/src/scrapers/reddit.py)：新增 OAuth2 支持（`REDDIT_CLIENT_ID`/`REDDIT_CLIENT_SECRET`）、`REDDIT_SESSION` + Playwright 访问 `old.reddit.com` 支持，以及 `_fetch_article_text` 外链正文提取。
- [src/scrapers/gdelt.py](file:///E:/workspace/Horizon/src/scrapers/gdelt.py)：新增 429 频控退避重试。
- [src/scrapers/google_news.py](file:///E:/workspace/Horizon/src/scrapers/google_news.py)：新增 Playwright 跳转解码真实 URL 与 `trafilatura` 正文提取。
- [src/scrapers/twitter_playwright.py](file:///E:/workspace/Horizon/src/scrapers/twitter_playwright.py)：支持显式传入 `proxy`，重写 `_extract_dom_tweets`（基于 `a[href*="/status/"]` + Snowflake ID 解码时间），并在无新推文时继续滚动排查置顶旧推文。
- [src/orchestrator.py](file:///E:/workspace/Horizon/src/orchestrator.py)：将 `self.http_proxy` 透传给 `RedditScraper`、`TwitterPlaywrightScraper`、`GoogleNewsScraper`。
- [src/item_dump.py](file:///E:/workspace/Horizon/src/item_dump.py)：`_META_SKIP` 加入 `"tags"`，隐藏 HTML 预览中冗长的文章标签胶囊。

### 环境与配置（均在 `.gitignore` 中）
- [data/config.json](file:///E:/workspace/Horizon/data/config.json)：已按上述方案更新所有源与代理配置（`http://127.0.0.1:7888`）。
- [.env](file:///E:/workspace/Horizon/.env)：已初始化并填入 `REDDIT_SESSION`、`TIINGO_TOKEN`、`FMP_API_KEY`；**AI API Key 与 `GITHUB_TOKEN` 暂为空**。
- [data/x_cookies_1.json](file:///E:/workspace/Horizon/data/x_cookies_1.json)：已保存完整 X Cookie（当前 `twitter.enabled` 为 `false`）。
- `.venv`：已通过 `uv sync --extra openbb --extra twitter --extra dev` 安装完整依赖及 Playwright Chromium。

---

## 三、测试验证状态

- `tests/test_reddit.py`、`tests/test_gdelt.py`、`tests/test_twitter_playwright.py`、`tests/test_openbb_scraper.py`：**77 passed**（在最后一次 `reddit.py` 与 `gdelt.py` 改动后运行）。
- `tests/test_github_events.py`、`tests/test_hackernews_text.py`、`tests/test_hackernews_visibility.py`、`tests/test_reddit.py`、`tests/test_google_news.py`、`tests/test_rss.py`：**97 passed**（`3.15s`）。
- `tests/test_twitter_playwright.py` 在 Snowflake DOM 改造后单独重跑：**4 passed**。

---

## 四、下一步待办（新会话接续）

1. **确定聚合与筛选规则**：用户查看 [items-20261204-102624.html](file:///E:/workspace/Horizon/output/items-20261204-102624.html) 后，确认各源内容的保留/过滤偏好，调整 `profiles/`（如 `tech-news`、`tech-blog`、`finance-news`）的评分标准、阈值及去重/配额设置。
2. **接入 AI 模型并跑通完整日报**：引导用户在 [.env](file:///E:/workspace/Horizon/.env) 配置可用的 AI API Key（并核对 [config.json](file:///E:/workspace/Horizon/data/config.json) 中的 `ai.provider` / `ai.model`），运行完整流程 `.venv\Scripts\python.exe -m src.main` 验证最终生成的日报效果。
3. **代码提交**：待用户验收满意后，再经用户明确同意执行 `git commit`。
