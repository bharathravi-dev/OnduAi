/** Words for the codes the API uses. An unknown code is shown as plain words rather than hidden. */

export type Tone = "good" | "warn" | "bad" | "busy" | "plain";

const STATUS: Record<string, [string, Tone]> = {
  HOT: ["Hot", "good"],
  WARM: ["Warm", "good"],
  COLD: ["Cold", "plain"],
  NOT_QUALIFIED: ["Not qualified", "plain"],
  NEEDS_RESEARCH: ["Needs research", "warn"],
  QUALIFIED: ["Qualified", "good"],
  DISQUALIFIED: ["Not suitable", "plain"],
  NEW: ["New", "plain"],
  REVIEWED: ["Reviewed", "good"],
  WATCHING: ["Watching", "plain"],
  ARCHIVED: ["Archived", "plain"],
  VERIFIED: ["Verified", "good"],
  PARTIALLY_VERIFIED: ["Partly verified", "warn"],
  UNVERIFIED: ["Unverified", "warn"],
  CONTRADICTED: ["Contradicted", "bad"],
  STALE: ["Out of date", "warn"],
  RETRYING: ["Trying again", "busy"],
  REMOVED: ["Removed", "plain"],
  QUEUED: ["Waiting", "busy"],
  PENDING: ["Waiting", "busy"],
  RUNNING: ["Running", "busy"],
  COMPLETED: ["Done", "good"],
  PARTIAL: ["Partly done", "warn"],
  FAILED: ["Failed", "bad"],
  BLOCKED: ["Blocked", "bad"],
  CANCELLED: ["Cancelled", "plain"],
  DRAFT: ["Draft", "warn"],
  PENDING_APPROVAL: ["Waiting for approval", "busy"],
  REJECTED: ["Rejected", "bad"],
  EXPIRED: ["Replaced", "plain"],
  ACTIVE: ["Active", "good"],
  APPROVED: ["Approved", "good"],
  SUPERSEDED: ["Replaced", "plain"],
  REVOKED: ["Withdrawn", "plain"],
  INDEXED: ["Searchable", "good"],
  CONTACTED: ["Message sent", "plain"],
  IN_CONVERSATION: ["In conversation", "good"],
  MEETING_BOOKED: ["Meeting booked", "good"],
  MEETING_HELD: ["Meeting held", "good"],
  WON: ["Won", "good"],
  LOST: ["Lost", "plain"],
  FACT: ["Fact", "plain"],
  HYPOTHESIS: ["Hypothesis", "warn"],
  ON: ["On", "good"],
  OFF: ["Off", "plain"],
  CHANGED: ["Off: files changed", "warn"],
  BROKEN: ["Cannot be used", "bad"],
  SERVER_ON: ["In use", "good"],
  SERVER_OFF: ["Not in use", "plain"],
};

const WORDS: Record<string, string> = {
  SERVICE_MATCH: "Service match",
  SIGNAL_STRENGTH: "Strength of the event",
  ICP_MATCH: "Fit with the customer profile",
  URGENCY: "Urgency",
  CONTACT_ACCESS: "Contact access",
  EVIDENCE_QUALITY: "Quality of the evidence",
  PUBLIC_RISK: "Public risk",
  PROCUREMENT: "Tender",
  NATIVE: "Without BMAD",
  BMAD: "With BMAD",
  AGENT_PACK: "Agents",
  TOOL: "Data source",
  MODEL: "Model",
  EMBEDDING: "Document search",
  "AG-001": "Plan the run",
  "AG-002": "Read our services",
  "AG-003": "Draft a customer profile",
  "AG-004": "Find companies",
  "AG-005": "Research",
  "AG-006": "Find events",
  "AG-007": "Find contact roles",
  "AG-008": "Match a service",
  "AG-009": "Score",
  "AG-010": "Find vendors",
  "AG-011": "Check facts",
  "AG-012": "Draft a message",
  "AG-013": "Watch a company",
  "AG-014": "Learn from feedback",
  "AG-015": "Advise on the rules",
  EMAIL_DRAFT: "E-mail",
  PROFESSIONAL_MESSAGE_DRAFT: "Message on a professional network",
  FIRST_MESSAGE: "First message",
  FOLLOW_UP: "Follow-up",
  MEETING_REQUEST: "Meeting request",
  FIND: "Searching the internet",
  DRAFT_SERVICES: "Drafting our services",
  DRAFT_PROFILE: "Drafting a customer profile",
  DRAFT_OUTREACH: "Drafting a message",
  WATCH: "Checking a watched company",
  LEARN: "Looking at the feedback",
  REVIEW_DRAFT: "Advice on a draft",
  RESCORE: "Scoring again",
  DOCUMENTED: "Named in a public source",
  POTENTIAL: "Possible",
};

export const words = (code: string) =>
  WORDS[code] ?? STATUS[code]?.[0] ?? code.charAt(0) + code.slice(1).toLowerCase().replaceAll("_", " ");
export const tone = (code: string): Tone => STATUS[code]?.[1] ?? "plain";

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const moment = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const clock = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const meeting = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
export const asMeeting = (value: string) => meeting.format(new Date(value));
export const asDay = (value: string | null | undefined) => (value ? day.format(new Date(value)) : "No date");
export const asMoment = (value: string) => moment.format(new Date(value));
export const asClock = (value: string) => clock.format(new Date(value));
export const asNumber = (value: number) => value.toLocaleString("en-GB");
export const asMoney = (value: number) => `$${value.toFixed(2)}`;

export function duration(from: string | null, to: string | null): string {
  if (!from) return "Not started";
  const seconds = Math.max(0, Math.round(((to ? Date.parse(to) : Date.now()) - Date.parse(from)) / 1000));
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

export const FINISHED = new Set(["COMPLETED", "PARTIAL", "FAILED", "CANCELLED"]);
export const isAhead = (value: string) => Date.parse(value) > Date.now();
