"""Render public GitHub activity to self-contained SVGs. No third-party dependencies."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen

from palette import THEMES

OUT = Path(__file__).resolve().parents[1] / "assets" / "profile"
QUERY = """query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}"""
COLORS = {
    "dark": ["#263438", "#17504e", "#207f76", "#36b4a2", "#76f3d9"],
    "light": ["#e1edeb", "#b1e3d9", "#61bfaf", "#208b7c", "#00574e"],
}


def request(url, token=None, payload=None):
    headers = {"User-Agent": "AndrewMedvedev-profile-activity", "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    with urlopen(Request(url, data=data, headers=headers), timeout=30) as response:
        return response.read().decode("utf-8")


class PublicCalendarParser(HTMLParser):
    """Match the visible calendar's date cells to their public tooltip counts."""

    def __init__(self):
        super().__init__()
        self.cells = {}
        self.tooltips = {}
        self.active = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "td" and "ContributionCalendar-day" in attrs.get("class", ""):
            if attrs.get("id") and attrs.get("data-date"):
                self.cells[attrs["id"]] = attrs["data-date"]
        elif tag == "tool-tip" and attrs.get("for"):
            self.active = attrs["for"]
            self.parts = []

    def handle_data(self, data):
        if self.active is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "tool-tip" and self.active is not None:
            label = "".join(self.parts).strip()
            match = re.match(r"^(No|[\d,]+) contributions? on\b", label, re.I)
            if match:
                value = match.group(1).lower()
                self.tooltips[self.active] = 0 if value == "no" else int(value.replace(",", ""))
            self.active = None

    def days(self):
        return {date.fromisoformat(day): self.tooltips[cell]
                for cell, day in self.cells.items() if cell in self.tooltips}


def calendar_from_html(text):
    parser = PublicCalendarParser()
    parser.feed(text)
    return parser.days()


def validate_calendar(days, today):
    days = {d: count for d, count in days.items()
            if today - timedelta(days=364) <= d <= today}
    if not days or len(days) < 350 or max(days) < today - timedelta(days=2):
        raise ValueError("Incomplete or outdated contribution calendar")
    if min(days) > today - timedelta(days=360) or any(c < 0 for c in days.values()):
        raise ValueError("Invalid calendar range or negative count")
    if len(days) != (max(days) - min(days)).days + 1:
        raise ValueError("Calendar contains missing dates")
    return days


def fetch_calendar(login, token, today):
    if token:
        try:
            result = json.loads(request("https://api.github.com/graphql", token,
                              {"query": QUERY, "variables": {"login": login}}))
            if result.get("errors"):
                raise ValueError("GitHub GraphQL returned errors")
            weeks = result["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
            days = {date.fromisoformat(d["date"]): d["contributionCount"]
                    for week in weeks for d in week["contributionDays"]}
            return validate_calendar(days, today)
        except (OSError, ValueError, TypeError, KeyError) as error:
            print(f"GraphQL unavailable ({type(error).__name__}); using the public calendar.", file=sys.stderr)
    html = request(f"https://github.com/users/{login}/contributions")
    return validate_calendar(calendar_from_html(html), today)


def render(theme, days, repo_count, updated):
    c = THEMES[theme]
    palette = COLORS[theme]
    first, last = min(days), max(days)
    first_sunday = first - timedelta(days=(first.weekday() + 1) % 7)
    weeks = (last - first_sunday).days // 7 + 1
    step, cell = 15.8, 12.8
    left, top = 72, 152
    values = sorted([n for n in days.values() if n > 0])

    def level(n):
        if n == 0:
            return 0
        # Relative intensity: quartiles of nonzero daily counts, not fixed counts.
        thresholds = [values[int((len(values) - 1) * q)] for q in (.25, .50, .75)]
        return 1 + sum(n > t for t in thresholds)

    total = sum(days.values())
    active = sum(n > 0 for n in days.values())
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="302" viewBox="0 0 1000 302" role="img" aria-labelledby="title description">',
           '<title id="title">GitHub activity</title>',
           f'<desc id="description">{total:,} contributions across {active} active days; {repo_count} public repositories. Calendar from {first} to {last}.</desc>',
           f'<rect x="1" y="1" width="998" height="300" rx="18" fill="{c["bg"]}" stroke="{c["border"]}" stroke-width="1.5"/>',
           '<g font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">']
    for x, label, value in [(30, "Contributions", total), (355, "Active days", active), (680, "Public repositories", repo_count)]:
        out.append(f'<text x="{x}" y="33" fill="{c["muted"]}" font-size="13" font-weight="600">{label}</text>')
        out.append(f'<text x="{x}" y="72" fill="{c["text"]}" font-size="34" font-weight="700">{value:,}</text>')
    for x in (330, 655):
        out.append(f'<path d="M{x} 25V78" stroke="{c["border"]}"/>')
    out.append(f'<path d="M30 92H970" stroke="{c["border"]}"/>')
    out.append(f'<text x="30" y="116" fill="{c["accent"]}" font-size="13" font-weight="600">CONTRIBUTION CALENDAR</text>')
    out.append(f'<text x="970" y="116" text-anchor="end" fill="{c["muted"]}" font-size="12">{first:%b %d, %Y} – {last:%b %d, %Y}</text>')
    for row, label in [(1, "Mon"), (3, "Wed"), (5, "Fri")]:
        out.append(f'<text x="31" y="{top + row * step + 10:.1f}" fill="{c["muted"]}" font-size="10">{label}</text>')
    prev_month = first_sunday.month
    for week in range(weeks):
        sunday = first_sunday + timedelta(weeks=week)
        if week == 0 or sunday.month != prev_month:
            # Skip labels that would collide with a first/last partial month.
            if week == 0 and sunday.day > 24:
                pass
            elif week < weeks - 1:
                out.append(f'<text x="{left+week*step:.1f}" y="143" fill="{c["muted"]}" font-size="10">{sunday:%b}</text>')
        prev_month = sunday.month
        for row in range(7):
            day = sunday + timedelta(days=row)
            if day not in days:
                continue
            n = days[day]
            out.append(f'<rect x="{left+week*step:.1f}" y="{top+row*step:.1f}" width="{cell}" height="{cell}" rx="2.8" fill="{palette[level(n)]}"><title>{day.isoformat()}: {n} contributions</title></rect>')
    out.append(f'<text x="30" y="284" fill="{c["muted"]}" font-size="11">Updated {updated.isoformat()} UTC · GitHub-visible activity</text>')
    out.append(f'<text x="838" y="284" fill="{c["muted"]}" font-size="10">Less</text>')
    for i, color in enumerate(palette):
        out.append(f'<rect x="{867+i*15}" y="273" width="12" height="12" rx="2.5" fill="{color}"/>')
    out.append(f'<text x="970" y="284" text-anchor="end" fill="{c["muted"]}" font-size="10">More</text>')
    out.append('</g></svg>')
    return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--login", default="AndrewMedvedev")
    parser.add_argument("--calendar-html", type=Path, help="Local public calendar HTML for offline rendering")
    parser.add_argument("--repo-count", type=int, help="Verified public repository count for offline rendering")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", args.login):
        parser.error("Invalid GitHub username")
    if args.repo_count is not None and args.repo_count < 0:
        parser.error("Repository count cannot be negative")
    today = datetime.now(timezone.utc).date()
    token = os.environ.get("GITHUB_TOKEN")
    if args.calendar_html:
        days = validate_calendar(calendar_from_html(args.calendar_html.read_text(encoding="utf-8")), today)
    else:
        days = fetch_calendar(args.login, token, today)
    count = args.repo_count
    if count is None:
        count = json.loads(request(f"https://api.github.com/users/{args.login}", token))["public_repos"]
    OUT.mkdir(parents=True, exist_ok=True)
    # Fetch and validate all inputs before replacing either SVG.
    images = {name: render(name, days, count, today) for name in THEMES}
    for name, image in images.items():
        path = OUT / f"activity-{name}.svg"
        temp = path.with_suffix(".tmp")
        temp.write_text(image, encoding="utf-8")
        temp.replace(path)
    print(f"Rendered {len(days)} calendar days and {count} public repositories.")


if __name__ == "__main__":
    main()
