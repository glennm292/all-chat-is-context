# The rules the Data app keeps

What every change to the Data app (a collector, a dataset, a saved view, the page) must keep true.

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
