#!/usr/bin/env python3
"""Generate dark and light GitHub profile stats SVGs without exposing private repo names."""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

GRAPHQL_URL = "https://api.github.com/graphql"

# Intentionally omits all repository names/URLs/descriptions to prevent private repo leaks.
GRAPHQL_QUERY = """
query($login: String!, $cursor: String) {
  user(login: $login) {
    contributionsCollection {
      totalCommitContributions
      restrictedContributionsCount
      totalPullRequestContributions
      totalIssueContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            contributionCount
            date
          }
        }
      }
    }
    repositories(
      first: 100
      after: $cursor
      ownerAffiliations: OWNER
      isFork: false
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        isPrivate
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
  }
}
""".strip()

THEMES = {
    "dark": {
        "bg": "#0d1117",
        "tile": "#161b22",
        "border": "#30363d",
        "text": "#e6edf3",
        "muted": "#8b949e",
        "accent": "#58a6ff",
        "public": "#3fb950",
        "private": "#58a6ff",
        "track": "#21262d",
        "other": "#6e7681",
    },
    "light": {
        "bg": "#ffffff",
        "tile": "#f6f8fa",
        "border": "#d0d7de",
        "text": "#1f2328",
        "muted": "#656d76",
        "accent": "#0969da",
        "public": "#1a7f37",
        "private": "#0969da",
        "track": "#eaeef2",
        "other": "#8c959f",
    },
}


def graphql_request(token: str, login: str, cursor: str | None = None) -> dict:
    payload = json.dumps(
        {"query": GRAPHQL_QUERY, "variables": {"login": login, "cursor": cursor}}
    ).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-stats-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("errors"):
        messages = "; ".join(err.get("message", "Unknown GraphQL error") for err in data["errors"])
        raise RuntimeError(f"GitHub GraphQL error: {messages}")
    return data["data"]["user"]


def fetch_aggregate_stats(token: str, login: str) -> dict:
    user_data = graphql_request(token, login, cursor=None)
    contrib = user_data["contributionsCollection"]
    repo_nodes = list(user_data["repositories"]["nodes"])
    page_info = user_data["repositories"]["pageInfo"]

    while page_info["hasNextPage"]:
        next_data = graphql_request(token, login, cursor=page_info["endCursor"])
        repo_nodes.extend(next_data["repositories"]["nodes"])
        page_info = next_data["repositories"]["pageInfo"]

    days = [
        day
        for week in contrib["contributionCalendar"]["weeks"]
        for day in week["contributionDays"]
    ]
    days.sort(key=lambda d: d["date"])

    active_30d = sum(1 for d in days[-30:] if d["contributionCount"] > 0)

    streak = 0
    idx = len(days) - 1
    if idx >= 0 and days[idx]["contributionCount"] == 0:
        idx -= 1
    while idx >= 0 and days[idx]["contributionCount"] > 0:
        streak += 1
        idx -= 1

    public_repos = sum(1 for r in repo_nodes if not r["isPrivate"])
    private_repos = sum(1 for r in repo_nodes if r["isPrivate"])

    lang_totals: dict[str, dict[str, object]] = {}
    for repo in repo_nodes:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            color = edge["node"]["color"] or "#8b949e"
            size = int(edge["size"])
            if name not in lang_totals:
                lang_totals[name] = {"bytes": 0, "color": color}
            lang_totals[name]["bytes"] = int(lang_totals[name]["bytes"]) + size

    total_bytes = sum(int(v["bytes"]) for v in lang_totals.values())
    sorted_langs = sorted(
        lang_totals.items(), key=lambda item: int(item[1]["bytes"]), reverse=True
    )[:6]

    top_langs = [
        {
            "name": name,
            "color": str(info["color"]),
            "pct": (int(info["bytes"]) / total_bytes * 100.0) if total_bytes > 0 else 0.0,
        }
        for name, info in sorted_langs
    ]

    return {
        "total_contributions": int(contrib["contributionCalendar"]["totalContributions"]),
        "public_commits": int(contrib["totalCommitContributions"]),
        "private_commits": int(contrib["restrictedContributionsCount"]),
        "prs": int(contrib["totalPullRequestContributions"]),
        "issues": int(contrib["totalIssueContributions"]),
        "streak": streak,
        "active_30d": active_30d,
        "public_repos": public_repos,
        "private_repos": private_repos,
        "top_langs": top_langs,
        "updated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }


def render_svg(stats: dict, theme_name: str) -> str:
    t = THEMES[theme_name]
    esc = html.escape

    total_commits = stats["public_commits"] + stats["private_commits"]
    pub_pct = (stats["public_commits"] / total_commits * 100.0) if total_commits > 0 else 0.0
    priv_pct = (stats["private_commits"] / total_commits * 100.0) if total_commits > 0 else 0.0

    bar_w = 364.0
    pub_w = round(bar_w * (pub_pct / 100.0), 2) if total_commits > 0 else 0.0
    priv_w = round(bar_w - pub_w, 2)

    tiles = [
        (
            28,
            68,
            "12M Contributions",
            f"{stats['total_contributions']:,}",
            f"PRs {stats['prs']} · Issues {stats['issues']}",
        ),
        (
            214,
            68,
            "Commits (Pub / Priv)",
            f"{stats['public_commits']:,} / {stats['private_commits']:,}",
            f"{pub_pct:.1f}% public · {priv_pct:.1f}% private",
        ),
        (
            28,
            140,
            "Current Streak",
            f"{stats['streak']}d",
            f"{stats['active_30d']} / 30 active days",
        ),
        (
            214,
            140,
            "Owned Repositories",
            f"{stats['public_repos'] + stats['private_repos']}",
            f"{stats['public_repos']} public · {stats['private_repos']} private",
        ),
    ]

    tile_svg = []
    for x, y, label, value, sub in tiles:
        tile_svg.append(
            f'<rect x="{x}" y="{y}" width="178" height="62" rx="8" fill="{t["tile"]}" stroke="{t["border"]}" stroke-width="1"/>'
            f'<text x="{x + 12}" y="{y + 19}" font-size="11" font-weight="600" fill="{t["muted"]}">{esc(label)}</text>'
            f'<text x="{x + 12}" y="{y + 40}" font-size="16" font-weight="700" fill="{t["text"]}">{esc(value)}</text>'
            f'<text x="{x + 12}" y="{y + 54}" font-size="10.5" fill="{t["muted"]}">{esc(sub)}</text>'
        )

    lang_bar_w = 370.0
    lang_segments = []
    cur_x = 442.0
    used_pct = 0.0
    for lang in stats["top_langs"]:
        pct = float(lang["pct"])
        used_pct += pct
        seg_w = round(lang_bar_w * (pct / 100.0), 2)
        if seg_w > 0:
            lang_segments.append(
                f'<rect x="{cur_x:.2f}" y="76" width="{seg_w:.2f}" height="10" fill="{esc(lang["color"], quote=True)}"/>'
            )
            cur_x += seg_w
    rem_w = round(442.0 + lang_bar_w - cur_x, 2)
    if rem_w > 0.5:
        lang_segments.append(
            f'<rect x="{cur_x:.2f}" y="76" width="{rem_w:.2f}" height="10" fill="{t["other"]}"/>'
        )

    lang_rows = []
    for idx, lang in enumerate(stats["top_langs"]):
        row_y = 108 + idx * 24
        pct = float(lang["pct"])
        fill_w = max(2.0, round(150.0 * (pct / 100.0), 2))
        color = esc(lang["color"], quote=True)
        name = esc(str(lang["name"]))
        lang_rows.append(
            f'<circle cx="448" cy="{row_y - 4}" r="5" fill="{color}"/>'
            f'<text x="461" y="{row_y}" font-size="12" font-weight="600" fill="{t["text"]}">{name}</text>'
            f'<rect x="598" y="{row_y - 7}" width="150" height="6" rx="3" fill="{t["track"]}"/>'
            f'<rect x="598" y="{row_y - 7}" width="{fill_w:.2f}" height="6" rx="3" fill="{color}"/>'
            f'<text x="812" y="{row_y}" font-size="11.5" font-weight="600" text-anchor="end" fill="{t["muted"]}">{pct:.1f}%</text>'
        )

    if not lang_rows:
        lang_rows.append(
            f'<text x="442" y="114" font-size="12" fill="{t["muted"]}">No language data available</text>'
        )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="840" height="262" viewBox="0 0 840 262" role="img" aria-label="GitHub Activity and Language Breakdown">
  <defs>
    <clipPath id="commit-split-clip">
      <rect x="28" y="220" width="364" height="8" rx="4"/>
    </clipPath>
    <clipPath id="lang-bar-clip">
      <rect x="442" y="76" width="370" height="10" rx="5"/>
    </clipPath>
    <style>
      text {{
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
        font-variant-numeric: tabular-nums;
      }}
    </style>
  </defs>

  <rect x="0.5" y="0.5" width="839" height="261" rx="12" fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="1"/>

  <text x="28" y="34" font-size="15" font-weight="700" fill="{t["text"]}">Activity &amp; Language Breakdown</text>
  <text x="812" y="34" font-size="11.5" text-anchor="end" fill="{t["muted"]}">Public + Private · Updated {esc(stats["updated_utc"])}</text>
  <line x1="28" y1="50" x2="812" y2="50" stroke="{t["border"]}" stroke-width="1"/>

  {"".join(tile_svg)}

  <g clip-path="url(#commit-split-clip)">
    <rect x="28" y="220" width="364" height="8" fill="{t["track"]}"/>
    <rect x="28" y="220" width="{pub_w:.2f}" height="8" fill="{t["public"]}"/>
    <rect x="{28 + pub_w:.2f}" y="220" width="{priv_w:.2f}" height="8" fill="{t["private"]}"/>
  </g>
  <circle cx="33" cy="240" r="4" fill="{t["public"]}"/>
  <text x="42" y="244" font-size="11" fill="{t["muted"]}">Public commits ({pub_pct:.1f}%)</text>
  <circle cx="182" cy="240" r="4" fill="{t["private"]}"/>
  <text x="191" y="244" font-size="11" fill="{t["muted"]}">Private commits ({priv_pct:.1f}%)</text>

  <line x1="416" y1="66" x2="416" y2="242" stroke="{t["border"]}" stroke-width="1"/>

  <text x="442" y="68" font-size="11" font-weight="600" fill="{t["muted"]}">TOP LANGUAGES (OWNED NON-FORK REPOS)</text>
  <g clip-path="url(#lang-bar-clip)">
    <rect x="442" y="76" width="370" height="10" fill="{t["track"]}"/>
    {"".join(lang_segments)}
  </g>
  {"".join(lang_rows)}
</svg>
"""
    ET.fromstring(svg)
    return svg


def main() -> int:
    token = os.environ.get("STATS_TOKEN", "").strip()
    if not token:
        raise SystemExit("STATS_TOKEN environment variable is required.")

    login = os.environ.get("GITHUB_OWNER", "starlexleviaphan").strip() or "starlexleviaphan"
    stats = fetch_aggregate_stats(token, login)

    out_dir = Path("assets")
    out_dir.mkdir(parents=True, exist_ok=True)
    for theme in ("dark", "light"):
        svg_text = render_svg(stats, theme)
        (out_dir / f"stats-{theme}.svg").write_text(svg_text, encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
