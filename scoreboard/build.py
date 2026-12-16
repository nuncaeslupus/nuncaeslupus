"""Rebuild the scoreboard table in README.md.

Clones each public repo listed in repos.json (shallow), counts its test
functions, and writes a Markdown table between the scoreboard markers.
Every other column is a live badge rendered by a third party (GitHub
Actions, OpenSSF Scorecard, OpenSSF Best Practices, PyPI, browser stores),
so the numbers are not self-reported.

The test counts are served as shields.io endpoint badges from GitHub Pages
(gh-pages branch), so the README never needs a commit to main (main is
protected). After editing repos.json, run this script and commit README.md;
the scoreboard-check workflow fails the PR if you forget.

Usage: python scoreboard/build.py [--src DIR] [--badges DIR] [--skip-readme]
  --src DIR      use existing clones in DIR/<repo> instead of cloning.
  --badges DIR   write shields endpoint JSON (tests-<repo>.json, tests-total.json) to DIR.
  --skip-readme  do not rewrite README.md (what the scheduled workflow uses).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

OWNER = "nuncaeslupus"
ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
PAGES = f"https://{OWNER}.github.io/{OWNER}/scoreboard"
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
    return f"[![{alt}]({img})]({link})"


def tests_badge(name: str, label: str = "tests") -> str:
    url = f"{PAGES}/tests-{name}.json"
    return f"![{label}](https://img.shields.io/endpoint?url={url})"


def write_badges(out: Path, counts: dict[str, int]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    items = {**counts, "total": sum(counts.values())}
    for name, n in items.items():
        label = "test functions" if name == "total" else "tests"
        data = {"schemaVersion": 1, "label": label, "message": f"{n:,}", "color": "brightgreen"}
        (out / f"tests-{name}.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def row(entry: dict) -> str:
    r = entry["repo"]
    gh = f"https://github.com/{OWNER}/{r}"
    ci = badge(f"{gh}/actions/workflows/ci.yml/badge.svg", f"{gh}/actions/workflows/ci.yml", "CI")
    sc = badge(
        f"https://api.scorecard.dev/projects/github.com/{OWNER}/{r}/badge",
        f"https://scorecard.dev/viewer/?uri=github.com/{OWNER}/{r}",
        "OpenSSF Scorecard",
    )
    bp = badge(
        f"https://www.bestpractices.dev/projects/{entry['bp']}/badge",
        f"https://www.bestpractices.dev/projects/{entry['bp']}",
        "OpenSSF Best Practices",
    )
    users = []
    if "pypi" in entry:
        p = entry["pypi"]
        users.append(badge(f"https://img.shields.io/pypi/dm/{p}?label=PyPI", f"https://pypi.org/project/{p}/", "PyPI downloads"))
    if "chrome" in entry:
        c = entry["chrome"]
        users.append(badge(f"https://img.shields.io/chrome-web-store/users/{c}?label=Chrome", f"https://chromewebstore.google.com/detail/{c}", "Chrome users"))
    if "amo" in entry:
        a = entry["amo"]
        users.append(badge(f"https://img.shields.io/amo/users/{a}?label=Firefox", f"https://addons.mozilla.org/firefox/addon/{a}/", "Firefox users"))
    users.append(badge(f"https://img.shields.io/github/stars/{OWNER}/{r}?label=stars", f"{gh}/stargazers", "Stars"))
    mutation = entry.get("mutation", "")
    demo = f"[try it]({entry['demo']})" if "demo" in entry else ""
    return f"| [**{r}**]({gh}) | {entry['what']} | {tests_badge(r)} | {mutation} | {ci} | {sc} | {bp} | {' '.join(users)} | {demo} |"


def render(entries: list[dict]) -> str:
    lines = [
        START,
        "",
        f"{tests_badge('total', 'test functions')} across **{len(entries)} public repos**. Every repo runs CI and CodeQL on each push "
        "and is scored by the OpenSSF. The badges below are rendered live by those third parties, not by me.",
        "",
        "| Project | What it does | Tests | Mutation score | CI | Scorecard | Best Practices | Users | Demo |",
        "|---|---|--:|--:|---|---|---|---|---|",
        *(row(e) for e in entries),
        "",
        "<sub>Tests = test functions in the repo (parametrized cases count once), recounted daily by "
        "[scoreboard/build.py](scoreboard/build.py). Mutation score = share of injected bugs the tests catch, "
        "from the `mutation` field in [scoreboard/repos.json](scoreboard/repos.json); blank until measured.</sub>",
        "",
        END,
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", type=Path)
    parser.add_argument("--badges", type=Path)
    parser.add_argument("--skip-readme", action="store_true")
    args = parser.parse_args()
    entries = json.loads((Path(__file__).parent / "repos.json").read_text(encoding="utf-8"))
    if not args.skip_readme:
        write_readme(entries)
    if not args.badges:
        return
    counts: dict[str, int] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for e in entries:
            src = args.src / e["repo"] if args.src else clone(e["repo"], Path(tmp))
            counts[e["repo"]] = count_tests(src)
    write_badges(args.badges, counts)
    print(json.dumps(counts))


def write_readme(entries: list[dict]) -> None:
    text = README.read_text(encoding="utf-8")
    if START not in text or END not in text:
        raise SystemExit(f"README.md has no {START} ... {END} markers")
    head, rest = text.split(START, 1)
    README.write_text(head + render(entries) + rest.split(END, 1)[1], encoding="utf-8")


if __name__ == "__main__":
    main()
