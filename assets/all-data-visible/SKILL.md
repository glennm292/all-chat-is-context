---
name: all-data-visible
description: "Make every piece of user-relevant data in a Minds workspace visible and queryable: installs a 'Data' app (beside Chat, Browser and File Viewer) that opens the DACTAL query page over all of it. Exposed: conversations and their messages, each chat's progress steps, tracked tasks, the whole machine's folder tree, files in the user's folders, memories, apps, skills, scheduled jobs, and ALL the data of the user's own projects (app and skill records, CSV/TSV/JSON files in the user's folders, data files shipped with user-built apps, and data an app keeps in its code, via a small datasets.py module). Every row links back to its source; the data rebuilds itself as the workspace changes. Use when the user wants to see, query, or audit everything their workspace holds, wants 'all data visible', or asks for a Data option/app. Self-contained: bundles the app, its installer and tests, the DACTAL engine snapshot, the query-verification harness, and the DACTAL references it needs."
metadata:
  crystallized: true
  self_contained: true
  exempt-checks: size reachability contents
  exempt-reason: predates-checks
---

# All data visible

Installs the **Data** app into a Minds workspace: the stock [DACTAL](https://dactal.org) query
page, opened on a narrated tour of one export that holds every user-relevant record the
workspace keeps. It is the workspace-level expression of the Maker Ecology ethos
(`references/maker-ecology-ethos.md`): nothing the workspace knows about the user is hidden
from them, every view is a query they can read and change, and every row leads back to where
it came from.

What it exposes, where each piece comes from, and how to extend it:
`references/what-gets-exposed.md`. How a project hands over data that lives in its code:
`references/project-datasets.md`.

## What is in this skill

- `python/all_data_visible_skill/install.py` -- `install` (copy, register, install, start; re-run to update in
  place, keeping the port), `verify` (rebuild the export, run every saved view through the real
  engine), `status`.
- `assets/app/` -- the whole app (`workspace_data` package): `collect.py` (readers, one per
  kind of record), `export.py` (datasets, saved views, the tour), `runner.py` (serves the query
  page with the workspace glue), `export_test.py`, the manifest, icon, and the stock query page.
- `python/all_data_visible_skill/run.py` -- DACTAL mechanics: `fetch-frontend`, `verify-queries`, `verify-visual`,
  and `try-query '<query>' ...` (from the workspace root: runs queries not saved anywhere against
  the live export, to check one before showing it)
  (with `verify_queries.js`, `verify_visual.py`); `assets/dactal.js` is the engine snapshot.
- `references/` -- the ethos, the DACTAL query language, linking, connectors and charts, the
  export format, getting current DACTAL files, what gets exposed, and project datasets.

## The flow

Show the user each step's result as you go; the window is the last thing they see.

### 1. Install the app `[script]`

If this skill was just copied in, run `uv sync --all-packages` first.

From the workspace root:

```
uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/install.py install
```

It copies `assets/app/` to `system/apps/workspace_data/` (app name `workspace-data`, shown as
"Data", launcher rank 25: between File Viewer and Browser), pulls the current stock query page
from dactal.org (`--offline` keeps the bundled one), registers its program (through the
workspace's `app-install` on minds-v0.12 and later; written directly before), installs the package as a standalone project
(its own `uv.lock` and `.venv`, synced with `uv sync --locked --project
system/apps/workspace_data`), starts it, and waits for `/health`. Re-running it updates the
code in place and keeps the port; the user's data and explorations are untouched.

If the workspace follows the `build-app` / `update-app` conventions, this is the equivalent of
their scaffold step -- do not also scaffold. Take the `update-app` service lease
(`editing service workspace-data`) before re-installing over a running copy.

### 2. Let the user's projects hand over in-code data `[prose]`

List the user's own apps (`priority = "user"` in `system/apps/*/app.toml`). For each one whose
meaningful data lives in code rather than in files (a game's roster, a built-in catalog, a
rules table), add a `<package>/datasets.py` per `references/project-datasets.md`, writing the
project's data as one nested object, not a list holding one (and the app's stored records with it, when they belong to
the same picture). Load the
`update-app` skill before touching another app's code. Data already in files (stored records,
CSV/JSON in the user's folders, data files an app ships) needs nothing: it is picked up as-is.

While you are in an app, notice whether its rows are really a *picture* of something -- a board
position, a route, a line of writing and the comment beside it -- rather than a table. Where they
are, **offer** to ship the app's own way of drawing them as a renderer the query page can use
(`references/project-datasets.md`, "Drawing a project's own rows"), so a query over those rows can
be read the way the app reads them. Encouraged, never required: an app that draws nothing special,
or whose owner would rather not, is finished at `datasets.py`. What makes it cheap is that the
drawing is written once and serves both -- the app's own views and the query page -- so say that,
and say it is a change to the app's code, before the user decides.

Notice the other thing too, which is the one this skill's own ethos asks for and the one most
often missed. Once an app hands its records over, look at what the app itself *does* with them:
a page that groups, counts, ranks, filters or scores its own records in code is doing arithmetic
the user cannot see, beside an export where the same thing could be a query they can read. Where
you find that, **offer** to turn it round -- the app publishes the query, and its own page renders
the result of running it, so what the page shows and what "see the query" opens cannot drift apart.
That is the `dactal-based` skill's territory, not this one's: load it
(`references/use-what-you-expose.md` in particular) rather than improvising, and expect the move
to need three things -- the derived values a query cannot compute become fields in the shaped data,
with a `???note` saying how; the app runs the published query through the real engine rather than
reimplementing it; and every view it backs carries a link into the query page. Encouraged, never
required, and a real change to the app's code -- so say so, and say what it buys, before the user
decides. The gain is not tidiness: it is that the arithmetic stops being yours and starts being
theirs.

### 3. Verify `[script]`

```
uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/install.py verify
(cd system/apps/workspace_data && uv run --no-sync pytest -q)
```

`verify` must report no `error` and no `literal`; the only `empty` views allowed are the
diagnostics (orphan checks, which are empty when the data is clean). Then render the views in
a real browser before showing anyone -- the chart renderer and the page's own quirks only show
there:

```
uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/run.py verify-visual \
    --url http://127.0.0.1:<port> --export data/.apps/workspace-data/data/workspace.json
```

Look at the screenshots: each view should draw a table or chart, not the page's index. In
headless Chromium inside the workspace, pass the stealth build's path if the default browser
is missing (see the workspace's browser notes).

### 4. Put it in front of the user `[script]`

The launcher entry appears on its own (from the manifest). Add the desktop icon and open the
window -- both change what the user sees, so only after step 3 passes:

```
uv run --no-sync workspace-layout shortcut set workspace-data open --mode focus --cell <next free cell>
uv run --no-sync workspace-layout open workspace-data
```

Read the current shortcuts (`uv run --no-sync workspace-layout desktops`) to pick the next free cell in the column
of built-in shortcuts; never move the user's own icons.

## The rules this app keeps (do not break them when extending it)

- **One export, read by everything.** `data/.apps/workspace-data/data/workspace.json`,
  rewritten only when its content changes. The page re-imports its private browser copy only
  when that content hash moves, so the user's own saved queries and explorations survive.
- **A page already open catches up on its own.** Data a person changes in another app -- a
  notebook cleared, a note written -- has to reach a query page they left open, or they have to
  know to reload it, which is exactly the kind of thing nobody should have to know. Two halves,
  and both are needed: the server asks a cheap question between rebuilds (`collect.sources_stamp`,
  a stat walk of the places collectors read) and rebuilds when the answer moves rather than only
  on a timer; the page polls `versions` and pulls back through `datasets?names=` only the
  datasets whose hash moved (`_LIVE_DATA_SCRIPT`). Keep both cheap and keep them apart: a
  rebuild is seconds of work, so it is rate-limited to a multiple of what the last one cost and
  runs at a low priority, and the walk never reads a file. A new collector reading somewhere new
  belongs in `collect.WATCHED_ROOTS`, and this app's own output must stay out of it -- counting
  what a rebuild writes makes every rebuild trigger the next one.
- **Read in place, never copy-and-discard.** The workspace's own files are the raw source;
  every row carries `source` and/or an `open` link back to it.
- **Package related datasets as one object.** Datasets that belong together -- one project's
  data, one app's or skill's stored files, a family of files in one folder that share a first
  word -- are one dataset whose value is a single plain **object** (not a list), each member a
  property of that root object carrying its rows (`pokemon.figures`, `voice_chat.commands`,
  `workspace.skills_2026_10_16`), not a scatter of look-alike top-level datasets. In the export:
  `"pokemon": {"id": "pokemon", "name": "Pokemon Duel", "figures": [...], "moves": [...]}` --
  never `"pokemon": [{...}]`, a list holding one object. DACTAL loads an object-valued dataset
  as itself, so queries read the same. The collectors do this for files on their own; a
  project's `datasets.py` does it by handing over that object as `item`
  (`references/project-datasets.md`). The object's first two properties are always `id` then
  `name`; the export keeps them there. Only a lone,
  unrelated table stays a dataset of its own. Rules and naming: `references/what-gets-exposed.md`,
  "Packaging related datasets".
- **Properties in a logical order, never alphabetical.** The query page shows an item's
  properties in the order they are stored, so that order is part of what the user sees. Every
  item -- a row, a nested record, a group object -- starts with `id` then `name` (or the
  thing's title where it has one instead of a name), followed by what describes it, then
  derived numbers, then links and bookkeeping (`ts`, `source`, `open`). Build each row's dict in
  that order; the export keeps it (`export.logical`) and only pulls `id` and `name` to the
  front. Never sort keys (no `sort_keys=True`, no `sorted(row)`) -- the export stays
  byte-stable because the collectors build their rows the same way every time. Files read from
  the user's folders keep their own column order.
- **Stable join keys, with no hyphens.** A column named after a dataset auto-joins it
  (`messages.chat` -> `chats`); a key used in a clickable link must not contain `-`, because the
  page reads `agent-0d72...` as an expression. Chats are keyed by their id without `agent-`.
- **Saved views belong to the workspace, not to one browser.** The stock page keeps everything
  in the browser's own storage, private to one browser at one address, so a view saved in one
  tab, browser, device, or by another person using a shared workspace would never reach the
  others. The served page sends every save, edit and delete of a view to `saved-views`
  (`runner.py`, `_SAVED_VIEWS_SCRIPT`), which keeps them in `data/.apps/workspace-data/saved_views.json`
  (`export.change_saved_views`) and rebuilds the export with them; every page load imports the
  export, so every copy converges. A saved view replaces the built-in view of the same name;
  deleting it brings the built-in back. A view kept only in one browser from before this existed is
  sent up the next time that page loads. Only what a view is (name, tag, order, query, hide,
  relative) is kept; its cached results stay in the browser.
- **Every saved view carries `hide` and `order`** (empty/None when unused). The stock page
  crashes on a saved view without them -- it silently shows its index instead of the result.
- **No apostrophes in saved-view names**: the page's save box shows them as `&squo;`.
- **Connectors load through the export's `connectors` dataset only.** Preloading a renderer
  script in the page runs it before the engine exists. The one exception is a user-built app's
  own `dactal_render.js`, which the app loads as a *module* -- deferred, so it registers after
  the engine is built and before the first query runs (`references/project-datasets.md`,
  "Drawing a project's own rows").
- **Links that open workspace windows** are raw anchors to the app's `/open` route (204, so
  the page never navigates), clicked through the injected glue that passes the shell's client.

## Gotchas

- DACTAL swallows typos (a misspelled dataset becomes a literal); trust `verify`, not "no
  error". Sums need `..` to keep duplicates: `|total_kb=~(.of..size_kb....total)`.
- The query page loads the engine from dactal.org, so the window needs internet access.
- Updating the app replaces `system/apps/workspace_data/` code; customise through
  `references/project-datasets.md` or change this skill and re-install.
- Messages are kept to their first 2000 characters in the table; the full text stays in the
  chat. Only the words exchanged are exposed, not tool output.
