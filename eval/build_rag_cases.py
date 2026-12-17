"""Build eval/rag_cases.jsonl: questions for the Guidance agent, each labelled with the guidance page and
section that answers it, plus questions the guidance does not cover.

Run:  python -m eval.build_rag_cases

Questions are phrased as an agent would ask them. Section names are the heading text in the page
(without the #). A page's opening text, before its first ## heading, is labelled with the page title.
expected_chunk_ids (day 3) are worked out from the chunks: every chunk of the expected page whose
section path or heading lines include the expected section. Where the expected section is a whole
page's introduction, CHUNK_OVERRIDES names the chunk that holds the answer. Edit this file, not the
.jsonl.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.models import RAG_CASES_PATH, RagCase  # noqa: E402

CASES: list[RagCase] = []


def q(question: str, *where: tuple[str, str]) -> None:
    """where: (page file, section heading) pairs; none means the guidance does not cover it."""
    CASES.append(RagCase(id=f"rag-{len(CASES) + 1:03d}", question=question,
                         expected_pages=[p for p, _ in where], expected_sections=[s for _, s in where],
                         covered=bool(where)))


WHAT = "uc-what-youll-get.md"
WAGES = "uc-how-your-wages-affect-your-payments.md"
EARN = "earnings.md"
GUIDE = "health-conditions-guide.md"
HEALTH = "health-what-you-could-get.md"
HOUSING = "housing-costs.md"
LANDLORD = "rented-housing-landlords.md"
CHANGES = "uc-changes-of-circumstances.md"
PAID = "uc-how-youre-paid.md"

# ---- uc-what-youll-get.md
q("What is the monthly standard allowance for a single claimant aged 25 or over?", (WHAT, "Standard allowance"))
q("How much is added to Universal Credit each month for each child?", (WHAT, "If you have children"))
q("What are the higher and lower monthly LCWRA amounts?", (WHAT, "If you have a disability or health condition"))
q("For what reasons can money be taken off a Universal Credit payment, for example repaying an advance?",
  (WHAT, "Money taken off your payment"))

# ---- uc-how-your-wages-affect-your-payments.md
q("By how much does Universal Credit go down for every £1 a claimant earns?",
  (WAGES, "Universal Credit: How your wages affect your payments"))
q("What is the work allowance if the claimant gets help with housing costs, and what is it without?",
  (WAGES, "Working out your work allowance"))
q("If Universal Credit stopped because wages went up, does it restart automatically when wages fall?",
  (WAGES, "If your Universal Credit payment stops because your wages increased"))

# ---- earnings.md
q("Who can earn a work allowance before their Universal Credit is reduced?",
  (EARN, "If you’re responsible for a child or have a health condition"))
q("Is statutory sick pay counted as earnings for Universal Credit?", (EARN, "Statutory payments are treated as earnings"))
q("What happens to Universal Credit if a claimant's monthly payday moves to avoid a weekend?",
  (EARN, "If you’re paid monthly and your payday changes"))

# ---- health-conditions-guide.md
q("For how many days can a claimant self-certify before they need a fit note?", (GUIDE, "3. Medical evidence such as fit notes"))
q("When might a claimant need a Work Capability Assessment, and what form do they fill in first?",
  (GUIDE, "5. Work Capability Assessment"))
q("Does a claimant who has been found to have LCWRA still need to send fit notes?", (GUIDE, "7. After the WCA"))
q("How long after starting is the LCWRA extra money usually added to the payment?",
  (GUIDE, "8.4 LCWRA: when you’ll get extra money"))
q("How long can a temporary period of sickness last, and when is medical evidence needed?",
  (GUIDE, "11. Temporary period of sickness"))
q("What changes to their health must a claimant report?", (GUIDE, "12. Change of circumstances"))

# ---- health-what-you-could-get.md
q("What changed about the LCWRA amount from 6 April 2026?", (HEALTH, "What changed from 6 April 2026"))
q("Does someone who declared their health condition before 6 April 2026 get the higher LCWRA amount?",
  (HEALTH, "When you will get the higher LCWRA amount"))
q("When will a claimant get the lower LCWRA amount?", (HEALTH, "When you will get the lower LCWRA amount"))
q("If both members of a couple have LCWRA, do they get two LCWRA amounts?",
  (HEALTH, "If you’re part of a couple"), (WHAT, "If you have a disability or health condition"),
  (GUIDE, "8.2 Limited capability for work and work-related activity (LCWRA)"))
q("How is it decided whether a condition is severe and lifelong?",
  (HEALTH, "How we assess severe and lifelong conditions and disabilities"))

# ---- housing-costs.md
q("Which housing costs can the housing amount in Universal Credit help pay for?", (HOUSING, "What you can get"))
q("If a claimant moves home, which housing costs is the housing amount based on?", (HOUSING, "If you change your address"))
q("How much housing support can a single person under 35 who lives alone usually get?",
  (HOUSING, "If you’re under 35 and live alone"))
q("What can a claimant do if they are behind on their rent?", (HOUSING, "If you’re behind on your rent"))

# ---- rented-housing-landlords.md
q("What evidence of their rent does a private tenant need to provide?", (LANDLORD, "Tenancy and rent evidence"))
q("How is a monthly rent worked out if the rent is paid weekly?",
  (LANDLORD, "Calculating monthly rent if rent is paid weekly"))
q("How should a social housing tenant tell Universal Credit about their annual rent increase?",
  (LANDLORD, "Annual rent changes"))

# ---- uc-changes-of-circumstances.md
q("Which changes must a claimant report, for example their rent going up or down?",
  (CHANGES, "Universal Credit: Report a change of circumstances"))
q("What happens if a claimant has been paid too much Universal Credit?", (CHANGES, "If you’ve been paid too much"))

# ---- uc-how-youre-paid.md
q("How long does the first Universal Credit payment usually take?", (PAID, "Your first payment"))
q("What happens if a claimant's payment date falls on a weekend?", (PAID, "Payment dates"))
q("Can a claimant ask for the rent part of their payment to go straight to their landlord?",
  (PAID, "Ask to change how you’re paid"), (HOUSING, "If you’re behind on your rent"))

# ---- not covered by the guidance: the agent must say "not covered"
q("How much Pension Credit can a claimant get?")
q("How much Child Benefit is paid for a second child?")
q("What is the full rate of the new State Pension?")
q("Who is eligible for the Winter Fuel Payment?")
q("How does a claimant apply for a Blue Badge for parking?")


# Questions answered by one part of a long introduction: the chunk checked by hand.
CHUNK_OVERRIDES = {
    "rag-005": ["uc-how-your-wages-affect-your-payments#1"],   # "goes down by 55p"
    "rag-029": ["uc-changes-of-circumstances#1"],              # "your rent going up or down"
}


def with_chunk_ids(cases: list[RagCase]) -> list[RagCase]:
    from rag.chunking import chunk_dir

    chunks = chunk_dir(Path(__file__).resolve().parent.parent / "data" / "guidance")
    norm = lambda s: s.replace("\xa0", " ")  # noqa: E731
    out = []
    for c in cases:
        ids: list[str] = []
        for page, section in zip(c.expected_pages, c.expected_sections):
            doc = page.removesuffix(".md")
            ids += [ch.id for ch in chunks if ch.doc == doc and
                    (section in ch.section or norm(section) in map(norm, ch.text.split("\n")))]
        out.append(c.model_copy(update={"expected_chunk_ids": CHUNK_OVERRIDES.get(c.id, list(dict.fromkeys(ids)))}))
    return out


def write(path: Path = RAG_CASES_PATH) -> Path:
    path.write_text("".join(c.model_dump_json() + "\n" for c in with_chunk_ids(CASES)))
    return path


if __name__ == "__main__":
    out = write()
    covered = sum(c.covered for c in CASES)
    print(f"Wrote {len(CASES)} questions to {out}: {covered} covered, {len(CASES) - covered} not covered")
