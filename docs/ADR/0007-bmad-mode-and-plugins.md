# 7. BMAD mode and plugins

2026-12-29. Within the approved design.

## BMAD mode

- The 15 agents are written as Agent Skills folders, the format BMAD Method v7 uses. Google ADK loads one skill for each
  step. The stock BMAD agents build software, so they are not used inside the application.
- Only the way an agent gets its role differs. Tools, schemas, checks, budgets and scoring are the same in both modes, and
  the common safety rules stay in the system message.
- An answer is refused if the agent did not open its skill and every reference in it.
- Skills hold text only. Scripts, extra fields and tools above the agent's list are refused, and ADK gets no code executor.
- A comparison runs both modes one after the other on the same date and settings. Together they would write the same
  signals and slow each other down. An opportunity's page shows the score of the last run; the comparison keeps both.

## Plugins

- A plugin is a folder in `plugins/` with a `plugin.json`. It is off until its tests pass and an admin turns it on. The
  approval belongs to the exact files: a digest of the folder is stored, and any change turns the plugin off.
- Each run records the plugins it may use. A plugin turned on later is not used by that run; one turned off stops at once.
- A data source runs outside the application and is reached through MCP. It gets search words and dates only. Its results
  must come from the sites in its manifest, and it can never prove a company's identity.
- Models and the search model are listed but chosen in `.env`, because a real model costs money.
- Added routes: `/plugins`, `/plugins/{name}/check`, `/enable`, `/disable`, `/campaigns/{id}/compare`, `/comparisons/{id}`.

## Not done

- Changing the search model does not index stored documents again. An OpenAI adapter does not exist.
- Which mode is more accurate is unknown until both have run on a real model and people have judged the results.
- Two separate runs that reach the same company at the same moment can still disturb each other's signals.
