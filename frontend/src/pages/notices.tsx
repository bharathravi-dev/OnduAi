import { Link } from "react-router";

import { call } from "../api/client";
import { useChange, useList } from "../api/hooks";
import type { Notice, Unread } from "../api/types";
import { LoadedList, Page, Problem, Section, Status } from "../components/ui";
import { asMoment } from "../labels";

const PLACES = { execution: "/executions/", company: "/companies/", outreach_draft: "/drafts/" } as const;

export function Notices() {
  const list = useList<Notice>("/notifications", {}, 30_000);
  const read = useChange((ids: string[] | null) => call<Unread>("/notifications/read", { method: "POST", json: { ids } }));
  const fresh = list.data?.pages.some((p) => p.items.some((n) => !n.read)) ?? false;
  return (
    <Page
      title="Notices"
      intro="What happened while you were away. Notices stay in OnduAI; nothing is sent by e-mail."
      actions={
        fresh && (
          <button type="button" disabled={read.isPending} onClick={() => read.mutate(null)}>
            Mark all as read
          </button>
        )
      }
    >
      <Section title="Your notices">
        <LoadedList from={list} noun="notices" empty={<p>No notices yet. You get one when a run ends, a watched company has news or a draft needs a decision.</p>}>
          {(items) => (
            <ul className="claims">
              {items.map((n) => (
                <li key={n.id}>
                  {/* The link takes the person away, so reading it is saved on the way. */}
                  <Link to={PLACES[n.targetType] + n.targetId} onClick={() => !n.read && read.mutate([n.id])}>
                    {n.message}
                  </Link>
                  <p className="small">
                    {!n.read && <Status code="NEW" as="busy" />} {asMoment(n.createdAt)}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </LoadedList>
        {read.isError && <Problem error={read.error} />}
      </Section>
    </Page>
  );
}
