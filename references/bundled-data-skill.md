# The bundled all-data-visible skill

Context requires the Data app, so this skill carries a copy of the all-data-visible skill that installs it.
The installer puts that copy in place as `.agents/skills/all-data-visible/` when the workspace has none or an
older one, and from then on that skill is the one to follow. Nothing here is read in place. The copy is
refreshed by `python/all_chat_is_context_skill/refresh_assets.py`, which also rewrites this list.

What it holds:

- `.agents/skills/all-chat-is-context/assets/all-data-visible/README.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/SKILL.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/assets/app`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/assets/conftest.py`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/assets/dactal.js`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/python`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/app-rules.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/connectors-and-viz.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/dactal-query-language.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/export-and-serving.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/getting-dactal.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/linking.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/maker-ecology-ethos.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/project-datasets.md`
- `.agents/skills/all-chat-is-context/assets/all-data-visible/references/what-gets-exposed.md`
