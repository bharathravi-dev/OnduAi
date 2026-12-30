import { Link } from "react-router";

import { call } from "../api/client";
import { useApi, useCanEdit, useChange } from "../api/hooks";
import type { RunAccepted, Watch, WatchList } from "../api/types";
import { Loaded, Page, Problem, Section, Status, Table } from "../components/ui";
import { asDay, asMoment, isAhead, words } from "../labels";

export function Watching() {
  const list = useApi<WatchList>("/watchlists", { refetchInterval: 5000 });
  return (
    <Page title="Watched companies" intro="New public events of these companies are shown here. No message is sent to anyone.">
      <Loaded from={list}>
        {(w) =>
          w.items.length ? (
            w.items.map((x) => <OneWatch key={x.id} watch={x} />)
          ) : (
            <section className="sheet">
              <p>No company is watched. Open a company and choose “Watch this company”.</p>
            </section>
          )
        }
      </Loaded>
    </Page>
  );
}

function OneWatch({ watch: w }: { watch: Watch }) {
  const canEdit = useCanEdit();
  const pause = useChange((active: boolean) => call<Watch>(`/watchlists/${w.id}`, { method: "PATCH", json: { active } }));
  const check = useChange(() => call<RunAccepted>(`/watchlists/${w.id}/check`, { method: "POST", json: {} }));
  const busy = pause.isPending || check.isPending;
  return (
    <Section
      title={w.companyName}
      actions={
        canEdit && (
          <div className="actions">
            {w.active && (
              <button type="button" disabled={busy} onClick={() => check.mutate()} aria-label={`Check now: ${w.companyName}`}>
                Check now
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={() => pause.mutate(!w.active)}
              aria-label={`${w.active ? "Pause" : "Continue"} watching ${w.companyName}`}
            >
              {w.active ? "Pause" : "Continue"}
            </button>
          </div>
        )
      }
    >
      <p>
        <Status code={w.active ? "ON" : "OFF"}>{w.active ? `Checked ${words(w.cadence).toLowerCase()}` : "Paused"}</Status>{" "}
        {w.nextRunAt && (isAhead(w.nextRunAt) ? `Next check ${asMoment(w.nextRunAt)}.` : "Checking now.")}{" "}
        <Link to={`/companies/${w.companyId}`}>About the company</Link>
      </p>
      {w.found.length ? (
        <Table
          label={`New events of ${w.companyName}`}
          items={w.found}
          id={(e) => e.id}
          columns={[
            ["New event", (e) => e.title, "main"],
            ["Date", (e) => asDay(e.eventDate)],
            ["Check", (e) => <Status code={e.verificationStatus} />],
            ["Found", (e) => asMoment(e.foundAt)],
          ]}
        />
      ) : (
        <p className="note">Nothing new since the last campaign.</p>
      )}
      {check.isError && <Problem error={check.error} />}
      {pause.isError && <Problem error={pause.error} />}
    </Section>
  );
}

export function WatchButton({ companyId }: { companyId: string }) {
  const canEdit = useCanEdit();
  const list = useApi<WatchList>("/watchlists");
  const watched = list.data?.items.find((w) => w.companyId === companyId);
  const start = useChange(() =>
    call<Watch>("/watchlists", {
      method: "POST",
      json: { companyId, cadence: "DAILY", timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC" },
    }),
  );
  if (!list.data) return null;
  if (watched?.active) return <Link to="/watching">This company is watched</Link>;
  if (!canEdit) return null;
  return (
    <>
      <button type="button" disabled={start.isPending} onClick={() => start.mutate()}>
        Watch this company
      </button>
      {start.isError && <Problem error={start.error} />}
    </>
  );
}
