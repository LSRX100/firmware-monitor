#!/usr/bin/env python3
"""Fetch firmware versions and known issues, then write data/firmware.json.

Public sources only. A short-lived Logitech Hub guest token is read from the
public page HTML and is held in memory for GraphQL calls; it is never written
to the output file or to disk.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from html import unescape
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "firmware.json"

USER_AGENT = "firmware-monitor/1.0 (personal dashboard; +https://github.com/)"
HTTP_TIMEOUT = 45

LEARN_ROOMS = "https://learn.microsoft.com/en-us/microsoftteams/rooms/rooms-release-note"
LEARN_PANELS = "https://learn.microsoft.com/en-us/microsoftteams/devices/devices-release-notes?tabs=panels"
LEARN_ISSUES = "https://learn.microsoft.com/en-us/microsoftteams/devices/known-issues"
GOOGLE_MEET_ISSUES = (
    "https://knowledge.workspace.google.com/admin/meet-hardware/known-issues-with-meet-hardware"
)
GOOGLE_ORIGIN = "https://knowledge.workspace.google.com"
ZOOM_ROOMS = "https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0063542"
LOGI_COLLABOS = "https://hub.sync.logitech.com/collabos"
LOGI_ISSUES = "https://hub.sync.logitech.com/known-issues"
LOGI_GQL = "https://api.bettermode.com"  # GQL_ENDPOINT in the hub page HTML
LOGI_ISSUES_SPACE_ID = "DhUIcgkMnDXc"  # space id used by the hub RSS link and GraphQL
LOGI_NETWORK_ORIGIN = "https://hub.sync.logitech.com"
HISTORY_LIMIT = 8

COLLABOS_VERSION_RE = re.compile(r"CollabOS\s+[\d.]+", re.I)
US_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
MONTH_YEAR_RE = re.compile(
    r"^(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+(\d{4})$",
    re.I,
)
MONTH_DAY_YEAR_RE = re.compile(
    r"^(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+(\d{1,2}),\s+(\d{4})$",
    re.I,
)
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}

# Tags that name a service / platform rather than a hardware product.
LOGI_PLATFORM_TAGS = {
    "mtrow", "mtroa", "zrow", "zroa", "zoom-rooms", "zoom-rooms-on-android",
    "google-meet", "google-meet-on-android", "webex", "microsoft-teams",
    "teams", "collabos",
}


# ---------------------------------------------------------------------------
# HTTP / JSON helpers
# ---------------------------------------------------------------------------

def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def today_iso() -> str:
    return dt.date.today().isoformat()


def http_get(url: str, headers: dict[str, str] | None = None) -> str:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "text/html,application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return resp.read().decode("utf-8", errors="replace")


def decode_field_value(value: Any) -> Any:
    """Logitech custom-field values are JSON-encoded strings."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def parse_loose_date(text: str | None) -> str | None:
    """Return YYYY-MM-DD, YYYY-MM, or the original trimmed string."""
    if not text:
        return None
    text = unescape(str(text)).strip()
    if not text or text.lower() in {"none", "null", "--"}:
        return None
    # ISO date or datetime
    m = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[T\s].*)?$", text)
    if m:
        return m.group(1)
    m = US_DATE_RE.match(text)
    if m:
        month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{year:04d}-{month:02d}-{day:02d}"
    m = MONTH_DAY_YEAR_RE.match(text)
    if m:
        month = MONTHS[m.group(1).lower()]
        return f"{int(m.group(3)):04d}-{month:02d}-{int(m.group(2)):02d}"
    m = MONTH_YEAR_RE.match(text)
    if m:
        month = MONTHS[m.group(1).lower()]
        return f"{int(m.group(2)):04d}-{month:02d}"
    return text


def issue_hash(title: str, product: str) -> str:
    key = f"{(title or '').strip()}|{(product or '').strip()}".encode("utf-8")
    return hashlib.sha256(key).hexdigest()[:16]


def text_of(el) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()


def first_lines(items: list[str], limit: int = 8) -> list[str]:
    out: list[str] = []
    for item in items:
        cleaned = re.sub(r"\s+", " ", item).strip()
        if cleaned:
            out.append(cleaned)
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Merge with the previous snapshot
# ---------------------------------------------------------------------------

def previous_payload() -> dict[str, Any]:
    if not OUT.exists():
        return {}
    try:
        return json.loads(OUT.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def index_by_id(items: list[dict[str, Any]], key: str = "id") -> dict[str, dict[str, Any]]:
    return {item[key]: item for item in items if item.get(key)}


def mark_release_seen(entry: dict[str, Any], old: dict[str, Any] | None) -> dict[str, Any]:
    """Record when this version was first stored. Does not flag anything as new."""
    version = entry.get("version")
    changed = bool(version) and (not old or version != old.get("version"))
    if changed:
        entry["first_seen"] = today_iso()
    else:
        entry["first_seen"] = (old or {}).get("first_seen") or (today_iso() if version else None)
    entry.pop("is_new", None)
    return entry


def mark_issue_seen(entry: dict[str, Any], old: dict[str, Any] | None) -> dict[str, Any]:
    """Keep the date an issue was first stored. Does not flag it as new."""
    entry["first_seen"] = (old or {}).get("first_seen") or today_iso()
    entry.pop("is_new", None)
    return entry


def keep_previous(section: Any, fallback: Any, error: str | None) -> Any:
    if error and fallback:
        return fallback
    return section


# ---------------------------------------------------------------------------
# Logitech Hub (Bettermode) — verified GraphQL on api.bettermode.com
# ---------------------------------------------------------------------------

def extract_bm_data(html: str) -> dict[str, Any]:
    marker = "window['__BM_DATA__']="
    start = html.find(marker)
    if start < 0:
        raise RuntimeError("Logitech hub page did not contain window['__BM_DATA__']")
    start += len(marker)
    end = html.find("</script>", start)
    raw = html[start:end].strip()
    if raw.endswith(";"):
        raw = raw[:-1]
    return json.loads(raw)


def logitech_guest_session() -> tuple[str, dict[str, Any]]:
    html = http_get(LOGI_COLLABOS)
    data = extract_bm_data(html)
    token = data.get("accessToken")
    if not token:
        raise RuntimeError("Logitech hub page had no guest accessToken")
    return token, data


def gql(token: str, query: str, variables: dict[str, Any] | None = None, retries: int = 2) -> dict[str, Any]:
    body = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            LOGI_GQL,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
                "Origin": LOGI_NETWORK_ORIGIN,
                "Referer": LOGI_COLLABOS,
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            if payload.get("errors"):
                raise RuntimeError(f"GraphQL errors: {payload['errors']}")
            return payload["data"]
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in {403, 429} and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise RuntimeError(f"GraphQL HTTP {exc.code}: {detail}") from exc
    raise RuntimeError(f"GraphQL failed: {last_err}")


SPACES_BY_SLUGS = """
query GetSpacesBySlugs($slugs: [String!]!) {
  spacesBySlugs(slugs: $slugs) {
    id name slug description url relativeUrl updatedAt createdAt postsCount
  }
}
"""

SPACE_BY_SLUG = """
query GetSpace($slug: ID) {
  space(slug: $slug) {
    id name slug url
    slate {
      blocks { id name extraProps props }
    }
  }
}
"""

GET_POSTS = """
query GetPosts($limit: Int!, $spaceIds: [ID!], $orderBy: PostListOrderByEnum, $reverse: Boolean, $after: String) {
  posts(limit: $limit, spaceIds: $spaceIds, orderBy: $orderBy, reverse: $reverse, after: $after) {
    totalCount
    pageInfo { endCursor hasNextPage }
    nodes {
      id
      title
      slug
      url
      publishedAt
      updatedAt
      textContent
      fields { key value }
      tags { id slug title }
    }
  }
}
"""


def landing_space_slugs(bm_data: dict[str, Any]) -> list[str]:
    """Space slugs from the CollabOS landing-page SpacesList blocks, in page order."""
    blocks = (
        bm_data.get("page", {})
        .get("space", {})
        .get("slate", {})
        .get("blocks")
        or []
    )
    slugs: list[str] = []
    seen: set[str] = set()
    for block in blocks:
        if block.get("name") != "SpacesList":
            continue
        props = block.get("props")
        if isinstance(props, str):
            props = json.loads(props)
        for view in (props or {}).get("views") or []:
            for slug in view.get("spaceSlugs") or []:
                if slug and slug not in seen:
                    seen.add(slug)
                    slugs.append(slug)
    return slugs


def is_device_space(space: dict[str, Any]) -> bool:
    name = (space.get("name") or "").lower()
    slug = (space.get("slug") or "").lower()
    if "guide" in name or "guides" in slug:
        return False
    return True


def release_notes_space_ids(token: str, slug: str, default_id: str) -> list[str]:
    """Follow the device page's 'Release Notes' Posts view when it points at another space."""
    data = gql(token, SPACE_BY_SLUG, {"slug": slug})
    space = data.get("space") or {}
    for block in (space.get("slate") or {}).get("blocks") or []:
        if block.get("name") != "Posts":
            continue
        props = block.get("props")
        if isinstance(props, str):
            props = json.loads(props)
        for view in (props or {}).get("views") or []:
            if (view.get("name") or "").strip().lower() != "release notes":
                continue
            ids = [sid for sid in (view.get("spaceIds") or []) if sid]
            if view.get("source") == "specificSpaces" and ids:
                return ids
            return [default_id]
    return [default_id]


def field_map(node: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field in node.get("fields") or []:
        out[field.get("key")] = decode_field_value(field.get("value"))
    return out


def iter_posts(token: str, space_ids: list[str], limit: int = 50, max_pages: int = 8):
    after = None
    pages = 0
    while pages < max_pages:
        pages += 1
        data = gql(
            token,
            GET_POSTS,
            {
                "limit": limit,
                "spaceIds": space_ids,
                "orderBy": "publishedAt",
                "reverse": True,
                "after": after,
            },
        )
        posts = data["posts"]
        for node in posts.get("nodes") or []:
            yield node
        info = posts.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            return
        after = info.get("endCursor")
        time.sleep(0.25)


def latest_collabos_post(token: str, space_ids: list[str]) -> dict[str, Any] | None:
    for node in iter_posts(token, space_ids, limit=50, max_pages=6):
        title = node.get("title") or ""
        if COLLABOS_VERSION_RE.search(title):
            return node
    return None


def scrape_collabos(token: str, bm_data: dict[str, Any], previous: list[dict[str, Any]]) -> list[dict[str, Any]]:
    slugs = landing_space_slugs(bm_data)
    if not slugs:
        raise RuntimeError("No SpacesList slugs found on the CollabOS landing page")
    spaces = gql(token, SPACES_BY_SLUGS, {"slugs": slugs})["spacesBySlugs"]
    prev = index_by_id(previous, "id")
    results: list[dict[str, Any]] = []
    for space in spaces:
        if not space or not is_device_space(space):
            continue
        time.sleep(0.2)
        entry: dict[str, Any] = {
            "id": space["slug"],
            "device": space["name"],
            "version": None,
            "released": None,
            "notes_url": None,
            "device_url": space.get("url"),
            "error": None,
        }
        try:
            changelog_ids = release_notes_space_ids(token, space["slug"], space["id"])
            time.sleep(0.2)
            post = latest_collabos_post(token, changelog_ids)
            if post:
                fields = field_map(post)
                entry["version"] = post.get("title")
                entry["released"] = parse_loose_date(fields.get("releaseDate")) or parse_loose_date(post.get("publishedAt"))
                entry["notes_url"] = post.get("url")
        except Exception as exc:  # noqa: BLE001 — keep last good row for this device
            old = prev.get(space["slug"], {})
            for key in ("version", "released", "notes_url", "device_url"):
                if old.get(key) and not entry.get(key):
                    entry[key] = old[key]
            entry["error"] = str(exc)
        results.append(mark_release_seen(entry, prev.get(entry["id"])))
    return results


def parse_issue_body(text: str) -> dict[str, str | None]:
    """Split Logitech known-issue textContent into labelled parts."""
    labels = [
        "Products Affected",
        "Conditions",
        "Workaround",
        "Resolution",
        "Resolution Progress",
        "Issue Number",
    ]
    pattern = re.compile(
        r"(?:^|\n)\s*(%s)\s*:?\s*" % "|".join(re.escape(label) for label in labels),
        re.I,
    )
    parts = pattern.split(text or "")
    found: dict[str, str | None] = {label.lower(): None for label in labels}
    # parts: [preamble, label, body, label, body, ...]
    i = 1
    while i + 1 < len(parts):
        found[parts[i].strip().lower()] = parts[i + 1].strip() or None
        i += 2
    return {
        "products_affected": found.get("products affected"),
        "conditions": found.get("conditions"),
        "workaround": found.get("workaround"),
        "resolution": found.get("resolution") or found.get("resolution progress"),
        "issue_number": found.get("issue number"),
    }


def logitech_platform(fields: dict[str, Any], tags: list[dict[str, Any]]) -> str | None:
    provider = fields.get("serviceprovider")
    if isinstance(provider, str) and provider and not re.fullmatch(r"[A-Za-z0-9_-]{16,}", provider):
        # Real name such as "Zoom Rooms", not an opaque option id.
        return provider
    platforms = []
    for tag in tags:
        slug = (tag.get("slug") or "").lower()
        title = tag.get("title") or ""
        if slug in LOGI_PLATFORM_TAGS or slug.startswith(("mtro", "zro", "zoom", "google-meet", "webex")):
            if title and title not in platforms:
                platforms.append(title)
    return ", ".join(platforms) if platforms else (provider if isinstance(provider, str) else None)


def logitech_products(body: dict[str, str | None], tags: list[dict[str, Any]]) -> str | None:
    if body.get("products_affected"):
        return re.sub(r"\s+", " ", body["products_affected"]).strip()
    products = []
    for tag in tags:
        slug = (tag.get("slug") or "").lower()
        title = tag.get("title") or ""
        if title and slug not in LOGI_PLATFORM_TAGS and not slug.startswith(("mtro", "zro", "zoom", "google-meet", "webex")):
            products.append(title)
    return ", ".join(products) or None


def scrape_logitech_issues(token: str, previous: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prev = index_by_id(previous, "id")
    results: list[dict[str, Any]] = []
    for node in iter_posts(token, [LOGI_ISSUES_SPACE_ID], limit=50, max_pages=10):
        fields = field_map(node)
        tags = node.get("tags") or []
        body = parse_issue_body(node.get("textContent") or "")
        title = node.get("title") or fields.get("title") or ""
        product = logitech_products(body, tags)
        entry = {
            "id": node.get("id") or issue_hash(title, product or ""),
            "product": product,
            "platform": logitech_platform(fields, tags),
            "title": title,
            "description": body.get("conditions") or (node.get("textContent") or "").strip() or None,
            "workaround": body.get("workaround") or body.get("resolution"),
            "status": fields.get("knownissues"),
            "source": node.get("url"),
            "released": parse_loose_date(fields.get("releaseDate")) or parse_loose_date(node.get("publishedAt")),
            "issue_number": body.get("issue_number"),
        }
        results.append(mark_issue_seen(entry, prev.get(entry["id"])))
    return results


# ---------------------------------------------------------------------------
# Microsoft Learn — server-rendered HTML (verified)
# ---------------------------------------------------------------------------

def learn_soup(url: str) -> BeautifulSoup:
    return BeautifulSoup(http_get(url), "html.parser")


def table_rows(table) -> list[list[str]]:
    rows: list[list[str]] = []
    if table is None:
        return rows
    for tr in table.select("tbody tr"):
        cells = [text_of(td) for td in tr.find_all(["td", "th"])]
        if cells:
            rows.append(cells)
    return rows


def list_items(el) -> list[str]:
    """Top-level list items only, so nested bullets are not duplicated."""
    items = []
    for li in el.find_all("li", recursive=False):
        txt = text_of(li)
        if txt:
            items.append(txt)
    if items:
        return items
    return [text_of(li) for li in el.find_all("li") if text_of(li)]


def highlights_after_heading(heading, stop_tags: tuple[str, ...] = ("h2", "h3")) -> list[str]:
    items: list[str] = []
    saw_list = False
    for sibling in heading.next_siblings:
        name = getattr(sibling, "name", None)
        if name in stop_tags:
            break
        if name in {"ul", "ol"}:
            saw_list = True
            items.extend(list_items(sibling))
        elif name == "p" and not saw_list:
            txt = text_of(sibling)
            # Skip boilerplate lead-ins such as "Introduced in this update:"
            if txt and not txt.lower().rstrip(":").endswith("in this update"):
                items.append(txt)
    return first_lines(items)


COMPONENT_VERSION_RE = re.compile(
    r"(Teams Rooms app|Teams Admin Agent|Company Portal|Microsoft Authenticator|OEM agent|Teams app)"
    r"(?:\s+version)?\s*[:\-]?\s*([0-9]+(?:[./][0-9A-Za-z]+)+)",
    re.I,
)


def component_label(raw: str) -> str:
    key = re.sub(r"\s+", " ", raw).strip().lower()
    labels = {
        "teams rooms app": "Teams Rooms app",
        "teams admin agent": "Teams Admin Agent",
        "company portal": "Company Portal",
        "microsoft authenticator": "Microsoft Authenticator",
        "oem agent": "OEM agent",
        "teams app": "Teams app",
    }
    return labels.get(key, raw.strip())


def component_versions(text: str, fallback_label: str, fallback_version: str | None) -> list[dict[str, str]]:
    """Versions explicitly named in a release note. Never invents a number."""
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for matched in COMPONENT_VERSION_RE.finditer(text or ""):
        label = component_label(matched.group(1))
        if label.lower() in seen:
            continue
        seen.add(label.lower())
        found.append({"platform": label, "version": matched.group(2)})
    if not found and fallback_version:
        found.append({"platform": fallback_label, "version": fallback_version})
    return found


def release_block_text(heading, stop_tags: tuple[str, ...] = ("h2", "h3")) -> str:
    chunks = [text_of(heading)]
    for sibling in heading.next_siblings:
        name = getattr(sibling, "name", None)
        if name in stop_tags:
            break
        if name:
            chunks.append(text_of(sibling))
    return "\n".join(chunk for chunk in chunks if chunk)


def parse_mtr_tab(soup: BeautifulSoup, tab: str, product_id: str, name: str, source: str) -> dict[str, Any]:
    section = soup.find("section", id=f"tabpanel_1_{tab}") or soup.find("section", attrs={"data-tab": tab})
    if section is None:
        raise RuntimeError(f"Learn page is missing tab panel {tab}")
    table = section.find("table")
    rows = table_rows(table)
    if not rows:
        raise RuntimeError(f"No version-history rows in the {tab} tab")
    version, released_raw = rows[0][0], (rows[0][1] if len(rows[0]) > 1 else None)
    app_label = "Teams app" if tab == "Android" else "Teams Rooms app"
    highlights: list[str] = []
    history: list[dict[str, Any]] = []
    current_block = ""
    for heading in section.find_all("h3"):
        heading_text = text_of(heading)
        block = release_block_text(heading)
        matched = re.match(r"^(.+?)\s*\(([^)]+)\)\s*$", heading_text)
        if matched and len(history) < HISTORY_LIMIT:
            notes = highlights_after_heading(heading, stop_tags=("h2", "h3"))
            hist_version = matched.group(1).strip()
            history.append({
                "version": hist_version,
                "released": parse_loose_date(matched.group(2)),
                "highlights": first_lines(notes, limit=5),
                "full_versions": component_versions(block, app_label, hist_version),
            })
        if heading_text.startswith(version):
            highlights = highlights_after_heading(heading, stop_tags=("h2", "h3"))
            current_block = block
    return {
        "id": product_id,
        "name": name,
        "version": version,
        "released": parse_loose_date(released_raw),
        "highlights": highlights,
        "history": history,
        "full_versions": component_versions(current_block, app_label, version),
        "full_versions_note": None,
        "source": source,
        "error": None,
    }


def panel_release_from_heading(heading, highlight_limit: int = 8) -> dict[str, Any]:
    """One Teams panels month: version line plus the notes under that heading."""
    month = text_of(heading)
    version = None
    highlights: list[str] = []
    for sibling in heading.next_siblings:
        name = getattr(sibling, "name", None)
        if name == "h2":
            break
        if name == "p":
            txt = text_of(sibling)
            matched = re.search(r"Teams app version:?\s*([0-9./]+)", txt, re.I)
            if matched:
                version = matched.group(1)
            elif txt:
                highlights.append(txt)
        if name in {"ul", "ol"}:
            highlights.extend(list_items(sibling))
    block = release_block_text(heading, stop_tags=("h2",))
    return {
        "version": version,
        "released": parse_loose_date(month),
        "highlights": first_lines(highlights, limit=highlight_limit),
        "full_versions": component_versions(block, "Teams app", version),
    }


def parse_panels_tab(soup: BeautifulSoup) -> dict[str, Any]:
    section = soup.find("section", id="tabpanel_1_panels") or soup.find("section", attrs={"data-tab": "panels"})
    if section is None:
        raise RuntimeError("Learn page is missing the Teams panels tab")
    headings = section.find_all("h2")
    if not headings:
        raise RuntimeError("No month heading in the Teams panels tab")
    current = panel_release_from_heading(headings[0])
    history = [panel_release_from_heading(heading, highlight_limit=5) for heading in headings[:HISTORY_LIMIT]]
    return {
        "id": "teams-panels",
        "name": "Teams panels",
        "version": current["version"],
        "released": current["released"],
        "highlights": current["highlights"],
        "history": history,
        "full_versions": current.get("full_versions") or [],
        "full_versions_note": None,
        "source": LEARN_PANELS,
        "error": None,
    }


def scrape_microsoft_releases() -> list[dict[str, Any]]:
    rooms = learn_soup(f"{LEARN_ROOMS}?tabs=Windows")
    panels = learn_soup(LEARN_PANELS)
    return [
        parse_mtr_tab(
            rooms, "Windows", "mtr-windows", "Teams Rooms on Windows",
            f"{LEARN_ROOMS}?tabs=Windows",
        ),
        parse_mtr_tab(
            rooms, "Android", "mtr-android", "Teams Rooms on Android",
            f"{LEARN_ROOMS}?tabs=Android",
        ),
        parse_panels_tab(panels),
    ]


ISSUE_HEADING_PREFIX = "Issues affecting "


def scrape_microsoft_issues(previous: list[dict[str, Any]]) -> list[dict[str, Any]]:
    soup = learn_soup(LEARN_ISSUES)
    prev = index_by_id(previous, "id")
    results: list[dict[str, Any]] = []
    main = soup.find("main") or soup
    for heading in main.find_all("h2"):
        heading_text = text_of(heading)
        if not heading_text.startswith(ISSUE_HEADING_PREFIX):
            continue
        platform = heading_text[len(ISSUE_HEADING_PREFIX):].strip()
        table = None
        for sibling in heading.next_siblings:
            name = getattr(sibling, "name", None)
            if name == "h2":
                break
            if name == "table":
                table = sibling
                break
        if table is None:
            continue
        headers = [text_of(th).lower() for th in table.find_all("th")]
        for cells in table_rows(table):
            row = {headers[i] if i < len(headers) else f"col{i}": cells[i] for i in range(len(cells))}
            title = row.get("issue") or (cells[0] if cells else "")
            description = row.get("description") or (cells[1] if len(cells) > 1 else None)
            workaround = row.get("workaround") or (cells[2] if len(cells) > 2 else None)
            issue_id = issue_hash(title, platform)
            entry = {
                "id": issue_id,
                "product": platform,
                "platform": platform,
                "title": title,
                "description": description,
                "workaround": workaround,
                "status": None,
                "source": LEARN_ISSUES,
            }
            results.append(mark_issue_seen(entry, prev.get(issue_id)))
    return results


# ---------------------------------------------------------------------------
# Google Meet hardware known issues — server-rendered help article
# ---------------------------------------------------------------------------

DATE_IN_TEXT_RE = re.compile(
    r"(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+(\d{1,2}),\s+(\d{4})",
    re.I,
)
WORKAROUND_RE = re.compile(r"[^.]*\bworkaround\b[^.]*\.", re.I)
AFFECTED_RE = re.compile(r"Affected devices include ([^.]+)\.", re.I)


def absolute_google_url(href: str | None) -> str:
    if not href:
        return GOOGLE_MEET_ISSUES
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("/"):
        return GOOGLE_ORIGIN + href
    return GOOGLE_MEET_ISSUES


def first_date_in_text(text: str) -> str | None:
    matched = DATE_IN_TEXT_RE.search(text or "")
    if not matched:
        return None
    return parse_loose_date(matched.group(0))


def scrape_google_issues(previous: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Known issues from the Google Meet hardware help article.

    Categories are h2 headings and each issue is an h4 plus the paragraphs
    that follow it. A page with no such issues is a failure, so the caller
    can keep the last good list.
    """
    soup = learn_soup(GOOGLE_MEET_ISSUES)
    article = soup.find("article") or soup.find("main") or soup
    prev = index_by_id(previous, "id")
    results: list[dict[str, Any]] = []
    category = "Google Meet hardware"
    for heading in article.find_all(["h2", "h4"]):
        heading_text = text_of(heading)
        if heading.name == "h2":
            if heading_text.lower().startswith("still need help"):
                break
            if heading_text:
                category = heading_text
            continue
        paragraphs: list[str] = []
        for sibling in heading.next_siblings:
            name = getattr(sibling, "name", None)
            if name in {"h2", "h3", "h4"}:
                break
            if name in {"p", "div", "ul", "ol"}:
                paragraph = text_of(sibling)
                if paragraph:
                    paragraphs.append(paragraph)
        description = " ".join(paragraphs).strip() or None
        workaround = None
        if description:
            found = WORKAROUND_RE.search(description)
            if found:
                workaround = found.group(0).strip()
        affected = AFFECTED_RE.search(description or "")
        anchor = heading.get("id")
        title = heading_text or (anchor or "Untitled issue")
        issue_id = anchor or issue_hash(title, category)
        entry = {
            "id": issue_id,
            "product": affected.group(1).strip() if affected else None,
            "platform": category,
            "title": title,
            "description": description,
            "workaround": workaround,
            "status": None,
            "source": f"{GOOGLE_MEET_ISSUES}#{anchor}" if anchor else GOOGLE_MEET_ISSUES,
            "released": first_date_in_text(description or ""),
        }
        results.append(mark_issue_seen(entry, prev.get(issue_id)))
    if not results:
        raise RuntimeError("Google Meet known-issues page had no issue headings")
    return results


# ---------------------------------------------------------------------------
# Zoom Rooms — JSON-LD articleBody on the support page (verified)
# ---------------------------------------------------------------------------

def parse_zoom_dated_release(date_heading) -> dict[str, Any]:
    """One dated block under Zoom's Released heading."""
    released = parse_loose_date(text_of(date_heading))
    platforms: dict[str, str] = {}
    highlights: list[str] = []
    version = None
    full_versions: list[dict[str, str]] = []
    footnote = None
    for sibling in date_heading.next_siblings:
        name = getattr(sibling, "name", None)
        if name in {"h2", "h3"}:
            break
        # Full versions table is wrapped in <article> in the JSON-LD HTML.
        table = None
        if name == "table":
            table = sibling
        elif name == "article":
            table = sibling.find("table")
        if table is not None:
            headers = [text_of(th) for th in table.find_all("th")]
            rows = table_rows(table)
            if headers and "Windows" in headers and rows:
                for idx, header in enumerate(headers):
                    label = header.strip()
                    if not label:
                        continue
                    cell = rows[0][idx].strip() if idx < len(rows[0]) and rows[0][idx] else ""
                    full_versions.append({"platform": label, "version": cell or "--"})
                    if cell and cell != "--":
                        platforms[header.rstrip("*")] = cell
                version = platforms.get("Windows") or next(iter(platforms.values()), None)
                # Prefer the bare marketing version (7.2.6) plus build in highlights.
                if version and "(" in version:
                    bare = version.split("(", 1)[0].strip()
                    builds = ", ".join(f"{k} {v}" for k, v in platforms.items())
                    highlights.append(f"Platform builds: {builds}")
                    version = bare
            elif headers and "Description" in headers:
                # Platform names in this table are separated by <br>, not commas.
                body_rows = table.select("tbody tr") or table.find_all("tr")[1:]
                for tr in body_rows:
                    tds = tr.find_all("td")
                    if not tds:
                        continue
                    desc = text_of(tds[0])
                    plats = []
                    if len(tds) > 1:
                        for br in tds[1].find_all("br"):
                            br.replace_with("\n")
                        plats = [ln.strip() for ln in tds[1].get_text().splitlines() if ln.strip()]
                    plat_line = " / ".join(plats)
                    highlights.append(f"{desc} ({plat_line})" if plat_line else desc)
        elif name == "p" and footnote is None:
            note = text_of(sibling)
            if note.startswith("*"):
                footnote = note
    return {
        "version": version,
        "released": released,
        "highlights": first_lines(highlights, limit=10),
        "full_versions": full_versions,
        "full_versions_note": footnote,
    }


def scrape_zoom_rooms() -> dict[str, Any]:
    html = http_get(ZOOM_ROOMS)
    soup = BeautifulSoup(html, "html.parser")
    article_body = None
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("articleBody"):
            article_body = data["articleBody"]
            break
    if not article_body:
        raise RuntimeError("Zoom page had no JSON-LD articleBody (page is otherwise JS-rendered)")
    body = BeautifulSoup(article_body, "html.parser")
    released_h2 = None
    for heading in body.find_all("h2"):
        if text_of(heading).strip().lower() == "released":
            released_h2 = heading
            break
    if released_h2 is None:
        raise RuntimeError("Zoom articleBody has no Released heading")
    dated = []
    for sibling in released_h2.next_siblings:
        name = getattr(sibling, "name", None)
        if name == "h2":
            break
        if name == "h3" and MONTH_DAY_YEAR_RE.match(text_of(sibling)):
            dated.append(sibling)
    if not dated:
        raise RuntimeError("Zoom Released section has no dated h3")
    history = [parse_zoom_dated_release(heading) for heading in dated[:HISTORY_LIMIT]]
    # The card shows the full highlight list; older entries stay short.
    for older in history[1:]:
        older["highlights"] = older["highlights"][:5]
    current = history[0]
    return {
        "id": "zoom-rooms",
        "name": "Zoom Rooms",
        "version": current["version"],
        "released": current["released"],
        "highlights": current["highlights"],
        "history": history,
        "full_versions": current.get("full_versions") or [],
        "full_versions_note": current.get("full_versions_note"),
        "source": ZOOM_ROOMS,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def safe_section(label: str, fn, fallback: Any) -> tuple[Any, str | None]:
    try:
        return fn(), None
    except Exception as exc:  # noqa: BLE001 — a failed section must not abort the rest
        print(f"{label}: {exc}", file=sys.stderr)
        return fallback, str(exc)


def main() -> int:
    previous = previous_payload()
    prev_releases = previous.get("releases") or previous.get("products") or []
    prev_collabos = previous.get("collabos") or []
    prev_issues = previous.get("known_issues") or {}
    prev_logi_issues = prev_issues.get("logitech") or []
    prev_ms_issues = prev_issues.get("microsoft") or []
    prev_google_issues = prev_issues.get("google") or []
    prev_release_map = index_by_id(prev_releases, "id")

    # --- Releases (Teams + Zoom) ---
    def load_releases() -> list[dict[str, Any]]:
        items = scrape_microsoft_releases()
        items.append(scrape_zoom_rooms())
        return [mark_release_seen(item, prev_release_map.get(item["id"])) for item in items]

    releases, releases_err = safe_section("releases", load_releases, prev_releases)
    if releases_err and not releases:
        releases = [
            {"id": item, "name": None, "version": None, "released": None,
             "highlights": [], "source": None, "first_seen": None,
             "error": releases_err}
            for item in ("mtr-windows", "mtr-android", "teams-panels", "zoom-rooms")
        ]

    # --- Logitech ---
    collabos: list[dict[str, Any]] = prev_collabos
    logi_issues: list[dict[str, Any]] = prev_logi_issues
    logi_err: str | None = None
    try:
        token, bm_data = logitech_guest_session()
        try:
            collabos = scrape_collabos(token, bm_data, prev_collabos)
        except Exception as exc:  # noqa: BLE001
            logi_err = f"collabos: {exc}"
            print(logi_err, file=sys.stderr)
            collabos = prev_collabos
        try:
            logi_issues = scrape_logitech_issues(token, prev_logi_issues)
        except Exception as exc:  # noqa: BLE001
            issue_err = f"logitech known issues: {exc}"
            print(issue_err, file=sys.stderr)
            logi_err = f"{logi_err + '; ' if logi_err else ''}{issue_err}"
            logi_issues = prev_logi_issues
    except Exception as exc:  # noqa: BLE001
        logi_err = str(exc)
        print(f"logitech session: {logi_err}", file=sys.stderr)

    ms_issues, ms_err = safe_section("microsoft known issues", lambda: scrape_microsoft_issues(prev_ms_issues), prev_ms_issues)
    google_issues, google_err = safe_section(
        "google known issues",
        lambda: scrape_google_issues(prev_google_issues),
        prev_google_issues,
    )

    payload = {
        "generated_at": utc_now().isoformat(timespec="seconds"),
        "releases": releases,
        "collabos": collabos,
        "known_issues": {
            "logitech": logi_issues,
            "microsoft": ms_issues,
            "google": google_issues,
        },
    }
    errors = {
        k: v for k, v in {
            "releases": releases_err,
            "logitech": logi_err,
            "microsoft_known_issues": ms_err,
            "google_known_issues": google_err,
        }.items() if v
    }
    if errors:
        payload["errors"] = errors

    # Keep the previous generated_at when nothing else changed, so the file is
    # byte-identical and the workflow does not commit a timestamp-only change.
    if previous:
        before = {k: v for k, v in previous.items() if k != "generated_at"}
        after = {k: v for k, v in payload.items() if k != "generated_at"}
        if before == after and previous.get("generated_at"):
            payload["generated_at"] = previous["generated_at"]

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    print(
        f"Wrote {OUT} — "
        f"{len(releases)} releases, {len(collabos)} CollabOS devices, "
        f"{len(logi_issues)} Logitech issues, {len(ms_issues)} Microsoft issues, "
        f"{len(google_issues)} Google Meet issues"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
