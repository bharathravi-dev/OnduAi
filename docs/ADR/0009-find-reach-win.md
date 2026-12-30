# 9. One flow: Find, Reach, Win

2026-12-29. Bharath asked that the app searches the internet by itself for a chosen business domain, shows what it found,
and leads each company to a conversation and a meeting.

## Find

- A person names a business domain, and if they like a place and a need. Python writes four searches (companies, need,
  news, tenders) and the app runs them by itself. No model plans them, so the same request searches for the same things.
- The search service is Claude's own web search and web fetch, through the Anthropic SDK. Google was looked at first:
  Custom Search takes no new customers and ends on 1 January 2027, and the terms of Gemini's Google grounding forbid
  collecting and storing its links. OnduAI has to store its sources as evidence.
- Anthropic's servers read the pages and follow each site's robots.txt. OnduAI does not open found sites itself.
- An address counts only if the search returned it. The evidence is the quoted text of the page, or its title. The model's
  own sentence is shown as a description and is never evidence.
- A company is listed only for a page on its own site, which must carry its name. News, tenders and lists are shown apart.
- Only sites that a search of the same organisation found can be read in live mode.
- Each call reserves its highest cost in the run's budget first and then pays the real one. The four searches together
  reserve about 1 USD with `claude-opus-5-6`, so a lower `MAX_RUN_COST_USD` stops some of them.
- The agents check only the companies a person chose. That is a normal campaign, limited to those companies.

## Reach and Win

- A conversation belongs to an opportunity. People report what they did: message sent, reply, meeting booked, held or
  cancelled, won, lost. The server allows only steps that fit, and past steps cannot be changed.
- "Message sent" needs a text that an admin approved and someone exported, once for each text.
- OnduAI still sends nothing and books nothing. The specification leaves both to a separately approved extension. The
  calendar file is made in the browser and invites nobody.
- Won and lost also count as feedback on the score. The feedback form no longer offers them.

## Live data on one computer

The specification allows the local demo users only with sample data. `LOCAL_LIVE_SIGN_IN=true` departs from that: with
`APP_ENV=local` it lets them into a separate organisation that starts empty. It is off by default. **The team decides
whether to turn it on**; the other way is company sign-in (OIDC).

## Not proven

The live search was tested only against a stand-in for Anthropic's servers. No real search has run. How good its results
are, and what they cost, is not known.
