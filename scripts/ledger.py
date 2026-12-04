#!/usr/bin/env python3
"""Build the Upstream Ledger: merged work in other people's repositories.

Reads public pull requests and issues from the GitHub search API, then writes
assets/ledger-dark.svg, assets/ledger-light.svg and the README section between
the LEDGER markers. Standard library only.

Safety: any API error, incomplete search result, or a sudden drop to zero
merged PRs aborts before anything is written, so the README is never wiped.

Usage: GITHUB_TOKEN=... python3 scripts/ledger.py [--user sasmith-14]
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
ASSETS = ROOT / "assets"
START, END = "<!-- LEDGER:START -->", "<!-- LEDGER:END -->"

# (name, test) in ascending order. Thresholds are deliberately strict.
TIERS = [
    ("Explorer", "1+ merged PR", lambda m, r, top: m >= 1),
    ("Contributor", "5+ merged across 3+ repos", lambda m, r, top: m >= 5 and r >= 3),
    ("Regular", "15+ merged, or 5+ in one repo", lambda m, r, top: m >= 15 or top >= 5),
    ("Core-track", "40+ merged, or 15+ in one repo", lambda m, r, top: m >= 40 or top >= 15),
]

THEMES = {
    "dark": dict(bg="#0d1117", border="#30363d", fg="#e6edf3", muted="#8b949e",
                 faint="#21262d", accent="#3fb950", accent_dim="#238636"),
    "light": dict(bg="#ffffff", border="#d0d7de", fg="#1f2328", muted="#59636e",
                  faint="#eaeef2", accent="#1a7f37", accent_dim="#2da44e"),
}
FONT = "ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,'Liberation Mono',monospace"


class LedgerError(RuntimeError):
    pass


def api(path: str, token: str | None) -> dict:
    req = urllib.request.Request(
        "https://api.github.com" + path,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "upstream-ledger",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except Exception as exc:  # network, HTTP, JSON
        raise LedgerError(f"GET {path} failed: {exc}") from exc


def search(query: str, token: str | None) -> list[dict]:
    items, page = [], 1
    while True:
        q = urllib.parse.urlencode({"q": query, "per_page": 100, "page": page})
        data = api(f"/search/issues?{q}", token)
        if data.get("incomplete_results"):
            raise LedgerError(f"incomplete search results for {query!r}")
        items += data["items"]
        if len(items) >= data["total_count"] or not data["items"]:
            return items
        page += 1


def collect(user: str, token: str | None) -> dict:
    prs = search(f"author:{user} type:pr -user:{user}", token)
    fixed = search(f"author:{user} type:issue is:closed reason:completed -user:{user}", token)

    projects: dict[str, dict] = defaultdict(lambda: {"merged": [], "open": []})
    for pr in prs:
        repo = pr["repository_url"].split("/repos/", 1)[1]
        merged_at = (pr.get("pull_request") or {}).get("merged_at")
        entry = {
            "title": pr["title"],
            "url": pr["html_url"],
            "number": pr["number"],
            "date": (merged_at or pr["created_at"])[:10],
        }
        if merged_at:
            projects[repo]["merged"].append(entry)
        elif pr["state"] == "open":
            projects[repo]["open"].append(entry)
        # closed without merge: not shown

    projects = {k: v for k, v in projects.items() if v["merged"] or v["open"]}
    for repo, p in projects.items():
        p["stars"] = api(f"/repos/{repo}", token)["stargazers_count"]
        for key in ("merged", "open"):
            p[key].sort(key=lambda e: e["date"], reverse=True)

    merged = sum(len(p["merged"]) for p in projects.values())
    merged_repos = [r for r, p in projects.items() if p["merged"]]
    top = max((len(p["merged"]) for p in projects.values()), default=0)
    return {
        "user": user,
        "projects": projects,
        "merged": merged,
        "repos": len(merged_repos),
        "reach": sum(projects[r]["stars"] for r in merged_repos),
        "open": sum(len(p["open"]) for p in projects.values()),
        "fixed": len(fixed),
        "top": top,
        "date": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }


def tier(d: dict) -> tuple[int, str | None]:
    """Index of the highest tier reached (-1 = none) and progress text to the next."""
    idx = -1
    for i, (_, _, test) in enumerate(TIERS):
        if test(d["merged"], d["repos"], d["top"]):
            idx = i
    if idx + 1 >= len(TIERS):
        return idx, None
    name, rule, _ = TIERS[idx + 1]
    return idx, f"next: {name} ({rule})"


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def svg(d: dict, theme: str) -> str:
    c = THEMES[theme]
    W, pad = 820, 28
    rows = sorted(d["projects"].items(),
                  key=lambda kv: (-len(kv[1]["merged"]), -kv[1]["stars"], kv[0].lower()))
    row_h, rows_top = 28, 172
    legend_y = rows_top + len(rows) * row_h + 2
    ladder_top = legend_y + 26
    H = ladder_top + 102
    t_idx, nxt = tier(d)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'role="img" aria-labelledby="t">',
        f'<title id="t">Upstream Ledger for {esc(d["user"])}: {d["merged"]} merged pull requests '
        f'in {d["repos"]} repositories, {d["open"]} in review</title>',
        f'<style>text{{font-family:{FONT};fill:{c["fg"]}}} .m{{fill:{c["muted"]}}} '
        f'.a{{fill:{c["accent"]}}} .b{{font-weight:700}}</style>',
        f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="10" fill="{c["bg"]}" stroke="{c["border"]}"/>',
        # header
        f'<circle cx="{pad+5}" cy="34" r="5" fill="{c["accent"]}"/>',
        f'<text x="{pad+18}" y="39" font-size="15" class="b a" letter-spacing="2">UPSTREAM LEDGER</text>',
        f'<text x="{W-pad}" y="39" font-size="12" class="m" text-anchor="end">'
        f'merged work in other people\'s repositories</text>',
        f'<line x1="{pad}" y1="58" x2="{W-pad}" y2="58" stroke="{c["border"]}"/>',
    ]

    stats = [("MERGED", f'{d["merged"]}'), ("REPOS", f'{d["repos"]}'),
             ("STAR REACH", f'{d["reach"]:,}'), ("IN REVIEW", f'{d["open"]}'),
             ("ISSUES FIXED", f'{d["fixed"]}')]
    col = (W - 2 * pad) / len(stats)
    for i, (label, value) in enumerate(stats):
        x = pad + i * col
        cls = "b a" if i == 0 else "b"
        out.append(f'<text x="{x:.0f}" y="104" font-size="30" class="{cls}">{value}</text>')
        out.append(f'<text x="{x:.0f}" y="126" font-size="11" class="m" letter-spacing="1">{label}</text>')
    out.append(f'<line x1="{pad}" y1="146" x2="{W-pad}" y2="146" stroke="{c["border"]}"/>')

    # per-project rows: name | stars | blocks (filled = merged, hollow = in review) | count
    bx, bs, bg = 470, 14, 5
    for i, (repo, p) in enumerate(rows):
        y = rows_top + i * row_h
        out.append(f'<text x="{pad}" y="{y+4}" font-size="14">{esc(repo)}</text>')
        out.append(f'<text x="{bx-24}" y="{y+4}" font-size="13" class="m" text-anchor="end">'
                   f'★ {p["stars"]:,}</text>')
        x = bx
        for _ in p["merged"]:
            out.append(f'<rect x="{x}" y="{y-8}" width="{bs}" height="{bs}" rx="2" fill="{c["accent"]}"/>')
            x += bs + bg
        for _ in p["open"]:
            out.append(f'<rect x="{x+0.75}" y="{y-7.25}" width="{bs-1.5}" height="{bs-1.5}" rx="2" '
                       f'fill="none" stroke="{c["accent_dim"]}" stroke-width="1.5" stroke-dasharray="3 2"/>')
            x += bs + bg
        parts = ([f'{len(p["merged"])} merged'] if p["merged"] else []) + \
                ([f'{len(p["open"])} in review'] if p["open"] else [])
        label = " · ".join(parts)
        out.append(f'<text x="{W-pad}" y="{y+4}" font-size="12" class="m" text-anchor="end">{label}</text>')

    out.append(f'<text x="{W-pad}" y="{legend_y}" font-size="11" class="m" text-anchor="end">'
               f'■ merged   ▢ in review   ★ reach = combined stars of repos with a merged PR</text>')

    # tier ladder
    out.append(f'<line x1="{pad}" y1="{ladder_top-8}" x2="{W-pad}" y2="{ladder_top-8}" stroke="{c["border"]}"/>')
    ly = ladder_top + 24
    x0, x1 = pad + 8, W - pad - 8
    step = (x1 - x0) / (len(TIERS) - 1)
    out.append(f'<line x1="{x0}" y1="{ly}" x2="{x1}" y2="{ly}" stroke="{c["faint"]}" stroke-width="3"/>')
    if t_idx > 0:
        out.append(f'<line x1="{x0}" y1="{ly}" x2="{x0 + step*t_idx:.0f}" y2="{ly}" '
                   f'stroke="{c["accent"]}" stroke-width="3"/>')
    for i, (name, _, _) in enumerate(TIERS):
        x = x0 + step * i
        reached = i <= t_idx
        fill = c["accent"] if reached else c["bg"]
        stroke = c["accent"] if reached else c["border"]
        r = 7 if i == t_idx else 5
        out.append(f'<circle cx="{x:.0f}" cy="{ly}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        anchor = "start" if i == 0 else "end" if i == len(TIERS) - 1 else "middle"
        cls = "b a" if i == t_idx else ("" if reached else "m")
        out.append(f'<text x="{x:.0f}" y="{ly+26}" font-size="12" class="{cls}" '
                   f'text-anchor="{anchor}">{name}</text>')
    if nxt:
        out.append(f'<text x="{pad}" y="{H-18}" font-size="11" class="m">{esc(nxt)}</text>')
    out.append(f'<text x="{W-pad}" y="{H-18}" font-size="11" class="m" text-anchor="end">'
               f'updated {d["date"]}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def md_escape(s: str) -> str:
    return s.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def section(d: dict) -> str:
    rows = sorted(d["projects"].items(),
                  key=lambda kv: (-len(kv[1]["merged"]), -kv[1]["stars"], kv[0].lower()))
    alt = f'Upstream Ledger: {d["merged"]} merged PRs in {d["repos"]} repositories'
    lines = [
        START,
        "<!-- Generated by scripts/ledger.py. Edits here are overwritten. -->",
        "<picture>",
        '  <source media="(prefers-color-scheme: dark)" srcset="assets/ledger-dark.svg">',
        f'  <img alt="{alt}" src="assets/ledger-light.svg" width="100%">',
        "</picture>",
        "",
        "<details>",
        f'<summary><b>All upstream pull requests</b> ({d["merged"]} merged, {d["open"]} in review)</summary>',
        "",
        "| Project | Pull request | Status |",
        "|---|---|---|",
    ]
    for repo, p in rows:
        first = True
        for status, items in (("merged", p["merged"]), ("in review", p["open"])):
            for e in items:
                proj = f'[{repo}](https://github.com/{repo}) ★{p["stars"]:,}' if first else ""
                first = False
                lines.append(f'| {proj} | [{md_escape(e["title"])}]({e["url"]}) '
                             f'| {status} {e["date"]} |')
    lines += ["", "</details>", END]
    return "\n".join(lines)


def current_merged(readme: str) -> int:
    m = re.search(r"\((\d+) merged, \d+ in review\)", readme)
    return int(m.group(1)) if m else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("LEDGER_USER", "sasmith-14"))
    args = ap.parse_args()
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

    try:
        d = collect(args.user, token)
    except LedgerError as exc:
        print(f"ledger: {exc}; leaving files unchanged", file=sys.stderr)
        return 1

    readme = README.read_text()
    if START not in readme or END not in readme:
        print("ledger: README markers missing; leaving files unchanged", file=sys.stderr)
        return 1
    if d["merged"] == 0 and current_merged(readme) > 0:
        print("ledger: API returned 0 merged PRs but README shows some; refusing to overwrite",
              file=sys.stderr)
        return 1

    pre, rest = readme.split(START, 1)
    post = rest.split(END, 1)[1]

    # Only bump the "updated" date when the data itself changed.
    dark = ASSETS / "ledger-dark.svg"
    old = re.search(r"updated (\d{4}-\d{2}-\d{2})", dark.read_text()) if dark.exists() else None
    if old:
        same = dict(d, date=old.group(1))
        if (all((ASSETS / f"ledger-{t}.svg").exists()
                and (ASSETS / f"ledger-{t}.svg").read_text() == svg(same, t) for t in THEMES)
                and readme == pre + section(same) + post):
            print("ledger: no changes")
            return 0

    ASSETS.mkdir(exist_ok=True)
    for theme in THEMES:
        (ASSETS / f"ledger-{theme}.svg").write_text(svg(d, theme))
    README.write_text(pre + section(d) + post)
    t_idx, _ = tier(d)
    print(f'ledger: {d["merged"]} merged / {d["repos"]} repos / reach {d["reach"]} / '
          f'{d["open"]} in review / {d["fixed"]} fixed / tier {TIERS[t_idx][0] if t_idx >= 0 else "-"}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
