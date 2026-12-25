"""Static CSS and JavaScript for the server-rendered admin UI."""

BASE_CSS = """
:root {
  color-scheme: light;
  --bg: #f3f6fa;
  --surface: #ffffff;
  --surface-soft: #f8fafc;
  --surface-strong: #eef3f8;
  --ink: #0f172a;
  --ink-soft: #334155;
  --muted: #5b6b7f;
  --border: #dbe3ec;
  --border-strong: #78879b;
  --side-bg: #0f172a;
  --side-bg-soft: #172238;
  --side-text: #e2e8f0;
  --side-muted: #a8b6c9;
  --accent: #0f766e;
  --accent-strong: #0b5f59;
  --accent-soft: #e6f5f2;
  --accent-ink: #ffffff;
  --success: #067647;
  --success-soft: #ecfdf3;
  --warn: #a15c07;
  --warn-soft: #fffaeb;
  --danger: #b42318;
  --danger-soft: #fef3f2;
  --info: #175cd3;
  --info-soft: #eff8ff;
  --shadow: 0 1px 2px rgba(15, 23, 42, 0.06), 0 8px 24px rgba(15, 23, 42, 0.04);
  --radius: 10px;
  --radius-sm: 7px;
  --font: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
}
* { box-sizing: border-box; }
html { min-height: 100%; background: var(--bg); }
body { margin: 0; font-family: var(--font); font-size: 15px; line-height: 1.5; color: var(--ink); background: var(--bg); -webkit-font-smoothing: antialiased; }
a { color: var(--accent-strong); text-decoration: none; }
a:hover { text-decoration: underline; }
h1, h2, h3 { margin: 0; line-height: 1.25; color: var(--ink); }
h1 { font-size: 1.75rem; letter-spacing: -0.025em; font-weight: 700; }
h2 { font-size: 1.125rem; font-weight: 650; margin: 1.6rem 0 0.7rem; }
h3 { font-size: 0.98rem; font-weight: 650; }
p { margin: 0.6rem 0; color: var(--ink-soft); }
code { font-family: var(--mono); font-size: 0.86em; background: var(--surface-strong); border: 1px solid var(--border); border-radius: 5px; padding: 0.1rem 0.35rem; color: var(--ink); overflow-wrap: anywhere; }
pre { font-family: var(--mono); font-size: 0.82rem; background: var(--surface-soft); border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 0.75rem; overflow: auto; max-width: 100%; }
::selection { background: #a7e8db; color: var(--ink); }
:focus-visible { outline: 3px solid #2b9f91; outline-offset: 2px; }

.app-shell { display: flex; min-height: 100vh; }
.sidebar { width: 248px; flex: 0 0 248px; background: var(--side-bg); color: var(--side-text); padding: 1.1rem 0.85rem 1.2rem; position: sticky; top: 0; height: 100vh; overflow-y: auto; z-index: 20; }
.brand { display: flex; align-items: center; gap: 0.65rem; padding: 0.25rem 0.45rem 1.1rem; color: #ffffff; }
.brand:hover { text-decoration: none; }
.brand-mark { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 9px; background: linear-gradient(145deg, #2dd4bf, #0f766e); color: #042f2e; font-weight: 800; font-size: 0.9rem; flex: 0 0 auto; }
.brand-name { font-size: 1rem; font-weight: 700; letter-spacing: -0.01em; }
.brand-sub { display: block; color: var(--side-muted); font-size: 0.68rem; font-weight: 500; letter-spacing: 0.08em; text-transform: uppercase; }
.sidebar-cta { display: flex; align-items: center; justify-content: center; gap: 0.4rem; width: 100%; padding: 0.65rem 0.7rem; margin: 0 0 1rem; border-radius: var(--radius-sm); background: #2dd4bf; color: #042f2e; font-weight: 700; font-size: 0.88rem; }
.sidebar-cta:hover { background: #5eead4; text-decoration: none; }
.nav { display: flex; flex-direction: column; gap: 0.15rem; }
.nav-section { margin: 1rem 0 0.35rem; padding: 0 0.55rem; color: var(--side-muted); font-size: 0.68rem; font-weight: 700; letter-spacing: 0.11em; text-transform: uppercase; }
.nav-link { display: flex; align-items: center; gap: 0.65rem; min-height: 36px; padding: 0.42rem 0.55rem; border-radius: var(--radius-sm); color: var(--side-text); font-size: 0.88rem; font-weight: 500; }
.nav-link svg { width: 17px; height: 17px; flex: 0 0 auto; opacity: 0.78; }
.nav-link:hover { background: #1e293b; color: #ffffff; text-decoration: none; }
.nav-link.active { background: #115e59; color: #ffffff; box-shadow: inset 3px 0 0 #5eead4; }
.nav-link.active svg { opacity: 1; color: #5eead4; }
.sidebar-foot { margin-top: 1.4rem; padding-top: 0.9rem; border-top: 1px solid rgba(255, 255, 255, 0.12); color: var(--side-muted); font-size: 0.78rem; }
.sidebar-foot form { margin-top: 0.55rem; }
.sidebar-foot button { width: 100%; background: transparent; color: var(--side-text); border-color: rgba(255, 255, 255, 0.24); }
.sidebar-foot button:hover { background: #1e293b; border-color: rgba(255, 255, 255, 0.4); }
.mobilebar .brand { color: var(--ink); }
.main-shell { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.mobilebar { display: none; align-items: center; justify-content: space-between; gap: 0.75rem; padding: 0.7rem 1rem; background: var(--surface); border-bottom: 1px solid var(--border); position: sticky; top: 0; z-index: 10; }
.menu-toggle { display: inline-flex; align-items: center; gap: 0.4rem; min-height: 36px; }
.content { width: 100%; max-width: 1240px; margin: 0 auto; padding: 2rem 2rem 3rem; }
.page-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 1.25rem; margin-bottom: 1.5rem; }
.page-sub { margin: 0.35rem 0 0; max-width: 72ch; color: var(--muted); font-size: 0.93rem; }
.page-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 0.55rem; flex: 0 0 auto; }

.card { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 1.15rem 1.25rem; margin: 0.9rem 0; box-shadow: var(--shadow); }
.card > h2:first-child, .card > h3:first-child { margin-top: 0; }
.card > :last-child { margin-bottom: 0; }
.grid { display: grid; gap: 1rem; }
.stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0.9rem; margin-bottom: 1.15rem; }
.stat { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 1rem 1.05rem; box-shadow: var(--shadow); min-width: 0; }
.stat-label { color: var(--muted); font-size: 0.76rem; font-weight: 650; letter-spacing: 0.04em; text-transform: uppercase; }
.stat-value { margin-top: 0.32rem; font-size: 1.45rem; font-weight: 700; letter-spacing: -0.02em; color: var(--ink); overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.stat-value.small { font-size: 1rem; line-height: 1.45; }
.stat-note { margin-top: 0.35rem; color: var(--muted); font-size: 0.78rem; }
.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 0.6rem; margin: 0.4rem 0 1rem; }
.option-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1rem; margin: 1rem 0; }
.option-card { display: flex; flex-direction: column; align-items: flex-start; gap: 0.55rem; margin: 0; }
.option-card p { margin: 0; }
.option-icon { display: grid; place-items: center; width: 40px; height: 40px; border-radius: 9px; background: var(--accent-soft); color: var(--accent-strong); }
.option-icon svg { width: 21px; height: 21px; }
.split { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr); gap: 1rem; align-items: start; }
.empty { padding: 1.3rem 0.8rem; text-align: center; color: var(--muted); }
.muted { color: var(--muted); }
.lede { font-size: 1rem; max-width: 70ch; }

.badge { display: inline-flex; align-items: center; gap: 0.32rem; white-space: nowrap; border-radius: 999px; padding: 0.16rem 0.55rem; font-size: 0.74rem; font-weight: 650; line-height: 1.5; border: 1px solid transparent; }
.badge::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: currentColor; opacity: 0.9; }
.badge.good { background: var(--success-soft); color: var(--success); border-color: #abefc6; }
.badge.warn { background: var(--warn-soft); color: var(--warn); border-color: #fedf89; }
.badge.danger { background: var(--danger-soft); color: var(--danger); border-color: #fecdca; }
.badge.neutral { background: var(--surface-strong); color: var(--ink-soft); border-color: var(--border); }

button, .btn { display: inline-flex; align-items: center; justify-content: center; gap: 0.4rem; min-height: 36px; padding: 0.42rem 0.8rem; border-radius: var(--radius-sm); border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink); font: inherit; font-size: 0.86rem; font-weight: 600; cursor: pointer; text-decoration: none; }
button:hover, .btn:hover { background: var(--surface-soft); text-decoration: none; }
button[type="submit"]:not(.secondary):not(.ghost):not(.danger):not(.btn) { border-color: var(--accent-strong); background: var(--accent); color: var(--accent-ink); }
button[type="submit"]:not(.secondary):not(.ghost):not(.danger):not(.btn):hover { background: var(--accent-strong); }
.btn.primary, button.primary { border-color: var(--accent-strong); background: var(--accent); color: var(--accent-ink); }
.btn.primary:hover, button.primary:hover { background: var(--accent-strong); }
.btn.secondary { background: var(--surface); color: var(--ink); border-color: var(--border-strong); }
.btn.ghost { background: transparent; border-color: transparent; color: var(--accent-strong); }
.btn.ghost:hover { background: var(--accent-soft); }
.btn.danger, button.danger { background: var(--surface); color: var(--danger); border-color: var(--danger); }
.btn.danger:hover, button.danger:hover { background: var(--danger-soft); }
.btn.small, button.small { min-height: 30px; padding: 0.28rem 0.55rem; font-size: 0.78rem; }
.row-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem; }
form.inline { display: inline-flex; }

form { margin: 0.7rem 0; }
label { display: block; margin: 0.65rem 0 0.22rem; color: var(--ink-soft); font-size: 0.82rem; font-weight: 600; }
input[type="text"], input[type="password"], input[type="number"], input[type="email"], input[type="search"], select, textarea { display: block; width: 100%; max-width: 38rem; min-height: 38px; padding: 0.48rem 0.62rem; border: 1px solid var(--border-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--ink); font: inherit; font-size: 0.9rem; }
input[type="checkbox"], input[type="radio"] { width: 16px; height: 16px; accent-color: var(--accent); }
textarea { min-height: 5.5rem; resize: vertical; }
label > input[type="checkbox"], label > input[type="radio"] { display: inline-block; width: auto; min-height: 0; margin-right: 0.4rem; vertical-align: -2px; }
label:has(> input[type="checkbox"]), label:has(> input[type="radio"]) { display: flex; align-items: center; gap: 0.35rem; min-height: 32px; margin: 0.1rem 0; font-weight: 500; }
.check-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 0.25rem 0.8rem; margin: 0.5rem 0; }
.check-grid label { display: flex; align-items: center; gap: 0.35rem; min-height: 32px; margin: 0.1rem 0; font-weight: 500; }
.option-card p a { display: inline-flex; align-items: center; min-height: 24px; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 1rem; }
.form-grid .full { grid-column: 1 / -1; }
.field-hint { margin: 0.2rem 0 0; color: var(--muted); font-size: 0.78rem; }
details { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 0.55rem 0.75rem; margin: 0.75rem 0; background: var(--surface-soft); }
summary { cursor: pointer; font-weight: 600; color: var(--ink-soft); min-height: 24px; display: flex; align-items: center; }

.notice { margin: 0 0 1rem; padding: 0.65rem 0.85rem; border-radius: var(--radius-sm); border: 1px solid #a7e0d7; background: var(--accent-soft); color: #094f48; font-size: 0.88rem; }
.notice.error { border-color: #f0a8a1; background: var(--danger-soft); color: var(--danger); }
ul, ol { padding-left: 1.25rem; color: var(--ink-soft); }
li { margin: 0.25rem 0; }
hr { border: 0; border-top: 1px solid var(--border); margin: 1rem 0; }

table { width: 100%; border-collapse: separate; border-spacing: 0; margin: 0.55rem 0 1rem; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; font-size: 0.87rem; }
caption { text-align: left; padding: 0.5rem 0; color: var(--muted); }
th { text-align: left; font-size: 0.72rem; letter-spacing: 0.04em; text-transform: uppercase; color: var(--muted); background: var(--surface-soft); font-weight: 700; padding: 0.6rem 0.75rem; border-bottom: 1px solid var(--border); white-space: nowrap; }
td { padding: 0.62rem 0.75rem; border-bottom: 1px solid var(--border); vertical-align: middle; }
tr:last-child td { border-bottom: 0; }
tbody tr:hover td { background: #fbfdff; }
td.amount, th.amount { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; font-family: var(--mono); font-size: 0.82rem; }
.negative { color: var(--danger); }
.positive { color: var(--success); }

.auth-page { min-height: 100vh; display: grid; place-items: center; padding: 1.5rem; background: radial-gradient(circle at top left, #dff8f3 0, transparent 36rem), var(--bg); }
.auth-shell { width: 100%; max-width: 420px; }
.auth-brand { display: flex; align-items: center; justify-content: center; gap: 0.65rem; margin-bottom: 1.1rem; color: var(--ink); font-weight: 750; font-size: 1.15rem; }
.auth-brand .brand-mark { width: 38px; height: 38px; }
.auth-card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 1.4rem 1.5rem; box-shadow: var(--shadow); }
.auth-card h1 { font-size: 1.35rem; }
.auth-card p { margin-top: 0.35rem; }
.auth-card input[type="password"] { max-width: none; }
.auth-card button { width: 100%; margin-top: 0.9rem; min-height: 40px; }

@media (max-width: 1050px) {
  .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .split { grid-template-columns: 1fr; }
}
@media (max-width: 900px) {
  .sidebar { position: fixed; left: 0; top: 0; bottom: 0; transform: translateX(-102%); transition: transform 180ms ease; box-shadow: 12px 0 32px rgba(15, 23, 42, 0.25); }
  body.nav-open .sidebar { transform: translateX(0); }
  .mobilebar { display: flex; }
  .content { padding: 1.25rem 1rem 2.5rem; }
  .page-head { flex-direction: column; gap: 0.8rem; }
  .page-actions { width: 100%; }
}
@media (max-width: 680px) {
  h1 { font-size: 1.45rem; }
  .stats, .option-grid, .form-grid { grid-template-columns: 1fr; }
  table { display: block; overflow-x: auto; white-space: nowrap; max-width: 100%; }
  th, td { padding: 0.55rem 0.6rem; }
  .card { padding: 0.95rem; }
  input[type="text"], input[type="password"], input[type="number"], input[type="email"], input[type="search"], select, textarea { max-width: 100%; }
}
@media (prefers-reduced-motion: reduce) {
  .sidebar { transition: none; }
}
"""

BASE_JS = """
document.addEventListener('DOMContentLoaded', function () {
  var toggle = document.querySelector('.menu-toggle');
  var sidebar = document.getElementById('sidebar');
  if (!toggle || !sidebar) return;
  toggle.addEventListener('click', function () {
    var open = document.body.classList.toggle('nav-open');
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  });
  sidebar.addEventListener('click', function (event) {
    if (event.target.closest('a')) {
      document.body.classList.remove('nav-open');
      toggle.setAttribute('aria-expanded', 'false');
    }
  });
});
"""
