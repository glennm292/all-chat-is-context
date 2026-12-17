# How Context is designed, and why

Context replaces the idea of separate chat threads with **topics**: the subjects a person and
their AI keep coming back to. Nearly every meaningful interaction in the workspace ends up in
some topic. Each principle below came from the person who asked for it, and each has an
implementation consequence worth keeping.

Sections:

- Principles
- How it works
- Testing without speaking for the person

## Principles

- **The person owns the work; the AI does not gate it.** This reverses the usual chat UI, where
  the conversation owns what it produces and surfaces it when it chooses. In Context the topic's
  apps, skills and pictures sit in the middle pane whether the conversation is open or folded away.
- **The middle pane is the delivery surface.** Apps run live inside it, skills show their
  instructions, and pictures show full size. The topic's text sits above it, with only its
  first paragraph showing until the person asks for more. Each delivered thing carries a
  `version` stamp (the newest change to the app's code, the skill's files or the picture); when
  the stamp of the one on show moves, the pane reloads it a few seconds later, so a change the
  assistant makes appears without the person reloading anything.
- **Fluid, not widgety.** A topic is a few paragraphs of plain text that rewrite themselves as
  things move. There are no status badges, to-do lists or sorted action items.
- **Conversations continue in place.** Typing in a topic continues the chat that is still on that
  subject, if one exists; otherwise it starts the topic's own chat. It never opens "a new chat"
  somewhere else.
- **The record is the record.** The conversation pane shows messages exactly as they were
  exchanged. Lines the person didn't type (permission grants, task reports) show as small notes,
  and `/compact` is left out. The person's own messages are part of the record the instant they
  are sent: never greyed out, never pending. Any lag in processing is shown only by
  "Working on it…". Each chat's messages stay together, and the chats go in order of their most
  recent message, so the one that spoke last is at the bottom.
- **Nothing needs the Chat app.** A permission the assistant asks for shows as a card in the
  topic's conversation, read from the transcript (the latchkey request and its tagged answer);
  its Review button opens Imbue Studio's own dialog through the workspace's relay
  (`minds:open-request-modal`), and the card shows the answer once given.
- **Unread is visible.** A topic the assistant wrote in (or asked a permission in) since the
  person last looked gets a dot in the sidebar; what was seen is remembered per browser.
  Internal notes never count as unread.
- **Never undo what the reader did.** Refreshes keep scroll positions. A long message the reader
  opened stays open. Text and delivery updates touch only what changed, so a running app is never
  reloaded.
- **The data belongs to the person, and they can reach it directly.** Context requires the Data
  app (the `all-data-visible` skill; a copy is bundled in `assets/all-data-visible` and `install`
  puts it in place). Two things follow:
  - **A Data entry**, pinned last in the sidebar under Internal notes. It is not a sorted topic:
    `topics.with_fixed_topics` adds it (id `_data`, which no slug can be, kind `data`), and the
    sorter never sees it. Its middle pane is the Data app's query page; its conversation is
    started like any topic's, and its background (`live._data_note`) has the assistant answer
    with demonstrated queries wherever possible: write the query, run it against the live export
    (`all-data-visible`'s `run.py try-query`), show it with the delivery
    `{"kind": "data", "title", "query"}`, and state only what the view shows. When the
    data lacks something the answer needs, the assistant adds it as a visible data file (with its
    source) and rebuilds the export, so the work it would have done in its head is a query too.
    The rule rides ahead of every later message in the Data conversation (`live.reminder`, marked
    `[Context reminder]` and left out of the thread), so it holds on every turn and reaches a
    conversation started before the rule changed.
  - **A Data view beside work with data behind it.** The Data app writes its catalog
    (`datasets.json`, one row per dataset with its group) beside its export; `data_catalog`
    matches an app to the groups `app: <app>` and `project: <app>`, a skill to `skill: <skill>`,
    and each match follows the work as a view opening on that dataset
    (`dactal.html?dbname=workspace&query=<dataset>`). Work that keeps no data gets none.
- **One person, one assistant.** Every topic is the same person talking with the same assistant;
  a message moving from one topic to another is the topics organizing themselves, not one
  assistant writing to another. Each topic's conversation is told so in its background and in a
  `[Context reminder]` ahead of every later message (`live.ONE_ASSISTANT`): speak of other topics'
  work as its own, take up an off-topic request where it was raised, and never forward it to
  another topic's conversation, since the sorter files it under the right topic (a topic's own
  conversation keeps its messages unless one is clearly about another subject). The summary
  writer is told the same. Voice: "I" for actions in work the assistant pursues on its own toward
  a goal the person set; "gest" (the person's coined word, said "jest"; on trial) for inferences from general knowledge or training, not "I
  think"; "we" for closely directed work and for progress that came from the two together.
- **Two topics every workspace has.** "New and other topics" holds small one-off exchanges. A subject that
  comes up there again moves into a topic of its own, and a conversation started there moves out the
  moment it produces something lasting, such as the first working version of an app: its background
  tells the assistant to call the topic's spin-off route, which takes the conversation, what it
  delivered and its text into a new topic at once. Wherever a conversation goes on to a new topic
  (this way, or by the sorter splitting it off), the old topic's thread keeps a line saying so, with a
  button to the new topic. "Internal notes" holds conversations nobody
  but the agent spoke in, plus workspace updates and other upkeep.

## How it works

Data lives under `data/.apps/context/`:

| File | What it holds | Who writes it |
|---|---|---|
| `conversations.json` | every conversation on the host, messages as exchanged, each with its source transcript | `context.transcripts` (each sort run) |
| `topics.json` | the topics and the stretches of conversation (`agent_id`, `from`, `to`) that make them up | `context.sync` |
| `sort_state.json` | per conversation, how many messages have been sorted | `context.sync` |
| `live.json` | each topic's current text, its own chat (if Context started one), and the work delivered into it | `context.sync`, the API |
| `excluded.json` | (optional) conversations that must never appear, e.g. tests that spoke in the person's name | by hand |
| `pictures/` | pictures delivered into topics | the API |

**Sorting** (`python -m context.sync`, the `context-sorting` routine, every 10 minutes):

1. Re-reads every transcript.
2. Takes each conversation's unsorted messages, once the conversation has been quiet for 10
   minutes. A conversation nobody but the agent spoke in goes to Internal notes without a model
   call.
3. Sends the rest to one completion per batch, which splits stretches where the subject changes
   and files each piece into a topic, a new topic, New and other topics or Internal notes. It can also move
   a recurring subject out of New and other topics. Each app, skill or project is one topic: the
   sorter is told the workspace's apps and what every topic already holds (a topic made in an
   earlier batch of the same run has no text yet), and a new topic named like an existing one joins it.
4. If the run made new topics, one more completion checks them for duplicates (the same app under
   different names) and folds each into the topic it duplicates. Only topics made in that run are
   folded away, so nothing the person has seen disappears.
5. Rewrites every topic that changed, with one completion per topic. The rewrite returns new
   paragraphs, which may link to exact messages (`data-moment`) and other topics (`data-topic`).
   It may also rename the topic and list the workspace apps and skills the topic produced, which
   join its middle pane.

**Regenerating** (`python -m context.sync --regenerate`): keeps a copy of `topics.json`,
`sort_state.json` and `live.json` under `backups/<time>/`, then sorts the whole history from scratch
as above. Each old topic is matched to the new topic holding most of its messages; the new topic takes
the old one's id and name (the one it holds most of, when several match), and the others' work,
pictures and conversation join it, their ids kept as aliases in `live.json` that the app's topic
routes resolve. An old topic matching nothing stays as it was. `--undo-regenerate` copies the latest
backup back. Sorting and regenerating hold `sync.lock`, so the routine skips while a regenerate runs.

Cost, measured on a real workspace: about $0.001 per message for the first full sort, then
cents per run when something changed, and nothing when nothing did.

**Talking in place** (`POST /api/topics/<id>/message`) goes to one of two places:

- **A chat still on the topic.** This is a person-started chat whose newest sorted stretch is in
  this topic and whose agent still exists. The message goes straight to that chat through the
  chat app's API, and its unsorted tail shows in the topic live.
- **No such chat.** Context starts the topic's own chat. Its first message carries the topic's
  background together with what the person typed. Sending the background alone made the
  assistant invent a question to answer, so the two always go together.

That background tells the assistant about two routes:

- `POST /api/topics/<id>/deliveries` puts an app, skill or picture in the middle pane.
- `PUT /api/topics/<id>/text` rewrites the topic's text.

The text is escaped except for `<em>` and `<strong>`.

**App addresses.** The registry's link for an app is its port-less inside-only address. The page
builds the address the browser can reach by putting the app's label on the workspace coordinate
that Context itself is served from.

## Testing without speaking for the person

Never test talking in place by sending into a real topic: the test message then sits in the
person's record as if they had typed it. Test instead on a scratch copy:

1. Copy the data directory and run a second instance with `CONTEXT_PORT`, `CONTEXT_DATA_DIR` and
   `CONTEXT_SELF_API` pointing at it.
2. Name the chat it starts with a `Context-test` prefix, which the reader skips.
3. Destroy that chat afterwards.
