#!/usr/bin/env python3
"""Generate dark and light GitHub profile stats and research SVGs without exposing private repo names."""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

GRAPHQL_URL = "https://api.github.com/graphql"
OPENALEX_AUTHOR_URL = "https://api.openalex.org/authors/{openalex_id}"
ORCID_WORKS_URL = "https://pub.orcid.org/v3.0/{orcid_id}/works"
SCOPUS_AUTHOR_ID = "57201780377"
DEFAULT_OPENALEX_ID = "A5069092877"
DEFAULT_ORCID_ID = "0000-0003-4763-533X"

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


def _fetch_json(url: str, headers: dict[str, str] | None = None) -> dict:
    req_headers = {"User-Agent": "profile-stats-generator"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _extract_orcid_doi(work_summary: dict) -> str | None:
    ext_ids = (work_summary.get("external-ids") or {}).get("external-id") or []
    fallback: str | None = None
    for item in ext_ids:
        if (item.get("external-id-type") or "").lower() != "doi":
            continue
        norm = (item.get("external-id-normalized") or {}).get("value")
        val = (norm or item.get("external-id-value") or "").strip()
        if not val:
            continue
        if (item.get("external-id-relationship") or "").lower() == "self":
            return val
        if fallback is None:
            fallback = val
    return fallback


def fetch_research_metrics(
    openalex_id: str = DEFAULT_OPENALEX_ID,
    orcid_id: str = DEFAULT_ORCID_ID,
) -> dict:
    result: dict = {
        "openalex_id": openalex_id,
        "orcid_id": orcid_id,
        "scopus_id": SCOPUS_AUTHOR_ID,
        "works_count": 0,
        "cited_by_count": 0,
        "h_index": 0,
        "i10_index": 0,
        "two_yr_mean_citedness": 0.0,
        "oa_works_count": 0,
        "counts_by_year": [],
        "publications": [],
        "has_openalex": False,
        "has_orcid": False,
        "updated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }

    try:
        oa_data = _fetch_json(OPENALEX_AUTHOR_URL.format(openalex_id=openalex_id))
        summary = oa_data.get("summary_stats") or {}
        raw_years = oa_data.get("counts_by_year") or []
        counts_by_year = sorted(
            (
                {
                    "year": int(item["year"]),
                    "works_count": int(item.get("works_count") or 0),
                    "oa_works_count": int(item.get("oa_works_count") or 0),
                    "cited_by_count": int(item.get("cited_by_count") or 0),
                }
                for item in raw_years
                if item.get("year") is not None
            ),
            key=lambda entry: entry["year"],
        )
        result.update(
            {
                "works_count": int(oa_data.get("works_count") or 0),
                "cited_by_count": int(oa_data.get("cited_by_count") or 0),
                "h_index": int(summary.get("h_index") or 0),
                "i10_index": int(summary.get("i10_index") or 0),
                "two_yr_mean_citedness": float(summary.get("2yr_mean_citedness") or 0.0),
                "oa_works_count": sum(item["oa_works_count"] for item in counts_by_year),
                "counts_by_year": counts_by_year,
                "has_openalex": True,
            }
        )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, ValueError, KeyError) as exc:
        print(f"Warning: OpenAlex fetch failed ({exc}); skipping research SVG update.", file=sys.stderr)

    try:
        orcid_data = _fetch_json(
            ORCID_WORKS_URL.format(orcid_id=orcid_id),
            headers={"Accept": "application/json"},
        )
        parsed_works: list[tuple[tuple[int, int, int], dict]] = []
        for group in orcid_data.get("group") or []:
            summaries = group.get("work-summary") or []
            if not summaries:
                continue
            work = summaries[0]
            title_val = (((work.get("title") or {}).get("title") or {}).get("value") or "").strip()
            if not title_val:
                continue
            pub_date = work.get("publication-date") or {}
            year_str = ((pub_date.get("year") or {}).get("value") or "").strip()
            month_str = ((pub_date.get("month") or {}).get("value") or "0").strip()
            day_str = ((pub_date.get("day") or {}).get("value") or "0").strip()
            sort_key = (
                int(year_str) if year_str.isdigit() else 0,
                int(month_str) if month_str.isdigit() else 0,
                int(day_str) if day_str.isdigit() else 0,
            )
            journal = ((work.get("journal-title") or {}).get("value") or "").strip()
            work_type = (work.get("type") or "").replace("-", " ").strip()
            parsed_works.append(
                (
                    sort_key,
                    {
                        "year": year_str or "n.d.",
                        "title": " ".join(title_val.split()),
                        "journal": " ".join(journal.split()),
                        "doi": _extract_orcid_doi(work),
                        "type": work_type,
                    },
                )
            )

        parsed_works.sort(key=lambda item: item[0], reverse=True)
        result["publications"] = [item[1] for item in parsed_works[:5]]
        result["has_orcid"] = True
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, ValueError, KeyError) as exc:
        print(f"Warning: ORCID fetch failed ({exc}); skipping publications sync.", file=sys.stderr)

    return result


def render_research_svg(research: dict, theme_name: str) -> str:
    t = THEMES[theme_name]
    esc = html.escape

    works_count = int(research.get("works_count") or 0)
    cited_by = int(research.get("cited_by_count") or 0)
    h_index = int(research.get("h_index") or 0)
    i10_index = int(research.get("i10_index") or 0)
    two_yr = float(research.get("two_yr_mean_citedness") or 0.0)
    oa_works = int(research.get("oa_works_count") or 0)
    oa_pct = (oa_works / works_count * 100.0) if works_count > 0 else 0.0
    oa_bar_w = round(364.0 * min(oa_pct, 100.0) / 100.0, 2)

    tiles = [
        (28, 68, "Publications", f"{works_count:,}", f"OpenAlex {research.get('openalex_id', DEFAULT_OPENALEX_ID)}"),
        (214, 68, "Total Citations", f"{cited_by:,}", f"2-yr mean: {two_yr:.2f}"),
        (28, 140, "h-index / i10-index", f"{h_index} / {i10_index}", "Scientometric impact"),
        (214, 140, "Open Access Works", f"{oa_works:,}", f"{oa_pct:.0f}% of indexed works"),
    ]

    tile_svg = [
        f'<rect x="{x}" y="{y}" width="178" height="62" rx="8" fill="{t["tile"]}" stroke="{t["border"]}" stroke-width="1"/>'
        f'<text x="{x + 12}" y="{y + 19}" font-size="11" font-weight="600" fill="{t["muted"]}">{esc(label)}</text>'
        f'<text x="{x + 12}" y="{y + 40}" font-size="16" font-weight="700" fill="{t["text"]}">{esc(value)}</text>'
        f'<text x="{x + 12}" y="{y + 54}" font-size="10.5" fill="{t["muted"]}">{esc(sub)}</text>'
        for x, y, label, value, sub in tiles
    ]

    years = list(research.get("counts_by_year") or [])[-10:]
    chart_svg = []
    max_cites = max((int(item["cited_by_count"]) for item in years), default=0)
    max_works = max((int(item["works_count"]) for item in years), default=0)
    cite_scale = max(max_cites, 1)
    work_scale = max(max_works, 1)

    baseline_y = 204.0
    top_y = 92.0
    plot_h = baseline_y - top_y
    for grid_y in (top_y, top_y + plot_h / 2.0, baseline_y):
        dash = ' stroke-dasharray="3 3"' if grid_y != baseline_y else ""
        chart_svg.append(
            f'<line x1="442" y1="{grid_y:.1f}" x2="812" y2="{grid_y:.1f}" stroke="{t["border"]}" stroke-width="1"{dash}/>'
        )

    if years:
        slot_w = 370.0 / len(years)
        cite_bar_w = min(12.0, max(6.0, slot_w * 0.34))
        work_bar_w = min(9.0, max(5.0, slot_w * 0.25))
        gap = 2.0
        pair_w = cite_bar_w + gap + work_bar_w

        for idx, item in enumerate(years):
            slot_x = 442.0 + idx * slot_w
            pair_x = slot_x + (slot_w - pair_w) / 2.0
            cites = int(item["cited_by_count"])
            works = int(item["works_count"])

            cite_h = (cites / cite_scale) * plot_h if cites > 0 else 0.0
            work_h = (works / work_scale) * (plot_h * 0.85) if works > 0 else 0.0
            if cites > 0:
                cite_h = max(cite_h, 4.0)
            if works > 0:
                work_h = max(work_h, 4.0)

            cite_x = pair_x
            work_x = pair_x + cite_bar_w + gap
            cite_y = baseline_y - cite_h
            work_y = baseline_y - work_h

            if cite_h > 0:
                chart_svg.append(
                    f'<rect x="{cite_x:.2f}" y="{cite_y:.2f}" width="{cite_bar_w:.2f}" height="{cite_h:.2f}" rx="2" fill="{t["accent"]}"/>'
                    f'<text x="{cite_x + cite_bar_w / 2:.2f}" y="{cite_y - 4:.2f}" font-size="9" font-weight="600" text-anchor="middle" fill="{t["text"]}">{cites}</text>'
                )
            else:
                chart_svg.append(
                    f'<rect x="{cite_x:.2f}" y="{baseline_y - 2:.2f}" width="{cite_bar_w:.2f}" height="2" rx="1" fill="{t["track"]}"/>'
                )

            if work_h > 0:
                chart_svg.append(
                    f'<rect x="{work_x:.2f}" y="{work_y:.2f}" width="{work_bar_w:.2f}" height="{work_h:.2f}" rx="2" fill="{t["public"]}"/>'
                    f'<text x="{work_x + work_bar_w / 2:.2f}" y="{work_y - 4:.2f}" font-size="9" font-weight="600" text-anchor="middle" fill="{t["public"]}">{works}</text>'
                )
            else:
                chart_svg.append(
                    f'<rect x="{work_x:.2f}" y="{baseline_y - 2:.2f}" width="{work_bar_w:.2f}" height="2" rx="1" fill="{t["track"]}"/>'
                )

            chart_svg.append(
                f'<text x="{slot_x + slot_w / 2:.2f}" y="218" font-size="9.5" text-anchor="middle" fill="{t["muted"]}">{item["year"]}</text>'
            )
        range_label = f"{years[0]['year']}–{years[-1]['year']}"
    else:
        chart_svg.append(
            f'<text x="442" y="140" font-size="12" fill="{t["muted"]}">No yearly citation data available</text>'
        )
        range_label = "n/a"

    orcid_id = esc(str(research.get("orcid_id", DEFAULT_ORCID_ID)))
    scopus_id = esc(str(research.get("scopus_id", SCOPUS_AUTHOR_ID)))
    updated_utc = esc(str(research.get("updated_utc", "")))

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="840" height="262" viewBox="0 0 840 262" role="img" aria-label="Research and Scientometric Profile">
  <defs>
    <clipPath id="oa-bar-clip">
      <rect x="28" y="220" width="364" height="8" rx="4"/>
    </clipPath>
    <style>
      text {{
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
        font-variant-numeric: tabular-nums;
      }}
    </style>
  </defs>

  <rect x="0.5" y="0.5" width="839" height="261" rx="12" fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="1"/>

  <text x="28" y="34" font-size="15" font-weight="700" fill="{t["text"]}">Research &amp; Scientometric Profile</text>
  <text x="812" y="34" font-size="11.5" text-anchor="end" fill="{t["muted"]}">ORCID {orcid_id} · Scopus {scopus_id}</text>
  <line x1="28" y1="50" x2="812" y2="50" stroke="{t["border"]}" stroke-width="1"/>

  {"".join(tile_svg)}

  <g clip-path="url(#oa-bar-clip)">
    <rect x="28" y="220" width="364" height="8" fill="{t["track"]}"/>
    <rect x="28" y="220" width="{oa_bar_w:.2f}" height="8" fill="{t["public"]}"/>
  </g>
  <circle cx="33" cy="240" r="4" fill="{t["public"]}"/>
  <text x="42" y="244" font-size="11" fill="{t["muted"]}">Open Access ({oa_pct:.0f}%)</text>
  <text x="392" y="244" font-size="11" text-anchor="end" fill="{t["muted"]}">Updated {updated_utc}</text>

  <line x1="416" y1="66" x2="416" y2="242" stroke="{t["border"]}" stroke-width="1"/>

  <text x="442" y="68" font-size="11" font-weight="600" fill="{t["muted"]}">CITATIONS &amp; PUBLICATIONS BY YEAR</text>
  <text x="812" y="68" font-size="11" text-anchor="end" fill="{t["muted"]}">{esc(range_label)}</text>
  {"".join(chart_svg)}

  <rect x="442" y="236" width="8" height="8" rx="2" fill="{t["accent"]}"/>
  <text x="454" y="244" font-size="11" fill="{t["muted"]}">Citations (peak {max_cites}/yr)</text>
  <rect x="596" y="236" width="8" height="8" rx="2" fill="{t["public"]}"/>
  <text x="608" y="244" font-size="11" fill="{t["muted"]}">Publications (peak {max_works}/yr)</text>
</svg>
"""
    ET.fromstring(svg)
    return svg


def update_readme_publications(readme_path: Path, pubs: list[dict]) -> None:
    if not pubs or not readme_path.exists():
        return

    content = readme_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r"(<!-- PUBLICATIONS:START -->)(.*?)(<!-- PUBLICATIONS:END -->)",
        flags=re.DOTALL,
    )
    if not pattern.search(content):
        print(f"Warning: PUBLICATIONS markers not found in {readme_path}.", file=sys.stderr)
        return

    lines = []
    for pub in pubs:
        year = pub.get("year") or "n.d."
        title = pub.get("title") or "Untitled"
        journal = pub.get("journal") or ""
        doi = pub.get("doi")
        parts = [f"- **{year}** — *{title}*"]
        if journal:
            parts.append(f"— {journal}")
        if doi:
            parts.append(f"([DOI](https://doi.org/{doi}))")
        lines.append(" ".join(parts))

    replacement_body = "\n" + "\n".join(lines) + "\n"
    updated = pattern.sub(rf"\1{replacement_body}\3", content, count=1)
    if updated != content:
        readme_path.write_text(updated, encoding="utf-8")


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

    research = fetch_research_metrics()
    if research.get("has_openalex"):
        for theme in ("dark", "light"):
            research_svg = render_research_svg(research, theme)
            (out_dir / f"research-{theme}.svg").write_text(research_svg, encoding="utf-8")

    if research.get("has_orcid") and research.get("publications"):
        update_readme_publications(Path("README.md"), research["publications"])

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
