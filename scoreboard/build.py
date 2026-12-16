"""Rebuild the scoreboard table in README.md.

Clones each public repo listed in repos.json (shallow), counts its test
functions, and writes a Markdown table between the scoreboard markers.
Every other column is a live badge rendered by a third party (GitHub
Actions, OpenSSF Scorecard, OpenSSF Best Practices, PyPI, browser stores),
so the numbers are not self-reported.

Usage: python scoreboard/build.py [--src DIR]
  --src DIR  use existing clones in DIR/<repo> instead of cloning.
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


def gif_url(repo: str) -> str:
    """The README demo GIF, re-recorded on each release onto the repo's `demo` branch."""
    return f"https://raw.githubusercontent.com/{OWNER}/{repo}/demo/demo.gif"


def badge(img: str, link: str, alt: str) -> str:
    return f"[![{alt}]({img})]({link})"


def row(entry: dict, tests: int) -> str:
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
    links = [f"[try it]({entry['demo']})"] if "demo" in entry else []
    if entry.get("gif"):
        links.append(f"[GIF]({gif_url(r)})")
    demo = " · ".join(links)
    return f"| [**{r}**]({gh}) | {entry['what']} | {tests:,} | {mutation} | {ci} | {sc} | {bp} | {' '.join(users)} | {demo} |"


def render(entries: list[dict], counts: dict[str, int]) -> str:
    total = sum(counts.values())
    lines = [
        START,
        "",
        f"**{total:,} test functions across {len(entries)} public repos.** Every repo runs CI and CodeQL on each push "
        "and is scored by the OpenSSF. The badges below are rendered live by those third parties, not by me.",
        "",
        "| Project | What it does | Tests | Mutation score | CI | Scorecard | Best Practices | Users | Demo |",
        "|---|---|--:|--:|---|---|---|---|---|",
        *(row(e, counts[e["repo"]]) for e in entries),
        "",
        "<sub>Tests = test functions in the repo (parametrized cases count once), recounted weekly by "
        "[scoreboard/build.py](scoreboard/build.py). Mutation score = share of injected bugs the tests catch, "
        "from the `mutation` field in [scoreboard/repos.json](scoreboard/repos.json); blank until measured.</sub>",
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
    text = README.read_text(encoding="utf-8")
    block = render(entries, counts)
    if START in text and END in text:
        head, rest = text.split(START, 1)
        text = head + block + rest.split(END, 1)[1]
    else:
        raise SystemExit(f"README.md has no {START} ... {END} markers")
    README.write_text(text, encoding="utf-8")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
