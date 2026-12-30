# 11. Scoring again, notices, a new index, deletion and traces

2026-12-29. Asked for by Bharath ("so many things are incomplete"). The specification names all five.

## Scoring again

- An admin drafts other weights and approves them in the app. The approved specification's weights stay as version 1.
  After an approval, new searches and campaigns use the newest approved version. An approved version never changes.
- Scoring again uses the saved facts. No agent and no model takes part. Python looks again at the weights, the age of the
  event and withdrawn sources. Every earlier score stays, and the new one is recorded as a run of its own.

## Notices

- Notices stay inside the app: a run ended, a watched company has a new event, a draft needs a decision or got one. The
  server writes them. The specification's `send_notification` tool stays closed to agents, and nothing goes out by e-mail.
- One event gives one person one notice, also when a check is repeated.

## A new index after a change of the search model

- When a worker starts, it queues each approved document whose vectors come from another model, whose indexing failed, or
  whose index is gone. The documents page shows them as not searchable until then.
- Each model has its own collection in Qdrant. An old one stays, so going back needs less work. Withdrawing a document
  removes its vectors from all of them.

## Deleting old data

- Off until an admin turns it on. The specification proposes 90 days "pending owner approval", so 90 is only filled in.
- A company goes with everything about it when nothing about it changed for that time. Kept: watched companies, talks that
  are open or won, "do not contact" entries with the company's name, services, profiles, approved documents and the audit
  list. The audit list can hold a reason that a person typed; it is never deleted by the app.
- A run whose results are gone keeps one line: when, by whom and what it cost.
- The application role still cannot delete append-only rows. It may only call one database function, `purge_old_data`,
  which reads the admin's choice itself, never goes below 30 days, waits one day after each choice, and works at most once
  a day and never while a run is working. The function belongs to the owner, whom row-level security does not hold back,
  so every statement in it names the organisation.
- The preview runs the same statements and takes them back, so its numbers are the real ones.
- Backups are outside the app. Whoever makes them must delete them too.

## Traces

- OpenTelemetry, off without `TRACES_ENDPOINT`. A run's trace ID is the run's ID.
- Spans hold names, codes, counts and times. They never hold prompts, answers, tool arguments, addresses, error texts or
  keys. Google ADK writes richer spans to the global provider, so ours is a separate one.
- `make traces` adds Jaeger to look at them. It keeps them in memory only.
