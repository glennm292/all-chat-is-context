# workspace-data

The Data app: the DACTAL query page over every user-relevant dataset in this workspace,
installed and updated by the `all-data-visible` skill (`.agents/skills/all-data-visible/`).
Change it there, not here: re-running the skill's installer replaces this folder's code.

- `collect.py` reads each kind of record where the workspace keeps it (chats and their
  messages, progress steps, tasks, files in the user's folders, memories, apps, skills,
  scheduled jobs), plus all the data of the user's own projects: every app's and skill's
  stored JSON/JSON-lines records, every CSV/TSV/JSON file in the user's folders, the data
  files a user-built app ships, and what a user-built app hands over itself (below).
- `export.py` assembles them, with the saved queries (the built-in ones and the views people
  saved on the page, kept in `saved_views.json` so every browser shares them) and the narrated tour, into the one
  export `data/.apps/workspace-data/data/workspace.json`, written only when its content
  changed.
- `runner.py` serves the stock query page (`assets/dactal.html`, pulled with the skill's
  `run.py fetch-frontend`) on that export, rebuilding it on page load when stale and every
  two minutes in the background while the page is in use (the loop rests after 15 minutes
  without a page load). Each rebuild runs in its own short-lived process (a freshly spawned
  interpreter running `export.rebuild_in_own_process`), so the memory a rebuild needs -- a few hundred MB on a
  large machine -- is freed when it ends instead of staying with the server; the program also
  offers itself as the first thing stopped when memory runs short. A page load reuses the
  machine's cached folder tree however old it is; the background loop re-walks it every ten
  minutes.

Check every saved query against the real engine with
`uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/install.py verify`.

## Handing a project's data to the Data app

Data that lives in a project's code (a game's roster, a built-in catalog) reaches the Data app
through a `datasets.py` module in the project's package (`system/apps/<app>/src/<package>/`).
Run as `python -m <package>.datasets` under the project's own venv
(`system/apps/<app>/.venv`; the root venv with its `src/` on the path for a project with none), it writes to stdout one packaged item
per project (its collections as properties of a single object), its saved views, and whether it
takes in the app's own stored records:

```json
{"datasets": {"<thing>": {"about": "<one line>", "item": {"id": "<thing>", "name": "<Title>", "<part>": [{"id": "..."}]}}},
 "queries": [{"name": "<saved view>", "query": "<thing>.<part>#...", "hide": ["<column>"]}],
 "includes_app_records": true}
```

Related datasets are always packaged this way -- an app's or skill's several stored files, a
family of files in one folder sharing a first word, and a project's own data -- so each group is
one dataset whose value is one object (`pokemon.figures`, `voice_chat.commands`). Output is cached until the
package's Python or the app's stored records change.
`system/apps/pokemon_duel/src/pokemon_duel/datasets.py` is the example; the rules are in the
skill's `references/project-datasets.md` and `references/what-gets-exposed.md`.
