# all-data-visible

A **self-contained skill** for Minds workspaces: it makes every piece of user-relevant data
the workspace holds visible and queryable, by installing a **Data** app -- beside Chat,
Browser and File Viewer -- that opens the [DACTAL](https://dactal.org) query page over all of
it.

Exposed, each row linked back to its source and rebuilt as the workspace changes:

- conversations and every message in them (the words exchanged, not tool output), each
  chat's progress steps, tracked tasks;
- the whole machine's folder tree (`file system`), files in the user's folders, memories, apps, skills,
  scheduled jobs;
- **all the data of the user's own projects**: every app's and skill's stored records,
  CSV/TSV/JSON files in the user's folders, data files shipped with user-built apps, and data a
  user-built app keeps in its code (handed over through a small `datasets.py` module).

It applies the Maker Ecology ethos at the level of the whole workspace: nothing the workspace
knows is hidden from its owner, every view is a query they can read and change, and every
record leads back to where it came from.

## Use

Copy this folder to `.agents/skills/all-data-visible/` in a Minds workspace and ask the mind
for "all data visible" (or follow `SKILL.md`). The mechanical part is:

```
uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/install.py install
uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/install.py verify
```

## What's inside

```
SKILL.md                         the flow and the rules the app keeps
references/
  what-gets-exposed.md           every dataset, where it comes from, how to extend
  project-datasets.md            how a project hands over data that lives in its code
  maker-ecology-ethos.md         the why
  dactal-query-language.md       operators, joins, stable keys, qlink recipes
  linking.md                     links within the data and out to the source
  connectors-and-viz.md          renderers (charts, maps, timelines, heatmaps)
  export-and-serving.md          the {export, data, queries} format, the tour, verification
  getting-dactal.md              pulling the current DACTAL files
python/all_data_visible_skill/
  install.py                     install | verify | status
  run.py                         fetch-frontend | verify-queries | verify-visual
  verify_queries.js              headless query harness (real engine, in Node)
  verify_visual.py               screenshot each view (Playwright)
assets/
  dactal.js                      DACTAL engine snapshot
  app/                           the Data app (Flask): collect.py, export.py, runner.py, tests
```

## Requirements

A Minds workspace (supervisord, `forward_port.py`, uv), Python 3.12+, Node.js for query
verification, Playwright + Chromium for screenshots, and internet access to dactal.org for the
query page itself.

## Versions

Tagged from v3.6.0 (2026-11-23) onwards; everything before that is reachable only by commit.

The **major** is the generation of the export format -- the shape a saved query reads, so the
one thing that can break someone's work. It has turned over twice:

1. the first publish (2026-10-01): each related table a top-level dataset of its own;
2. `73f5ecf` (2026-10-29): related datasets packaged as one item;
3. `7d17974` (2026-11-04): each group written as one object rather than a list holding one.

The **minor** counts the feature waves since the format last turned over: logical property
order, workspace-wide saved views, the rebuild in a short-lived process, skipping an app's
test material, project renderers, and a page that catches up without being reloaded. Six, so
the first tag is v3.6.0 rather than v3.0.0 -- pinning it gets you what is here now, not what
the format looked like when it settled.

Since then: v3.7.0 (2026-12-03) added `try-query` and the dataset catalog beside the export;
v3.8.0 (2026-12-03) makes the page open fast -- it never waits on a
rebuild, arrives with its first view already drawn, and opens from the browser's stored copy,
pulling only the datasets that changed instead of the whole export.
v3.9.0 (2026-12-04): inside Context the page leaves out its banner and starts higher, and the
query box takes the width there is, so run and debug stay on its line.
v3.10.0 (2026-12-07): a message's `role` tells who wrote it -- `you` only for what the person
typed, `mind` for the replies, and the new `sent` for what arrived in background work (from the
chat that launched it, or Imbue Studio) and for guidance Context sent on its own; a message typed
in a Context topic keeps only the person's words.
v3.11.0 (2026-12-17): installs on Imbue Studio's minds-v0.12 workspaces, whose apps keep a record:
the workspace's own `app-install` registers the app and writes its program (an install from before
is converted, keeping its port), and the app's pinned libraries match that release.
v3.11.1 (2026-12-17): the skill's instructions pass every skill check with no exemptions; the app's
rules moved to `references/app-rules.md`. No change to the app.

A change that alters how an existing query reads is a major; anything additive is a minor.

## Provenance

DACTAL and the Maker Ecology ethos are Glenn McDonald's (dactal.org, furia.com). The DACTAL
references and verification scripts come from the
[dactal-based](https://github.com/glennm292/dactal-based) skill; the engine, front-end, and
connectors are fetched from dactal.org and remain his.
