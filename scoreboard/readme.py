"""What a repo's README says about it: its opening sentence and its demo video.

Used by scoreboard/build.py (profile cards) and stats/build.py (stats pages), so a README
edit shows up on both without touching this repo.
"""

import re

OWNER = "nuncaeslupus"

COMMENT = re.compile(r"<!--.*?-->", re.S)
CODE_BLOCK = re.compile(r"^```.*?^```", re.M | re.S)
SENTENCE = re.compile(r"^\*\*(.+?)\*\*", re.M | re.S)
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
# An animated image, in Markdown or HTML. The quote or bracket after the extension keeps out
# plain links to a video.
VIDEO = re.compile(r"""(?:!\[[^\]]*\]\(|<img\b[^>]*?\ssrc=["'])([^"')\s]+\.(?:gif|webp))["')\s]""")


def sentence(text: str) -> str:
    """The bold line that opens the README, as plain text; "" if there is none before the
    first section."""
    top = re.split(r"^## ", COMMENT.sub("", text), maxsplit=1, flags=re.M)[0]
    m = SENTENCE.search(top)
    return " ".join(LINK.sub(r"\1", m[1]).replace("`", "").split()) if m else ""


def video(text: str, repo: str) -> str:
    """Absolute URL of the README's first GIF or WebP; "" if there is none."""
    m = VIDEO.search(CODE_BLOCK.sub("", COMMENT.sub("", text)))
    if not m:
        return ""
    if m[1].startswith("https://"):
        return m[1]
    return f"https://raw.githubusercontent.com/{OWNER}/{repo}/HEAD/{m[1].removeprefix('./').lstrip('/')}"
