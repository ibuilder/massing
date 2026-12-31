"""The setup steps people copy must name files that exist and a path the API can start with.

Until 2026-12-31 the home page and docs/getting-started.md both said `pip install -r requirements.txt` in
services/api, where there is no such file, and then started the API with `PYTHONPATH=src`, which cannot import
`aec_data`. Nobody following the page could get past step two, and no test read it.
Run: python test_setup_commands.py"""
import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGES = ["README.md", "AGENTS.md", "docs/index.html", "docs/getting-started.md", "docs/deploy.md", "docs/mcp.md",
         "docs/mcp-skills/SKILL.md", "docs/authoring-modules.md", "docs/user-guide/drawings.md", "docs/user-guide/troubleshooting.md"]


def blocks(text: str, page: str) -> list[str]:
    if page.endswith(".html"):
        return [html.unescape(re.sub(r"<[^>]+>", "", b)) for b in re.findall(r"<pre>(.*?)</pre>", text, re.S)]
    return re.findall(r"^```(?:bash|sh)?\n(.*?)^```", text, re.S | re.M)


def problems(block: str) -> list[str]:
    """Follow `cd` from the repository root down the block. Each `cd services/...` starts again from the root."""
    here, bad = ROOT, []
    for line in block.splitlines():
        for m in re.finditer(r"\bcd (\S+)|-r (\S+\.(?:txt|in|lock))\b", line):
            if m[1]:
                if "git clone" in line and m[1] != "massing":
                    bad.append(f"the clone makes `massing`, not `{m[1]}`")
                elif (ROOT / m[1]).is_dir():
                    here = ROOT / m[1]
            elif not (here / m[2]).is_file():
                bad.append(f"no file {m[2]} in {here.relative_to(ROOT)}")
        path = re.search(r"PYTHONPATH\s*=\s*(\"[^\"]*\"|'[^']*'|\S+)", line.split(" #")[0])    # what runs, not the comment after it
        if "aec_api.main:app" in line and path and "data/src" not in path[1]:
            bad.append("the API needs services/data/src on PYTHONPATH as well")
    return bad


# the three steps that were wrong are caught, and their replacements are not
assert len(problems("git clone https://x/massing.git && cd Massing\ncd services/api\npip install -r requirements.txt\n"
                    "PYTHONPATH=src uvicorn aec_api.main:app")) == 3
assert not problems("cd services/api\npip install -r requirements.in -r requirements-dev.txt\n"
                    'PYTHONPATH="src:../data/src" uvicorn aec_api.main:app')
assert len(problems("cd services/api\nPYTHONPATH=src uvicorn aec_api.main:app   # Windows: set PYTHONPATH=src;../data/src")) == 1
assert len(problems("cd services/api\npip install -r services/api/requirements.in")) == 1

seen, wrong = 0, []
for page in PAGES:
    for block in blocks((ROOT / page).read_text(encoding="utf-8"), page):
        seen += len(re.findall(r"-r \S+\.(?:txt|in|lock)|aec_api\.main:app", block))
        wrong += [f"{page}: {p}" for p in problems(block)]
assert seen >= 6, f"only {seen} setup commands found, so this is reading the wrong thing"
assert not wrong, "\n".join(wrong)
print(f"SETUP COMMANDS OK - {seen} install and start commands on {len(PAGES)} pages")
