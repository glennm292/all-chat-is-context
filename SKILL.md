---
name: all-chat-is-context
description: "Install Context in a Minds workspace: an app that turns every conversation with the AI into living topics instead of separate chat threads. Each topic shows where its subject stands (text that rewrites itself), the work it produced (apps running live, skills, documents, pictures) in the middle, and the real conversation beside it, which continues in place. New conversations are sorted into topics automatically every 10 minutes; one-offs go to New and other topics, agent-only work and updates to Internal notes. The person's data stays theirs to read directly: Context requires and installs the Data app (the all-data-visible skill, bundled), has a Data entry for exploring it with the AI alongside, and shows a Data view beside any work with data behind it. Use when the user wants Context, topics instead of chats, 'all chat is context', or gives this skill's repo. Self-contained: bundles the app, its sorting routine, its tests, an installer, and the all-data-visible skill it requires."
metadata:
  self_contained: true
---

# All chat is context

Installs **Context**: the workspace's conversations, organized by what they are about rather
than by when a chat was opened.

- **Topics, not threads.** Every meaningful exchange between the person and the AI lands in a
  topic, which can gather pieces of many chats. A chat that changes subject partway is split
  between topics. **New and other topics** holds the small one-offs, and **Internal notes** holds what
  the agent did on its own (updates, background work).
- **Each topic has three parts:**
  - a few paragraphs saying where the subject stands, which rewrite themselves as things move
  - the work it produced, in the middle: apps running live, skills, documents, pictures
  - the actual conversation, exactly as exchanged, with a divider wherever a separate
    conversation began
- **Talking continues in place.** Typing in a topic continues the chat still on that subject, or
  starts the topic's own chat, handed the topic's background. What the AI makes appears in the
  middle pane.
- **The person owns the work and the data.** The conversation can be folded away and the work
  stays. The data is theirs to read directly, with or without the AI: Context requires the
  **Data** app (the `all-data-visible` skill), and has
  - a **Data** entry at the bottom of the sidebar, under Internal notes, whose middle pane is the
    Data app's query page, with a conversation beside it for exploring the data together. The AI
    answers questions there with demonstrated queries wherever it can: it writes the query, runs
    it against the data, and shows it as a view of its own, so the answer comes with its records
  - a **Data** view right after any app or skill in a topic whose data the Data app holds
  `references/design.md` gives the principles and how each is kept.

## What is in this skill

- `python/all_chat_is_context_skill/install.py` has four subcommands:
  - `check` (read-only): whether the workspace can run Context, whether the Data app it requires
    is here and new enough, and how much history the first sort will read and roughly what it costs
  - `install`: put the Data app in place (installing the bundled `all-data-visible` skill when the
    workspace has none or an older one), copy the app, start it, add the sorting routine
  - `verify`: the app answers, describes its API, passes its tests, and has its routine
  - `status`: where it is, its port, its topics
- `assets/app/` holds the app: a Flask service, its page, and the sorting pipeline
  (`python -m context.sync`), with its tests.
- `references/design.md` covers the principles, the data files, how sorting and talking in place
  work, and how to test without speaking for the person.
- `assets/all-data-visible/` is a copy of the `all-data-visible` skill, which installs the Data
  app Context requires; `references/bundled-data-skill.md` lists what it holds.
- `python/all_chat_is_context_skill/refresh_assets.py` is for the maintainer: it refreshes `assets/app` from a workspace
  where Context was changed, refreshes the bundled skill, and rewrites that list.
- `.agents/skills/all-chat-is-context/README.md` is the page people see when they browse the
  published skill.

## The flow

Run each step from the workspace root, and show the user what it found before moving on.

### 1. See what is there `[script]`

If this skill was just copied in, run `uv sync --all-packages` first.

```
uv run --no-sync .agents/skills/all-chat-is-context/python/all_chat_is_context_skill/install.py check
```

It reports:
- whether the chat app offers what Context drives (starting a chat, sending to it, telling
  whether it is busy)
- whether Context is already installed
- how many conversations and messages the first sort will read, with an estimated cost (about
  a dollar per thousand messages)

If chat routes are missing, stop and tell the user the chat app here is too old or too
different; do not install.

### 2. Tell the user the cost, and install `[script]`

Tell the user, in plain terms, what the first sort will read and roughly what it will cost. After
that, sorting costs cents per run when something changed, and nothing when nothing did. Then:

```
uv run --no-sync .agents/skills/all-chat-is-context/python/all_chat_is_context_skill/install.py install
```

It does five things:
1. Puts the Data app in place: it installs the bundled `all-data-visible` skill when the
   workspace has none or an older one, and installs or updates the Data app from it. (That
   skill's own steps 2 to 4 -- project datasets, checking, showing -- can follow later.)
1. Copies the app to `system/apps/context/`, keeping an existing install's port and leaving its
   data under `data/.apps/context/` untouched.
2. Registers the app's program: on a workspace whose apps keep records (minds-v0.12 and later)
   through the workspace's own `app-install`, which gives it its port and writes its program
   (an install from before records is converted, keeping its port); on an older one it writes
   the program itself.
3. Installs and starts it.
4. Adds the `context-sorting` routine, unless it is there (in the app's own `routines/` folder
   on minds-v0.12 and later, in `system/routines/` before); an update keeps it.

The routine's first run starts at once and sorts the whole history. That takes a few minutes,
and the page fills in on its own while it runs.

### 3. Check it `[script]`

```
uv run --no-sync .agents/skills/all-chat-is-context/python/all_chat_is_context_skill/install.py verify
```

### 4. Show it `[prose]`

Open the app beside the chat with `uv run --no-sync workspace-layout open context --beside`.
Tell the user, in plain terms:
- **Topics appear as the first sort finishes.** For a large history it can take a few minutes.
- **The middle pane is their work.** It shows the apps, skills, documents and pictures each topic produced, and reloads them on its own when they change.
- **Typing in a topic carries on that conversation.** It never starts a separate chat somewhere
  else.
- **Their data is one click away.** The Data entry at the bottom of the sidebar opens all of it,
  with a conversation beside it for asking about it; a topic whose app or skill keeps data shows
  a Data view next to it.
- **Everything happens in Context.** Permission requests show in the topic that asked, with a
  Review button, and a dot in the sidebar marks topics with replies they haven't seen.

## Updating

Run `install` again with a newer copy of this skill. It replaces the app's code and keeps its
port, its data and its routine. If the workspace's topics came from a version before v1.14 and one
app is split across several topics, offer to regenerate them (below).

## Things to know

- **Transcripts.** Context reads every agent transcript on the host, including destroyed agents'
  preserved ones.
- **Chat list.** Chats Context starts for a topic also appear in the Chat app's list, named
  "Context: <topic>".
- **Excluding conversations.** To keep a conversation out for good, add its agent id to
  `data/.apps/context/excluded.json`, for example a test that spoke in the person's name.
- **Regenerating topics.** When the person asks for the topics to be redone (say one app is split
  across several), run, in the background since it takes some minutes:
  `uv run --no-sync --project system/apps/context python -m context.sync --regenerate`.
  It keeps a copy under `data/.apps/context/backups/`, re-sorts every conversation from scratch,
  and folds duplicates together. Each new topic keeps the name, conversation, work and pictures of
  the old topic it holds most of, and a folded topic's old address leads to the topic it joined.
  `--undo-regenerate` puts the last copy back. It costs about the same as the first sort.
- **Testing.** Never test talking in place in a real topic. `references/design.md` gives the
  scratch-copy recipe.
