# Project Algroww — Research Lifecycle Architecture

> **Document ID:** `docs/08_RESEARCH_LIFECYCLE_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (Research Engine & lifecycle orchestration)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02`–`07`
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Research Engine, research lifecycle state machine, validation orchestration (walk-forward / out-of-sample), multiple-testing accounting, promotion gates, decay detection & demotion

This document specifies the **research lifecycle layer** — the Research Engine that drives an idea from hypothesis to production and back into knowledge. It answers one question: **how does Algroww orchestrate the scientific method over trading strategies so that only genuinely-validated ideas reach capital, and every step is honest, gated, and reversible?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, and no algorithms (including no specific statistical formulae) — those belong to the implementation phase that descends from this document. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why This Layer Exists

Docs 02–06 define the pipeline that *executes* a research run; doc 07 defines how runs and hypotheses are *recorded*. But nothing yet defines the *workflow* that decides **which runs to perform, in what order, with what statistical discipline, and when an idea has earned the right to trade real capital.** That workflow is the Research Engine, and it is what makes Algroww a disciplined scientific instrument rather than a fast way to overfit.

The constitution frames every strategy as a **scientific hypothesis** and insists the platform "refuse to let the researcher fool themselves." The failure modes it names — overfitting, multiple-testing inflation, data snooping, hindsight rationalization, premature capital deployment — are all failures of *process*, not of any single backtest. The Research Engine is where that process is encoded and enforced, so that the honest path is the *default* path and the dishonest shortcuts are structurally difficult.

Its core job: orchestrate hypotheses through a **gated lifecycle** where each transition requires meeting explicit, recorded criteria, and where the most dangerous transitions — those that commit capital — are the most heavily gated and always human-approved.

---

## 2. Position in the Architecture

The Research Engine sits in the **Research & Knowledge ring** (doc 01). It *orchestrates* the subsystems below it and *records into* the layer beside it; it implements none of their logic.

```
                 ┌───────────────────────────────────────────────┐
                 │  RESEARCH ENGINE (orchestrator)                │
                 │   • lifecycle state machine                    │
                 │   • validation orchestration (walk-forward)    │
                 │   • multiple-testing accounting                │
                 │   • promotion gates (human-approved)           │
                 │   • decay detection & demotion                 │
                 └───┬───────────────────────┬───────────────┬────┘
        composes runs│              registers │ reads/writes  │ consults
                     ▼                        ▼               ▼
        Backtesting Engine (03)     Experiment Manager (07)   Risk Engine (05)
        Live Runtime (01)           (hypotheses, ledger,      (promotion risk
        (drives the pipeline)        knowledge base)           checks, gates)
                     │                                         │
                     └──────── the core pipeline (04/05/06) ───┘
                              (Feature→Strategy→Portfolio→Risk→Execution)
```

Key relationships, consistent with the blueprint:

- **It orchestrates; it never reimplements.** The Research Engine decides *which* backtests/validations to run and *what they mean*, but the Backtesting Engine (doc 03) and Live Runtime (doc 01) actually run the pipeline, and the Feature/Strategy/Portfolio/Risk core (docs 04/05) does the computation. The Research Engine never contains strategy, portfolio, or risk logic.
- **It composes runs into experimental designs.** Doc 03 §9 deliberately gave the engine only the *single-run primitive* and reserved *experimental design across runs* for the Research Engine. This document is that reservation redeemed: walk-forward windowing, out-of-sample splits, and multiple-testing accounting live here.
- **It is bound to the knowledge layer.** Every hypothesis it advances is registered in doc 07's Hypothesis Registry; every run it triggers is recorded in the ledger; its lifecycle-status decisions are written back to the knowledge base. The Research Engine owns the *lifecycle status*; the Experiment Manager owns *storage of it*.
- **It consults, never bypasses, the Risk Engine.** Promotion gates that commit capital consult the independent Risk Engine (doc 05); the Research Engine can *refuse* to promote but can never *relax* risk.

---

## 3. Subsystem Boundaries Within This Layer

| Component | Responsibility (owns) | Must never |
|---|---|---|
| **Research Engine** | Orchestrate the lifecycle: schedule validation runs, apply multiple-testing accounting, enforce promotion gates, detect decay, drive demotion. | Reimplement pipeline logic; compute features/signals/risk; place orders; relax risk; auto-approve capital transitions. |
| **Lifecycle State Machine (contract)** | Define the states a hypothesis/strategy moves through and the legal, gated transitions between them. | Permit a transition without its criteria met; allow skipping capital gates. |
| **Validation Orchestration (contract)** | Define how single runs compose into walk-forward / out-of-sample designs. | Leak train data into test; report in-sample results as out-of-sample. |
| **Multiple-Testing Accounting (contract)** | Track how many hypotheses/variants were tried and adjust the bar for significance accordingly. | Ignore the search history; let best-of-N be reported as expected performance. |
| **Promotion Gate (contract)** | Define the explicit, recorded criteria (including human approval for capital) for each transition. | Auto-advance a capital-affecting transition; be bypassed. |

The **Research Engine orchestrates; the pipeline executes; the Experiment Manager records; the Risk Engine gates capital risk.** These separations are the defining structural facts of this layer.

---

## 4. The Research Lifecycle State Machine

### 4.1 The lifecycle
The Research Engine drives each hypothesis through the scientific lifecycle the constitution defines. The canonical states and transitions:

```
   IDEA
    │  register as a falsifiable hypothesis (doc 07 §6)  ← required first step
    ▼
   HYPOTHESIS
    │  express features + strategy (doc 04)
    ▼
   FEATURE ENGINEERING
    │  historical validation (Backtesting Engine, doc 03) — deterministic, lookahead-free
    ▼
   HISTORICAL VALIDATION ──(fails criteria)──▶ INVALIDATED (recorded, retained)
    │  walk-forward / out-of-sample (orchestrated here) + multiple-testing accounting
    ▼
   WALK-FORWARD VALIDATION ──(fails)──▶ INVALIDATED
    │  promotion gate #1 (criteria + human review)
    ▼
   PAPER TRADING ──(fails live-vs-expected)──▶ back to research / INVALIDATED
    │  promotion gate #2 (criteria + Risk consult + HUMAN approval)
    ▼
   SMALL CAPITAL ──(fails)──▶ demote
    │  promotion gate #3 (criteria + Risk consult + HUMAN approval)
    ▼
   PRODUCTION
    │  continuous monitoring (doc 01) — live-vs-expected surveillance
    ▼
   CONTINUOUS MONITORING ──(decay detected)──▶ DEMOTION / RETIREMENT
    │
    ▼
   KNOWLEDGE BASE (every state transition deposits durable, queryable knowledge — doc 07)
```

### 4.2 Why the lifecycle exists (the reasoning, not just the diagram)
Each stage is a progressively more expensive, more real test, and the ordering ensures **cheap tests reject bad ideas before expensive ones are spent on them**:

- **Historical validation** is the cheapest filter — a deterministic backtest. Most ideas die here, cheaply.
- **Walk-forward / out-of-sample** is the honesty filter — it asks "does this survive on data it never saw?", defeating overfitting to a single sample.
- **Paper trading** is the reality filter — it runs the *real* execution path (doc 06) against live data with no capital at risk, catching implementation and live-data issues a backtest cannot.
- **Small capital** is the truth filter — real fills, real costs, real slippage, but bounded downside; it reveals what paper cannot (genuine market impact, real broker behavior).
- **Production** is full deployment, and **continuous monitoring** never stops, because an edge that was real can decay.

The progression is deliberately one of **increasing cost and realism gated by increasing evidence**. Skipping stages — the natural temptation of an excited researcher — is exactly what the state machine forbids.

### 4.3 Invariants
- **No stage is skipped.** A hypothesis cannot jump from historical validation to production; each transition is explicit and gated.
- **Every transition is recorded.** Advancement, rejection, and demotion are all written to the knowledge base (doc 07) with their criteria and evidence.
- **Transitions are reversible.** Demotion is a first-class transition; a decayed or misbehaving strategy moves back down the ladder. The lifecycle is not a one-way ratchet.
- **Registration precedes everything.** Per doc 07 §6.4, a hypothesis must be registered before it can be validated or advanced.

---

## 5. Validation Orchestration (Walk-Forward & Out-of-Sample)

The Research Engine composes the Backtesting Engine's deterministic single-run primitive (doc 03 §9) into honest experimental designs. This is where the platform's defense against overfitting is orchestrated.

### 5.1 Out-of-sample discipline
The engine never lets a strategy be judged on the data used to design or tune it. It orchestrates a strict separation between the data a strategy/model was fit on and the data it is evaluated on. Reported performance is always the *out-of-sample* performance; in-sample fit is diagnostic only and is never presented as the expected result.

### 5.2 Walk-forward
For strategies (and ML models, doc 04 §7.3) that require fitting, the engine orchestrates **walk-forward**: fit on a training window, evaluate on the subsequent unseen window, then roll forward, so the evaluation always mimics how the strategy would actually have been run through time. The engine owns the *windowing policy* (window sizes, roll cadence, purging/embargo between train and test to prevent leakage across the boundary); the Backtesting Engine supplies the honest per-window replay.

### 5.3 The train/test boundary is a leakage surface
Because doc 02 guarantees point-in-time data and doc 03 guarantees per-run lookahead-freedom, the remaining leakage risk lives at the *experimental-design* boundary — e.g., normalizing features using statistics computed over the whole sample, or letting a test window inform a training choice. The Research Engine is responsible for closing this surface: purging/embargoing around window boundaries and ensuring no test-window information flows into training. This is the leakage class that only an orchestration layer can prevent, which is precisely why doc 03 reserved it for here.

---

## 6. Multiple-Testing Accounting

This is one of the most important and most neglected honesty mechanisms in quantitative research, and the Research Engine owns it.

### 6.1 The problem
If you test 500 variants of an idea and report the best one, you will almost always find something that looks profitable purely by chance. Reporting that best-of-500 as if it were a single tested hypothesis is a lie — an inflated significance produced by the *search itself*. A solo researcher running many backtests is especially prone to this, often unknowingly.

### 6.2 The mechanism
Because every hypothesis and every run is registered (doc 07), the Research Engine has the one thing needed to defeat this: **a complete record of how much was tried.** It uses that record to adjust the bar a result must clear before it is considered validated — the more variants explored around a hypothesis family, the stronger a result must be to earn advancement. The specific statistical method (the *how*) is a build-phase choice; the *architectural requirement* is that the search history is tracked and that significance is judged relative to it, never in isolation.

### 6.3 Why it must live here
Multiple-testing accounting is impossible at the single-run level (a backtest doesn't know how many siblings it has) and meaningless at the storage level (the ledger records but doesn't judge). Only the orchestrator that *launched* the family of runs and *decides advancement* can account for the breadth of the search. This is why doc 03 explicitly assigned it to the Research Engine and Experiment Manager jointly: the Experiment Manager supplies the count and lineage; the Research Engine applies the adjusted bar.

---

## 7. Promotion Gates

A promotion gate is the checkpoint between two lifecycle stages. Gates are what make the lifecycle *disciplined* rather than aspirational.

### 7.1 What a gate is (contract)
A gate defines the **explicit, recorded criteria** a hypothesis must meet to advance from one stage to the next, and the *authority* required to approve the advance. Criteria are evaluated against the recorded evidence (out-of-sample performance, robustness, multiple-testing-adjusted significance, live-vs-expected agreement), and the decision — approve or refuse, with reasons — is written to the knowledge base.

### 7.2 Capital-affecting gates are human-approved
Consistent with the constitution's security philosophy and doc 06, the gates that commit real capital — **paper→small-capital and small-capital→production** — require **explicit human approval** and a **Risk Engine consult**. The Research Engine can *present* the evidence and *enforce* that criteria are met, but it may **never auto-approve a capital transition**, and AI assistants (doc 10) may never approve one at all. This is the hard line between automated research and autonomous trading that the constitution draws.

### 7.3 Gates consult Risk, never relax it
At each capital gate the independent Risk Engine (doc 05) is consulted to confirm the promoted strategy fits within risk policy at its intended capital. The Research Engine composes this into the gate but has no power to override a risk refusal — risk independence (doc 05 §5.2) is preserved through the promotion path exactly as it is through execution.

### 7.4 Why gates are recorded
A promotion decision is itself knowledge: *why* a strategy was advanced (or held back) is as valuable as the result that justified it. Recording gate decisions (with criteria and evidence) means the researcher can later ask "why did we deploy this?" and get an honest, auditable answer — and can learn from strategies that passed gates but later failed.

---

## 8. Decay Detection and Demotion

An edge that was genuinely real can stop working — regimes change, inefficiencies get arbitraged away, structure shifts. The lifecycle therefore does not end at production; **continuous monitoring is a permanent stage**, and demotion is a first-class, expected transition.

- **Monitoring feeds the engine.** Monitoring (doc 01) continuously compares live behavior against the strategy's validated expectations and surfaces divergence. The Research Engine consumes this to detect **decay** — a persistent, meaningful departure of live performance from what validation predicted.
- **Decay triggers demotion, not silence.** On detected decay, the Research Engine drives the strategy *down* the lifecycle — reducing capital, returning it to research, or retiring it — through the same gated, recorded, reversible machinery used for promotion. Severe cases coordinate with the Risk Engine's kill-switch (doc 05 §5.5).
- **Demotion is knowledge.** A decayed strategy and *why* it decayed become durable knowledge-base entries (doc 07), informing future hypotheses. A retirement is not a deletion.
- **The loop never closes prematurely.** Because monitoring is permanent, no strategy is ever "done" — it is only "currently validated," and it remains under surveillance for as long as it trades.

---

## 9. Data Flow: A Hypothesis Through the Engine

```
   Researcher / AI proposes idea
        │
        ▼
   Register hypothesis (doc 07 §6)  ── required
        │
        ▼
   Research Engine schedules HISTORICAL validation
        → Backtesting Engine runs (doc 03) → Run Record (doc 07)
        → Analytics computes metrics (doc 01)
        │  criteria met?
        ▼
   Research Engine schedules WALK-FORWARD / OOS  (owns windowing, purge/embargo)
        → multiple-testing accounting applied (search history from doc 07)
        │  adjusted bar cleared?
        ▼
   PROMOTION GATE #1 → PAPER (criteria + human review)
        → Live Runtime paper mode (doc 01/06), real execution path, no capital
        │  live-vs-expected agrees?
        ▼
   PROMOTION GATE #2 → SMALL CAPITAL (criteria + Risk consult + HUMAN approval)
        ▼
   PROMOTION GATE #3 → PRODUCTION (criteria + Risk consult + HUMAN approval)
        ▼
   CONTINUOUS MONITORING → (decay) → DEMOTION/RETIREMENT
        │
        ▼
   Every transition recorded in the Knowledge Base (doc 07)
```

Properties: registration precedes testing; cheap filters precede expensive ones; out-of-sample and multiple-testing honesty are applied before any capital gate; capital gates are human-approved and Risk-consulted; monitoring is permanent; every transition compounds into knowledge.

---

## 10. Error Handling

Consistent with the platform posture:

- **Fail loudly in research orchestration.** If a validation cannot be run honestly (e.g., insufficient out-of-sample data, a leakage-prone window configuration, a missing hypothesis registration), the Research Engine halts that advancement and surfaces the reason rather than producing a misleading "pass."
- **A failed criterion is a normal outcome, not an error.** Not meeting a gate's criteria is expected control flow — the hypothesis is recorded as invalidated/held, exactly like a risk rejection (doc 05) is normal control flow.
- **Capital gates fail closed.** On any uncertainty at a capital-affecting gate (ambiguous evidence, unavailable Risk consult, absent human approval), the gate does **not** advance. Fail-safe, per the constitution.
- **Decay uncertainty errs toward caution.** Ambiguous decay signals bias toward increased scrutiny/reduced capital rather than continued full deployment.
- **Everything is observable and recorded.** Orchestration decisions, gate outcomes, and demotions are logged (doc 01) and written to the knowledge base (doc 07).

---

## 11. Testing Strategy for the Research Lifecycle Layer

- **State-machine tests.** Assert no stage can be skipped; every transition requires its criteria; demotion transitions exist and work.
- **Out-of-sample integrity tests.** Assert reported performance is out-of-sample; in-sample results can never be presented as expected performance.
- **Leakage tests.** Assert walk-forward purging/embargo prevents any test-window information from reaching training; planted leakage must fail.
- **Multiple-testing tests.** Assert the advancement bar tightens as the recorded search breadth grows; best-of-N cannot pass as a single hypothesis.
- **Gate authority tests.** Assert capital-affecting gates cannot auto-advance and cannot advance without a Risk consult and recorded human approval; AI cannot approve capital gates.
- **Risk-independence tests.** Assert the Research Engine cannot override a Risk refusal at a gate.
- **Hypothesis-gating tests.** Assert nothing is validated/promoted without a registered hypothesis (doc 07 §6.4).
- **Decay/demotion tests.** Assert detected decay drives gated, recorded, reversible demotion.

These encode the layer's defining invariants — no-skip lifecycle, out-of-sample honesty, multiple-testing accounting, human-approved capital gates, preserved risk independence, and reversible demotion — as failing builds.

---

## 12. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- **The Research Engine orchestrates; it never reimplements pipeline logic or relaxes risk.**
- **A gated, no-skip, reversible lifecycle** from idea → hypothesis → historical → walk-forward → paper → small capital → production → monitoring → knowledge.
- **Validation orchestration (walk-forward/OOS) and multiple-testing accounting live here**, composed on top of the Backtesting Engine's single-run primitive (doc 03 §9).
- **Capital-affecting gates require human approval and a Risk consult**; AI never approves capital transitions.
- **Monitoring is permanent; decay drives gated, recorded demotion.**
- **The engine owns lifecycle status; the Experiment Manager stores it; every transition compounds into knowledge (doc 07).**

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **Concrete promotion criteria and thresholds** at each gate (performance, robustness, live-vs-expected agreement bars) — the *existence and recording* of criteria is resolved; the *values* are a build choice.
2. **Multiple-testing statistical method** (the specific adjustment technique) — the requirement to account for search breadth is resolved; the method is a build choice.
3. **Walk-forward windowing defaults** (window sizes, roll cadence, purge/embargo lengths) for the v1 daily universe.
4. **Decay-detection method and thresholds** — how persistent/meaningful a live-vs-expected divergence must be to trigger demotion.
5. **Small-capital sizing policy** — how much real capital the first live gate authorizes, coordinated with the Risk Engine (doc 05).
6. **Regulatory & bookkeeping reconciliation** *(designed-for, deferred — see `99_ROADMAP.md`)* — contract-note ingestion/reconciliation against the ledger, LTCG/STCG reporting, and SEBI/ITR-suitable audit trails. Groundwork exists (holding-duration-aware costs doc 03 §8, tax-aware Analytics doc 11, immutable auditable ledger doc 07); it layers on top rather than altering the lifecycle.

---

## 13. How This Completes the Research Operating System

With the research lifecycle layer specified, Algroww's identity as a *research operating system* is architecturally complete:

- **The pipeline (docs 02–06)** can *execute* research runs and trades.
- **The knowledge layer (doc 07)** makes every run and hypothesis permanent, reproducible, and queryable.
- **The Research Engine (this doc)** orchestrates the scientific method over all of it — deciding what to test, enforcing out-of-sample and multiple-testing honesty, gating the path to capital, and driving decayed strategies back down — so that only genuinely-validated ideas ever trade, and every step compounds into knowledge.

Together these realize the constitution's central claims: strategies are treated as hypotheses, the honest path is the default, research compounds, and capital is committed only through gated, human-approved, reversible promotion.

The remaining design documents concern the **cross-cutting foundation** — `09_PLATFORM_SERVICES_ARCHITECTURE.md` (configuration, logging, monitoring, core infrastructure, database) — and the **`10_AI_INTEGRATION_ARCHITECTURE.md`** surface through which AI assistants participate as bounded research collaborators. The recommended next document is **`09_PLATFORM_SERVICES_ARCHITECTURE.md`**, which formalizes the foundation subsystems every layer above has depended upon.

---

*End of `docs/08_RESEARCH_LIFECYCLE_ARCHITECTURE.md`. This document governs the Research Engine and lifecycle orchestration and must remain consistent with `docs/00`–`07`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their criteria, statistical methods, and thresholds from this design.*
