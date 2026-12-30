"""What each agent does, in the words of the screens. The agents never see this text."""

from dataclasses import dataclass
from typing import Literal

Part = Literal["FIND", "REACH", "WIN", "SETUP"]


@dataclass(frozen=True)
class About:
    part: Part
    does: str
    when: str


ABOUT = {
    "AG-001": About(
        "FIND",
        "Plans the run: which steps are needed, in which order, and when to stop.",
        "At the start of every campaign run",
    ),
    "AG-002": About(
        "SETUP",
        "Reads your approved services, and drafts a service list from documents you upload.",
        "At the start of every run, and when you ask on a document",
    ),
    "AG-003": About(
        "SETUP",
        "Drafts a customer profile: industries, places, size and what to leave out. A person approves it.",
        "When you ask on the customer profile page",
    ),
    "AG-004": About(
        "FIND",
        "Finds companies that fit the approved profile and makes sure each one is a real, separate company.",
        "In every campaign run, unless you picked the companies from a search",
    ),
    "AG-005": About(
        "FIND",
        "Reads public pages about one company and writes down what it does, each fact with its source.",
        "For every company in a run",
    ),
    "AG-006": About(
        "FIND",
        "Looks for dated events that can create a need: hiring, expansion, funding, tenders, a move to new technology.",
        "For every company in a run",
    ),
    "AG-007": About(
        "REACH",
        "Names the job role that fits the problem. It never guesses an e-mail address or a phone number.",
        "In a run where contact roles are switched on",
    ),
    "AG-008": About(
        "FIND",
        "Matches a checked event to one of your approved services, and says so when none fits.",
        "For every company with a checked event",
    ),
    "AG-009": About(
        "FIND",
        "Judges six factors from the evidence. The program works out the score, not the model.",
        "For every matched opportunity",
    ),
    "AG-010": About(
        "REACH",
        "Finds publicly known vendors and competing products at the company.",
        "In a run where vendors are switched on",
    ),
    "AG-011": About(
        "FIND",
        "Checks every claim against its saved source and marks what is wrong, old or not supported.",
        "For every company in a run, before anything is scored",
    ),
    "AG-012": About(
        "REACH",
        "Drafts a first message, a follow-up or a meeting request from checked facts. It never sends anything.",
        "When you ask on an opportunity",
    ),
    "AG-013": About(
        "REACH",
        "Looks again at the companies you watch and reports only what is new.",
        "Every day or every week, for each watched company",
    ),
    "AG-014": About(
        "WIN",
        "Reads your team's feedback and suggests better settings. It changes nothing by itself.",
        "When you ask on a campaign",
    ),
    "AG-015": About(
        "REACH",
        "Reads a draft against the rules on contact, consent and personal data, and gives advice.",
        "When you ask on a draft",
    ),
}


@dataclass(frozen=True)
class Helper:
    name: str
    title: str
    does: str


# BMAD Method's own agents (v7.3.0). They work in Claude Code on this program and never run inside it.
BUILDERS = (
    Helper("Mary", "Business Analyst", "Checks whether and why something is worth building, with market research."),
    Helper("John", "Product Manager", "Turns the idea into requirements and keeps them true as the product changes."),
    Helper("Sofia", "Product Owner", "Splits the work into epics and stories, and decides what counts as done."),
    Helper("Sally", "UX Designer", "Designs how people use the product, with sketches and prototypes."),
    Helper("Winston", "System Architect", "Makes the technical decisions and names what each option costs."),
    Helper("Amelia", "Developer", "Builds, tests, repairs and reviews the code, story by story."),
)
