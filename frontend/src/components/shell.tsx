import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";

import { session } from "../api/client";
import { useApi, useMe } from "../api/hooks";
import type { Unread } from "../api/types";
import { words } from "../labels";
import { Problem } from "./ui";

const GROUPS: [string, [string, string][]][] = [
  [
    "1 Find",
    [
      ["/find", "Search the internet"],
      ["/campaigns", "Campaigns"],
      ["/leads", "Leads"],
      ["/watching", "Watched companies"],
    ],
  ],
  [
    "2 Reach",
    [
      ["/opportunities", "Opportunities"],
      ["/drafts", "Drafts to approve"],
      ["/conversations", "Conversations"],
    ],
  ],
  ["3 Win", [["/meetings", "Meetings"]]],
  [
    "Set up",
    [
      ["/knowledge", "Documents"],
      ["/profiles", "Customers and services"],
      ["/agents", "Agents"],
    ],
  ],
];

export function Shell() {
  const me = useMe();
  const unread = useApi<Unread>("/notifications/unread", { refetchInterval: 30_000 }).data?.unread ?? 0;
  const client = useQueryClient();
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const main = useRef<HTMLElement>(null);
  const first = useRef(true);
  useEffect(() => {
    // A new screen starts at its top, and a screen reader starts there too.
    if (first.current) first.current = false;
    else main.current?.focus();
    window.scrollTo(0, 0);
  }, [pathname]);
  const link = (to: string, name: string) => (
    <li key={to}>
      <NavLink to={to} end={to === "/"} onClick={() => setOpen(false)}>
        {name}
      </NavLink>
    </li>
  );
  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="side">
        <NavLink to="/" className="brand" onClick={() => setOpen(false)}>
          <img src="/icon.svg" alt="" width="28" height="28" /> OnduAI
        </NavLink>
        <button type="button" className="menu" aria-expanded={open} aria-controls="nav" onClick={() => setOpen(!open)}>
          Menu{unread > 0 && ` (${unread} new)`}
        </button>
        <nav id="nav" aria-label="Main" className={open ? "open" : ""}>
          <div>
            <ul>
              {link("/", "Overview")}
              {link("/notices", unread > 0 ? `Notices (${unread} new)` : "Notices")}
            </ul>
            {GROUPS.map(([title, links], i) => (
              <div key={title} className="group">
                <h2 id={`nav-${i}`}>{title}</h2>
                <ul aria-labelledby={`nav-${i}`}>
                  {links.map(([to, name]) => link(to, name))}
                  {title === "Set up" && me.data?.role === "ADMIN" && link("/settings", "Settings")}
                </ul>
              </div>
            ))}
          </div>
          {me.data && (
            <div className="who">
              <span>
                {me.data.displayName}
                <br />
                Role: {words(me.data.role)}
              </span>
              <button
                type="button"
                onClick={() => {
                  session.set(null);
                  client.clear();
                }}
              >
                Sign out
              </button>
            </div>
          )}
        </nav>
      </header>
      <div className="work">
        {me.data?.mode === "FIXTURE" && (
          <aside className="banner" aria-label="About the data">
            <strong>Sample data.</strong> Every company, event and service here is made up.
            {!me.data.model.sample && ` The agents run on ${me.data.model.modelId}.`}
          </aside>
        )}
        {me.data?.mode === "LIVE" && (
          <aside className="banner" aria-label="About the data">
            <strong>Live data.</strong> Companies come from the internet. Each search and check costs money.
          </aside>
        )}
        <main id="main" ref={main} tabIndex={-1}>
          {me.isError ? (
            <Problem error={me.error} retry={() => void me.refetch()} />
          ) : (

            <Outlet />

          )}
        </main>
      </div>
    </div>
  );
}
