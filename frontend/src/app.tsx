import { QueryClient } from "@tanstack/react-query";
import { Component, type ReactNode, useSyncExternalStore } from "react";
import { BrowserRouter, Link, Route, Routes } from "react-router";

import { ApiError, session } from "./api/client";
import { Shell } from "./components/shell";
import { Page, Problem } from "./components/ui";
import { CampaignDetail, CampaignNew, Campaigns } from "./pages/campaigns";
import { ComparisonScreen } from "./pages/comparison";
import { Conversations, Meetings } from "./pages/conversations";
import { Documents, DocumentScreen } from "./pages/documents";
import { Find, FindResult } from "./pages/find";
import { CompanyDetail, Leads, Opportunities } from "./pages/leads";
import { Notices } from "./pages/notices";
import { OpportunityScreen } from "./pages/opportunity";
import { Drafts, DraftScreen } from "./pages/outreach";
import { Overview } from "./pages/overview";
import { ProfileNew, Profiles } from "./pages/profiles";
import { RunDetail } from "./pages/run";
import { SignIn } from "./pages/sign-in";
import { AgentList, SettingsScreen } from "./pages/system";
import { Watching } from "./pages/watching";

export const newQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 5_000,
        // A refusal stays a refusal. Only a lost connection or a server fault is worth another try.
        retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
      },
    },
  });

class Boundary extends Component<{ children: ReactNode }, { error: unknown }> {
  override state = { error: null };
  static getDerivedStateFromError = (error: unknown) => ({ error });
  override render() {
    if (this.state.error === null) return this.props.children;
    return (
      <main className="sign-in">
        <Problem error={this.state.error} retry={() => window.location.reload()} />
      </main>
    );
  }
}

export function App() {
  const token = useSyncExternalStore(session.subscribe, session.token);
  return (
    <Boundary>
      <BrowserRouter>
        {token ? (
          <Routes>
            <Route element={<Shell />}>
              <Route index element={<Overview />} />
              <Route path="find" element={<Find />} />
              <Route path="find/:id" element={<FindResult />} />
              <Route path="conversations" element={<Conversations />} />
              <Route path="meetings" element={<Meetings />} />
              <Route path="campaigns" element={<Campaigns />} />
              <Route path="campaigns/new" element={<CampaignNew />} />
              <Route path="campaigns/:id" element={<CampaignDetail />} />
              <Route path="executions/:id" element={<RunDetail />} />
              <Route path="comparisons/:id" element={<ComparisonScreen />} />
              <Route path="leads" element={<Leads />} />
              <Route path="companies/:id" element={<CompanyDetail />} />
              <Route path="opportunities" element={<Opportunities />} />
              <Route path="opportunities/:id" element={<OpportunityScreen />} />
              <Route path="notices" element={<Notices />} />
              <Route path="watching" element={<Watching />} />
              <Route path="drafts" element={<Drafts />} />
              <Route path="drafts/:id" element={<DraftScreen />} />
              <Route path="knowledge" element={<Documents />} />
              <Route path="knowledge/:id" element={<DocumentScreen />} />
              <Route path="profiles" element={<Profiles />} />
              <Route path="profiles/new" element={<ProfileNew />} />
              <Route path="agents" element={<AgentList />} />
              <Route path="settings" element={<SettingsScreen />} />
              <Route path="*" element={<Missing />} />
            </Route>
          </Routes>
        ) : (
          <SignIn />
        )}
      </BrowserRouter>
    </Boundary>
  );
}

const Missing = () => (
  <Page title="Page not found">
    <p>
      This address does not exist. <Link to="/">Go to the overview</Link>
    </p>
  </Page>
);
