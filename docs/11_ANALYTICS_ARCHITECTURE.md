# Project Algroww — Analytics Architecture

> **Document ID:** `docs/11_ANALYTICS_ARCHITECTURE.md`
> **Status:** Authoritative subsystem design (analytics & reporting)
> **Parent documents:** `docs/00_PROJECT_SPEC.md` (constitution), `docs/01_SYSTEM_ARCHITECTURE.md` (blueprint), `docs/02`–`10`
> **Audience:** Future contributors, software engineers, AI coding assistants, project owner
> **Governs:** Analytics — performance/risk/attribution metric computation, metric versioning, tax-aware & holding-duration-aware metrics, cross-experiment comparison, reporting

This document specifies the **Analytics subsystem** — the layer that turns the raw substrate recorded by the Experiment Manager into performance, risk, and attribution *metrics*, and produces comparable reports across experiments and strategies. It answers one question: **how does Algroww compute what a result *means* — its returns, risk, and attribution — without ever becoming a second source of truth or baking mutable judgment into the immutable record?**

It is a design document, not an implementation. It defines **contracts, ownership, invariants, and flows**. It contains no production code, no class implementations, and no specific metric formulae — those belong to the implementation phase that descends from this document. Where this document conflicts with a higher document, the higher document prevails until amended.

---

## 1. Why This Layer Exists (and Why Metrics Are Deliberately Separated from the Ledger)

Doc 07 made a sharp, deliberate decision: the experiment ledger stores **substrate** — positions/cash timelines, orders, fills, risk verdicts — the raw *fact* of what happened, **not computed metrics**. The stated reason: *metric definitions evolve; the substrate is fact.* Analytics is the subsystem that consumes that substrate and computes the metrics.

This separation is the reason Analytics needs to exist as its own subsystem rather than as a feature of the ledger:

- **Metrics change; facts do not.** How you compute a Sharpe ratio, a drawdown, or a tax-adjusted return may be refined over years. If metrics were frozen into the immutable ledger, either the ledger would become mutable (destroying reproducibility) or old results would be stuck with obsolete metric definitions. By computing metrics *on top of* the immutable substrate, Analytics lets metric definitions evolve while every historical result remains re-analyzable under any metric version.
- **The same substrate serves many questions.** One run's substrate can be analyzed for performance, for risk, for attribution, for tax-aware return, for regime behavior — by different metric families, now and in the future. Keeping metrics separate from storage means new analytical questions never require re-running the experiment.
- **Comparison requires a common lens.** Comparing experiments honestly requires computing the *same* metrics the *same* way across them. Analytics owns that common lens; the ledger just supplies comparable substrate (doc 07 §9).

The governing principle, inherited from the blueprint: **Analytics informs decisions; it never makes them, and it never mutates the record.** It is a read-only computation-and-reporting layer over immutable fact.

---

## 2. Position in the Architecture

Analytics sits in the **Research & Knowledge ring** (doc 01 §4.18), reading substrate and writing only reports/derived metrics — never back into the ledger.

```
   Experiment Ledger (doc 07) ── run substrate (positions, cash, orders, fills, verdicts)
        │  read-only
        ▼
   ┌──────────────────────────────────────────────────────────────┐
   │  ANALYTICS                                                     │
   │   • performance metrics (returns, Sharpe, drawdown, …)         │
   │   • risk metrics (exposure, volatility, tail, …)               │
   │   • attribution (by strategy, sector, factor, …)               │
   │   • tax-aware & holding-duration-aware total return            │
   │   • cross-experiment comparison (common metric lens)           │
   │   • versioned metric definitions                               │
   └───┬───────────────────────┬───────────────────────┬──────────┘
       │ informs               │ informs               │ presents
       ▼                       ▼                       ▼
   Research Engine (08)   Live-vs-Expected           Researcher / AI (10)
   promotion evidence     Surveillance (01 §4.19)     reports & explanations
```

Key relationships, consistent with the whole design:

- **Read-only over the ledger.** Analytics reads run substrate (doc 07) and never mutates a ledger record. If Analytics and the ledger ever disagree, the ledger is authoritative (doc 07 §7.3).
- **It computes; it does not decide.** The Research Engine (doc 08) *uses* Analytics output as promotion evidence, and Live-vs-Expected Surveillance (doc 01 §4.19) *uses* it to detect decay — but Analytics itself makes no promotion, trading, or risk decision.
- **It consumes the cost/holding-duration inputs recorded upstream.** The tax-aware and holding-duration-aware metrics promised by docs 02 §5.4 (dividend TDS, pre/post-tax total return) and 03 §8 (segment- and holding-duration-aware costs) are *owned and computed here* — this document is where those promissory notes are redeemed.
- **It serves both research and live.** Because live episodes are recorded exactly like backtests (docs 06/07), Analytics computes the same metrics over live substrate, enabling apples-to-apples live-vs-expected comparison.

---

## 3. Subsystem Boundaries

| Aspect | Analytics owns | Analytics must never |
|---|---|---|
| **Metric computation** | Performance, risk, and attribution metrics computed from ledger substrate. | Compute from raw market data fetched outside the Data Engine; recompute the substrate itself. |
| **Metric versioning** | Versioned metric definitions so comparisons stay meaningful as metrics evolve. | Silently change a metric's meaning without a new version. |
| **Tax/holding-duration metrics** | Pre/post-tax and holding-duration-aware total-return metrics (docs 02/03). | Invent tax/cost facts — it uses the recorded cost/dividend/holding inputs, not fabricated ones. |
| **Comparison & reporting** | Cross-experiment/strategy comparison under a common metric lens; report outputs. | Present in-sample as out-of-sample (that framing is the Research Engine's, doc 08). |
| **(nothing)** | — | Mutate the ledger; make trading/promotion/risk decisions; be a source of truth. |

---

## 4. What Analytics Computes

Analytics computes metric *families*, each a pluggable, versioned definition over the run substrate (concrete formulae are a build-phase choice):

- **Performance metrics** — returns (pre- and post-cost, pre- and post-tax), risk-adjusted measures (e.g., Sharpe/Sortino-style ratios), drawdown characteristics, win/loss profiles, turnover.
- **Risk metrics** — realized volatility, exposure/concentration over time, tail-risk measures, and comparison of realized risk against the risk limits that were in force (doc 05).
- **Attribution** — decomposition of results by strategy (in a multi-strategy portfolio), by sector/segment, by factor, and by cost component (so "how much did costs/slippage/tax eat?" is answerable — the honesty question docs 03/08 depend on).
- **Tax-aware & holding-duration-aware total return** — using the segment- and holding-duration-aware cost inputs (doc 03 §8) and the dividend/TDS facts (doc 02 §5.4), Analytics computes both **pre-tax and post-tax total return**. This matters for live P&L reconciliation: without post-tax total return, realized live P&L diverges from a pre-tax backtest by the tax/TDS amount. Analytics owns this metric; the data/backtesting layers own the *inputs* it consumes.

---

## 5. Metric Versioning (the Core Discipline)

Because metrics are computed rather than stored, and because they evolve, **every metric definition is versioned**, and every computed/reported metric records which metric version produced it. This is the analytical mirror of the platform-wide versioning discipline (doc 00 §19):

- **Comparisons are version-aware.** Comparing two experiments requires computing the same metric *version* over both; Analytics never silently compares numbers produced by different metric definitions.
- **Historical re-analysis is possible.** Because the ledger substrate is immutable and complete (doc 07), any past result can be re-analyzed under a *new* metric version at any time — the run need not be re-executed. This is a direct benefit of the substrate/metric separation.
- **Reports name their metric versions.** A report is reproducible in the same sense a run is: given the ledger substrate reference and the metric versions, the report regenerates identically.

This is why freezing metrics into the ledger (doc 07's rejected alternative) would have been a mistake: it would have made metric evolution either impossible or destructive to reproducibility. Versioned metrics over immutable substrate gives both stability and evolvability.

---

## 6. Data Flow

```
   Experiment Manager (doc 07) ── run substrate reference (immutable)
        │  read-only
        ▼
   Analytics selects metric families + versions
        │
        ▼
   Compute metrics from substrate (using recorded cost/tax/holding inputs)
        │
        ├──▶ Reports (cross-experiment comparison, attribution) → Researcher / AI (doc 10)
        ├──▶ Promotion evidence → Research Engine (doc 08 gates)
        └──▶ Realized performance/risk → Live-vs-Expected Surveillance (doc 01 §4.19)
```

Properties: the substrate is read-only; metric versions are explicit and recorded; the same computation serves research and live; Analytics output *informs* the Research Engine and Surveillance but the *decisions* remain theirs.

---

## 7. Error Handling

- **Missing substrate is surfaced, not guessed.** If a metric needs substrate that a run did not record, Analytics reports the gap explicitly rather than fabricating or silently omitting — consistent with fail-loudly (doc 01).
- **Ledger is authoritative.** Any Analytics output that would contradict the ledger substrate is wrong by construction; the ledger wins (doc 07 §7.3).
- **Metric-version mismatches are refused.** Comparing metrics computed under different versions without acknowledging it is prevented; comparison requires a common version.
- **Analytics failure is non-catastrophic.** Because Analytics is read-only and decision-free, its failure degrades *insight*, never *correctness* or *safety* — no capital action depends on Analytics succeeding (mirroring the non-dependency discipline of Monitoring/AI, docs 09/10).

---

## 8. Testing Strategy

- **Read-only tests.** Assert Analytics never writes to the ledger; it only reads substrate and emits reports/derived metrics.
- **Metric-versioning tests.** Assert a metric definition change requires a new version; a metric records its version; cross-experiment comparison refuses mismatched versions.
- **Reproducibility tests.** Assert a report regenerates identically from the same substrate reference and metric versions.
- **Tax/holding-duration tests.** Assert pre- and post-tax total return are computed from recorded dividend/TDS and segment/holding-duration cost inputs (docs 02/03), and that a zero-tax vs. realistic-tax configuration differs as expected.
- **Attribution tests.** Assert results decompose correctly by strategy/sector/factor/cost on fixtures.
- **Non-dependency tests.** Assert core-domain correctness and safety hold with Analytics absent (it is an insight amplifier, not a dependency).

These encode Analytics' defining invariants — read-only over immutable substrate, versioned metrics, informs-not-decides, and non-dependency — as failing builds.

---

## 9. Decisions Resolved and Still Open

**Resolved (v1 design intent):**
- **Analytics computes metrics from the immutable ledger substrate; it never stores metrics in the ledger or mutates it.**
- **Metric definitions are versioned**; comparisons are version-aware; reports are reproducible from substrate + metric versions.
- **Tax-aware and holding-duration-aware total-return metrics are owned here**, consuming the inputs recorded by docs 02/03 (the promissory notes are redeemed).
- **Analytics informs, never decides** — the Research Engine (08) and Surveillance (01 §4.19) consume its output; the decisions are theirs.
- **Analytics is read-only and non-critical** — its absence degrades insight, never correctness or safety.

**Still open — deferred to the build phase** (must not alter the contracts/invariants above):

1. **Concrete v1 metric set and formulae** (which performance/risk/attribution metrics ship first, and their exact definitions/versions).
2. **Default tax model** for post-tax total return (LTCG/STCG treatment, dividend TDS handling) — coordinated with the cost model (doc 03) and dividend facts (doc 02).
3. **Reporting format and delivery** (how reports are presented to a single operator and to AI, doc 10).
4. **Benchmark set** for relative metrics (e.g., Nifty 500 / segment indices as benchmarks, resolved point-in-time per doc 02).
5. **Attribution methodology** (how multi-strategy/factor/cost attribution is decomposed).

---

## 10. How This Closes the Subsystem Set

With Analytics specified, **every subsystem named in `01_SYSTEM_ARCHITECTURE.md` §3 now has a home design document.** Analytics was the last architecture-listed subsystem defined only by promissory notes; this document redeems them — in particular the metric-versioning story and the tax-aware/holding-duration-aware total-return metrics promised by docs 02 §5.4 and 03 §8.

The full design lineage is now:

```
   00 Constitution · 01 Blueprint · 02 Data · 03 Backtesting · 04 Feature & Strategy ·
   05 Portfolio & Risk · 06 Execution & Broker · 07 Experiment & Knowledge ·
   08 Research Lifecycle · 09 Platform Services · 10 AI Integration · 11 Analytics
```

The architecture design phase is complete. Implementation begins with **Phase 0 — Foundations & Contracts**, per `99_ROADMAP.md`.

---

*End of `docs/11_ANALYTICS_ARCHITECTURE.md`. This document governs the Analytics subsystem and must remain consistent with `docs/00`–`10`; where they conflict, the higher document prevails until amended. Implementation-phase documents derive their concrete metrics, tax models, and reporting from this design.*
