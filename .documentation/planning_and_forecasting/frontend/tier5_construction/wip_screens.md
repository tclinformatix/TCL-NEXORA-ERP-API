# Tier 5 — Work In Progress (WIP) (Construction & WIP ▸ WIP)

Backend: `../../wip/README.md` and `../../construction/README.md §1, §9`. Slug `wip`. Base path
`/api/project-management/wip/...`. **Posts GL** (relief, POC) via PostingEngine; **signatory-gated**
(WIPReliefDocument).

WIP is the project-cost subledger sitting between cost (material issues + subcontractor RA bills) and
the P&L. Cost is **capitalised** into WIP, **relieved** to COGS (explicitly or via POC revenue
recognition), and the **WIP report** proves over/under-billing reconciles to the GL. The financial
capstone of the module. Lives under **Construction & WIP ▸ WIP** + the Workspace Construction tab.

---

## Screen A — WIP Balances & Ledger

**Purpose & impact.** Shows accumulated project cost in WIP (capitalised − relieved) and the entry-by-
entry ledger. Answers "how much cost is tied up in this project as an asset?"

**Data.** `/wip/balances/` (per project/contract: `capitalized_base, relieved_base, balance`) ·
`/wip/ledger/` (entries: source material_issue / subcontract_ra / relief, amount, date, reference).

**Layout.** A balance card (capitalised, relieved, current balance) + a ledger `SmartTableSection`
(date, source, reference `EntityLink`, debit/credit, running balance). A small WIP-balance trend chart.

**User walkthrough.** PM opens WIP → balance BD 1.1M (500k material + 600k RA). The ledger lists each
material issue and RA bill; clicking a row peeks the source document.

**Insights & links.** Each ledger entry → its source (material issue / RA bill `EntityLink`); balance
feeds the WIP report.

---

## Screen B — WIP Relief Documents

**Purpose & impact.** Explicitly relieve cost from WIP to COGS (`Dr COGS / Cr WIP`) — for periods or
events outside automatic POC. Signatory-gated, balance-guarded, reversible by mirror entry.

**Data.** `/wip/relief-documents/`: create (→signatory, model `WIPReliefDocument`) · reverse. Posts
`Dr COGS / Cr WIP`; guarded so you can't relieve more than the balance.

**Layout.** Relief list → create form (amount, period, reason) + **`GLPreviewPanel`** (Dr COGS / Cr
WIP) + `SignatoryTimeline`. Reverse posts a mirror entry.

**User walkthrough.** At month-end, the cost controller relieves 1.1M of incurred cost to COGS →
GL preview → Submit → approved → WIP balance drops; COGS rises.

**Insights & links.** Relief → its journal entry (`EntityLink`); reduces WIP balance; feeds the WIP
report's costs-to-date.

---

## Screen C — POC Revenue Recognition

**Purpose & impact.** Percentage-of-completion revenue recognition (IFRS 15): books the *difference*
between earned (% × contract value) and billed as an **unbilled receivable** or **deferred revenue**,
and auto-relieves the period cost to COGS. Makes revenue-in-GL equal the recognised figure.

**Data.** `/wip/revenue-recognition/`: create (`post-run`). Method ∈ percent_complete (cost-to-cost) /
units_complete (measured) / manual. Posts: relief (`Dr COGS / Cr WIP`) + the earned−billed difference
(`Dr Unbilled / Cr Revenue` when earned > billed, or `Dr Revenue / Cr Deferred` when billed > earned).

**Layout.** A run builder: pick method + as_of → computed % complete, earned, billed, difference →
**`GLPreviewPanel`** (both legs) → Run. History of runs with their GL.

**User walkthrough.** Month-end: cost incurred 1.1M, revised estimated cost 9M → % complete 12.2%;
earned = 12.2% × 10.5M = 1.281M; billed = 1.0M → underbilled 281k. The run relieves cost to COGS and
books `Dr Unbilled 281k / Cr Revenue 281k`.

**Insights & links.** Run → its journal entries; uses the Budget `RollingForecast` EAC for % complete
(`EntityLink`); the unbilled/deferred balance is exactly the WIP report's over/under-billing.

---

## Screen D — WIP Report (over/under-billing reconciliation)

**Purpose & impact.** The capstone report: contract value, estimated cost (original + revised), %
complete, costs to date, committed costs, billed/received, earned revenue, and **over/under-billing**
that reconciles to the GL. The single view that proves the project's financial position is sound.

**Data.** `GET /wip/wip-report?contract=<id>` (or `project_code=<code>`). Returns every field below +
a `gl_reconciliation` block tying over/under-billing to the POC GL.

**Layout.** A structured report (read-only) with a `gl_reconciliation` callout, plus an export (reuse
the reporting export). Fields:
| Field | Source |
|---|---|
| Total contract value | Contract (incl. VOs) |
| Original / Revised estimated cost | RollingForecast `bac_base` / `eac_base` (WIP method) |
| % complete | cost-to-cost or measured |
| Total costs to date | WIP capitalised |
| Committed costs | open POs + awarded subcontract packages |
| Amount billed to date | Σ certified IPC revenue |
| Revenue received to date | Σ posted client receipts |
| Earned revenue | % × contract value |
| **Over/under-billed** | earned − billed (ties to POC unbilled/deferred GL) |

**Layout note.** Render the over/under-billing with a clear green (underbilled = asset) / red
(overbilled = liability) emphasis and show the `gl_reconciliation` match (✓ reconciled).

**User walkthrough.** PM opens the WIP report for Riverside → contract 10.5M, revised cost 9M, 12.2%
complete, costs 1.1M, billed 1.0M, earned 1.281M → **+281k underbilled ✓ reconciled to GL**. Exports
it for the monthly review.

**Insights & links.** Every figure deep-links to its source (contract, WIP ledger, IPCs, POC run);
the reconciliation block is the proof the WIP report ties to the P&L and balance sheet — the financial
full circle.

---

## Components reused
`GLPreviewPanel` (relief + POC), the reporting export, `EntityLink`, chart.js (WIP-balance trend).
No new charts. See `00 §7`.
