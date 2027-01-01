# Shoko Unrecognized Files — Self-Serve Tutorial

This guide shows how to clear Shoko's **Unrecognized** list yourself from the dashboard.
You do **not** need to edit the database or ask an agent.

- **PC UI:** http://127.0.0.1:8788/media
- **NAS UI:** https://ugreen-nas-dns.tailfa3155.ts.net:8444/media

> The screenshots below are from the PC UI. The NAS UI uses the same **Media → Unrecognized** page.
> Red outlines mean **click this**.

---

## What is this page for?

Shoko creates an “Unrecognized” entry when it sees a video file it could not match to an
anime episode. Most of the time the file is one of these:

| What you see | What it means | What to press |
|---|---|---|
| `staging` badge | File is still in `_staging` from a download | **Ignore staging** (or **Ignore** on that row) |
| `missing on disk` badge | Shoko still has a row for a file that was moved/deleted | **Purge stale rows** |
| `library` file that needs a manual match | File is in the library, but Shoko could not auto-map it | **Link to episode** |
| Anything else / normal auto-fixable files | Shoko can fix it automatically | **Fix everything now** |

The summary line at the top always tells you what you are dealing with:

```
92 unrecognized file(s) · 92 staging · 0 library · 62 missing on disk · 90.6 GB
```

---

## Flowchart

![Cleanup flowchart](img/media-unrecognized/00-flowchart.svg)

```mermaid
flowchart TD
    A[Open Media → Unrecognized] --> B{Summary line}
    B --> C{Any "missing on disk"?}
    C -- Yes --> D[Press Purge stale rows]
    D --> E[Confirm: Purge stale rows]
    E --> B
    C -- No --> F{Any "staging"?}
    F -- Yes --> G[Press Ignore staging]
    G --> H[Confirm: Ignore ... file(s)]
    H --> B
    F -- No --> I{Any "library" files left?}
    I -- Yes --> J[Open Link to episode on that row]
    J --> K[Search series]
    K --> L[Pick series]
    L --> M[Pick episode]
    M --> N[Confirm: Link to selected episode]
    N --> B
    I -- No --> O[Clean! Press Fix everything now to do it all]
```

---

## Step-by-step

### 1. Open the Media page

Click **Media** in the left sidebar, then click the **Unrecognized** tab at the top.

![Media page with the Unrecognized tab outlined](img/media-unrecognized/01-media-tab.png)

### 2. Read the summary

Once the tab opens you will see the summary, filters, and the list of files.

![Unrecognized tab overview](img/media-unrecognized/02-unrecognized-tab.png)

The summary badges tell you exactly what each row is:

- **staging** — still in `_staging` (safe to ignore)
- **missing on disk** — the file was moved or deleted, but Shoko still has a row
- **ignored** — already marked ignored in Shoko

### 3. The easy way: press **Fix everything now**

Press the blue **Fix everything now** button in the red box.

![Fix everything now button outlined](img/media-unrecognized/12-fix-everything-button.png)

A preview window shows what it is about to do (purge stale rows, ignore staging files, link
safe library files, clean duplicates). Press **Apply fix** to confirm. Shoko is backed up
first.

When it finishes, a **Last Fix everything report** appears. It shows the counts, any notes
about problems, and buttons to download the report as JSON or Markdown.

![Fix everything report](img/media-unrecognized/13-fix-everything-report.png)

Read the notes if there are warnings or errors. A yellow **warn** or red **error** tells you
what needs a manual look.

### Manual steps (only if you want to do it one button at a time)

#### 4. Purge rows whose files are gone

If the summary says `N missing on disk`, press **Purge stale rows (N)**.

![Purge stale rows button outlined](img/media-unrecognized/05-purge-stale-button.png)

Then confirm in the dialog. Shoko is backed up first, and only rows whose file is missing
from disk are removed.

![Purge confirmation dialog](img/media-unrecognized/06-purge-confirm.png)

> If the button is greyed out, there are no missing-on-disk rows to purge. That is normal.

#### 5. Ignore the staging noise

If the summary says `N staging`, press **Ignore staging (N)**. This marks all staging files
as ignored in Shoko. Files stay on disk and Plex is not touched.

![Ignore staging button outlined](img/media-unrecognized/03-ignore-staging.png)

Confirm the dialog:

![Ignore staging confirmation dialog](img/media-unrecognized/04-ignore-confirm.png)

To ignore just one file instead, press **Ignore** on that row.

#### 6. Link a library file to an episode

Use this only for real library files that Shoko could not map automatically (for example,
split-season numbering where a `S01E54` file belongs to a later Shoko series).

On the row, press **Link to episode**.

![Row with Link to episode outlined](img/media-unrecognized/07-row-link-button.png)

Search for the series, then press **Search series**.

![Link modal with series search](img/media-unrecognized/08-link-search.png)

Pick the correct Shoko series from the results.

![Series results in the link modal](img/media-unrecognized/09-link-series.png)

Then pick the episode and press **Link to selected episode**.

![Episode list in the link modal](img/media-unrecognized/10-link-episodes.png)

#### 7. Check the result

The summary line should be clean (or only contain files you are intentionally leaving alone).
If anything is left, it will normally be a library file that needs another manual **Link to
episode**.



---

## Quick answer for “there are a lot of things in Unrecognized”

If the list is huge, the fastest sequence is:

1. Click **Fix everything now** → **Apply fix**.
2. Read the **Last Fix everything report** and download it if you want to keep it.
3. If anything is still left, use **Purge stale rows**, **Ignore staging**, or **Link to episode** by hand.

That turns a large cleanup into three button presses plus any real manual links.

---

## Troubleshooting

- **“Ignore staging” is greyed out**: no staging files are currently unrecognized.
- **“Purge stale rows” is greyed out**: none of the rows are missing from disk.
- **I ignored something by mistake**: Shoko’s ignored state is per file; re-scanning or
  using Shoko’s file management can clear it if needed.
- **Link fails**: make sure you picked the episode from the episode list (not a series name).
  Library files with mixed numbering may belong to a different Shoko series than the folder
  name suggests.
- **The list keeps growing**: new downloads land in `_staging` first. Ignore staging after a
  batch, or press **Fix everything now** after the downloads finish.

---

## Where this lives

- UI: `frontend/src/components/MediaUnrecognizedPanel.tsx` (rendered inside the Media page under the **Unrecognized** tab)
- API: `agent/app/main.py` routes under `/api/media/unrecognized`
- Logic: `agent/app/media.py` (`unrecognized_files`, `unrecognized_ignore`, `unrecognized_purge_missing`, `unrecognized_link`, `unrecognized_series_search`, `unrecognized_series_episodes`)
