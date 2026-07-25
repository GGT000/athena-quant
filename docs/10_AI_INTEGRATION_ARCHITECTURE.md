# Project Algroww — AI Integration Architecture

> **Document ID:** `docs/10_AI_INTEGRATION_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (AI integration surface)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02`–`09`
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** AI Integration Surface — the bounded, interface-mediated, auditable roles through which AI assistants participate in research

This document specifies the **AI integration surface** — how AI assistants participate in Algroww as bounded research collaborators. It answers one question: **how does AI amplify a solo researcher's reach without ever gaining unsupervised authority over capital or the ability to quietly corrupt the research record?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, no prompt templates, and no model-specific detail. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why This Layer Exists

Algroww is, by name and by intent, an **AI-assisted** research operating system. The constitution devotes an entire section to AI integration and lists it as a core component precisely because AI is meant to be integral — not a bolted-on chatbot, but a genuine participant in the research loop that multiplies what one person can do.

But AI that can quietly produce wrong research or move capital is dangerous, and the danger is asymmetric: a plausible-but-wrong AI-generated backtest or an unsupervised AI trade can cost real money and destroy trust in the research record. So this layer's design is governed by a single tension and its resolution:

> **AI is a research *collaborator*, never an autonomous *trader*; it participates through the same contracts and guardrails as any other component, and everything it does is checkable, auditable, and reversible.**

The whole architecture above makes this integration *safe by construction*: because the platform is interface-driven, reproducible, contract-tested, and gated, AI can be given real creative latitude in research while being structurally prevented from the two catastrophic outcomes — silently corrupting knowledge, or committing capital without human approval.

---

## 2. Position in the Architecture

The AI Integration Surface sits in the **Research & Knowledge ring** (doc 01), alongside the Research Engine and Experiment Manager. It is a *mediated participant*, not a privileged overseer.

```
        Researcher (owns all consequential decisions)
              │  reviews, approves, directs
              ▼
   ┌──────────────────────────────────────────────────────────────┐
   │  AI INTEGRATION SURFACE (bounded, interface-mediated)          │
   │   • propose hypotheses      • scaffold features/strategies     │
   │   • analyze & explain results • flag self-deception risks      │
   │   • query the knowledge base as memory                         │
   └───┬───────────────┬───────────────┬───────────────┬──────────┘
       │ reads         │ writes         │ generates      │ proposes
       ▼ (read-only)   ▼ (proposals)    ▼ (against       ▼ (never approves
   Knowledge Base   Hypothesis         contracts)        capital gates)
   & Ledger (07)    Registry (07)    Features/Strategies  Research Engine
                    as PROPOSED      (04) + contract      gates (08)
                                     tests (01)
```

Key relationships, consistent with the whole design:

- **AI participates through the *same* contracts as everything else.** It does not get a privileged, unconstrained pathway. It reads the knowledge base, writes proposals, and generates contract implementations — all through the interfaces defined in docs 04/07/08.
- **The knowledge base is AI's memory.** Per doc 07 and the constitution, AI reasons over the durable, queryable research record rather than a single ephemeral conversation, so its contributions compound with the researcher's.
- **Every AI contribution is checkable.** Because the platform is reproducible (docs 03/07) and contract-tested (doc 01), an AI-generated strategy, feature, or analysis is subject to the *identical* validation rigor as a human-authored one — no idea, regardless of origin, skips the research lifecycle (doc 08).
- **The researcher owns consequential decisions.** AI proposes and assists; the human directs, reviews, and approves. This is enforced structurally at the capital gates (doc 08 §7.2), which AI can never approve.

---

## 3. Subsystem Boundaries — What AI May and May Not Do

| AI capability (bounded) | Allowed | Never |
|---|---|---|
| **Hypothesis generation** | Propose falsifiable hypotheses; register them as PROPOSED in the registry (doc 07). | Self-validate or self-promote a hypothesis. |
| **Feature/strategy/model scaffolding** | Generate implementations against the doc-04 contracts, verified by contract tests. | Bypass the Feature Engine/point-in-time contracts; ship unverified code to live. |
| **Result analysis & explanation** | Read the ledger/knowledge base and explain results, decay, and comparisons. | Alter records; present in-sample as out-of-sample; assert claims that contradict the ledger. |
| **Self-deception surveillance** | Flag potential lookahead, overfitting, multiple-testing inflation, inconsistencies with prior experiments. | Silently "fix" a flagged issue in a way that hides it. |
| **Knowledge-base querying** | Read hypotheses, results, observations, failures as memory. | Write curated "truth" that contradicts the immutable ledger. |
| **Capital-affecting actions** | (none) | Approve any promotion gate; place, modify, or cancel orders; relax risk; reset the kill-switch. |

The last row is the hard line the constitution draws and every layer enforces: **AI has no capital authority, supervised or otherwise, at the moment of a capital-affecting decision.**

---

## 4. The Bounded Roles of AI

### 4.1 Hypothesis generator
AI proposes falsifiable hypotheses — grounded in the knowledge base (what has been tried, what failed, what regimes were observed) and in economic reasoning. A proposed hypothesis enters the Hypothesis Registry (doc 07 §6) with **provenance marked as AI-originated** and status PROPOSED. From that point it is indistinguishable in *treatment* from a human hypothesis: it must pass the same registration, validation, multiple-testing accounting, and gates (doc 08). AI can *suggest* what to test; it cannot decide that a test *passed*.

### 4.2 Implementation scaffolder
Because every extension point in Algroww is a clear contract with contract tests (doc 01 §8; doc 04 §9), AI can generate new features, strategies, and models against a *known shape*, with mechanical verification of correctness. This is the constitution's "AI-friendly by design" made concrete: the contracts constrain AI-generated code to the correct interface, the point-in-time and determinism guarantees are inherited from the layers below, and the contract tests catch violations. The researcher reviews; the tests enforce. AI-scaffolded code is not special — it is ordinary code that must pass the same review and tests as any other.

### 4.3 Analyst and explainer
AI reads the ledger and knowledge base (doc 07) and Analytics output (doc 01) to explain results, compare experiments, narrate why a strategy decayed, and surface patterns across the research history. Because results are reproducible and records immutable, its explanations are *checkable against the source of truth* — an AI narrative that contradicts the ledger is, by construction, wrong, and the ledger wins (doc 07 §7.3).

### 4.4 Honesty ally (the most valuable role)
A distinctive and deliberately-emphasized role: AI as a *catcher of the researcher's own self-deception*. The constitution names the failure modes — lookahead, overfitting, multiple-testing inflation, data snooping. AI, reasoning over the full registered history (doc 07) and the platform's guarantees, is well-positioned to flag them: "this feature may peek at the future," "you have tested 40 variants of this family — the significance bar should tighten (doc 08 §6)," "this result contradicts experiment X from last year." Here AI *amplifies honesty*, not just speed — turning it into an ally of statistical discipline rather than a faster way to overfit. Crucially, it *flags*; it does not silently *fix*, because a hidden fix would defeat the very transparency this role exists to provide.

---

## 5. The Guardrails (How Safety Is Structural, Not Trusted)

The safety of AI integration does not rest on trusting the AI to behave. It rests on the architecture making misbehavior *structurally impossible or immediately visible*:

- **Interface-mediation.** AI acts only through the same contracts as any component (docs 01/04/07/08). It has no privileged, unconstrained access. There is no pathway by which AI reaches the broker except the one that requires human-approved promotion.
- **No capital authority, ever.** AI cannot approve a promotion gate (doc 08 §7.2), cannot place/modify/cancel orders (doc 06), cannot relax risk (doc 05), and cannot reset the kill-switch (doc 05 §5.5). These are enforced by the same mechanisms that constrain every other subsystem — not by AI-specific policy.
- **Checkability.** Every AI output is verifiable: generated code must pass contract tests; proposed hypotheses must pass the lifecycle; analyses must be consistent with the immutable ledger. Reproducibility (docs 03/07) means an AI claim can always be independently regenerated and checked.
- **Immutability of the record.** AI can *propose* and *annotate* (in the knowledge base), but it cannot alter the ledger (doc 07 §4.4). The source of truth is beyond AI's (and everyone's) ability to rewrite.
- **Auditability.** AI-initiated operations are logged in an auditable way (doc 09 §6.2; constitution security philosophy), so every AI action is traceable after the fact.
- **Reversibility.** Nothing AI does is unrecoverable: proposals can be rejected, scaffolded code can be discarded, annotations can be corrected against the ledger. AI operates only in spaces where its actions can be undone.
- **Human gating at consequence.** At every point where a decision has real consequence — committing capital, resuming after a kill-switch — an explicit human approval is structurally required (doc 08 §7.2). This is the bright line between AI-assisted research and autonomous trading.

The design intent: give AI *maximal creative latitude in research* (where mistakes are cheap, caught, and recorded) and *zero unsupervised authority at consequence* (where mistakes are expensive and irreversible).

---

## 6. Data Flow: An AI-Originated Idea

```
   AI reads Knowledge Base (doc 07) as memory
        │
        ▼
   AI proposes a falsifiable hypothesis  → registered PROPOSED, provenance = AI (doc 07 §6)
        │
        ▼
   AI scaffolds features/strategy against contracts (doc 04) → contract tests run (doc 01)
        │  (researcher reviews; tests enforce)
        ▼
   Research Engine (doc 08) treats it identically to a human hypothesis:
        historical → walk-forward/OOS → multiple-testing-adjusted → gates
        │
        ▼
   Capital gates (doc 08 §7.2): HUMAN approves; AI may NOT approve
        │
        ▼
   Deployed & monitored (docs 01/08); AI may analyze/explain live behavior,
   flag decay — but never act on capital
        │
        ▼
   Every step recorded (doc 07); AI's contribution compounds into the knowledge base
```

Property: an AI idea travels the *exact same honest, gated path* as a human idea, with AI's role ending at "propose / scaffold / analyze / flag" and the human's beginning at every consequential approval.

---

## 7. Error Handling and Failure Modes

The AI-specific failure modes and how the architecture contains them:

- **Hallucinated results/claims.** Contained by reproducibility and ledger-primacy: any AI claim is checkable against the immutable record; a claim that cannot be substantiated is discarded, not trusted.
- **Lookahead in AI-scaffolded code.** Contained by the point-in-time contracts (docs 02/03/04) and no-lookahead tests (doc 03 §12; doc 04 §11): AI-generated code inherits the same seams and must pass the same tests as human code.
- **Overfitting via AI-driven search.** Contained by multiple-testing accounting (doc 08 §6): AI running many variants only tightens the significance bar, because every run is registered (doc 07).
- **Silent knowledge corruption.** Structurally impossible: AI cannot mutate the ledger (doc 07 §4.4); it can only propose/annotate, and annotations may never contradict the ledger.
- **Attempted capital action.** Structurally impossible: no interface exposes capital authority to AI; the capital gates require human approval (doc 08 §7.2).
- **AI unavailable or wrong.** The platform is fully operable *without* AI — AI is an amplifier, not a dependency. No core-domain subsystem depends on AI (mirroring Monitoring's non-dependency, doc 09 §7.5), so AI being absent, slow, or mistaken degrades *assistance*, never *correctness* or *safety*.

The last point is important design discipline: **AI is never on the critical path of correctness or safety.** Removing it makes Algroww slower to research with, not wrong or unsafe.

---

## 8. Testing Strategy for the AI Integration Surface

- **No-capital-authority tests.** Assert there exists no interface path by which AI can approve a gate, place/modify/cancel an order, relax risk, or reset the kill-switch.
- **Immutability tests.** Assert AI can propose/annotate but cannot mutate or delete ledger records (with doc 07).
- **Contract-test enforcement.** Assert AI-scaffolded features/strategies/models are subject to the identical contract and no-lookahead tests as human code; unverified code cannot advance.
- **Lifecycle-parity tests.** Assert an AI-originated hypothesis is treated identically to a human one — same registration, validation, multiple-testing accounting, and gates (doc 08).
- **Auditability tests.** Assert every AI-initiated operation is logged traceably (doc 09 §6.2).
- **Non-dependency tests.** Assert core-domain correctness and safety hold with the AI surface entirely absent (AI is an amplifier, not a dependency).
- **Ledger-consistency tests.** Assert AI analyses/annotations that contradict the ledger are rejected; the ledger wins.

These encode the layer's defining invariants — interface-mediation, no capital authority, checkability, immutability, lifecycle parity, auditability, reversibility, and non-dependency — as failing builds.

---

## 9. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- **AI is a research collaborator, never an autonomous trader**; it has zero capital authority, supervised or otherwise, at the moment of a capital decision.
- **AI participates through the same contracts and guardrails as every other component** — no privileged pathway.
- **AI roles are bounded to: propose hypotheses, scaffold implementations, analyze/explain, flag self-deception, query the knowledge base as memory.**
- **Every AI contribution is checkable, auditable, reversible**; AI-originated ideas travel the identical gated lifecycle as human ideas.
- **AI cannot mutate the ledger**; it proposes and annotates, and the ledger is always authoritative.
- **AI is an amplifier, not a dependency** — the platform is fully correct and safe without it.
- **Humans gate all consequence** — capital transitions and kill-switch resets are human-only (docs 05/08).

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **Concrete AI interaction mechanism** — how the researcher invokes AI roles in practice (tooling, session model), without granting any capability beyond those defined here.
2. **Knowledge-base access interface for AI** — the concrete read/query and propose/annotate surface AI uses (built on doc 07's query capability).
3. **Provenance tagging specifics** — exactly how AI-originated hypotheses/annotations/code are marked and surfaced for review.
4. **Human-review workflow ergonomics** — how AI proposals are presented for efficient researcher review and approval.
5. **Model/assistant selection and update policy** — which AI models are used and how that evolves, orthogonal to the guardrails (which hold regardless of model).

---

## 10. How This Completes the Architecture

With the AI integration surface specified, the architecture's *core-component* documentation is essentially complete. The component the constitution named last — the one that most distinguishes Algroww from any conventional trading or research tool — is now defined with the same rigor as the rest, and, crucially, *without weakening any guarantee below it*. AI is woven in as an amplifier of research velocity and honesty, bounded by the very interfaces, reproducibility, gating, and immutability that the earlier documents established. (One further subsystem doc, `11_ANALYTICS_ARCHITECTURE.md`, specifies Analytics — metric computation over the immutable ledger substrate — so that every subsystem in `01` §3 has a home document.)

The full design lineage:

```
   00  Constitution (why Algroww exists)
   01  System blueprint (how it is organized)
   02  Data (point-in-time, survivorship-free, corporate actions)
   03  Backtesting (no-lookahead, deterministic, reproducible)
   04  Feature & Strategy (hypotheses as code; ML)
   05  Portfolio & Risk (construction proposes; independent risk disposes)
   06  Execution & Broker (thin, broker-agnostic, fail-safe)
   07  Experiment & Knowledge (immutable ledger; compounding knowledge)
   08  Research Lifecycle (gated scientific method; honesty enforced)
   09  Platform Services (foundation: parity, determinism, reproducibility)
   10  AI Integration (bounded collaborator; amplifies without authority)
   11  Analytics (versioned metrics over immutable substrate)
```

Together these realize the constitution's vision: a research operating system for the Indian markets that treats strategies as hypotheses, makes the honest path the default, compounds knowledge permanently, commits capital only through gated human-approved promotion, and uses AI to multiply a single researcher's reach — architected to grow over many years without redesign.

**The design phase is complete.** Implementation begins with **Phase 0 — Foundations & Contracts** (doc 09 foundation + the core interfaces), per `99_ROADMAP.md`.

---

*End of `docs/10_AI_INTEGRATION_ARCHITECTURE.md`. This document governs the AI integration surface and must remain consistent with `docs/00`–`09`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their interaction mechanisms and tooling from this design, and may never widen AI's authority beyond the bounds defined here.*
