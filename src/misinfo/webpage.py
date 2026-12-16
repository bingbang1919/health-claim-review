"""Write a run's findings as one web page you open in a browser.

    misinfo page 21                      writes reports/run-21-findings.html
    misinfo page 21 --out FILE

The page is a single self-contained HTML file: no server, no internet
needed, nothing sent anywhere. It holds the same data as `misinfo findings`
(every catalog finding and every claim outside the catalog) and lets you
switch views and filter in the browser.

It quotes real posts and names accounts, so it is written to reports/,
which git ignores. Don't commit or publish it.

Post text is untrusted. The page never turns it into HTML: the data is
embedded as JSON with every '<' escaped, and the script only ever sets
textContent. Links are kept only if they point at x.com or twitter.com.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path

from misinfo.classify.rules import CONFIDENT_CLAIM, CONFIDENT_HEALTH_CLAIM, HEALTH_CLAIM_CUTOFF
from misinfo.findings import STANCE_ORDER, _codes, _rows, _sampled_posts
from misinfo.references import real_catalog_claims
from misinfo.show import clean_text

DEFAULT_DIR = Path("reports")
SAFE_URL = re.compile(r"^https://(x|twitter)\.com/[A-Za-z0-9_]+/status/[0-9]+$")


def default_path(run_id: int) -> Path:
    return DEFAULT_DIR / f"run-{run_id}-findings.html"


def safe_url(url: str | None) -> str | None:
    return url if url and SAFE_URL.match(url) else None


def _day(moment: datetime | None) -> str | None:
    return moment.strftime("%Y-%m-%d") if moment else None


def merge_entries(rows: list[dict]) -> list[dict]:
    """One entry per distinct sentence an account posted for a claim and
    stance; repeats become a count with a date range and averaged scores.
    Text is cleaned (control characters removed, HTML entities decoded)
    the same way the terminal view does it."""
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        text = clean_text(html.unescape(r["sentence"]))
        groups.setdefault((r["username"], r["slug"], r["stance"], text), []).append(r)

    def mean(values):
        values = [v for v in values if v is not None]
        return round(sum(values) / len(values), 3) if values else None

    entries = []
    for (username, slug, stance, text), copies in groups.items():
        copies.sort(key=lambda c: c["posted_at"] or datetime.min)
        reasons = list(dict.fromkeys(reason for c in copies if c["needs_review"]
                                     for reason in (c["review_reason"] or "").split("; ")
                                     if reason))
        entries.append({
            "a": username, "c": slug, "s": stance, "t": text,
            "ps": mean(c["p_stance"] for c in copies),
            "ph": mean(c["p_health"] for c in copies),
            "pm": mean(c["p_claim"] for c in copies) if slug else None,
            "n": len(copies),
            "d1": _day(copies[0]["posted_at"]), "d2": _day(copies[-1]["posted_at"]),
            "u": safe_url(copies[0]["url"]),
            "p": sorted({c["post_id"] for c in copies}),
            "r": reasons,
            "rv": sum(1 for c in copies if c["needs_review"]),   # copies needing review
        })
    return entries


def page_data(conn, run_id: int) -> dict:
    run = conn.execute("SELECT id, mode, config, started_at FROM runs WHERE id = %s",
                       (run_id,)).fetchone()
    if run is None:
        raise ValueError(f"Run {run_id} does not exist.")
    model = conn.execute("SELECT MIN(model) AS m FROM claim_mentions WHERE run_id = %s",
                         (run_id,)).fetchone()["m"]
    if model is None:
        raise ValueError(f"Run {run_id} has no findings yet (misinfo classify {run_id}).")

    totals = conn.execute(
        """
        SELECT COUNT(*) AS sentences,
               COUNT(*) FILTER (WHERE probability >= %s) AS health_claims
        FROM classifications
        WHERE run_id = %s AND model = %s AND question = 'is_health_claim'
        """, (HEALTH_CLAIM_CUTOFF, run_id, model)).fetchone()

    rows = (_rows(conn, run_id, None, None, False, False, None, None)
            + _rows(conn, run_id, None, None, False, True, None, None))

    sampled = _sampled_posts(conn, run_id)
    accounts = {
        r["username"]: {"rank": r["selection_rank"], "followers": r["follower_count"],
                        "sampled": sampled.get(r["username"], 0)}
        for r in conn.execute(
            """
            SELECT a.username, a.follower_count, ac.selection_rank
            FROM account_collections ac JOIN accounts a ON a.id = ac.account_id
            WHERE ac.run_id = %s
            """, (run_id,)).fetchall()
    }

    codes = _codes(conn, run_id)
    catalog = {c["slug"]: c for c in real_catalog_claims()} if codes else {}
    labels = {r["slug"]: r["label"] for r in rows if r["slug"]}
    claims = [{"slug": slug, "code": codes.get(slug, ""), "label": label,
               "topic": catalog.get(slug, {}).get("topic", ""),
               "description": catalog.get(slug, {}).get("description", "")}
              for slug, label in labels.items()]
    # Catalog file order (V1, V2, ...) so codes sort naturally.
    order = {slug: i for i, slug in enumerate(codes)}
    claims.sort(key=lambda c: (order.get(c["slug"], len(order)), c["slug"]))

    config = run["config"] or {}
    return {
        "run": {"id": run["id"], "mode": run["mode"], "model": model,
                "terms": config.get("search_terms", []),
                "start": config.get("start_date"), "end": config.get("end_date"),
                "collected": _day(run["started_at"]),
                "generated": datetime.now().strftime("%Y-%m-%d %H:%M")},
        "cutoffs": {"health": HEALTH_CLAIM_CUTOFF, "sure": CONFIDENT_HEALTH_CLAIM,
                    "match": CONFIDENT_CLAIM},
        "totals": {"sentences": totals["sentences"], "health_claims": totals["health_claims"],
                   "accounts": len(accounts)},
        "stances": STANCE_ORDER,
        "accounts": accounts,
        "claims": claims,
        "entries": merge_entries(rows),
    }


def embed_json(data: dict) -> str:
    """JSON that is safe inside a <script> element: no '<' can close it,
    and line separators can't break the script."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def render_page(data: dict) -> str:
    title = html.escape(f"Run {data['run']['id']} findings")
    return (TEMPLATE.replace("__TITLE__", title)
            .replace("__DATA__", embed_json(data)))


def write_page(conn, run_id: int, path: Path | None = None) -> Path:
    data = page_data(conn, run_id)
    path = Path(path) if path else default_path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_page(data), encoding="utf-8")
    catalog = sum(1 for e in data["entries"] if e["c"])
    print(f"Wrote {path} ({catalog:,} catalog findings and "
          f"{len(data['entries']) - catalog:,} outside the catalog, repeats merged).")
    print("It quotes real posts and names accounts: it stays in reports/, which git ignores.")
    print(f"Open it with:  open {path}")
    return path


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:">
<meta name="referrer" content="no-referrer">
<title>__TITLE__</title>
<style>
.viz-root {
  color-scheme: light;
  --surface-0: #f6f6f4;
  --surface-1: #ffffff;
  --surface-2: #efefef;
  --border: #e2e2df;
  --text-primary: #191919;
  --text-secondary: #666666;
  --text-link: #1b64be;
  --track: #e8e8e6;
  --bar: #257de0;
  --warning-ink: #8a5a00;
  --warning-bg: #fff4d6;
  --series-1: #257de0; --series-2: #f47230; --series-3: #00b894;
  --series-4: #f2a600; --series-5: #ee7fac;
}
@media (prefers-color-scheme: dark) {
  .viz-root {
    color-scheme: dark;
    --surface-0: #111111;
    --surface-1: #191919;
    --surface-2: #242424;
    --border: #2e2e2e;
    --text-primary: #efefef;
    --text-secondary: #9c9c9c;
    --text-link: #84b9f3;
    --track: #2c2c2c;
    --bar: #338ced;
    --warning-ink: #fbb315;
    --warning-bg: #2e2510;
    --series-1: #338ced; --series-2: #e76624; --series-3: #00a888;
    --series-4: #d28e05; --series-5: #e24d8b;
  }
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
body { margin: 0; }
.viz-root {
  min-height: 100vh; background: var(--surface-0); color: var(--text-primary);
  font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
}
.wrap { max-width: 1040px; margin: 0 auto; padding: 28px 20px 80px; }
h1 { font-size: 26px; line-height: 1.2; margin: 0 0 6px; }
.sub { color: var(--text-secondary); margin: 0 0 20px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 16px; }
.tile { background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
.tile .num { font-size: 26px; font-weight: 650; font-variant-numeric: tabular-nums; }
.tile .lbl { color: var(--text-secondary); font-size: 13px; }
details.about { background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px; padding: 10px 16px; margin-bottom: 18px; }
details.about summary { cursor: pointer; font-weight: 600; }
details.about ul { margin: 8px 0 4px; padding-left: 20px; color: var(--text-secondary); }
details.about li { margin: 4px 0; }
.controls {
  position: sticky; top: 0; z-index: 5; background: var(--surface-0);
  padding: 10px 0 12px; border-bottom: 1px solid var(--border); margin-bottom: 16px;
  display: flex; flex-wrap: wrap; gap: 10px 18px; align-items: center;
}
.tabs { display: inline-flex; background: var(--surface-2); border-radius: 8px; padding: 3px; }
.tabs button {
  border: 0; background: transparent; color: var(--text-secondary); font: inherit; font-size: 14px;
  padding: 5px 12px; border-radius: 6px; cursor: pointer;
}
.tabs button[aria-pressed="true"] { background: var(--surface-1); color: var(--text-primary); font-weight: 600; box-shadow: 0 1px 2px rgba(0,0,0,.12); }
.group { display: inline-flex; align-items: center; gap: 6px; font-size: 14px; color: var(--text-secondary); }
.chip {
  display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--border); background: var(--surface-1);
  color: var(--text-primary); border-radius: 999px; padding: 3px 10px; font: inherit; font-size: 13px; cursor: pointer;
}
.chip[aria-pressed="false"] { opacity: .5; }
.dot { width: 9px; height: 9px; border-radius: 50%; flex: none; }
input[type="search"], select {
  font: inherit; font-size: 14px; padding: 5px 9px; border-radius: 7px; border: 1px solid var(--border);
  background: var(--surface-1); color: var(--text-primary);
}
input[type="search"] { width: 220px; }
input[type="range"] { width: 110px; accent-color: var(--bar); }
.count { width: 100%; font-size: 14px; color: var(--text-secondary); }
.card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-bottom: 12px; }
.card-head { display: flex; gap: 12px; align-items: baseline; justify-content: space-between; flex-wrap: wrap; }
.card-title { font-size: 17px; font-weight: 650; margin: 0; }
.card-title a { color: var(--text-primary); text-decoration: none; }
.card-title a:hover { text-decoration: underline; }
.code { display: inline-block; min-width: 36px; font-weight: 700; color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.muted { color: var(--text-secondary); font-size: 14px; }
.desc { color: var(--text-secondary); font-size: 14px; margin: 2px 0 10px; }
.meter { display: flex; align-items: center; gap: 10px; margin: 8px 0; font-size: 14px; }
.track { position: relative; flex: 0 0 220px; height: 8px; border-radius: 4px; background: var(--track); overflow: hidden; }
.fill { position: absolute; inset: 0 auto 0 0; border-radius: 0 4px 4px 0; background: var(--bar); }
.stats { display: flex; flex-wrap: wrap; gap: 4px 16px; font-size: 14px; color: var(--text-secondary); margin: 4px 0 8px; }
.stats b { color: var(--text-primary); font-weight: 600; font-variant-numeric: tabular-nums; }
.who { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 4px; }
.who span { font-size: 13px; background: var(--surface-2); border-radius: 6px; padding: 2px 8px; }
table { width: 100%; border-collapse: collapse; font-size: 14px; margin: 10px 0 4px; }
th { text-align: left; font-weight: 600; color: var(--text-secondary); border-bottom: 1px solid var(--border); padding: 6px 8px; font-size: 13px; }
td { border-bottom: 1px solid var(--border); padding: 6px 8px; vertical-align: top; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
tr:last-child td { border-bottom: 0; }
.toggle { margin-top: 8px; border: 0; background: none; color: var(--text-link); font: inherit; font-size: 14px; cursor: pointer; padding: 4px 0; }
.quotes { margin-top: 8px; border-top: 1px solid var(--border); }
.quote { padding: 12px 0; border-bottom: 1px solid var(--border); }
.quote:last-child { border-bottom: 0; }
.quote blockquote { margin: 0 0 6px; font-size: 15px; line-height: 1.55; overflow-wrap: anywhere; }
.qmeta { display: flex; flex-wrap: wrap; gap: 4px 14px; align-items: center; font-size: 13px; color: var(--text-secondary); }
.qmeta .stance { display: inline-flex; align-items: center; gap: 6px; color: var(--text-primary); font-weight: 600; }
.qmeta a { color: var(--text-link); text-decoration: none; }
.qmeta a:hover { text-decoration: underline; }
.qwho { font-size: 13px; font-weight: 600; margin-bottom: 4px; }
.review { margin-top: 6px; display: inline-block; font-size: 13px; color: var(--warning-ink); background: var(--warning-bg); border-radius: 6px; padding: 2px 8px; }
.more { margin-top: 6px; }
.empty { color: var(--text-secondary); padding: 30px 0; text-align: center; }
footer { margin-top: 30px; font-size: 13px; color: var(--text-secondary); }
@media (max-width: 640px) { .track { flex-basis: 120px; } input[type="search"] { width: 100%; } }
</style>
</head>
<body>
<div class="viz-root">
<div class="wrap">
  <h1 id="title"></h1>
  <p class="sub" id="subtitle"></p>
  <div class="tiles" id="tiles"></div>
  <details class="about">
    <summary>How to read this page</summary>
    <ul id="about"></ul>
  </details>
  <div class="controls">
    <div class="tabs" role="group" aria-label="View" id="tabs"></div>
    <div class="group" id="stances" role="group" aria-label="Stances"></div>
    <label class="group">Stance score ≥ <input type="range" id="minStance" min="0" max="1" step="0.05" value="0"> <b id="minStanceVal">0.00</b></label>
    <label class="group"><input type="checkbox" id="reviewOnly"> Needs review only</label>
    <label class="group" id="topicWrap">Topic <select id="topic"></select></label>
    <label class="group" id="sortWrap">Sort <select id="sort">
      <option value="posts">Most posts with findings</option>
      <option value="share">Highest share of posts</option>
      <option value="followers">Most followers</option>
    </select></label>
    <input type="search" id="search" placeholder="Search text or @account" aria-label="Search">
    <div class="count" id="count" aria-live="polite"></div>
  </div>
  <main id="content"></main>
  <footer id="footer"></footer>
</div>
</div>
<script type="application/json" id="data">__DATA__</script>
<script>
"use strict";
const DATA = JSON.parse(document.getElementById("data").textContent);
const STANCE_SLOT = {endorses: 1, questions: 2, reports: 3, rebuts: 4, unclear: 5};
const STANCE_HELP = {
  endorses: "pushes the claim", questions: "hints at it or raises doubt", reports: "relays it without taking a side",
  rebuts: "argues against it (often wrong on hostile replies)", unclear: "Jev can't tell",
};
const claimBySlug = Object.fromEntries(DATA.claims.map(c => [c.slug, c]));
const fmt = n => n.toLocaleString("en-US");
const f2 = x => (x == null ? "–" : x.toFixed(2));
const pct = (a, b) => (b ? Math.round(100 * a / b) : 0);
const state = { view: "claims", stances: new Set(["endorses"]), minStance: 0, reviewOnly: false,
                topic: "all", sort: "posts", query: "" };

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "style") node.setAttribute("style", v);
    else node.setAttribute(k, v);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function stanceDot(stance) {
  return el("span", {class: "dot", style: `background: var(--series-${STANCE_SLOT[stance] || 1})`, "aria-hidden": "true"});
}

function meter(value, total, label, tip) {
  const share = total ? Math.min(1, value / total) : 0;
  return el("div", {class: "meter", title: tip},
    el("div", {class: "track", role: "img", "aria-label": tip},
      el("div", {class: "fill", style: `width: ${(share * 100).toFixed(1)}%`})),
    el("span", {}, label));
}

/* ---------- header ---------- */
function header() {
  const r = DATA.run;
  document.getElementById("title").textContent = `Run ${r.id}: what Jev found`;
  const parts = [];
  if (r.start && r.end) parts.push(`Posts from ${r.start} to ${r.end}`);
  if (r.terms.length) parts.push(`found through ${r.terms.join(", ")}`);
  parts.push(`classified by ${r.model}`);
  document.getElementById("subtitle").textContent = parts.join(" · ");

  const catalog = DATA.entries.filter(e => e.c);
  const endorsing = catalog.filter(e => e.s === "endorses");
  const endorsingAccounts = new Set(endorsing.map(e => e.a)).size;
  const tiles = [
    [fmt(DATA.totals.sentences), "sentences classified"],
    [fmt(DATA.totals.health_claims), `health claims (score ≥ ${DATA.cutoffs.health})`],
    [fmt(catalog.reduce((n, e) => n + e.n, 0)), "match a catalog claim"],
    [fmt(endorsing.reduce((n, e) => n + e.n, 0)), "endorse a catalog claim"],
    [`${endorsingAccounts} of ${DATA.totals.accounts}`, "accounts endorse at least one claim"],
  ];
  const box = document.getElementById("tiles");
  for (const [num, lbl] of tiles) box.append(el("div", {class: "tile"}, el("div", {class: "num", text: num}), el("div", {class: "lbl", text: lbl})));

  const about = [
    "Every quote is the exact sentence from the account's own post (no reposts), with a link to it on X.",
    "Scores are Jev's confidence from 0 to 1, not the probability that it is right. 'claim' = is this a health claim; 'match' = is it this catalog claim; 'stance' = how sure Jev is of the stance it gave.",
    `A claim score from ${DATA.cutoffs.health} to ${DATA.cutoffs.sure} is borderline: it is counted but flagged for review, because more of these turn out not to be health claims.`,
    `A match below ${DATA.cutoffs.match} is flagged for review: Jev wasn't sure which catalog claim it is (often it was torn between overlapping claims).`,
    "Jev's 'rebuts' is often wrong on hostile anti-vaccine replies: it was right only 2 of 8 times in the accuracy check. Check those by hand.",
    "Repeated identical posts are shown once, with how many times they were posted.",
    "Jev doesn't judge whether a claim is true. The claim catalog defines which claims are counted.",
  ];
  const list = document.getElementById("about");
  for (const line of about) list.append(el("li", {text: line}));
  document.getElementById("footer").textContent =
    `Generated ${DATA.run.generated} from the project database. This file quotes real posts and names accounts: keep it private.`;
}

/* ---------- controls ---------- */
function controls() {
  const tabs = document.getElementById("tabs");
  for (const [view, label] of [["claims", "By claim"], ["accounts", "By account"], ["gaps", "Outside the catalog"]]) {
    const b = el("button", {type: "button", "aria-pressed": String(state.view === view), text: label});
    b.addEventListener("click", () => {
      state.view = view;
      render();
      const top = document.getElementById("content").getBoundingClientRect().top + window.scrollY - 170;
      if (window.scrollY > top) window.scrollTo({top});
    });
    tabs.append(b);
  }
  const stances = document.getElementById("stances");
  stances.append("Stance");
  for (const s of DATA.stances) {
    const b = el("button", {type: "button", class: "chip", "aria-pressed": String(state.stances.has(s)), title: STANCE_HELP[s]}, stanceDot(s), s);
    b.addEventListener("click", () => {
      state.stances.has(s) ? state.stances.delete(s) : state.stances.add(s);
      b.setAttribute("aria-pressed", String(state.stances.has(s)));
      render();
    });
    stances.append(b);
  }
  const slider = document.getElementById("minStance");
  slider.addEventListener("input", () => {
    state.minStance = Number(slider.value);
    document.getElementById("minStanceVal").textContent = state.minStance.toFixed(2);
    render();
  });
  document.getElementById("reviewOnly").addEventListener("change", e => { state.reviewOnly = e.target.checked; render(); });
  const topic = document.getElementById("topic");
  topic.append(el("option", {value: "all", text: "All"}));
  for (const t of [...new Set(DATA.claims.map(c => c.topic).filter(Boolean))]) topic.append(el("option", {value: t, text: t}));
  topic.addEventListener("change", () => { state.topic = topic.value; render(); });
  document.getElementById("sort").addEventListener("change", e => { state.sort = e.target.value; render(); });
  let timer;
  document.getElementById("search").addEventListener("input", e => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.query = e.target.value.trim().toLowerCase(); render(); }, 150);
  });
}

function visibleEntries() {
  const gaps = state.view === "gaps";
  const q = state.query;
  const accountQuery = q.startsWith("@") ? q.slice(1) : null;
  return DATA.entries.filter(e => {
    if (gaps ? e.c : !e.c) return false;
    if (!state.stances.has(e.s)) return false;
    if ((e.ps ?? 0) < state.minStance) return false;
    if (state.reviewOnly && !e.r.length) return false;
    if (!gaps && state.topic !== "all" && (claimBySlug[e.c] || {}).topic !== state.topic) return false;
    if (accountQuery !== null) return e.a.toLowerCase().includes(accountQuery);
    if (q && !e.t.toLowerCase().includes(q) && !e.a.toLowerCase().includes(q)) return false;
    return true;
  });
}

const sentences = list => list.reduce((n, e) => n + e.n, 0);
const mean = (list, key) => {
  let total = 0, weight = 0;
  for (const e of list) if (e[key] != null) { total += e[key] * e.n; weight += e.n; }
  return weight ? total / weight : null;
};
const postsOf = list => new Set(list.flatMap(e => e.p)).size;

/* ---------- quotes ---------- */
function quote(e, showAccount) {
  const claim = claimBySlug[e.c];
  const meta = [el("span", {class: "stance"}, stanceDot(e.s), `${e.s} ${f2(e.ps)}`), `claim ${f2(e.ph)}`];
  if (e.c) meta.push(`match ${f2(e.pm)}`);
  if (e.n > 1) meta.push(`posted ${e.n} times, ${e.d1} to ${e.d2}`);
  else if (e.d1) meta.push(e.d1);
  if (e.u) meta.push(el("a", {href: e.u, target: "_blank", rel: "noopener noreferrer", text: "View on X ↗"}));
  return el("div", {class: "quote"},
    showAccount ? el("div", {class: "qwho", text: "@" + e.a}) :
      (claim ? el("div", {class: "qwho"}, el("span", {class: "code", text: claim.code}), claim.label) : null),
    el("blockquote", {text: `“${e.t}”`}),
    el("div", {class: "qmeta"}, meta.map(m => el("span", {}, m))),
    e.r.length ? el("div", {class: "review", text: "⚠ Review: " + e.r.join("; ")}) : null);
}

function quoteList(list, showAccount) {
  const sorted = [...list].sort((x, y) => (y.ps ?? 0) - (x.ps ?? 0) || (x.d1 || "").localeCompare(y.d1 || ""));
  const box = el("div", {class: "quotes"});
  let shown = 0;
  const more = el("button", {type: "button", class: "toggle more"});
  function next() {
    sorted.slice(shown, shown + 25).forEach(e => box.insertBefore(quote(e, showAccount), more));
    shown = Math.min(sorted.length, shown + 25);
    more.textContent = `Show more (${sorted.length - shown} left)`;
    more.hidden = shown >= sorted.length;
  }
  more.addEventListener("click", next);
  box.append(more);
  next();
  return box;
}

function expandable(list, showAccount) {
  const wrap = el("div");
  const n = sentences(list);
  const button = el("button", {type: "button", class: "toggle", "aria-expanded": "false", text: `Show quotes (${fmt(list.length)} distinct)`});
  let box = null;
  button.addEventListener("click", () => {
    if (box) { box.remove(); box = null; button.setAttribute("aria-expanded", "false"); button.textContent = `Show quotes (${fmt(list.length)} distinct)`; return; }
    box = quoteList(list, showAccount);
    wrap.append(box);
    button.setAttribute("aria-expanded", "true");
    button.textContent = "Hide quotes";
  });
  wrap.append(button);
  return wrap;
}

/* ---------- views ---------- */
function claimsView(list) {
  const byClaim = new Map();
  for (const e of list) (byClaim.get(e.c) || byClaim.set(e.c, []).get(e.c)).push(e);
  const cards = [...byClaim.entries()].sort((a, b) => new Set(b[1].map(e => e.a)).size - new Set(a[1].map(e => e.a)).size || sentences(b[1]) - sentences(a[1]));
  return cards.map(([slug, items]) => {
    const claim = claimBySlug[slug] || {code: "", label: slug, description: ""};
    const perAccount = new Map();
    for (const e of items) perAccount.set(e.a, (perAccount.get(e.a) || 0) + e.n);
    const who = [...perAccount.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    const review = items.reduce((n, e) => n + e.rv, 0);
    const total = DATA.totals.accounts;
    return el("section", {class: "card"},
      el("div", {class: "card-head"},
        el("h2", {class: "card-title"}, el("span", {class: "code", text: claim.code}), claim.label),
        el("span", {class: "muted", text: `${fmt(sentences(items))} sentences · ${fmt(items.length)} distinct`})),
      claim.description ? el("p", {class: "desc", text: claim.description}) : null,
      meter(who.length, total, `${who.length} of ${total} accounts`, `${who.length} of the ${total} collected accounts (${pct(who.length, total)}%)`),
      el("div", {class: "stats"},
        el("span", {}, "average stance ", el("b", {text: f2(mean(items, "ps"))})),
        el("span", {}, "average match ", el("b", {text: f2(mean(items, "pm"))})),
        el("span", {}, el("b", {text: fmt(review)}), " need review")),
      el("div", {class: "who"}, who.slice(0, 14).map(([a, n]) => el("span", {text: `@${a} ${n}`})),
        who.length > 14 ? el("span", {text: `+${who.length - 14} more`}) : null),
      expandable(items, true));
  });
}

function accountsView(list, gaps) {
  const byAccount = new Map();
  for (const e of list) (byAccount.get(e.a) || byAccount.set(e.a, []).get(e.a)).push(e);
  const rows = [...byAccount.entries()].map(([name, items]) => {
    const info = DATA.accounts[name] || {};
    const posts = postsOf(items);
    return {name, items, info, posts, share: info.sampled ? posts / info.sampled : 0};
  });
  const key = {posts: r => r.posts, share: r => r.share, followers: r => r.info.followers || 0}[state.sort];
  rows.sort((a, b) => key(b) - key(a) || (a.info.rank || 0) - (b.info.rank || 0));
  return rows.map(({name, items, info, posts}) => {
    const review = items.reduce((n, e) => n + e.rv, 0);
    const profile = el("a", {href: "https://x.com/" + encodeURIComponent(name), target: "_blank", rel: "noopener noreferrer", text: "@" + name});
    const card = el("section", {class: "card"},
      el("div", {class: "card-head"},
        el("h2", {class: "card-title"}, profile),
        el("span", {class: "muted", text: `${info.followers != null ? fmt(info.followers) + " followers" : ""}${info.rank ? " · selection rank #" + info.rank : ""}`})),
      info.sampled ? meter(posts, info.sampled, `${posts} of ${info.sampled} sampled posts (${pct(posts, info.sampled)}%)`,
        `${posts} of this account's ${info.sampled} collected posts have at least one sentence shown here`) : null);
    const stats = [el("span", {}, el("b", {text: fmt(sentences(items))}), " sentences")];
    const claims = new Map();
    for (const e of items) if (e.c) (claims.get(e.c) || claims.set(e.c, []).get(e.c)).push(e);
    if (!gaps) stats.push(el("span", {}, el("b", {text: claims.size}), claims.size === 1 ? " claim" : " claims"));
    stats.push(el("span", {}, "average stance ", el("b", {text: f2(mean(items, "ps"))})));
    if (!gaps) stats.push(el("span", {}, "average match ", el("b", {text: f2(mean(items, "pm"))})));
    if (review) stats.push(el("span", {}, el("b", {text: fmt(review)}), " need review"));
    card.append(el("div", {class: "stats"}, stats));
    if (!gaps) {
      const table = el("table", {},
        el("thead", {}, el("tr", {},
          el("th", {text: "Claim"}), el("th", {class: "n", text: "Sentences"}), el("th", {class: "n", text: "Posts"}),
          el("th", {class: "n", text: "Avg stance"}), el("th", {class: "n", text: "Avg match"}), el("th", {class: "n", text: "Review"}))),
        el("tbody", {}, [...claims.entries()]
          .sort((a, b) => postsOf(b[1]) - postsOf(a[1]) || sentences(b[1]) - sentences(a[1]))
          .map(([slug, group]) => {
            const c = claimBySlug[slug] || {code: "", label: slug};
            const r = group.reduce((n, e) => n + e.rv, 0);
            return el("tr", {},
              el("td", {}, el("span", {class: "code", text: c.code}), c.label),
              el("td", {class: "n", text: fmt(sentences(group))}), el("td", {class: "n", text: fmt(postsOf(group))}),
              el("td", {class: "n", text: f2(mean(group, "ps"))}), el("td", {class: "n", text: f2(mean(group, "pm"))}),
              el("td", {class: "n", text: r ? fmt(r) : ""}));
          })));
      card.append(table);
    }
    card.append(expandable(items, false));
    return card;
  });
}

function render() {
  for (const b of document.querySelectorAll("#tabs button"))
    b.setAttribute("aria-pressed", String(b.textContent === {claims: "By claim", accounts: "By account", gaps: "Outside the catalog"}[state.view]));
  document.getElementById("topicWrap").hidden = state.view === "gaps";
  document.getElementById("sortWrap").hidden = state.view === "claims";
  const list = visibleEntries();
  const accounts = new Set(list.map(e => e.a)).size;
  const review = list.reduce((n, e) => n + e.rv, 0);
  const what = state.view === "gaps" ? "health claims outside the catalog" : "catalog-claim sentences";
  document.getElementById("count").textContent =
    `Showing ${fmt(sentences(list))} ${what} (${fmt(list.length)} distinct) from ${accounts} accounts` +
    (state.view === "gaps" ? "" : ` · ${fmt(review)} need review`) +
    (state.stances.has("endorses") && !state.stances.has("rebuts") ? " · Tip: also check 'rebuts', which hides some supporters" : "");
  const content = document.getElementById("content");
  content.replaceChildren();
  if (!list.length) { content.append(el("p", {class: "empty", text: "Nothing matches these filters."})); return; }
  const cards = state.view === "claims" ? claimsView(list) : accountsView(list, state.view === "gaps");
  content.append(...cards);
}

header();
controls();
render();
</script>
</body>
</html>
"""
