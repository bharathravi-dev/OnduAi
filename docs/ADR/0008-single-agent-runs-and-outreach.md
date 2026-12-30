# 8. Runs with one agent, outreach and watching

2026-12-29. Within the approved design (A-01 and the extras X-01 to X-07).

## Runs with one agent

- Drafting services, profiles and messages, watching a company, looking at feedback and advice on a draft are runs with
  one agent. They use the same queue, leases, budgets, gateway and records as a campaign (`orchestration/run.py`).
- They always run without BMAD. Only campaigns can be compared, so a second mode would add nothing to measure.
- AG-002 drafts services with no service list yet, so `capabilityVersionId` of `search_knowledge_base` may be null there.
  The search is then limited to the documents the admin chose.
- Drafted services can be corrected until they are approved. A service keeps its key when its name is known.

## Contacts and vendors

- AG-007 and AG-010 run in a campaign only when chosen. If one fails, the scores are made without it.
- A name is kept only if its page names the person and is at most 365 days old. Otherwise only the role is kept and the
  page's text is hidden. Contact access is then 75 for a current person and 50 for a role. It is never 100, because
  OnduAI has no permitted channel. E-mail addresses and phone numbers are refused.
- Vendors are shown and never change the score.

## Outreach

- A saved text never changes. Each edit is a new revision and ends the approval of the older one.
- An approval belongs to one exact text, ends after 7 days and allows one export. Rules on sources, private details,
  promises and companies that must not be contacted are checked at the request, the approval and the export.
- AG-015 only advises. The server's checks (`app/policy.py`) decide, and the agent cannot allow what they refuse.
- Nothing can be sent. The export returns text for a person to copy.
- An admin may approve a text they asked for themselves. The team has to decide if a second person must approve.

## Watching

- Each watch has one waiting job, so there is no separate scheduler. The time of day is kept in the watch's time zone.
- An event is known if the text of its source already belongs to an event of that company. The place reached moves on
  only after a finished check. Changes are shown in the app; no notification is sent.
- AG-013's output has no title or kind, so both come from the source.

## Feedback

- AG-014 needs at least 20 answers. Its suggestions are shown and change nothing.

## Not done

- `POST /opportunities/{id}/rescore` from the specification: there is only one approved scoring version, so there is
  nothing to score with again. A second version has to come first.
- Added routes: `/capability-versions/draft` and its services, `/customer-profiles/draft`, `/campaigns/{id}/learn`,
  `/opportunities/{id}/drafts`, `/approvals`, `/outreach-drafts/{id}/export`, `/companies/{id}/no-contact`,
  `/watchlists/{id}` and `/check`.
