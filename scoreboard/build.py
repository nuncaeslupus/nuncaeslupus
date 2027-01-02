"""Rebuild the scoreboard table in README.md.

Clones each public repo listed in repos.json (shallow), counts its test
functions, and writes project cards between the scoreboard markers.
Each card's text is the sentence that opens the repo's README; "what" in
repos.json replaces it (for a README that is not in English).
The CI badge reads ci.yml; "ci" in repos.json names another workflow file.
Every other column is a live badge rendered by a third party (GitHub
Actions, OpenSSF Scorecard, OpenSSF Best Practices, PyPI, browser stores),
so the numbers are not self-reported. Browser-store user counts come from
the stats site (shields.io can no longer read the Chrome Web Store).

Usage: python scoreboard/build.py [--src DIR]
  --src DIR  use existing clones in DIR/<repo> instead of cloning.
"""

from __future__ import annotations

import argparse
import csv
import html
import io
import json
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

import readme

OWNER = "nuncaeslupus"
ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
START = "<!-- scoreboard:start -->"
END = "<!-- scoreboard:end -->"

SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "dist", "build", "target", ".claude"}
PATTERNS = {
    ".py": re.compile(r"^\s*(?:async\s+)?def\s+test_\w*\s*\(", re.M),
    ".rs": re.compile(r"^\s*#\[(?:tokio::)?test\]", re.M),
    "js": re.compile(r"^\s*(?:it|test)(?:\.each\([^)]*\))?\s*\(", re.M),
}
JS_EXT = (".ts", ".tsx", ".js", ".mjs", ".jsx")


def count_tests(repo_dir: Path) -> int:
    total = 0
    for path in repo_dir.rglob("*"):
        if not path.is_file() or SKIP_DIRS & set(path.relative_to(repo_dir).parts):
            continue
        name = path.name
        if name.endswith(".py"):
            pattern = PATTERNS[".py"]
        elif name.endswith(".rs"):
            pattern = PATTERNS[".rs"]
        elif name.endswith(JS_EXT) and (".test." in name or ".spec." in name):
            pattern = PATTERNS["js"]
        else:
            continue
        try:
            total += len(pattern.findall(path.read_text(encoding="utf-8", errors="ignore")))
        except OSError:
            continue
    return total


def clone(repo: str, dest: Path) -> Path:
    target = dest / repo
    subprocess.run(
        ["git", "clone", "--quiet", "--depth", "1", f"https://github.com/{OWNER}/{repo}", str(target)],
        check=True,
    )
    return target


def badge(img: str, link: str, alt: str) -> str:
    return f'<a href="{link}"><img src="{img}" alt="{alt}"></a>'


def store_users(repo: str) -> dict[str, str]:
    """Latest Chrome/Firefox user counts from the stats site's daily history.

    shields.io cannot read the Chrome Web Store any more, so the count comes from
    stats/build.py, which reads the public listing page every day.
    """
    url = f"https://raw.githubusercontent.com/{OWNER}/{OWNER}/gh-pages/stats/{repo}/history.csv"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            rows = list(csv.DictReader(io.StringIO(resp.read().decode("utf-8"))))
    except (OSError, ValueError):
        return {}
    last = rows[-1] if rows else {}
    return {k: last[k] for k in ("chrome_users", "amo_users") if last.get(k)}


def static_badge(label: str, value: str, color: str, link: str, logo: str = "") -> str:
    q = urllib.parse.quote
    img = f"https://img.shields.io/badge/{q(label)}-{q(value)}-{color}" + (f"?logo={logo}" if logo else "")
    return badge(img, link, f"{label}: {value}")


def people(count: str) -> str:
    n = int(count)
    return f"{n:,} user{'' if n == 1 else 's'}"


def card(entry: dict, tests: int, users: dict[str, str]) -> str:
    r = entry["repo"]
    gh = f"https://github.com/{OWNER}/{r}"
    # Every repo keeps its logo here, so a redesign shows up without touching this one.
    logo = f"https://raw.githubusercontent.com/{OWNER}/{r}/HEAD/docs/logo.svg"
    # GitHub's own badge shows each workflow's name ("ci" or "CI"); shields.io lets us fix the label.
    workflow = entry.get("ci", "ci.yml")
    ci = f"https://img.shields.io/github/actions/workflow/status/{OWNER}/{r}/{workflow}?branch=main&amp;label=CI&amp;logo=github"
    # OpenSSF's CDN can keep a stale 404 for the plain project URL, which its own badge shows as
    # "invalid repo path" (ossf/scorecard-webapp#1087). A query string avoids that cached entry.
    score = urllib.parse.quote(f"https://api.scorecard.dev/projects/github.com/{OWNER}/{r}?source=profile", safe="")
    quality = [
        badge(ci, f"{gh}/actions/workflows/{workflow}", "CI"),
        badge(
            f"https://img.shields.io/badge/dynamic/json?url={score}&amp;query=%24.score&amp;label=openssf%20scorecard&amp;color=blue",
            f"https://scorecard.dev/viewer/?uri=github.com/{OWNER}/{r}",
            "OpenSSF Scorecard",
        ),
    ]
    m = re.search(r"\((https://img\.shields\.io/endpoint[^)]+)\)\]\(([^)]+)\)", entry.get("mutation", ""))
    if m:
        quality.append(badge(m.group(1), m.group(2), "Mutation score"))
    usage = []
    if "pypi" in entry:
        p = entry["pypi"]
        usage.append(badge(f"https://img.shields.io/pypi/dm/{p}?label=PyPI", f"https://pypi.org/project/{p}/", "PyPI downloads"))
    if "chrome" in entry and "chrome_users" in users:
        link = f"https://chromewebstore.google.com/detail/{entry['chrome']}"
        usage.append(static_badge("Chrome", people(users['chrome_users']), "4285F4", link, "googlechrome"))
    if "amo" in entry and "amo_users" in users:
        link = f"https://addons.mozilla.org/firefox/addon/{entry['amo']}/"
        usage.append(static_badge("Firefox", people(users['amo_users']), "FF7139", link, "firefoxbrowser"))
    usage.append(badge(f"https://img.shields.io/github/stars/{OWNER}/{r}?label=stars", f"{gh}/stargazers", "Stars"))
    links = [f'<a href="{gh}">Code</a>']
    if "demo" in entry:
        links.append(f'<a href="{entry["demo"]}">Try it</a>')
    if entry["video"]:
        links.append(f'<a href="{gh}#readme">Watch the demo</a>')
    return "\n".join(
        [
            '<td width="50%" valign="top">',
            f'<h3><a href="{gh}"><img src="{logo}" width="40" height="40" align="absmiddle" alt=""></a>&nbsp; '
            f'<a href="{gh}">{r}</a></h3>',
            f"<sub>{entry['kind'].upper()}</sub>",
            f"<p>{html.escape(entry['what'], quote=False)}</p>",
            f"<p>{' '.join(usage)}</p>",
            f"<p>{' '.join(quality)}</p>",
            f"<p><sub><b>{tests:,}</b> tests</sub></p>",
            f"<p><b>{' · '.join(links)}</b></p>",
            "</td>",
        ]
    )


def render(entries: list[dict], counts: dict[str, int], users: dict[str, dict[str, str]]) -> str:
    total = sum(counts.values())
    bp = sum(1 for e in entries if "bp" in e)
    bp_text = f"all {bp}" if bp == len(entries) else f"{bp} of {len(entries)}"
    cells = [card(e, counts[e["repo"]], users.get(e["repo"], {})) for e in entries]
    rows = ["<tr>\n" + "\n".join(cells[i : i + 2]) + "\n</tr>" for i in range(0, len(cells), 2)]
    lines = [
        START,
        "",
        f"<p><b>{len(entries)} public projects · {total:,} tests · CI and CodeQL on every push · "
        f"{bp_text} at OpenSSF Best Practices “passing”</b><br>",
        '<sub>Badges are rendered live by GitHub, OpenSSF, PyPI and shields.io, not by me. '
        'Usage over time: <a href="https://nuncaeslupus.github.io/nuncaeslupus/stats/">stats page</a>.</sub></p>',
        "",
        "<table>",
        *rows,
        "</table>",
        "",
        "<sub>Tests = test functions in the repo (parametrized cases count once), recounted weekly by "
        '<a href="scoreboard/build.py">scoreboard/build.py</a>; browser-store users come from the stats page. '
        "Mutation score = share of injected bugs the tests catch.</sub>",
        "",
        END,
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", type=Path)
    args = parser.parse_args()
    entries = json.loads((Path(__file__).parent / "repos.json").read_text(encoding="utf-8"))
    counts: dict[str, int] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for e in entries:
            src = args.src / e["repo"] if args.src else clone(e["repo"], Path(tmp))
            counts[e["repo"]] = count_tests(src)
            about = (src / "README.md").read_text(encoding="utf-8")
            e["what"] = e.get("what") or readme.sentence(about)
            e["video"] = readme.video(about, e["repo"])
            if not e["what"]:
                raise SystemExit(f"{e['repo']}: its README has no bold opening sentence; add one, or set \"what\"")
    text = README.read_text(encoding="utf-8")
    users = {e["repo"]: store_users(e["repo"]) for e in entries if "chrome" in e or "amo" in e}
    block = render(entries, counts, users)
    if START in text and END in text:
        head, rest = text.split(START, 1)
        text = head + block + rest.split(END, 1)[1]
    else:
        raise SystemExit(f"README.md has no {START} ... {END} markers")
    README.write_text(text, encoding="utf-8")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
