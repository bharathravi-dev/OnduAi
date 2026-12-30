# Plugins

Put a folder here with a `plugin.json`, then turn it on in **Settings** as an admin. OnduAI needs no rebuild or restart.

| Kind | What it adds | Example |
| --- | --- | --- |
| `AGENT_PACK` | Agents as skills, for BMAD mode | `bmad-agents` |
| `TOOL` | A data source behind an MCP server | `sample-events` |
| `MODEL` | Names a provider, chosen in Settings under **AI model** | `ollama`, `claude` |
| `EMBEDDING` | Shown in Settings, chosen in `.env` | `local-search` |

## A new data source

1. Copy `sample-events` and change the name in `plugin.json` to the folder's name.
2. Your server offers one or more of `web_search`, `search_news`, `search_job_postings`, `search_tenders` and
   `fetch_webpage`. Each returns `{"items": [{"title", "url", "text", "publishedAt", "deadline"}]}`. The last two are
   optional dates.
3. List every site your results may come from in `server.domains`. A result from another site is refused.
4. Set `server.modes` to `FIXTURE` for sample data or `LIVE` for real data.
5. Add a service for it in `compose.yaml`, like `sample-events`. If it needs a token, name the variable in
   `server.tokenEnv` (it must start with `PLUGIN_`) and give that variable to `api` and `worker`.

## New agents for BMAD mode

Copy `bmad-agents`. Each folder has a `SKILL.md` and `references/*.md`, and no other files. The pack must include AG-001,
AG-002, AG-004, AG-005, AG-006, AG-008, AG-009 and AG-011. Only one pack can be on at a time.

OnduAI's skills use the format of BMAD Method v7. They are not part of BMAD and not endorsed by its authors.
