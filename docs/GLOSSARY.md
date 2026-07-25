# Project Algroww — Glossary

> **Document ID:** `docs/GLOSSARY.md`
> **Status:** Reference (living document)
> **Purpose:** Precise, single-source definitions of cross-cutting terms used throughout `docs/00`–`11`.

These terms carry precise, sometimes non-obvious meanings across the architecture. This page is the canonical definition; individual documents use the terms as defined here. Where a term has a "home" document, it is cited.

---

## Core time & data concepts

- **`K` (as-of knowledge time).** The simulated or real instant that bounds a point-in-time query: "what was knowable at time `K`?" The backtester binds `K` to its simulated clock; live mode binds it to the wall clock. Nothing dated after `K` may influence a decision made at `K`. (doc 02 §4, doc 03 §4)
- **Event time vs. knowledge time.** *Event time* is the instant a datum describes (e.g., the trading day of a bar). *Knowledge time* is the instant Algroww could first have known it (e.g., when a correction or corporate action became available). Conflating them is the root cause of lookahead. (doc 02 §4.1)
- **Bitemporal.** A record keyed by *both* event time and knowledge time, so a query can reconstruct exactly what was known as-of any past instant — even after later corrections. (doc 02 §4.2)
- **Point-in-time.** The property that a query returns only information knowable as-of its `K` bound; the platform's primary anti-lookahead guarantee. (doc 02)
- **Four-store model.** The market-data store's four separately-persisted artifacts: **Raw OHLCV** (immutable source of record), **Corporate Actions** (independently ingested), **Adjustment Factors** (derived), and **Adjusted OHLCV** (derived, regenerable). (doc 02 §5.6)
- **Provenance.** The recorded origin of a datum or result: which provider/source supplied it, and (for results) the exact versioned inputs that produced it. (docs 02 §9, 07 §4)
- **Surveillance status (T2T / ASM / GSM).** NSE regimes that constrain tradability: **Trade-to-Trade (T2T)** = delivery-only, no intraday; **ASM/GSM** (Additional / Graded Surveillance Measures) = higher margins, price bands, auction-only, or restrictions. Carried as point-in-time instrument metadata. (doc 02 §5.3, doc 03 §8)
- **Elective corporate action.** A corporate action requiring the holder to *choose* (rights subscribe/renounce, buyback tender, OFS participation, merger cash/stock election) — modeled by a **corporate-action policy**, distinct from mechanical price adjustment. (doc 02 §5.4)

## Pipeline & decision concepts

- **Intent.** A strategy's output: relative *signals* (conviction scores) or relative *target weights* for its own sleeve — never absolute capital or shares. (doc 04 §6)
- **Target (target portfolio).** The Portfolio Engine's output: absolute desired holdings against total capital, before risk validation. "Proposed" until the Risk Engine approves it. (doc 05 §4)
- **Order.** The Execution Engine's output: a concrete instruction to a broker to move actual holdings toward an approved target. (doc 06 §4)
- **Sleeve.** One strategy's slice of the portfolio — its allocated capital and the positions within it, before netting across strategies. (doc 05 §4.2)
- **Signal vs. target vs. order.** The three progressively-more-concrete forms of a decision: *signal* (relative conviction, strategy) → *target* (absolute desired holding, portfolio) → *order* (broker instruction, execution).
- **Bar cadence vs. rebalance cadence.** *Bar cadence* = how finely the clock advances (daily in v1). *Rebalance cadence* = how often a strategy is invoked to re-form a target (may be weekly/monthly/event-driven). Independent by design. (doc 03 §6.1, doc 05 §11)
- **Decide-on-close / fill-at-next-open.** The v1 default fill convention: decisions use a day's close; the resulting order fills at the next session's open — enforcing the decision/execution-time separation. (doc 03 §4.2, §13)
- **Risk verdict.** The Risk Engine's binding approve/reject decision on a proposed target. Rejection is normal, recorded control flow — not an error. (doc 05 §5.4)
- **Kill-switch.** The Risk Engine-owned mechanism that immediately halts trading on a severe condition. Reset is human-only; research continues; open positions are held by default. (doc 05 §5.5)

## Research lifecycle concepts

- **Promotion gate.** A checkpoint between lifecycle stages with explicit, recorded criteria; capital-affecting gates require a Risk consult and explicit human approval. (doc 08 §7)
- **Demotion.** The reverse transition — reducing capital, returning to research, or retiring a strategy — driven by detected decay. A first-class, reversible transition. (doc 08 §8)
- **Decay.** A persistent, meaningful departure of live performance from validated expectations, detected by live-vs-expected surveillance and consumed by the Research Engine. (doc 08 §8)
- **Walk-forward / out-of-sample (OOS).** Validation where a strategy/model is fit on a training window and evaluated only on subsequent unseen data, rolled forward — the core anti-overfitting discipline. (doc 08 §5)
- **Multiple-testing accounting.** Adjusting the significance bar for how many hypotheses/variants were tried, so best-of-N cannot masquerade as a single validated result. (doc 08 §6)
- **Lifecycle-as-code.** Treating a strategy's progression (idea → hypothesis → … → production → monitoring) as an explicit, versioned, gated state machine rather than an informal habit. (doc 08 §4)

## Knowledge & records concepts

- **Experiment ledger.** The immutable, append-only store of every run's complete, reproducible Run Record. The source of truth. (doc 07 §4)
- **Run Record.** The self-describing, versioned record of one run: identity/lineage, data/code/config provenance, seeds, output substrate, environment fingerprint, and record-schema version. (doc 07 §4.3)
- **Knowledge base.** The curated, queryable layer built *on top of* the ledger: hypotheses, results, observations, failures, deployed strategies, and their relationships. Never contradicts the ledger. (doc 07 §7)
- **Ledger vs. knowledge base.** The ledger is immutable *fact* (what happened); the knowledge base is curated *meaning* (what it means), derived from and always subordinate to the ledger. (doc 07 §7.3)
- **Hypothesis registry.** The record of every research idea as a falsifiable hypothesis, with status and lineage; registration precedes any validation or promotion. (doc 07 §6)
- **Substrate.** The raw output of a run (positions, cash, orders, fills, verdicts) stored in the ledger — *not* computed metrics, which Analytics derives on top. (docs 07 §4.3, 11)

## Architecture mechanism concepts

- **Port / adapter.** A *port* is an interface an inner subsystem needs (e.g., the broker contract); an *adapter* is a concrete implementation supplied from outside (e.g., the Upstox adapter). Ports point inward, adapters live at the edges. (doc 01 §8)
- **Composition root.** The single place where concrete adapters are constructed and injected into ports at startup; where run mode (backtest/paper/live) is selected by wiring, not by branching. (doc 09 §4.2)
- **Contract test.** A shared test suite every implementation of a contract must pass, guaranteeing all adapters behave identically at the boundary — what makes swapping brokers/providers safe. (doc 01 §8)
- **Research/production parity.** The property that the identical Feature→Strategy→Portfolio→Risk core runs in backtest, paper, and live — only the injected edges (data, clock, broker) differ. (doc 01, doc 09 §4.2)
- **Fail loudly (research) / fail safe (execution).** Research halts on any anomaly (a wrong number is the enemy); execution halts *action* on uncertainty and alerts (an uncontrolled trade is the enemy). (doc 01 §11)
- **Metric version.** The versioned identity of an Analytics metric definition; every computed metric records its version so comparisons stay meaningful and past runs can be re-analyzed under new metrics. (doc 11 §5)

---

*This glossary is a living document. When a new cross-cutting term acquires a precise meaning in any design document, define it here and cite the home document.*
