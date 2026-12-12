# Firmware monitor

Daily snapshot of firmware and app versions for Teams Rooms (Windows and
Android), Teams panels, Zoom Rooms and Logitech CollabOS devices, plus
known-issue lists from Logitech and Microsoft.

The dashboard is a single HTML file. It reads `data/firmware.json` and
needs no build step and no extra libraries in the browser. Tabs switch between CollabOS (the default), Service Provider (Teams
Rooms on Windows, Teams Rooms on Android, Teams panels and Zoom Rooms),
Logitech known issues, Microsoft known issues and Google Meet known
issues. The address hash keeps the selected tab, so a reload or a
shared link opens the same one. `#microsoft` and `#zoom` open the
Service Provider tab.

**Dashboard:** <https://lsrx100.github.io/firmware-monitor/>

## What it does

- Collects the latest version, release date and a short list of highlights
  for four products, and keeps a few earlier releases so the dashboard can
  expand the recent history.
- Collects the latest CollabOS version for each device on the Logitech
  CollabOS hub. A device with no version post is stored with `version`
  set to `null` and shown as “not yet published”.
- Collects Logitech known issues (unresolved and resolved), Microsoft
  Teams device known issues, and Google Meet hardware known issues.
- Records `first_seen` as the date a version or issue was first stored.
  The dashboard does not mark items as new.
- If a source fails, the last good data for that section is kept and an
  `errors` entry names the failure. The dashboard shows a banner on that
  section.

`data/firmware.example.json` is a real snapshot (it includes a `comment`
field the scraper does not write). `data/firmware.json` is the file the
workflow updates.

## Sources

| Section | Source |
| --- | --- |
| Teams Rooms on Windows | [Rooms release notes, Windows tab](https://learn.microsoft.com/en-us/microsoftteams/rooms/rooms-release-note?tabs=Windows) (`#tabpanel_1_Windows`) |
| Teams Rooms on Android | [Rooms release notes, Android tab](https://learn.microsoft.com/en-us/microsoftteams/rooms/rooms-release-note?tabs=Android) (`#tabpanel_1_Android`) |
| Teams panels | [Devices release notes, panels tab](https://learn.microsoft.com/en-us/microsoftteams/devices/devices-release-notes?tabs=panels) (`#tabpanel_1_panels`) |
| Zoom Rooms | [Zoom support article KB0063542](https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0063542) (JSON-LD `articleBody`) |
| CollabOS versions | [Logitech CollabOS hub](https://hub.sync.logitech.com/collabos) |
| Logitech known issues | [Logitech known issues](https://hub.sync.logitech.com/known-issues) |
| Microsoft known issues | [Teams devices known issues](https://learn.microsoft.com/en-us/microsoftteams/devices/known-issues) |
| Google Meet known issues | [Known issues with Meet hardware](https://knowledge.workspace.google.com/admin/meet-hardware/known-issues-with-meet-hardware) |

Microsoft Learn pages are server-rendered HTML. The Zoom article is in the
page’s JSON-LD `articleBody` (the visible page is otherwise script-rendered).
Logitech Hub is a Bettermode site. Device slugs come from
`window['__BM_DATA__']` on the public CollabOS page. Versions and issues
come from the public GraphQL API at `https://api.bettermode.com`. A
short-lived guest token is read from that page and held in memory only.
It is never written to `data/firmware.json`, to disk, or to the git history.

## How the daily update works

[`.github/workflows/firmware.yml`](.github/workflows/firmware.yml) runs
**every hour, at 17 minutes past** the hour. If nothing except the
timestamp changed, the previous `generated_at` is kept, so no commit is
made. GitHub runs a scheduled workflow only from the repository’s
default branch (`main`).

The job uses Python 3.12, installs `requests` and `beautifulsoup4`, and
runs `python scripts/scrape.py`. It commits **only** `data/firmware.json`,
and only when the file changed. The workflow sets
`permissions: contents: write` so that commit can be pushed.

You can also start it by hand from the Actions tab: open **Firmware
monitor** and choose **Run workflow**. That uses the same
`workflow_dispatch` trigger.

A failed section does not wipe older data. The JSON keeps the previous
releases, CollabOS rows or issue lists for that section and records the
error under `errors`.

## Run it locally

```bash
python3 -m pip install requests beautifulsoup4
python3 scripts/scrape.py
python3 -m http.server
```

Then open <http://127.0.0.1:8000/>. The page fetches `data/firmware.json`
by a relative path.

If you open `index.html` directly from disk (`file://`), the relative
fetch cannot run, and the page falls back to the published copy:

`https://raw.githubusercontent.com/LSRX100/firmware-monitor/main/data/firmware.json`

`dashboard.html` redirects to `index.html`.

GitHub Pages serves this repository from the root of `main`, with no
build step. `.nojekyll` is present so Pages does not pass the files
through Jekyll.

## Refresh from the dashboard

The header has **Refresh now**. It asks GitHub to run the Firmware
monitor workflow on `main`, then waits until that run finishes and loads
the new snapshot. Loading or reloading the page never asks for a token.

While the page is open it re-reads `data/firmware.json` every 5 minutes,
and again when the tab becomes visible (at most once every 5 minutes), using a
cache-busting query and no token. A small “Last checked” line under
“Last updated” shows when the page last read the file. GitHub Pages
caches files for about 10 minutes, so a newly committed snapshot can take
up to about 10 minutes to appear.

The first time you use it on a browser, a dialog asks for a
[fine-grained personal access token](https://github.com/settings/personal-access-tokens/new):

- Limit the token to this repository only.
- Grant **Actions** read and write permission.
- Give the token an expiry.

The token is stored in that browser’s `localStorage`, with a copy in
`sessionStorage` in case `localStorage` is unavailable. The page
sends it to `api.github.com` and nowhere else. It is never written into
this repository, never shown on the page, and never written to the
browser console. **Forget token** removes it from this browser.

After a successful run the page reads
`data/firmware.json` from `raw.githubusercontent.com` with a cache-busting
query, because GitHub Pages can take about a minute to publish the same
file. A failed run links to that run. A 401 or 403 response is reported
as a rejected token.

**Run on GitHub instead** opens the workflow’s Actions page, for when
you do not want to store a token.

## How to add a source

1. Add a parser in [`scripts/scrape.py`](scripts/scrape.py) that returns
   the same shape as the existing releases or issues (see the fields
   below). Give a release a stable `id`.
2. Call it from `main()`. Wrap a whole section in `safe_section`, or
   follow the Logitech pattern, so a failure prints the error, keeps the
   previous JSON for that section, and sets `errors`.
3. Microsoft and Zoom entries in the `releases` list show as full-width
   cards on the Service Provider tab (`mtr-windows`, `mtr-android`,
   `teams-panels`, `zoom-rooms`).
   The JSON key stays `releases`. CollabOS devices are discovered from
   the hub landing page, so a new device space appears without an HTML
   change. A new known-issue vendor needs a tab in [`index.html`](index.html);
   Logitech, Microsoft and Google Meet issues already render from
   `known_issues` (`logitech`, `microsoft` and `google`). If the Google
   page cannot be read, the other sections still update and the Google
   tab says the source is unavailable.
4. Run `python3 scripts/scrape.py` and check `data/firmware.json` before
   relying on the daily job.

Things that would need a parser change, not a new source: Zoom dropping
JSON-LD `articleBody`; Logitech moving the guest token or the GraphQL
field names; Microsoft renaming a tab panel id; Google Meet dropping
the issue headings (`h2` categories and `h4` titles) on the hardware
known-issues article.

## Data: `data/firmware.json`

```json
{
  "generated_at": "2026-12-06T18:43:17+00:00",
  "releases": [ { "id": "mtr-windows", "name": "Teams Rooms on Windows" } ],
  "collabos": [ { "id": "roommate-changelog-cl8ab1oo", "device": "RoomMate" } ],
  "known_issues": {
    "logitech": [ { "id": "…", "title": "…" } ],
    "microsoft": [ { "id": "…", "title": "…" } ],
    "google": [ { "id": "…", "title": "…" } ]
  }
}
```

`errors` is present only when a section failed, for example
`"releases"`, `"logitech"`, `"microsoft_known_issues"` or
`"google_known_issues"`.

### `releases[]`

| Field | Meaning |
| --- | --- |
| `id` | Stable key: `mtr-windows`, `mtr-android`, `teams-panels`, `zoom-rooms` |
| `name` | Display name |
| `version` | Latest version as listed by the source |
| `released` | Date when it can be parsed (`YYYY-MM-DD`, or `YYYY-MM` for a month-only source) |
| `highlights` | Short list of changes from that release |
| `full_versions` | Per-platform or per-component versions listed for that release. Each item is `platform` and `version` (`--` when the source shows none). Omitted values are not invented |
| `full_versions_note` | Footnote from the source, such as Zoom's app-store note |
| `history` | Recent releases, newest first, each with `version`, `released` and a short `highlights` list. The dashboard hides the first entry when it is the same version as the card |
| `source` | Canonical release-notes URL |
| `first_seen` | Date that version was first stored. It is not shown as a new badge |
| `error` | Set on a single product when its own fetch failed and the last good values were kept |

Teams Rooms on Windows uses the **first row** of Microsoft’s version-history
table, even when an older servicing build has a later published date.
Android dates are often month-only (`November 2026` becomes `2026-11`).
Zoom Rooms `version` is the marketing version (for example `7.2.6`);
per-platform builds are in `highlights`.

### `collabos[]`

One row per device on the CollabOS landing page. The Admin Guide space
is skipped.

| Field | Meaning |
| --- | --- |
| `id` | Device space slug |
| `device` | Device name |
| `version` | Latest post title matching `CollabOS …`, or `null` when nothing has been published |
| `released` | Custom `releaseDate` field, otherwise the post’s published date |
| `notes_url` | Link to that release-notes post |
| `device_url` | Device space on the Logitech Hub |
| `first_seen` / `error` | Same rules as releases |

Some device pages (Rally Bar and Rally Bar Mini) show release notes from
a shared changelog space. Both rows then carry the same version and notes
link.

### `known_issues.logitech[]` and `known_issues.microsoft[]`

| Field | Meaning |
| --- | --- |
| `id` | Logitech: the hub post id. Microsoft: SHA-256 of `title\|platform`, first 16 hex characters |
| `product` | Affected product or products. Logitech uses the “Products Affected” text, or product tags |
| `platform` | Service or family, for example Zoom Rooms or Teams Rooms on Windows |
| `title` | Issue title |
| `description` | Conditions (Logitech) or the Description column (Microsoft) |
| `workaround` | Workaround, or Logitech’s resolution text when no workaround is listed |
| `status` | Logitech only: `Unresolved` or `Resolved`. Microsoft does not publish a status column |
| `source` | Logitech post, or the Microsoft Learn page |
| `released` | Logitech release date when present |
| `issue_number` | Logitech issue number when present |
| `first_seen` | Date the issue was first stored. It is not shown as a new badge |
