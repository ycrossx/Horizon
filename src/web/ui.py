"""Horizon 家庭服务器 Web 控制台前端页面（零 CDN 依赖，暗/亮双主题）。"""

from __future__ import annotations


def render_login_html() -> str:
    """渲染登录页面。"""
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Horizon 控制台登录</title>
<style>
  :root {
    --bg: #0b0f17;
    --card: #131a26;
    --border: #243045;
    --text: #e6edf7;
    --muted: #8ea0ba;
    --accent: #4f8cff;
    --accent-hover: #3b77eb;
    --danger: #ff6b6b;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    background: radial-gradient(circle at top, #152238 0%, var(--bg) 60%);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    padding: 20px;
  }
  .card {
    width: 100%;
    max-width: 390px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 32px 28px;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
  }
  .brand {
    font-size: 22px;
    font-weight: 700;
    letter-spacing: 0.3px;
    margin: 0 0 6px;
  }
  .subtitle {
    margin: 0 0 24px;
    color: var(--muted);
    font-size: 13px;
  }
  label {
    display: block;
    font-size: 13px;
    color: var(--muted);
    margin-bottom: 8px;
  }
  input[type="password"] {
    width: 100%;
    padding: 11px 14px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: #0d131d;
    color: var(--text);
    font-size: 15px;
    outline: none;
  }
  input[type="password"]:focus {
    border-color: var(--accent);
  }
  button {
    margin-top: 18px;
    width: 100%;
    padding: 11px 16px;
    border: none;
    border-radius: 10px;
    background: var(--accent);
    color: #fff;
    font-size: 15px;
    font-weight: 600;
    cursor: pointer;
  }
  button:hover { background: var(--accent-hover); }
  button:disabled { opacity: 0.6; cursor: wait; }
  .error {
    margin-top: 14px;
    color: var(--danger);
    font-size: 13px;
    min-height: 18px;
  }
</style>
</head>
<body>
  <div class="card">
    <h1 class="brand">Horizon Home Console</h1>
    <p class="subtitle">请输入家庭服务器访问密码（HORIZON_WEB_PASSWORD）</p>
    <form id="login-form">
      <label for="password">访问密码</label>
      <input id="password" type="password" autocomplete="current-password" required autofocus />
      <button id="submit-btn" type="submit">进入控制台</button>
      <div id="err" class="error"></div>
    </form>
  </div>
<script>
const form = document.getElementById('login-form');
const pwd = document.getElementById('password');
const btn = document.getElementById('submit-btn');
const err = document.getElementById('err');

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  err.textContent = '';
  btn.disabled = true;
  try {
    const resp = await fetch('/api/auth/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({password: pwd.value})
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      err.textContent = data.error || '登录失败';
      return;
    }
    window.location.href = '/';
  } catch (ex) {
    err.textContent = '网络请求失败，请检查服务是否在线';
  } finally {
    btn.disabled = false;
  }
});
</script>
</body>
</html>"""


def render_console_html() -> str:
    """渲染主控制台单页应用（5 个功能 Tab）。"""
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Horizon 家庭服务控制台</title>
<style>
  :root {
    --bg: #0b0f17;
    --surface: #121926;
    --surface-2: #182234;
    --border: #25324a;
    --text: #e7eef8;
    --muted: #8fa2be;
    --accent: #4f8cff;
    --accent-soft: rgba(79, 140, 255, 0.14);
    --ok: #22c55e;
    --warn: #f59e0b;
    --danger: #ef4444;
    --radius: 12px;
  }
  [data-theme="light"] {
    --bg: #f4f6fb;
    --surface: #ffffff;
    --surface-2: #f8fafc;
    --border: #dde4ef;
    --text: #141c2b;
    --muted: #5a6a82;
    --accent: #2563eb;
    --accent-soft: rgba(37, 99, 235, 0.1);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    line-height: 1.5;
  }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }

  .topbar {
    position: sticky;
    top: 0;
    z-index: 20;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 0 20px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    min-height: 58px;
    flex-wrap: wrap;
  }
  .brand {
    font-weight: 700;
    font-size: 17px;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .tabs {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
  }
  .tab-btn {
    background: transparent;
    border: 1px solid transparent;
    color: var(--muted);
    padding: 8px 13px;
    border-radius: 8px;
    cursor: pointer;
    font-size: 14px;
    font-weight: 500;
  }
  .tab-btn:hover { color: var(--text); background: var(--surface-2); }
  .tab-btn.active {
    color: var(--accent);
    background: var(--accent-soft);
    border-color: rgba(79, 140, 255, 0.35);
  }
  .actions { display: flex; gap: 8px; align-items: center; }

  .btn {
    background: var(--surface-2);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 7px 13px;
    border-radius: 8px;
    font-size: 13px;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .btn:hover { border-color: var(--accent); }
  .btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
  .btn-primary:hover { opacity: 0.92; }
  .btn-danger { border-color: rgba(239, 68, 68, 0.5); color: var(--danger); }
  .btn-sm { padding: 4px 10px; font-size: 12px; }
  .btn:disabled { opacity: 0.55; cursor: wait; }

  .container {
    max-width: 1240px;
    margin: 0 auto;
    padding: 22px 20px 60px;
  }
  .panel { display: none; }
  .panel.active { display: block; }

  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 18px 20px;
    margin-bottom: 16px;
  }
  .card-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 14px;
  }
  .card-title { margin: 0; font-size: 16px; font-weight: 600; }
  .muted { color: var(--muted); font-size: 13px; }

  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }
  .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }

  .stat-box {
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
  }
  .stat-label { font-size: 12px; color: var(--muted); }
  .stat-value { font-size: 22px; font-weight: 700; margin-top: 4px; }

  .badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    border: 1px solid transparent;
  }
  .badge-new { background: rgba(34, 197, 94, 0.16); color: var(--ok); border-color: rgba(34, 197, 94, 0.35); }
  .badge-up { background: rgba(79, 140, 255, 0.16); color: var(--accent); border-color: rgba(79, 140, 255, 0.35); }
  .badge-down { background: rgba(245, 158, 11, 0.16); color: var(--warn); border-color: rgba(245, 158, 11, 0.35); }
  .badge-same { background: var(--surface-2); color: var(--muted); border-color: var(--border); }
  .badge-fail { background: rgba(239, 68, 68, 0.16); color: var(--danger); border-color: rgba(239, 68, 68, 0.35); }

  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 10px 10px; border-bottom: 1px solid var(--border); vertical-align: middle; }
  th { color: var(--muted); font-weight: 600; font-size: 12px; }

  .field { margin-bottom: 12px; }
  .field label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 5px; }
  .field input[type="text"],
  .field input[type="number"],
  .field input[type="password"],
  .field select {
    width: 100%;
    padding: 8px 11px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--text);
    font-size: 13px;
  }

  .tracker-item {
    display: flex;
    gap: 14px;
    padding: 14px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--surface-2);
    margin-bottom: 10px;
    align-items: flex-start;
  }
  .rank-num {
    min-width: 34px;
    height: 34px;
    border-radius: 8px;
    background: var(--accent-soft);
    color: var(--accent);
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 14px;
  }
  .tag {
    display: inline-block;
    font-size: 11px;
    padding: 2px 7px;
    border-radius: 6px;
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--muted);
    margin-right: 5px;
    margin-top: 4px;
  }
  .readme-box {
    margin-top: 8px;
    padding: 10px 12px;
    border-radius: 8px;
    background: var(--surface);
    border: 1px solid var(--border);
    font-size: 13px;
    color: var(--text);
    white-space: pre-line;
  }
  .highlights-list {
    margin: 8px 0 0;
    padding-left: 18px;
    font-size: 13px;
    color: var(--text);
  }
  .highlights-list li {
    margin-bottom: 3px;
  }
  .meta-line {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    margin-top: 6px;
    font-size: 12px;
    color: var(--muted);
  }
  .preview-frame {
    width: 100%;
    height: 68vh;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: #fff;
  }
  .toast {
    position: fixed;
    right: 20px;
    bottom: 20px;
    background: var(--surface);
    border: 1px solid var(--accent);
    color: var(--text);
    padding: 11px 16px;
    border-radius: 10px;
    box-shadow: 0 12px 30px rgba(0,0,0,0.35);
    display: none;
    z-index: 50;
    font-size: 13px;
  }
  .toggle-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface-2);
    margin-bottom: 8px;
    gap: 10px;
  }
  .prompt-layout {
    display: grid;
    grid-template-columns: 280px 1fr;
    gap: 16px;
    align-items: start;
  }
  @media (max-width: 820px) {
    .prompt-layout { grid-template-columns: 1fr; }
  }
  .prompt-nav {
    max-height: 70vh;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--surface-2);
    padding: 10px;
  }
  .prompt-group-title {
    font-size: 11px;
    font-weight: 700;
    color: var(--muted);
    margin: 10px 6px 5px;
    text-transform: uppercase;
  }
  .prompt-nav-item {
    width: 100%;
    text-align: left;
    background: transparent;
    border: 1px solid transparent;
    color: var(--text);
    padding: 7px 9px;
    border-radius: 7px;
    cursor: pointer;
    font-size: 13px;
    margin-bottom: 3px;
  }
  .prompt-nav-item:hover { background: var(--surface); }
  .prompt-nav-item.active {
    background: var(--accent-soft);
    color: var(--accent);
    border-color: rgba(79, 140, 255, 0.35);
    font-weight: 600;
  }
  .prompt-editor {
    width: 100%;
    min-height: 60vh;
    padding: 14px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--text);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Courier New", monospace;
    font-size: 13px;
    line-height: 1.65;
    resize: vertical;
  }
</style>
</head>
<body>
  <header class="topbar">
    <div class="brand">Horizon 家庭控制台</div>
    <nav class="tabs">
      <button class="tab-btn active" data-tab="archives">日报归档</button>
      <button class="tab-btn" data-tab="github">GitHub Top N</button>
      <button class="tab-btn" data-tab="product-hunt">Product Hunt Top N</button>
      <button class="tab-btn" data-tab="starter-story">Starter Story Top N</button>
      <button class="tab-btn" data-tab="health">失效源诊断</button>
      <button class="tab-btn" data-tab="prompts">Prompt 管理</button>
      <button class="tab-btn" data-tab="settings">系统设置</button>
    </nav>
    <div class="actions">
      <button class="btn btn-sm" id="theme-btn">切换主题</button>
      <button class="btn btn-sm btn-danger" id="logout-btn">退出登录</button>
    </div>
  </header>

  <main class="container">
    <!-- Tab 1: 日报归档与下载 -->
    <section id="panel-archives" class="panel active">
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">周报与月报（二次蒸馏总结）</h2>
            <div class="muted">基于同期精选日报单次 LLM 蒸馏，合并跨日主线；支持打包下载同期全部文档供外部 Agent 分析</div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button class="btn btn-primary btn-sm" id="gen-weekly-btn" onclick="generatePeriodic('weekly')">生成本周总结</button>
            <button class="btn btn-sm" id="gen-monthly-btn" onclick="generatePeriodic('monthly')">生成本月总结</button>
          </div>
        </div>
        <div id="periodic-list" class="muted">加载中...</div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">每日日报归档与产物下载</h2>
            <div class="muted">在线浏览精选日报与全量原始池，支持单文件下载或整期 ZIP 打包</div>
          </div>
          <div style="display:flex;gap:8px;">
            <a id="archive-index-link" class="btn btn-sm" href="/archive/index.html" target="_blank" style="display:none;">打开历史索引页</a>
            <button class="btn btn-sm" onclick="loadArchives()">刷新列表</button>
          </div>
        </div>
        <div id="archives-list" class="muted">加载中...</div>
      </div>
      <div id="preview-card" class="card" style="display:none;">
        <div class="card-header">
          <h3 id="preview-title" class="card-title">在线预览</h3>
          <div style="display:flex;gap:8px;">
            <a id="preview-external" class="btn btn-sm" href="#" target="_blank">新标签页打开</a>
            <button class="btn btn-sm" onclick="closePreview()">关闭预览</button>
          </div>
        </div>
        <iframe id="preview-iframe" class="preview-frame"></iframe>
      </div>
    </section>

    <!-- Tab 2: GitHub Top N -->
    <section id="panel-github" class="panel">
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">GitHub Top N 独立追踪（无 LLM 总结）</h2>
            <div id="github-meta" class="muted">加载中...</div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <button class="btn btn-primary" id="github-scan-btn" onclick="scanTracker('github')">立即扫描 GitHub</button>
          </div>
        </div>
        <div id="github-list" class="muted">加载中...</div>
      </div>
    </section>

    <!-- Tab 2.5: Product Hunt Top N -->
    <section id="panel-product-hunt" class="panel">
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Product Hunt Top N 独立追踪（无 LLM 总结）</h2>
            <div id="product-hunt-meta" class="muted">加载中...</div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <button class="btn btn-primary" id="product-hunt-scan-btn" onclick="scanTracker('product-hunt')">立即扫描 Product Hunt</button>
          </div>
        </div>
        <div id="product-hunt-list" class="muted">加载中...</div>
      </div>
    </section>

    <!-- Tab 3: Starter Story Top N -->
    <section id="panel-starter-story" class="panel">
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Starter Story Top N 独立追踪（公开 RSS · 无 LLM）</h2>
            <div id="starter-story-meta" class="muted">加载中...</div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <button class="btn btn-primary" id="starter-story-scan-btn" onclick="scanTracker('starter-story')">立即扫描 RSS</button>
          </div>
        </div>
        <div id="starter-story-list" class="muted">加载中...</div>
      </div>
    </section>

    <!-- Tab 4: 失效源诊断 -->
    <section id="panel-health" class="panel">
      <div class="grid-3" id="health-stats" style="margin-bottom:16px;"></div>
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">最近一次扫描异常</h2>
          <button class="btn btn-sm" onclick="loadHealth()">刷新诊断</button>
        </div>
        <div id="health-latest" class="muted">加载中...</div>
      </div>
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">历史连续失败排行</h2>
          <span class="muted">按当前连续失败次数降序排列，可直接一键禁用失效源</span>
        </div>
        <div id="health-ranking" class="muted">加载中...</div>
      </div>
    </section>

    <!-- Tab 4.5: Prompt 在线管理 -->
    <section id="panel-prompts" class="panel">
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Prompt 在线编辑器</h2>
            <div class="muted">直接修改各板块的分类/评分/富化规则、全局去重及周报/月报 Prompt，保存前自动备份旧版，下次扫描立即生效</div>
          </div>
          <div style="display:flex;gap:8px;">
            <button class="btn btn-sm" id="prompt-restore-btn" onclick="restoreCurrentPrompt()" disabled>恢复上一版本</button>
            <button class="btn btn-primary btn-sm" id="prompt-save-btn" onclick="saveCurrentPrompt()" disabled>保存 Prompt (Ctrl+S)</button>
          </div>
        </div>
        <div class="prompt-layout">
          <div id="prompt-nav" class="prompt-nav muted">加载中...</div>
          <div>
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
              <strong id="prompt-current-id" class="muted">请从左侧选择一个 Prompt</strong>
              <span id="prompt-char-count" class="muted" style="font-size:12px;"></span>
            </div>
            <textarea id="prompt-editor" class="prompt-editor" placeholder="选择左侧任意 Prompt 开始编辑..." disabled></textarea>
          </div>
        </div>
      </div>
    </section>

    <!-- Tab 5: 系统设置 -->
    <section id="panel-settings" class="panel">
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">每日新闻全量扫描</h2>
            <div id="daily-scan-meta" class="muted">手动触发一次完整日报抓取、AI 评分富化、原始池归档与健康诊断</div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <span id="daily-scan-badge" class="badge badge-same">空闲</span>
            <button class="btn btn-primary" id="daily-scan-btn" onclick="startDailyScan()">立即开始每日扫描</button>
          </div>
        </div>
        <details id="daily-scan-log-wrap">
          <summary class="muted" style="cursor:pointer;font-size:12px;">查看最近扫描日志</summary>
          <pre id="daily-scan-log" style="margin-top:10px;padding:12px;border-radius:8px;background:var(--surface-2);border:1px solid var(--border);font-size:12px;max-height:280px;overflow:auto;white-space:pre-wrap;">暂无日志</pre>
        </details>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">可视化配置中心</h2>
            <div class="muted">常规参数写入 data/config.json，追踪器参数写入 data/trackers/config.json，API Key 严格隔离写入 .env</div>
          </div>
          <button class="btn btn-primary" id="save-config-btn" onclick="saveConfig()">保存全部修改</button>
        </div>
        <div id="settings-body" class="muted">加载中...</div>
      </div>
    </section>
  </main>

  <div id="toast" class="toast"></div>

<script>
let currentConfig = null;
let clearedSecrets = new Set();

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function showToast(msg, isError=false) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.style.borderColor = isError ? 'var(--danger)' : 'var(--accent)';
  t.style.display = 'block';
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => { t.style.display = 'none'; }, 3500);
}

async function apiFetch(url, options={}) {
  const resp = await fetch(url, options);
  if (resp.status === 401) {
    window.location.href = '/login';
    throw new Error('未登录');
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || ('请求失败: ' + resp.status));
  return data;
}

// 主题切换
const savedTheme = localStorage.getItem('horizon_web_theme') || 'dark';
document.documentElement.setAttribute('data-theme', savedTheme);
document.getElementById('theme-btn').onclick = () => {
  const cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', cur);
  localStorage.setItem('horizon_web_theme', cur);
};

document.getElementById('logout-btn').onclick = async () => {
  await fetch('/api/auth/logout', {method: 'POST'});
  window.location.href = '/login';
};

// Tab 切换
document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    const tab = btn.dataset.tab;
    document.getElementById('panel-' + tab).classList.add('active');
    if (tab === 'archives') loadArchives();
    if (tab === 'github') loadTracker('github');
    if (tab === 'product-hunt') loadTracker('product-hunt');
    if (tab === 'starter-story') loadTracker('starter-story');
    if (tab === 'health') loadHealth();
    if (tab === 'prompts') loadPromptsList();
    if (tab === 'settings') { loadConfig(); pollDailyScanStatus(); }
  };
});

let dailyScanTimer = null;

async function pollDailyScanStatus() {
  try {
    const st = await apiFetch('/api/scan/daily/status');
    const badge = document.getElementById('daily-scan-badge');
    const btn = document.getElementById('daily-scan-btn');
    const meta = document.getElementById('daily-scan-meta');
    const logEl = document.getElementById('daily-scan-log');

    if (st.status === 'running') {
      badge.className = 'badge badge-up';
      badge.textContent = '运行中';
      btn.disabled = true;
      btn.textContent = '扫描进行中...';
      meta.textContent = `开始于 ${st.started_at || '-'}（后台运行，可自由切换页面）`;
      document.getElementById('daily-scan-log-wrap').open = true;
      clearTimeout(dailyScanTimer);
      dailyScanTimer = setTimeout(pollDailyScanStatus, 3000);
    } else if (st.status === 'success') {
      badge.className = 'badge badge-new';
      badge.textContent = '上次成功';
      btn.disabled = false;
      btn.textContent = '立即开始每日扫描';
      meta.textContent = `最近完成于 ${st.finished_at || '-'}（可前往「日报归档」查看结果）`;
    } else if (st.status === 'failed') {
      badge.className = 'badge badge-fail';
      badge.textContent = '上次失败';
      btn.disabled = false;
      btn.textContent = '重新开始每日扫描';
      meta.textContent = `失败原因：${st.error || '请展开日志查看'}`;
    } else {
      badge.className = 'badge badge-same';
      badge.textContent = '空闲';
      btn.disabled = false;
      btn.textContent = '立即开始每日扫描';
    }
    if (st.log_tail) {
      logEl.textContent = st.log_tail;
      logEl.scrollTop = logEl.scrollHeight;
    }
  } catch (e) {
    // 忽略轮询偶发错误
  }
}

async function startDailyScan() {
  const btn = document.getElementById('daily-scan-btn');
  btn.disabled = true;
  try {
    await apiFetch('/api/scan/daily', {method: 'POST'});
    showToast('已启动后台每日扫描，下方日志将实时更新');
    document.getElementById('daily-scan-log-wrap').open = true;
    await pollDailyScanStatus();
  } catch (e) {
    showToast(e.message, true);
    btn.disabled = false;
  }
}

// 1. 日报归档与周/月报
async function loadArchives() {
  const el = document.getElementById('archives-list');
  const pEl = document.getElementById('periodic-list');
  try {
    const data = await apiFetch('/api/archives');
    document.getElementById('archive-index-link').style.display = data.has_index ? 'inline-flex' : 'none';

    const periodic = data.periodic || [];
    if (!periodic.length) {
      pEl.innerHTML = '<div class="muted">暂无周报或月报，点击右上角按钮可基于已有日报立即生成。</div>';
    } else {
      pEl.innerHTML = '<table><thead><tr><th>类型</th><th>周期</th><th>在线浏览</th><th>单文件下载</th><th>整周期打包（含同期日报）</th></tr></thead><tbody>' +
        periodic.map(r => {
          const badge = r.period === 'weekly'
            ? '<span class="badge badge-up">周报</span>'
            : '<span class="badge badge-new">月报</span>';
          const viewBtn = r.html_file
            ? `<button class="btn btn-sm" onclick="openPreview('${esc(r.html_file)}')">在线阅读</button>`
            : '<span class="muted">-</span>';
          const dls = [
            `<a class="btn btn-sm" href="/api/download/file?kind=summary&name=${encodeURIComponent(r.md_file)}">MD</a>`,
            r.html_file ? `<a class="btn btn-sm" href="/api/download/file?kind=archive&name=${encodeURIComponent(r.html_file)}">HTML</a>` : ''
          ].filter(Boolean).join('');
          return `<tr>
            <td>${badge}</td>
            <td><strong>${esc(r.period_id)}</strong> <span class="muted">(${esc(r.language)})</span></td>
            <td>${viewBtn}</td>
            <td><div style="display:flex;gap:6px;">${dls}</div></td>
            <td><a class="btn btn-sm btn-primary" href="/api/download/period-zip/${encodeURIComponent(r.period_key)}">下载整周期 ZIP</a></td>
          </tr>`;
        }).join('') + '</tbody></table>';
    }

    if (!data.issues || !data.issues.length) {
      el.innerHTML = '<div class="muted">暂无归档日报，请先运行一次 Horizon 生成日报。</div>';
      return;
    }
    let html = '<table><thead><tr><th>日期</th><th>在线浏览</th><th>单文件下载</th><th>整期打包</th></tr></thead><tbody>';
    for (const issue of data.issues) {
      const views = [];
      for (const f of issue.md_files) {
        views.push(`<button class="btn btn-sm btn-primary" onclick="openMdPreview('${esc(f)}')">完整总结(在线看)</button>`);
      }
      for (const f of issue.html_files) {
        views.push(`<button class="btn btn-sm" onclick="openPreview('${esc(f)}')">交互卡片版</button>`);
      }
      if (issue.raw_html) {
        views.push(`<button class="btn btn-sm" onclick="openPreview('${esc(issue.raw_html)}')">全量原始池</button>`);
      }
      const dls = [];
      for (const f of issue.md_files) {
        dls.push(`<a class="btn btn-sm" href="/api/download/file?kind=summary&name=${encodeURIComponent(f)}">MD</a>`);
      }
      for (const f of issue.html_files) {
        dls.push(`<a class="btn btn-sm" href="/api/download/file?kind=archive&name=${encodeURIComponent(f)}">HTML</a>`);
      }
      if (issue.raw_html) {
        dls.push(`<a class="btn btn-sm" href="/api/download/file?kind=archive&name=${encodeURIComponent(issue.raw_html)}">Raw HTML</a>`);
      }
      for (const f of issue.jsonl_files) {
        dls.push(`<a class="btn btn-sm" href="/api/download/file?kind=summary&name=${encodeURIComponent(f)}">JSONL</a>`);
      }
      html += `<tr>
        <td><strong>${esc(issue.date)}</strong></td>
        <td style="display:flex;gap:6px;flex-wrap:wrap;">${views.join('') || '<span class="muted">无</span>'}</td>
        <td><div style="display:flex;gap:6px;flex-wrap:wrap;">${dls.join('') || '<span class="muted">无</span>'}</div></td>
        <td><a class="btn btn-sm btn-primary" href="/api/download/zip/${encodeURIComponent(issue.date)}">下载 ZIP</a></td>
      </tr>`;
    }
    html += '</tbody></table>';
    el.innerHTML = html;
  } catch (e) {
    el.innerHTML = `<div style="color:var(--danger)">${esc(e.message)}</div>`;
  }
}

function openPreview(filename) {
  const url = '/archive/' + encodeURIComponent(filename);
  document.getElementById('preview-title').textContent = '预览：' + filename;
  document.getElementById('preview-external').href = url;
  document.getElementById('preview-iframe').src = url;
  document.getElementById('preview-card').style.display = 'block';
}
function openMdPreview(filename) {
  const url = '/preview/md/' + encodeURIComponent(filename);
  document.getElementById('preview-title').textContent = '完整 AI 总结：' + filename;
  document.getElementById('preview-external').href = url;
  document.getElementById('preview-iframe').src = url;
  document.getElementById('preview-card').style.display = 'block';
}
function closePreview() {
  document.getElementById('preview-iframe').src = 'about:blank';
  document.getElementById('preview-card').style.display = 'none';
}

async function generatePeriodic(period) {
  const btn = document.getElementById(period === 'weekly' ? 'gen-weekly-btn' : 'gen-monthly-btn');
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = '生成中...';
  try {
    const res = await apiFetch('/api/periodic/generate', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({period})
    });
    showToast(`已生成 ${res.result.period_id} 总结（基于 ${res.result.source_count} 份文档）`);
    await loadArchives();
  } catch (e) {
    showToast(e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

// 2 & 3. 独立追踪器
function renderStatusBadge(item) {
  if (item.status === 'new') return '<span class="badge badge-new">NEW 新上榜</span>';
  if (item.status === 'up') return `<span class="badge badge-up">↑ +${item.rank_delta}</span>`;
  if (item.status === 'down') return `<span class="badge badge-down">↓ ${item.rank_delta}</span>`;
  return '<span class="badge badge-same">持平</span>';
}

function renderTrackerSnapshot(name, cfg, snap) {
  const metaEl = document.getElementById(name + '-meta');
  const listEl = document.getElementById(name + '-list');
  if (!snap) {
    metaEl.textContent = `当前配置 Top ${cfg.top_n} · 尚未执行过扫描`;
    listEl.innerHTML = '<div class="muted">点击右上角「立即扫描」获取最新榜单快照（不消耗任何 LLM Token）。</div>';
    return;
  }
  metaEl.textContent = `配置 Top ${cfg.top_n} · 共 ${snap.item_count} 条 · 新上榜 ${snap.new_count} 条 · 更新于 ${snap.updated_at}`;
  if (!snap.items || !snap.items.length) {
    listEl.innerHTML = '<div class="muted">本次扫描未获取到条目。</div>';
    return;
  }
  listEl.innerHTML = snap.items.map((it, idx) => {
    const m = it.metrics || {};
    const extraParts = name === 'github'
      ? [
          m.language ? `语言: ${m.language}` : '',
          m.stars != null ? `★ ${m.stars.toLocaleString()}` : (m.stars_text ? `★ ${m.stars_text}` : ''),
          m.stars_today || '',
          m.forks != null ? `Forks: ${m.forks.toLocaleString()}` : '',
          m.license ? `协议: ${m.license}` : '',
          m.created_at ? `创建: ${String(m.created_at).slice(0, 7)}` : '',
          it.updated_at ? `更新: ${String(it.updated_at).slice(0, 10)}` : ''
        ].filter(Boolean)
      : name === 'product-hunt'
      ? [
          m.votes != null ? `▲ ${m.votes.toLocaleString()} Upvotes` : '',
          m.comments != null ? `💬 ${m.comments}` : '',
          it.author ? `Maker: ${it.author}` : '',
          it.source_label || '',
          it.published_at ? String(it.published_at).slice(0, 16).replace('T', ' ') : ''
        ].filter(Boolean)
      : [
          it.source_label || '',
          it.published_at ? String(it.published_at).slice(0, 16).replace('T', ' ') : ''
        ].filter(Boolean);
    const homepageLink = ((name === 'github' || name === 'product-hunt') && it.homepage)
      ? `<a href="${esc(it.homepage)}" target="_blank" rel="noopener">官网 / Demo ↗</a>`
      : '';
    const highlights = (it.highlights && it.highlights.length)
      ? `<ul class="highlights-list">${it.highlights.map(h => `<li>${esc(h)}</li>`).join('')}</ul>`
      : '';
    let readmeHtml = '';
    if (it.readme_intro) {
      const fullText = String(it.readme_intro);
      if (fullText.length > 240) {
        const shortText = fullText.slice(0, 240) + '...';
        const boxId = `readme-${name}-${idx}`;
        readmeHtml = `<div class="readme-box">
          <div id="${boxId}-short">${esc(shortText)} <a href="javascript:void(0)" onclick="toggleReadme('${boxId}')">展开全文</a></div>
          <div id="${boxId}-full" style="display:none;">${esc(fullText)} <a href="javascript:void(0)" onclick="toggleReadme('${boxId}')">收起</a></div>
        </div>`;
      } else {
        readmeHtml = `<div class="readme-box">${esc(fullText)}</div>`;
      }
    }
    const tags = (it.tags || []).map(t => `<span class="tag">${esc(t)}</span>`).join('');
    return `<div class="tracker-item">
      <div class="rank-num">#${it.rank}</div>
      <div style="flex:1;min-width:0;">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <a href="${esc(it.url)}" target="_blank" rel="noopener" style="font-weight:600;font-size:15px;">${esc(it.title)}</a>
          ${renderStatusBadge(it)}
          ${homepageLink}
        </div>
        ${it.description ? `<div style="margin-top:4px;font-size:14px;">${esc(it.description)}</div>` : ''}
        <div class="meta-line">${extraParts.map(p => `<span>${esc(p)}</span>`).join('')}</div>
        ${highlights}
        ${readmeHtml}
        ${tags ? `<div style="margin-top:6px;">${tags}</div>` : ''}
      </div>
    </div>`;
  }).join('');
}

function toggleReadme(boxId) {
  const s = document.getElementById(boxId + '-short');
  const f = document.getElementById(boxId + '-full');
  if (!s || !f) return;
  const showingShort = s.style.display !== 'none';
  s.style.display = showingShort ? 'none' : 'block';
  f.style.display = showingShort ? 'block' : 'none';
}

async function loadTracker(name) {
  try {
    const data = await apiFetch('/api/trackers/' + name);
    renderTrackerSnapshot(name, data.config, data.snapshot);
  } catch (e) {
    document.getElementById(name + '-list').innerHTML = `<div style="color:var(--danger)">${esc(e.message)}</div>`;
  }
}

async function scanTracker(name) {
  const btn = document.getElementById(name + '-scan-btn');
  btn.disabled = true;
  const orig = btn.textContent;
  btn.textContent = '扫描中...';
  try {
    await apiFetch('/api/trackers/' + name + '/scan', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: '{}'
    });
    showToast('扫描完成，快照已更新');
    await loadTracker(name);
  } catch (e) {
    showToast(e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

// 4. 失效源诊断
async function loadHealth() {
  const statsEl = document.getElementById('health-stats');
  const latestEl = document.getElementById('health-latest');
  const rankEl = document.getElementById('health-ranking');
  try {
    const data = await apiFetch('/api/health');
    const latest = data.latest_run;
    const activeFails = (data.consecutive_failures || []).filter(x => x.consecutive_failures > 0).length;
    statsEl.innerHTML = `
      <div class="stat-box"><div class="stat-label">累计记录运行次数</div><div class="stat-value">${data.total_runs}</div></div>
      <div class="stat-box"><div class="stat-label">最近一次状态</div><div class="stat-value">${latest ? esc(latest.run_status) : '暂无记录'}</div></div>
      <div class="stat-box"><div class="stat-label">当前连续失效源数</div><div class="stat-value" style="color:${activeFails ? 'var(--danger)' : 'var(--ok)'}">${activeFails}</div></div>
    `;
    if (!latest || !latest.issues || !latest.issues.length) {
      latestEl.innerHTML = '<div class="muted">最近一次扫描无失效信息源。</div>';
    } else {
      latestEl.innerHTML = '<table><thead><tr><th>信息源</th><th>状态</th><th>错误信息</th><th>操作</th></tr></thead><tbody>' +
        latest.issues.map(it => `<tr>
          <td><strong>${esc(it.key)}</strong></td>
          <td><span class="badge badge-fail">${esc(it.status)}</span></td>
          <td class="muted">${esc(it.error || '无返回条目')}</td>
          <td><button class="btn btn-sm btn-danger" onclick="toggleSource('${esc(it.key)}', false)">一键禁用</button></td>
        </tr>`).join('') + '</tbody></table>';
    }
    const ranks = data.consecutive_failures || [];
    if (!ranks.length) {
      rankEl.innerHTML = '<div class="muted">暂无历史失效记录。</div>';
    } else {
      rankEl.innerHTML = '<table><thead><tr><th>信息源</th><th>连续失败</th><th>累计失败</th><th>最近错误</th><th>操作</th></tr></thead><tbody>' +
        ranks.map(r => `<tr>
          <td><strong>${esc(r.key)}</strong></td>
          <td><span class="badge ${r.consecutive_failures > 0 ? 'badge-fail' : 'badge-same'}">${r.consecutive_failures} 次</span></td>
          <td>${r.total_failures} / ${r.total_runs}</td>
          <td class="muted">${esc(r.last_error || '-')}</td>
          <td><button class="btn btn-sm btn-danger" onclick="toggleSource('${esc(r.key)}', false)">禁用</button></td>
        </tr>`).join('') + '</tbody></table>';
    }
  } catch (e) {
    latestEl.innerHTML = `<div style="color:var(--danger)">${esc(e.message)}</div>`;
  }
}

async function toggleSource(key, enabled) {
  try {
    const res = await apiFetch('/api/health/toggle-source', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({key, enabled})
    });
    showToast(res.message || '操作成功');
  } catch (e) {
    showToast(e.message, true);
  }
}

// 4.5 Prompt 在线管理
let activePromptId = null;

async function loadPromptsList() {
  const nav = document.getElementById('prompt-nav');
  try {
    const res = await apiFetch('/api/prompts');
    const items = res.items || [];
    if (!items.length) {
      nav.innerHTML = '<div class="muted">未找到可编辑的 Prompt 文件。</div>';
      return;
    }
    const groups = {};
    for (const it of items) {
      (groups[it.group] = groups[it.group] || []).push(it);
    }
    let html = '';
    for (const [gName, list] of Object.entries(groups)) {
      html += `<div class="prompt-group-title">${esc(gName)}</div>`;
      for (const it of list) {
        const cls = it.id === activePromptId ? 'prompt-nav-item active' : 'prompt-nav-item';
        html += `<button class="${cls}" data-pid="${esc(it.id)}" onclick="selectPrompt('${esc(it.id)}')">${esc(it.title)}</button>`;
      }
    }
    nav.innerHTML = html;
    if (!activePromptId && items.length) {
      await selectPrompt(items[0].id);
    }
  } catch (e) {
    nav.innerHTML = `<div style="color:var(--danger)">${esc(e.message)}</div>`;
  }
}

async function selectPrompt(pid) {
  activePromptId = pid;
  document.querySelectorAll('.prompt-nav-item').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.pid === pid);
  });
  const editor = document.getElementById('prompt-editor');
  const titleEl = document.getElementById('prompt-current-id');
  const saveBtn = document.getElementById('prompt-save-btn');
  const restoreBtn = document.getElementById('prompt-restore-btn');
  editor.disabled = true;
  titleEl.textContent = '加载中: ' + pid;
  try {
    const data = await apiFetch('/api/prompts/item?id=' + encodeURIComponent(pid));
    titleEl.textContent = data.id + (data.is_custom ? '' : '（当前使用内置默认模板）');
    editor.value = data.content || '';
    editor.disabled = false;
    saveBtn.disabled = false;
    restoreBtn.disabled = !(data.has_backup || (data.has_default && data.is_custom));
    updatePromptCount();
  } catch (e) {
    showToast(e.message, true);
  }
}

function updatePromptCount() {
  const editor = document.getElementById('prompt-editor');
  document.getElementById('prompt-char-count').textContent = `${editor.value.length} 字符`;
}

document.getElementById('prompt-editor').addEventListener('input', updatePromptCount);
document.getElementById('prompt-editor').addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
    e.preventDefault();
    saveCurrentPrompt();
  }
});

async function saveCurrentPrompt() {
  if (!activePromptId) return;
  const saveBtn = document.getElementById('prompt-save-btn');
  saveBtn.disabled = true;
  try {
    const content = document.getElementById('prompt-editor').value;
    await apiFetch('/api/prompts/save', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({id: activePromptId, content})
    });
    showToast('Prompt 已保存并自动备份旧版');
    await selectPrompt(activePromptId);
  } catch (e) {
    showToast(e.message, true);
  } finally {
    saveBtn.disabled = false;
  }
}

async function restoreCurrentPrompt() {
  if (!activePromptId) return;
  if (!confirm('确定将当前 Prompt 恢复为上一备份版本（或内置默认）吗？')) return;
  try {
    await apiFetch('/api/prompts/restore', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({id: activePromptId})
    });
    showToast('已恢复上一版本');
    await selectPrompt(activePromptId);
  } catch (e) {
    showToast(e.message, true);
  }
}

// 5. 可视化配置中心
async function loadConfig() {
  const el = document.getElementById('settings-body');
  clearedSecrets = new Set();
  try {
    const cfg = await apiFetch('/api/config');
    currentConfig = cfg;
    const providerOpts = (cfg.providers || []).map(p =>
      `<option value="${esc(p.id)}" ${p.id === cfg.ai.provider ? 'selected' : ''}>${esc(p.id)}</option>`
    ).join('');

    const profileRows = Object.entries(cfg.profile_settings || {}).map(([pid, st]) => `
      <div class="toggle-row">
        <div><strong>${esc(pid)}</strong></div>
        <div style="display:flex;gap:10px;align-items:center;">
          <label class="muted" style="margin:0;">阈值
            <input type="number" step="0.5" min="0" max="10" data-profile-th="${esc(pid)}"
              value="${st.threshold != null ? esc(st.threshold) : ''}" placeholder="默认" style="width:82px;margin-left:4px;" />
          </label>
          <label class="muted" style="margin:0;">
            <input type="checkbox" data-profile-dedup="${esc(pid)}" ${st.topic_dedup ? 'checked' : ''} /> 话题去重
          </label>
        </div>
      </div>
    `).join('');

    const topSrcRows = (cfg.sources.top_level || []).map(s => `
      <div class="toggle-row">
        <span>${esc(s.key)} <span class="muted">(${esc(s.field)})</span></span>
        <input type="checkbox" data-top-src="${esc(s.field)}" ${s.enabled ? 'checked' : ''} ${s.configured ? '' : 'disabled'} />
      </div>
    `).join('');

    const rssRows = (cfg.sources.rss || []).map(r => `
      <div class="toggle-row">
        <div style="min-width:0;overflow:hidden;text-overflow:ellipsis;">
          <strong>${esc(r.name)}</strong>
          <div class="muted" style="font-size:11px;overflow:hidden;text-overflow:ellipsis;">${esc(r.url)}</div>
        </div>
        <input type="checkbox" data-rss-idx="${r.index}" ${r.enabled ? 'checked' : ''} />
      </div>
    `).join('');

    const secretRows = (cfg.secrets || []).map(sec => `
      <div class="toggle-row">
        <div style="flex:1;min-width:180px;">
          <div><strong>${esc(sec.key)}</strong> <span class="muted">${esc(sec.label)}</span></div>
          <div class="muted" style="font-size:11px;">当前状态：${sec.configured ? esc(sec.masked) : '未配置'}</div>
        </div>
        <div style="display:flex;gap:6px;align-items:center;">
          <input type="password" data-secret-key="${esc(sec.key)}" placeholder="留空保持不变，输入新密钥覆盖" style="width:230px;" />
          ${sec.configured ? `<button class="btn btn-sm btn-danger" type="button" onclick="markClearSecret('${esc(sec.key)}', this)">清空</button>` : ''}
        </div>
      </div>
    `).join('');

    const gh = cfg.trackers.github || {};
    const ph = cfg.trackers.product_hunt || {};
    const ss = cfg.trackers.starter_story || {};

    el.innerHTML = `
      <div class="grid-2">
        <div class="card" style="margin:0;">
          <h3 class="card-title" style="margin-bottom:12px;">AI 与抓取基础设置</h3>
          <div class="field"><label>AI Provider</label><select id="cfg-provider">${providerOpts}</select></div>
          <div class="field"><label>AI Model</label><input id="cfg-model" type="text" value="${esc(cfg.ai.model)}" /></div>
          <div class="field"><label>Base URL（留空使用默认）</label><input id="cfg-base-url" type="text" value="${esc(cfg.ai.base_url)}" /></div>
          <div class="field"><label>API Key 环境变量名</label><input id="cfg-api-key-env" type="text" value="${esc(cfg.ai.api_key_env)}" /></div>
          <div class="field"><label>网络代理（network.proxy，例如 http://127.0.0.1:7890）</label><input id="cfg-proxy" type="text" value="${esc(cfg.network.proxy)}" /></div>
          <div class="grid-2">
            <div class="field"><label>抓取时间窗口（小时）</label><input id="cfg-hours" type="number" min="1" max="720" value="${esc(cfg.collection.time_window_hours)}" /></div>
            <div class="field"><label>精选条数上限（留空不限）</label><input id="cfg-max-items" type="number" min="1" value="${cfg.digest.max_items != null ? esc(cfg.digest.max_items) : ''}" placeholder="不限制" /></div>
          </div>
        </div>

        <div class="card" style="margin:0;">
          <h3 class="card-title" style="margin-bottom:12px;">板块分数阈值 & 独立追踪参数</h3>
          ${profileRows}
          <hr style="border:none;border-top:1px solid var(--border);margin:14px 0;" />
          <div class="grid-2">
            <div class="field"><label>GitHub Top N</label><input id="trk-gh-n" type="number" min="1" max="100" value="${esc(gh.top_n || 20)}" /></div>
            <div class="field"><label>GitHub 周期</label>
              <select id="trk-gh-since">
                <option value="daily" ${gh.since === 'daily' ? 'selected' : ''}>daily</option>
                <option value="weekly" ${gh.since === 'weekly' ? 'selected' : ''}>weekly</option>
                <option value="monthly" ${gh.since === 'monthly' ? 'selected' : ''}>monthly</option>
              </select>
            </div>
          </div>
          <div class="grid-3">
            <div class="field"><label>GitHub 语言过滤（留空全部）</label><input id="trk-gh-lang" type="text" value="${esc(gh.language || '')}" placeholder="python / rust / ..." /></div>
            <div class="field"><label>Product Hunt Top N</label><input id="trk-ph-n" type="number" min="1" max="100" value="${esc(ph.top_n || 20)}" /></div>
            <div class="field"><label>Starter Story Top N</label><input id="trk-ss-n" type="number" min="1" max="100" value="${esc(ss.top_n || 15)}" /></div>
          </div>
        </div>
      </div>

      <div class="card" style="margin-top:16px;">
        <h3 class="card-title" style="margin-bottom:12px;">API Key 安全隔离管理（仅写入 .env，前端脱敏）</h3>
        ${secretRows}
      </div>

      <div class="grid-2" style="margin-top:16px;">
        <div class="card" style="margin:0;">
          <h3 class="card-title" style="margin-bottom:12px;">平台信息源开关</h3>
          ${topSrcRows}
        </div>
        <div class="card" style="margin:0;max-height:420px;overflow:auto;">
          <h3 class="card-title" style="margin-bottom:12px;">RSS 订阅源开关（${(cfg.sources.rss || []).length} 个）</h3>
          ${rssRows || '<div class="muted">暂无 RSS 源</div>'}
        </div>
      </div>
    `;
  } catch (e) {
    el.innerHTML = `<div style="color:var(--danger)">${esc(e.message)}</div>`;
  }
}

function markClearSecret(key, btn) {
  if (clearedSecrets.has(key)) {
    clearedSecrets.delete(key);
    btn.textContent = '清空';
  } else {
    clearedSecrets.add(key);
    btn.textContent = '已标记清空';
  }
}

async function saveConfig() {
  const btn = document.getElementById('save-config-btn');
  btn.disabled = true;
  try {
    const profileSettings = {};
    document.querySelectorAll('[data-profile-th]').forEach(inp => {
      const pid = inp.dataset.profileTh;
      const dedup = document.querySelector(`[data-profile-dedup="${CSS.escape(pid)}"]`);
      profileSettings[pid] = {
        threshold: inp.value === '' ? null : parseFloat(inp.value),
        topic_dedup: dedup ? dedup.checked : true
      };
    });

    const topLevel = {};
    document.querySelectorAll('[data-top-src]').forEach(cb => {
      if (!cb.disabled) topLevel[cb.dataset.topSrc] = cb.checked;
    });
    const rssMap = {};
    document.querySelectorAll('[data-rss-idx]').forEach(cb => {
      rssMap[cb.dataset.rssIdx] = cb.checked;
    });

    const secrets = {};
    document.querySelectorAll('[data-secret-key]').forEach(inp => {
      if (inp.value.trim()) secrets[inp.dataset.secretKey] = inp.value.trim();
    });

    const maxItemsRaw = document.getElementById('cfg-max-items').value.trim();
    const payload = {
      config: {
        ai: {
          provider: document.getElementById('cfg-provider').value,
          model: document.getElementById('cfg-model').value,
          base_url: document.getElementById('cfg-base-url').value,
          api_key_env: document.getElementById('cfg-api-key-env').value
        },
        network: { proxy: document.getElementById('cfg-proxy').value },
        collection: { time_window_hours: parseInt(document.getElementById('cfg-hours').value, 10) },
        digest: { max_items: maxItemsRaw === '' ? null : parseInt(maxItemsRaw, 10) },
        profile_settings: profileSettings,
        sources: { top_level: topLevel, rss: rssMap }
      },
      trackers: {
        github: {
          top_n: parseInt(document.getElementById('trk-gh-n').value, 10),
          since: document.getElementById('trk-gh-since').value,
          language: document.getElementById('trk-gh-lang').value
        },
        product_hunt: {
          top_n: parseInt(document.getElementById('trk-ph-n').value, 10)
        },
        starter_story: {
          top_n: parseInt(document.getElementById('trk-ss-n').value, 10)
        }
      },
      secrets,
      clear_secrets: Array.from(clearedSecrets)
    };

    const res = await apiFetch('/api/config', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    showToast('配置已保存：' + (res.updated || []).join(', '));
    await loadConfig();
  } catch (e) {
    showToast(e.message, true);
  } finally {
    btn.disabled = false;
  }
}

// 初始加载
loadArchives();
</script>
</body>
</html>"""
