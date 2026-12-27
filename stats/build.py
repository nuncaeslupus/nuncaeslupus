#!/usr/bin/env python3
"""Usage statistics site for every public repo of OWNER: `build.py <out dir>`.

The repo list is read from GitHub on each run (public, not forks, not archived, not the
profile repo itself), so a new public repo shows up by itself. scoreboard/repos.json sets
the order and adds what GitHub does not know (pypi, chrome, amo, stats); a repo that is not
in it is listed after those, with its GitHub description. If the listing fails, repos.json
alone is used.

The demo is the first GIF or WebP in each repo's README. The text of a repo in repos.json is
the sentence that opens its README, unless "what" there replaces it (for a README that is
not in English).

One overview page plus one page per repo, published on gh-pages under /stats/. Each source
is read from its own platform and never mixed with another:

- GitHub (every repo): stars over time, forks, watchers, open issues, release downloads.
  Traffic (views, clones, referrers, popular pages) needs TRAFFIC_TOKEN, a fine-grained
  token with Administration: read on the repos (GITHUB_TOKEN cannot read traffic); without
  it the traffic cards are skipped. GitHub keeps only 14 days, so days are merged into
  <repo>/traffic.csv and each day's referrers are logged to <repo>/referrers.csv.
- PyPI ("pypi" in repos.json): daily downloads without mirrors from pypistats.org (180 days),
  merged into <repo>/pypi.csv so the history outlives that window.
- Chrome Web Store ("chrome"): users and rating, read from the public listing page (there is
  no API). Firefox Add-ons ("amo"): daily users and rating from the AMO API. One row a day
  goes to <repo>/history.csv, so these build a trend from the first run on.
- "stats" in repos.json: a repo's own, richer stats page, linked from its card.

Any source that fails (rate limit, page change) is skipped for that run; saved data stays.
"""

import csv
import datetime
import html
import itertools
import json
import os
import re
import sys
import urllib.error
import urllib.request

OWNER = "nuncaeslupus"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scoreboard"))
import readme  # noqa: E402

UA = "stats-page (+https://github.com/nuncaeslupus/nuncaeslupus)"


def log(msg):
    print(msg, file=sys.stderr)


def fetch(url, token=None, accept="application/vnd.github+json", raw=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read()
    return body.decode("utf-8", "replace") if raw else json.loads(body)


def gh(path, token=None, **kw):
    """token None means GH_TOKEN; "" means no token."""
    return fetch(
        f"https://api.github.com/repos/{OWNER}/{path}",
        os.environ.get("GH_TOKEN") if token is None else token,
        **kw,
    )


def gh_pages(path, limit=20, **kw):
    out = []
    for page in range(1, limit + 1):
        sep = "&" if "?" in path else "?"
        batch = gh(f"{path}{sep}per_page=100&page={page}", **kw)
        out += batch
        if len(batch) < 100:
            break
    return out


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, fields, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def merge_daily(path, fields, new_rows):
    """Upsert rows by date into a CSV; returns all rows, oldest first."""
    days = {r["date"]: r for r in read_csv(path)}
    for r in new_rows:
        days[r["date"]] = {**days.get(r["date"], {}), **r}
    rows = [days[k] for k in sorted(days)]
    write_csv(path, fields, rows)
    return rows


def num(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return 0


# --------------------------------------------------------------------------- sources


def github_basics(repo):
    info = gh(repo)
    return {
        "stars": info["stargazers_count"],
        "forks": info["forks_count"],
        "watchers": info["subscribers_count"],
        "issues": info["open_issues_count"],
        "pushed": info["pushed_at"][:10],
        "created": info["created_at"][:10],
    }


def star_dates(repo):
    """Day each current star was given (GitHub returns starred_at with this media type)."""
    # GITHUB_TOKEN is refused here for other repos: use the traffic PAT, or no token at all.
    token = os.environ.get("TRAFFIC_TOKEN") or ""
    stars = gh_pages(
        f"{repo}/stargazers", token=token, accept="application/vnd.github.star+json"
    )
    return sorted(s["starred_at"][:10] for s in stars)


def release_downloads(repo):
    """[(tag, downloads)] newest first. Signatures and updater manifests are left out, and each
    file counts one less: sign-release.yml downloads every asset once to sign it."""
    rels = gh_pages(f"{repo}/releases", limit=5)
    rels.sort(key=lambda r: r.get("published_at") or r["created_at"], reverse=True)
    out = []
    for rel in rels:
        n = sum(
            max(0, a["download_count"] - 1)
            for a in rel["assets"]
            if a["name"] != "latest.json"
            and not a["name"].endswith(
                (".sigstore", ".sigstore.json", ".sig", ".pem", ".intoto.jsonl")
            )
        )
        out.append((rel["tag_name"], n))
    return out


TRAFFIC = ["Views", "Visitors", "Clones", "Cloners"]


def traffic(repo, out):
    token = os.environ.get("TRAFFIC_TOKEN")
    if not token:
        return None
    try:
        views = gh(f"{repo}/traffic/views", token)["views"]
        clones = gh(f"{repo}/traffic/clones", token)["clones"]
        refs = gh(f"{repo}/traffic/popular/referrers", token)
        paths = gh(f"{repo}/traffic/popular/paths", token)
    except (OSError, ValueError, KeyError) as e:  # HTTPError is an OSError
        log(f"{repo}: traffic skipped: {e}")
        return None
    new = {}
    for key, series in (("Views", views), ("Clones", clones)):
        uniq = "Visitors" if key == "Views" else "Cloners"
        for d in series:
            day = d["timestamp"][:10]
            new.setdefault(day, {"date": day})
            new[day][key], new[day][uniq] = d["count"], d["uniques"]
    rows = merge_daily(
        os.path.join(out, "traffic.csv"), ["date", *TRAFFIC], new.values()
    )
    today = datetime.datetime.now(datetime.UTC).date().isoformat()
    path = os.path.join(out, "referrers.csv")
    logged = [r for r in read_csv(path) if r["date"] != today]
    logged += [
        {
            "date": today,
            "referrer": r["referrer"],
            "views": r["count"],
            "visitors": r["uniques"],
        }
        for r in refs
    ]
    write_csv(path, ["date", "referrer", "views", "visitors"], logged)
    prefix = f"/{OWNER}/{repo}"
    return {
        "rows": rows,
        "refs": [(r["referrer"], r["uniques"]) for r in refs],
        "paths": [(p["path"].removeprefix(prefix) or "/", p["uniques"]) for p in paths],
    }


def pypi(pkg, out):
    try:
        data = fetch(
            f"https://pypistats.org/api/packages/{pkg}/overall?mirrors=false",
            accept="application/json",
        )["data"]
    except (OSError, ValueError, KeyError) as e:
        log(f"{pkg}: PyPI skipped: {e}")
        data = []
    new = [
        {"date": d["date"], "Downloads": d["downloads"]}
        for d in data
        if d.get("category") == "without_mirrors"
    ]
    return merge_daily(os.path.join(out, "pypi.csv"), ["date", "Downloads"], new)


def pypi_os(pkg):
    """Downloads of the last 180 days by operating system, as pip reports it."""
    try:
        data = fetch(
            f"https://pypistats.org/api/packages/{pkg}/system",
            accept="application/json",
        )["data"]
    except (OSError, ValueError, KeyError) as e:
        log(f"{pkg}: PyPI OS breakdown skipped: {e}")
        return []
    names = {"Darwin": "macOS", "null": "Unknown (no installer info)"}
    tot = {}
    for d in data:
        k = names.get(str(d.get("category")), str(d.get("category")))
        tot[k] = tot.get(k, 0) + d["downloads"]
    return sorted(tot.items(), key=lambda kv: -kv[1])


def chrome(ext_id):
    """(users, rating) from the public listing; the store has no API, so this is best effort."""
    try:
        page = fetch(
            f"https://chromewebstore.google.com/detail/{ext_id}?hl=en",
            accept="text/html",
            raw=True,
        )
    except OSError as e:
        log(f"chrome skipped: {e}")
        return None, None
    text = re.sub(r"<[^>]+>", " ", page).replace("\xa0", " ")
    users = re.search(r"([\d,.]+)\s*([KM]?)\+?\s+users?\b", text)
    rating = re.search(r"(\d(?:\.\d)?) out of 5", text)
    if not users:
        i = text.find("user")
        log(
            f"chrome: no user count found; near 'user': {text[max(0, i - 80) : i + 40]!r}"
        )
    return (
        int(
            float(users.group(1).replace(",", ""))
            * {"K": 1e3, "M": 1e6}.get(users.group(2), 1)
        )
        if users
        else None,
        float(rating.group(1)) if rating and float(rating.group(1)) > 0 else None,
    )


def amo(slug):
    try:
        d = fetch(
            f"https://addons.mozilla.org/api/v5/addons/addon/{slug}/",
            accept="application/json",
        )
    except (OSError, ValueError) as e:
        log(f"amo skipped: {e}")
        return None, None
    r = d.get("ratings") or {}
    return d.get("average_daily_users"), (
        round(r["average"], 1) if r.get("count") else None
    )


# --------------------------------------------------------------------------- rendering

COLORS = [
    "#2f6fdb",
    "#d9822b",
    "#2e9e6b",
    "#8a5cd1",
    "#c9435a",
    "#1f9fb4",
    "#b58a12",
    "#d35fb7",
    "#6b8e23",
    "#8a8a90",
]
CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1f;--muted:#6b6b70;--line:#e4e4e0;--track:#eeeeea}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--card:#1e1e21;--ink:#ececef;
--muted:#9a9aa2;--line:#2e2e33;--track:#2a2a2f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.45 system-ui,sans-serif}main{max-width:1000px;margin:0 auto;padding:28px 16px 48px}
h1{font-size:24px;margin:0}h2{font-size:15px;margin:0 0 12px}h3{font-size:13px;color:var(--muted);margin:22px 0 10px;
text-transform:uppercase;letter-spacing:.05em}.sub{color:var(--muted);margin:4px 0 20px}
.grid{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(300px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px}
.kpis{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));margin-bottom:14px}
.kpi b{display:block;font-size:26px;font-variant-numeric:tabular-nums}.kpi span{color:var(--muted);font-size:13px}
.wide{grid-column:1/-1}.legend{display:flex;flex-wrap:wrap;gap:12px;font-size:13px;color:var(--muted);margin-bottom:8px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px}
.row{display:grid;grid-template-columns:minmax(80px,40%) 1fr 44px;gap:8px;align-items:center;font-size:13px;margin:5px 0}
.row span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row .n{text-align:right;font-variant-numeric:tabular-nums}.bar{display:flex;height:14px;
background:var(--track);border-radius:4px;overflow:hidden}.bar i{display:block;height:100%}
.axis{display:flex;justify-content:space-between;color:var(--muted);font-size:12px}.note{color:var(--muted);font-size:13px}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:7px 8px;text-align:right;border-bottom:1px solid var(--line);
font-variant-numeric:tabular-nums;white-space:nowrap}td:first-child,th:first-child{text-align:left}
th{color:var(--muted);font-weight:500;font-size:12px}.scroll{overflow-x:auto}
.band{fill:var(--ink);opacity:0}.band:hover{opacity:.08}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--bg);padding:4px 8px;
border-radius:6px;font-size:13px;white-space:nowrap;display:none;z-index:9}
footer{color:var(--muted);font-size:13px;margin-top:20px}a{color:inherit}.back{color:var(--muted);font-size:13px}
"""

TIP_JS = """
const tip = document.getElementById("tip");
document.addEventListener("pointermove", e => {
  const t = e.target.closest("[data-tip]");
  if (!t) { tip.style.display = "none"; return; }
  // One line per series, each with its colour swatch; the first line (the day) in bold.
  const lines = t.dataset.tip.split("\\n"), cols = (t.dataset.colors || "").split("|");
  tip.replaceChildren(...lines.map((text, i) => {
    const row = document.createElement("div");
    if (lines.length > 1 && i === 0) row.style.fontWeight = "600";
    const c = cols[i - (lines.length > 1 ? 1 : 0)];
    if (c && (lines.length === 1 || i > 0)) {
      const sw = document.createElement("i");
      sw.style.cssText = "display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px;border:1px solid var(--bg);background:" + c;
      row.append(sw);
    }
    row.append(text);
    return row;
  }));
  tip.style.display = "block";
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.max(4, Math.min(e.clientX + 12, innerWidth - r.width - 4)) + "px";
  tip.style.top = Math.max(4, e.clientY - r.height - 10) + "px";
});
document.addEventListener("pointerleave", () => { tip.style.display = "none"; });
"""


def esc(x):
    return html.escape(str(x))


def fmt(n):
    return "–" if n is None or n == "" else f"{n:,}" if isinstance(n, int) else str(n)


def bars(items):
    top = max((v for _, v in items), default=0) or 1
    return (
        "".join(
            f'<div class="row"><span title="{esc(k)}">{esc(k)}</span><div class="bar">'
            f'<i style="width:{100 * v / top:.2f}%;background:{COLORS[0]}" data-tip="{esc(k)} · {v}"></i></div>'
            f'<span class="n">{fmt(v)}</span></div>'
            for k, v in items
        )
        or '<p class="note">Nothing yet.</p>'
    )


def legend(names):
    return (
        '<div class="legend">'
        + "".join(
            f'<span><i style="background:{COLORS[k]}"></i>{esc(n)}</span>'
            for k, n in enumerate(names)
        )
        + "</div>"
    )


def line_chart(rows, names, what, height=180):
    """rows: [{"date": ..., name: value}], oldest first. One hover band per day lists every series."""
    pts = [
        (datetime.date.fromisoformat(r["date"]), [num(r.get(n)) for n in names])
        for r in rows
    ]
    if len(pts) < 2:
        return '<p class="note">The trend appears once there are two days of data.</p>'
    w, h = 900, 220
    span = (pts[-1][0] - pts[0][0]).days or 1
    top = max(max(v) for _, v in pts) or 1

    def x(day):
        return (day - pts[0][0]).days * w / span

    def y(v):
        return h - 4 - v * (h - 8) / top

    xs = [x(d) for d, _ in pts]
    edges = [0, *((a + b) / 2 for a, b in itertools.pairwise(xs)), w]
    bands = "".join(
        f'<rect class="band" x="{edges[i]:.1f}" y="0" width="{edges[i + 1] - edges[i]:.1f}" height="{h}" '
        f'data-colors="{"|".join(COLORS[: len(names)])}" data-tip="{d}&#10;'
        + "&#10;".join(esc(f"{n}: {v[k]:,}") for k, n in enumerate(names))
        + '"/>'
        for i, (d, v) in enumerate(pts)
    )
    lines = "".join(
        f'<polyline fill="none" stroke="{COLORS[k]}" stroke-width="2.5" vector-effect="non-scaling-stroke" '
        'points="' + " ".join(f"{x(d):.1f},{y(v[k]):.1f}" for d, v in pts) + '"/>'
        for k in range(len(names))
    )
    return (
        (legend(names) if len(names) > 1 else "")
        + f'<div class="axis"><span>{fmt(top)}</span></div>'
        f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" width="100%" height="{height}" role="img" '
        f'aria-label="{esc(what)} from {pts[0][0]} to {pts[-1][0]}">{lines}{bands}</svg>'
        f'<div class="axis"><span>{pts[0][0]}</span><span>{pts[-1][0]}</span></div>'
    )


def cumulative(dates, start, today):
    """Daily running total from a sorted list of event dates."""
    if not dates:
        return []
    d0 = min(datetime.date.fromisoformat(dates[0]), datetime.date.fromisoformat(start))
    end = datetime.date.fromisoformat(today)
    rows, i, n, d = [], 0, 0, d0
    while d <= end:
        while i < len(dates) and dates[i] <= d.isoformat():
            n, i = n + 1, i + 1
        rows.append({"date": d.isoformat(), "Stars": n})
        d += datetime.timedelta(days=1)
    return rows


def card(title, body, wide=False):
    return (
        f'<div class="card{" wide" if wide else ""}"><h2>{esc(title)}</h2>{body}</div>'
    )


def kpis(items):
    return (
        '<div class="kpis">'
        + "".join(
            f'<div class="card kpi"><b>{fmt(v)}</b><span>{esc(k)}</span></div>'
            for k, v in items
        )
        + "</div>"
    )


def page(title, sub, body, today, up=False):
    back = '<a class="back" href="../">← All repos</a>' if up else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}</title>
<style>{CSS}</style></head><body><main>{back}<h1>{esc(title)}</h1><p class="sub">{sub}</p>{body}
<footer>Updated {today} by <a href="https://github.com/{OWNER}/{OWNER}/blob/main/stats/build.py">stats/build.py</a>.
Each number comes from its own platform: GitHub, PyPI (pypistats.org, without mirrors), Chrome Web Store, Firefox Add-ons.
Data as CSV in each repo's folder.</footer></main><div id="tip"></div><script>{TIP_JS}</script></body></html>"""


def sum_last(rows, key, days, today):
    since = (
        datetime.date.fromisoformat(today) - datetime.timedelta(days=days)
    ).isoformat()
    return sum(num(r.get(key)) for r in rows if r["date"] > since)


def repo_page(e, s, today):
    r = e["repo"]
    gh_url = f"https://github.com/{OWNER}/{r}"
    links = [f'<a href="{gh_url}">GitHub</a>']
    if "pypi" in e:
        links.append(f'<a href="https://pypi.org/project/{e["pypi"]}/">PyPI</a>')
    if "chrome" in e:
        links.append(
            f'<a href="https://chromewebstore.google.com/detail/{e["chrome"]}">Chrome Web Store</a>'
        )
    if "amo" in e:
        links.append(
            f'<a href="https://addons.mozilla.org/firefox/addon/{e["amo"]}/">Firefox Add-ons</a>'
        )
    if "stats" in e:
        links.append(
            f'<a href="{e["stats"]}"><b>Full download stats (all platforms)</b></a>'
        )
    body = []
    if e.get("video"):
        body.append(
            card(
                "Demo",
                f'<img src="{esc(e["video"])}" alt="{esc(r)} demo" '
                'style="width:100%;border-radius:8px" loading="lazy">',
                True,
            )
        )

    b = s["github"]
    t = s.get("traffic")
    head = [
        ("Stars", b["stars"]),
        ("Forks", b["forks"]),
        ("Watchers", b["watchers"]),
        ("Open issues + PRs", b["issues"]),
    ]
    if t:
        head.append(
            ("Visitors, last 14 days", sum_last(t["rows"], "Visitors", 14, today))
        )
    if s["releases"]:
        head.append(("Release downloads", sum(n for _, n in s["releases"])))
    body += ["<h3>GitHub</h3>", kpis(head), '<div class="grid">']
    if t:
        body.append(
            card(
                "Views and unique visitors per day",
                line_chart(t["rows"], ["Views", "Visitors"], "Views"),
                True,
            )
        )
        body.append(
            card(
                "Clones per day",
                '<p class="note">Mostly CI jobs, cloud agent sessions, Dependabot and crawlers, '
                "not people: GitHub counts every checkout and does not say who cloned. Shown for completeness only.</p>"
                + line_chart(t["rows"], ["Clones", "Cloners"], "Clones", height=120),
                True,
            )
        )
        body.append(card("Where visitors come from (last 14 days)", bars(t["refs"])))
        body.append(card("Most visited pages (last 14 days)", bars(t["paths"][:10])))
    else:
        body.append(
            card(
                "Traffic",
                '<p class="note">Views and clones appear once the TRAFFIC_TOKEN secret is set.</p>',
                True,
            )
        )
    body.append(
        card("Stars over time", line_chart(s["stars"], ["Stars"], "Stars"), True)
    )
    if s["releases"]:
        body.append(
            card("Downloads per release (newest first)", bars(s["releases"][:15]), True)
        )
    body.append("</div>")

    if "pypi" in e:
        rows = s["pypi"]
        body += [
            f"<h3>PyPI · {esc(e['pypi'])}</h3>",
            kpis(
                [
                    ("Downloads, last 7 days", sum_last(rows, "Downloads", 7, today)),
                    ("Downloads, last 30 days", sum_last(rows, "Downloads", 30, today)),
                    ("Downloads, all recorded", sum(num(x["Downloads"]) for x in rows)),
                ]
            ),
            '<div class="grid">',
            card(
                "Downloads per day (without mirrors)",
                line_chart(rows, ["Downloads"], "PyPI downloads"),
                True,
            ),
            card(
                "Who downloads it: operating system, last 180 days",
                '<p class="note">Unknown = no pip or OS info: security scanners, mirrors and '
                "bots. Linux is mostly CI and cloud agents. Windows and macOS are the "
                "likeliest people.</p>" + bars(s.get("pypi_os", [])),
                True,
            ),
            "</div>",
        ]

    store = [k for k in ("chrome", "amo") if k in e]
    if store:
        hist = s["history"]
        last = hist[-1] if hist else {}
        items = []
        if "chrome" in e:
            items += [
                ("Chrome users", num(last.get("chrome_users")) or None),
                ("Chrome rating", last.get("chrome_rating") or None),
            ]
        if "amo" in e:
            items += [
                ("Firefox daily users", num(last.get("amo_users")) or None),
                ("Firefox rating", last.get("amo_rating") or None),
            ]
        names = [
            n for k, n in (("chrome", "chrome_users"), ("amo", "amo_users")) if k in e
        ]
        rows = [
            {
                "date": h["date"],
                **{
                    ("Chrome" if n == "chrome_users" else "Firefox"): h.get(n)
                    for n in names
                },
            }
            for h in hist
        ]
        body += [
            "<h3>Browser stores</h3>",
            kpis(items),
            '<div class="grid">',
            card(
                "Users over time",
                line_chart(
                    rows,
                    [("Chrome" if n == "chrome_users" else "Firefox") for n in names],
                    "Users",
                ),
                True,
            ),
            "</div>",
        ]
    return page(
        r, f"{esc(e['what'])}<br>{' · '.join(links)}", "".join(body), today, up=True
    )


def index_page(entries, stats, today):
    has_t = any(stats[e["repo"]].get("traffic") for e in entries)
    head = (
        ["Repo", "Stars", "Forks"]
        + (["Visitors 14d"] if has_t else [])
        + ["Release downloads", "PyPI 30d", "Store users", ""]
    )
    rows, total = [], {"stars": 0, "vis": 0, "pypi": 0}
    combined = {}
    for e in entries:
        s = stats[e["repo"]]
        b, t = s["github"], s.get("traffic")
        vis = sum_last(t["rows"], "Visitors", 14, today) if t else None
        if t:
            for x in t["rows"]:
                combined.setdefault(
                    x["date"], {"date": x["date"], "Views": 0, "Visitors": 0}
                )
                combined[x["date"]]["Views"] += num(x.get("Views"))
                combined[x["date"]]["Visitors"] += num(x.get("Visitors"))
        rel = sum(n for _, n in s["releases"]) if s["releases"] else None
        py = sum_last(s["pypi"], "Downloads", 30, today) if "pypi" in e else None
        last = s["history"][-1] if s["history"] else {}
        users = None
        if "chrome" in e or "amo" in e:
            users = num(last.get("chrome_users")) + num(last.get("amo_users"))
        total["stars"] += b["stars"]
        total["vis"] += vis or 0
        total["pypi"] += py or 0
        cells = [
            f'<a href="{e["repo"]}/"><b>{esc(e["repo"])}</b></a>',
            fmt(b["stars"]),
            fmt(b["forks"]),
        ]
        cells += [fmt(vis)] if has_t else []
        cells += [
            fmt(rel),
            fmt(py),
            fmt(users),
            f'<a href="{e["repo"]}/">details →</a>',
        ]
        rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    table = (
        '<div class="scroll"><table><tr>'
        + "".join(f"<th>{h}</th>" for h in head)
        + "</tr>"
        + "".join(rows)
        + "</table></div>"
    )
    tiles = [("Repos", len(entries)), ("Stars", total["stars"])]
    if has_t:
        tiles.append(("Visitors, last 14 days", total["vis"]))
    tiles.append(("PyPI downloads, last 30 days", total["pypi"]))
    body = [kpis(tiles), card("Every repo", table)]

    def pivot(series):
        """{name: rows} -> rows with one column per name, for one multi-line chart."""
        days = {}
        for name, rws in series.items():
            for x in rws:
                days.setdefault(x["date"], {"date": x["date"]})[name] = x["value"]
        return [days[k] for k in sorted(days)]

    def top(series, title):
        """At most len(COLORS) lines in one chart: the series with the highest latest value."""
        if len(series) <= len(COLORS):
            return title, series
        last = {k: num(v[-1]["value"]) if v else 0 for k, v in series.items()}
        keep = sorted(series, key=lambda k: -last[k])[: len(COLORS)]
        return f"{title} (top {len(COLORS)})", {k: series[k] for k in keep}

    charts = []
    vis = {
        e["repo"]: [{"date": x["date"], "value": x.get("Visitors")} for x in t["rows"]]
        for e in entries
        if (t := stats[e["repo"]].get("traffic"))
    }
    if vis:
        charts.append(top(vis, "Unique visitors per day, by repo"))
    py = {
        e["pypi"]: [
            {"date": x["date"], "value": x.get("Downloads")}
            for x in stats[e["repo"]]["pypi"]
        ]
        for e in entries
        if "pypi" in e
    }
    if py:
        charts.append(top(py, "PyPI downloads per day, by package"))
    st = {
        e["repo"]: [
            {"date": h["date"], "value": h["stars"]}
            for h in stats[e["repo"]]["history"]
        ]
        for e in entries
    }
    charts.append(top(st, "Stars by repo (daily snapshot)"))
    body.append(
        '<div class="grid" style="margin-top:14px">'
        + "".join(
            card(title, line_chart(pivot(sr), list(sr), title), True)
            for title, sr in charts
        )
        + "</div>"
    )
    if combined:
        body.append(
            '<div class="grid" style="margin-top:14px">'
            + card(
                "Views across all repos per day",
                line_chart(
                    [combined[k] for k in sorted(combined)],
                    ["Views", "Visitors"],
                    "Views",
                ),
                True,
            )
            + "</div>"
        )
    return page(
        "Project statistics",
        f'Usage of <a href="https://github.com/{OWNER}">{OWNER}</a>\'s public repos, '
        "each from its own platform.",
        "".join(body),
        today,
    )


# --------------------------------------------------------------------------- main

HIST = [
    "date",
    "stars",
    "forks",
    "watchers",
    "issues",
    "release_downloads",
    "chrome_users",
    "chrome_rating",
    "amo_users",
    "amo_rating",
]


def collect(e, out, today):
    r = e["repo"]
    os.makedirs(out, exist_ok=True)
    s = {"github": github_basics(r)}
    try:
        s["stars"] = cumulative(star_dates(r), s["github"]["created"], today)
    except (OSError, ValueError) as err:
        log(f"{r}: stars timeline skipped: {err}")
        s["stars"] = []
    try:
        s["releases"] = release_downloads(r)
    except (OSError, ValueError) as err:
        log(f"{r}: releases skipped: {err}")
        s["releases"] = []
    s["traffic"] = traffic(r, out)
    if "pypi" in e:
        s["pypi"] = pypi(e["pypi"], out)
        s["pypi_os"] = pypi_os(e["pypi"])
    row = {
        "date": today,
        **{k: s["github"][k] for k in ("stars", "forks", "watchers", "issues")},
        "release_downloads": sum(n for _, n in s["releases"]),
    }
    if "chrome" in e:
        u, rt = chrome(e["chrome"])
        row |= {
            "chrome_users": u if u is not None else "",
            "chrome_rating": rt if rt is not None else "",
        }
    if "amo" in e:
        u, rt = amo(e["amo"])
        row |= {
            "amo_users": u if u is not None else "",
            "amo_rating": rt if rt is not None else "",
        }
    # A failed store read keeps the day's earlier value rather than blanking it.
    old = {x["date"]: x for x in read_csv(os.path.join(out, "history.csv"))}.get(
        today, {}
    )
    row = {k: (v if v != "" else old.get(k, "")) for k, v in row.items()}
    s["history"] = merge_daily(os.path.join(out, "history.csv"), HIST, [row])
    if not s[
        "stars"
    ]:  # no timestamps without the PAT: fall back to the daily snapshots
        s["stars"] = [{"date": h["date"], "Stars": h["stars"]} for h in s["history"]]
    return s


def public_repos():
    """Names and descriptions of OWNER's public repos, minus forks, archived ones and the
    profile repo, in creation order."""
    out = []
    for page in range(1, 11):
        batch = fetch(
            f"https://api.github.com/users/{OWNER}/repos?type=owner&sort=created"
            f"&direction=asc&per_page=100&page={page}",
            os.environ.get("GH_TOKEN"),
        )
        out += [
            {"repo": r["name"], "what": r.get("description") or ""}
            for r in batch
            if not (r["private"] or r["fork"] or r["archived"] or r["name"] == OWNER)
        ]
        if len(batch) < 100:
            break
    return out


def all_entries(listed, curated):
    """curated (repos.json) order first, then every other listed repo. A curated repo that
    GitHub no longer lists as public is dropped, unless the listing itself failed."""
    if listed is None:
        return curated
    names = {r["repo"] for r in listed}
    known = {e["repo"] for e in curated}
    return [e for e in curated if e["repo"] in names] + [
        r for r in listed if r["repo"] not in known
    ]


def add_readme(entry, curated, description):
    """Fill in the entry's text and video from its README."""
    r = entry["repo"]
    try:
        text = fetch(f"https://raw.githubusercontent.com/{OWNER}/{r}/HEAD/README.md", raw=True)
    except (OSError, ValueError) as err:
        log(f"{r}: README not read: {err}")
        text = ""
    entry["video"] = readme.video(text, r)
    if curated:
        entry["what"] = entry.get("what") or readme.sentence(text) or description


def main(out):
    with open(os.path.join(ROOT, "scoreboard", "repos.json")) as f:
        curated = json.load(f)
    try:
        listed = public_repos()
    except (OSError, ValueError, KeyError) as err:
        log(f"repo listing failed, using repos.json only: {err}")
        listed = None
    entries = all_entries(listed, curated)
    known = {e["repo"] for e in curated}
    descriptions = {r["repo"]: r["what"] for r in listed or []}
    for e in entries:
        add_readme(e, e["repo"] in known, descriptions.get(e["repo"], ""))
    today = datetime.datetime.now(datetime.UTC).date().isoformat()
    os.makedirs(out, exist_ok=True)
    stats = {}
    for e in entries:
        try:
            stats[e["repo"]] = collect(e, os.path.join(out, e["repo"]), today)
        except (OSError, ValueError, KeyError) as err:
            log(f"{e['repo']}: skipped: {err}")
    entries = [e for e in entries if e["repo"] in stats]
    for e in entries:
        with open(os.path.join(out, e["repo"], "index.html"), "w") as f:
            f.write(repo_page(e, stats[e["repo"]], today))
    with open(os.path.join(out, "index.html"), "w") as f:
        f.write(index_page(entries, stats, today))
    log(f"wrote {len(entries)} repo pages to {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "site/stats")
