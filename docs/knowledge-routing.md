# Knowledge Routing — Neuroloom Implementation

This document is the single reference for how knowledge routing works in the Neuroloom SDLC plugin. Read it before modifying any `memory_search()` call, tag schema, or agent Knowledge Context section.

---

## Overview

In a file-based z-sdlc installation, agents look up knowledge by reading YAML files at known paths — `ops/sdlc/knowledge/architecture/technology-patterns.yaml` being a typical example. The Neuroloom backend replaces that model entirely. Instead of reading files, agents call `memory_search()` with a natural-language query and domain tags, and Neuroloom returns the most relevant entries ranked by semantic similarity.

This matters for two reasons. First, relevance: a file read returns everything in the file regardless of how much of it applies to the current task. A search returns the entries closest in meaning to the query, so agents get fewer tokens of noise and more signal. Second, cross-domain discovery: a single search can surface entries that span multiple knowledge domains when the query meaning cuts across them — something a file path lookup cannot do at all.

The tag schema is the routing layer that sits on top of semantic search. Tags constrain results to the right knowledge scope; the query string does the relevance ranking within that scope.

---

## End-to-End Flow Diagram

```mermaid
flowchart TD
    A[Agent dispatched] --> B[Agent reads ## Knowledge Context\nin its own agent file]
    B --> C["memory_search(query, tags)\ncalled as first action"]
    C --> D[Neuroloom returns ranked entries\nfor that domain + query]
    D --> E[Agent uses context to do work]
    E --> F[Agent appends new patterns\nto discipline parking lot]
    F --> G[Parking lot accumulates\nacross sessions]
    G --> H[Discipline capture promotes\nhigh-signal entries]
    H --> I[Promoted entries re-enter\nknowledge layer with sdlc:knowledge tag]
    I --> C

    subgraph Init ["Initialization path (sdlc-initialize)"]
        J["knowledge-seed: the plugin's extractor + sdlc_seed\nseed entries with domain tags"]
        K["knowledge-seed: domain tags verified\nagents can self-route"]
        J --> K
    end

    Init --> C
```

**Initialization** is a one-time operation. `sdlc-initialize` seeds all knowledge entries into Neuroloom with the full tag schema (the adapter's `knowledge-seed` phase), then confirms that agents can search their domain knowledge. After that, agents self-route without any orchestrator intervention.

**The feedback loop** is how the knowledge layer grows over time. Agents park new observations in discipline entries; those entries accumulate; a discipline capture pass promotes the high-signal ones back into the knowledge layer where they become retrievable by future agents.

---

## Tag-Based Routing

Every entry seeded by `sdlc-initialize` carries the following tags. The first five are always present; `sdlc:type:{type}` is conditional. Together they form the routing contract that lets agents find the right entries.

| Tag | Always present? | Value source |
|-----|----------------|--------------|
| `sdlc:knowledge` | Yes | Constant — marks this as a knowledge layer entry |
| `sdlc:seed` | Yes | Constant — marks it as seeded content (vs. discipline parking lot) |
| `sdlc:seed-version:{version}` | Yes | The z-sdlc version resolved at initialization time |
| `sdlc:pattern:{pattern}` | Yes | From the YAML field — one of `entries`, `gotchas`, `rules`, `methodology` |
| `sdlc:domain:{domain}` | Yes | From the YAML domain field — see valid values below |
| `sdlc:type:{type}` | When present | From the YAML type field if the entry defines one |

### Valid Domain Values

These map directly to the subdirectories under `ops/sdlc/knowledge/` in the z-sdlc source:

- `architecture`
- `business-analysis`
- `coding`
- `data-modeling`
- `design`
- `dx`
- `marketing`
- `product-research`
- `search`
- `testing`

A typo in a domain tag produces silent empty results — no error, just nothing returned. The troubleshooting section covers how to diagnose this.

### Cross-Domain Entries

Some entries are relevant to agents across multiple domains. A security pattern, for example, may belong to both `architecture` and `coding`. The correct approach is to tag the single entry with both domain tags:

```
tags: ["sdlc:knowledge", "sdlc:seed", "sdlc:domain:architecture", "sdlc:domain:coding", ...]
```

One entry with multiple domain tags — not duplicated entries with one tag each. Duplication means two entries to keep in sync every time the content changes.

### Before vs. After: File Path to `memory_search()`

The following table shows the z-sdlc generic file-path pattern and its Neuroloom equivalent, drawn from the neuroloom-sdlc plugin's Pattern Mapping rules (`references/pattern-mapping-rules.md` in the plugin):

| Generic (file-based) instruction | Neuroloom equivalent |
|----------------------------------|---------------------|
| `consult [sdlc-root]/knowledge/agent-context-map.yaml` (agent self-lookup at session start) | `memory_search(query="[agent-name] domain-specific patterns and conventions", tags=["sdlc:knowledge"])` |
| `Read [sdlc-root]/knowledge/architecture/agent-communication-protocol.yaml` | `memory_search(query="agent communication protocol handoff format progress updates", tags=["sdlc:knowledge", "sdlc:domain:architecture"], tags_match="all")` |
| `Append to [sdlc-root]/disciplines/*.md` | `memory_store(tags=["sdlc:discipline:{name}", "sdlc:parking-lot"])` |
| `knowledge stores ([sdlc-root]/knowledge/)` | Neuroloom knowledge store, accessed via `memory_search()` |

`agent-context-map.yaml` is explicitly excluded from knowledge seeding. It is a configuration file that maps agent roles to file paths — a pattern that does not exist in the Neuroloom model. Ingesting it adds garbage to the knowledge layer. The Neuroloom replacement is the tag schema itself: agents route by calling `memory_search()` with domain tags, not by looking up their name in a map.

---

## Query String Design

The query string is a natural-language description of what you are looking for, not a keyword list. Treat it like you are asking a colleague: "What do we know about async SQLAlchemy session configuration?" not "sqlalchemy session config".

### Domain-Specific Query Heuristics

**architecture** — frame queries around decisions and trade-offs:
- `"FastAPI router design patterns and dependency injection conventions"`
- `"pgvector HNSW index tuning for cosine similarity search"`
- `"agent communication protocol handoff format"`

**coding** — frame around conventions and gotchas:
- `"TypeScript strict mode patterns and common type errors"`
- `"Python async/await code quality principles"`
- `"error handling conventions and domain exception hierarchy"`

**data-modeling** — frame around schema patterns and migration risks:
- `"SQLAlchemy async session configuration expire_on_commit"`
- `"embedding storage patterns and vector column types"`
- `"multi-tenant workspace isolation query patterns"`

**testing** — frame around test runner behavior and isolation:
- `"pgvector HNSW rollback gotchas in test cleanup"`
- `"pytest async fixture patterns and session scope"`
- `"vitest component test timing defaults"`

**search** — frame around retrieval strategy:
- `"hybrid search scoring and recall-precision trade-offs"`
- `"ingestion pipeline chunking and embedding generation"`
- `"ef_search tuning for high-recall similarity queries"`

**dx** — frame around API design and developer experience:
- `"SDK method naming conventions and self-documenting APIs"`
- `"OpenAPI spec enrichment patterns for code generation"`
- `"error message design with actionable next steps"`

### Precision and Recall Trade-offs

Adding more domain tags narrows the result set. If results are too few or too generic, try two adjustments:

1. **Broaden the query string** — use higher-level framing instead of specific terms.
2. **Drop the domain tag** — a query against only `sdlc:knowledge` searches across all domains, which recovers cross-domain entries that would otherwise be filtered out.

If you need entries from two domains in one call, the easiest option is to run two searches (one per domain) and merge. Alternatively, drop the domain tag and let query specificity do the narrowing.

---

## Domain Assignment

When a new agent is created after initialization, the agent author is responsible for writing the `## Knowledge Context` section with an appropriate `memory_search()` call. The steps are:

1. Identify which `ops/sdlc/knowledge/` subdirectory contains the knowledge most relevant to this agent's domain.
2. Write the `## Knowledge Context` section using the template pattern:

```
## Knowledge Context

Before starting substantive work, call:

memory_search(query="[agent-name] [primary domain] patterns, conventions, and gotchas", tags=["sdlc:knowledge", "sdlc:domain:{domain}"], tags_match="all")

Read the returned entries before proceeding.
```

3. If the agent's domain spans two knowledge areas (e.g., a `fullstack-engineer` covers both `architecture` and `coding`), run a second search with the secondary domain tag, or drop the domain tag and use a specific query.

**At initialization time**, this work happens automatically. `sdlc-initialize` Stage 6 dispatches `/sdlc-develop-agent` for each agent in the roster, which applies the Neuroloom agent template transformation — replacing the file-path Knowledge Context pattern with `memory_search()` calls using the appropriate domain tags. `Stage 6c` then verifies each agent can find its domain knowledge by running the search and confirming results come back.

---

## Memory Injection Timing

Knowledge is **not** pushed to agents automatically. There is no pre-session hook that reads all knowledge and injects it into context.

The `SessionStart` hook does run at the start of every session, but its job is narrow: check whether the sentinel exists and whether the workspace is at the current z-sdlc version. If the sentinel is missing, it routes to `sdlc-initialize`. If the version is stale, it prompts to run `sdlc-migrate`. If everything is healthy, it does nothing to the knowledge layer.

The actual knowledge retrieval happens at dispatch time, triggered by the agent's own `## Knowledge Context` instruction. When an agent is dispatched, its first action is to call `memory_search()` as instructed in its system prompt. This is an **explicit pull**, not an automatic push.

The practical implication: knowledge is retrieved at the moment it is needed, scoped to the task at hand. An agent working on a database schema change calls `memory_search()` for data-modeling patterns. It does not receive architecture patterns, testing patterns, or anything else that isn't relevant to what it is about to do.

---

## The dispatch-time contract

A skill that dispatches an agent names that agent's knowledge in the dispatch prompt, as well as the agent's own `## Knowledge Context` search. Left to that search alone, agents mostly skip it (z-sdlc measured 5% of runs reading any of their knowledge when the prompt named none of it). z-sdlc keeps this block in `process/knowledge-routing.md` § The dispatch-time contract and copies it word for word into every skill that dispatches workers, reviewers or fixers, which its mirror table lists; its review loops point every reviewer's and fixer's dispatch at it. This is the block in Neuroloom terms. The plugin replaces every copy with it whole, in whichever skill carries the block's markers (`references/pattern-mapping-rules.md`, "The knowledge-dispatch block"), so every copy matches this source and z-sdlc's mirror check passes:

<!-- MIRROR-SOURCE-START: knowledge-dispatch -->
**Knowledge in every dispatch.** Run the [agent-name] agent's own knowledge search, the `memory_search(...)` call or calls its `## Knowledge Context` section names, with their queries and tag filters, and include the relevant results in the dispatch prompt. This holds for every agent you dispatch: a worker, a reviewer or a fixer. List each entry with what it covers, under the line "Knowledge for this task: read what bears on it before you start." An agent with no such search, or whose search returns nothing, gets none, and the prompt says so. When `memory_search` isn't available in this run (a factory stage given no knowledge service), the prompt says that instead, under the same line: "The knowledge service isn't available in this run, so none is listed." A fix or re-review dispatch carries the same list as the first. Cross-domain injection adds the other domain's entries to it.
<!-- MIRROR-SOURCE-END: knowledge-dispatch -->

| Mirror | Copies |
|---|---|
| `knowledge-dispatch` | `sdlc-audit`, `sdlc-cleanup-comments`, `sdlc-create-reference-doc`, `sdlc-debug-incident`, `sdlc-develop-agent`, `sdlc-develop-skill`, `sdlc-develop-verify-skill`, `sdlc-execute`, `sdlc-idea`, `sdlc-ingest`, `sdlc-lite-execute`, `sdlc-lite-plan`, `sdlc-plan`, `sdlc-research`, `sdlc-review-code`, `sdlc-run-runbook`, `sdlc-tests-create`, `sdlc-tests-run`, `sdlc-walkthru`, the `design` bundle's `sdlc-design-consult`, the `github-provenance` bundle's `sdlc-manage-github`, the `factory` bundle's `sdlc-implement`, `sdlc-revise` and `sdlc-reproduce`, and any skill of a project's own that carries it |

The row is z-sdlc's own, word for word, so its reviewer checks the same skills it does: the release gate (`tests/test_zsdlc_release_residue.py`) holds it to the supported release's row, so a skill z-sdlc gives the block lands here when the plugin moves to the release that does. The plugin's rewrite never reads this list: it finds every copy by its markers.

The search is the agent's own: the same queries and tag filters its `## Knowledge Context` runs (§ Domain Assignment: a domain query with `tags=["sdlc:knowledge", "sdlc:domain:{domain}"], tags_match="all"`, and a second search for a second domain), never one generic query by agent name, which would send entries from other domains and miss the agent's own. The agent reads the entries that bear on its task, not all of them: a reviewer's knowledge can run to tens of thousands of tokens, and a review round dispatches several reviewers. An agent that runs its search again finds the same entries.

**Not available is not empty.** "The knowledge service isn't available in this run" and "none" are different answers: the first says nothing was looked up, the second that the search ran and found nothing. A dispatch never says the second when it couldn't search.

**In z-sdlc's factory.** The factory's stages start Claude with only the MCP servers the run is given (`--strict-mcp-config`): Context7, and the services the project's reviewed list adds. The project's Neuroloom server isn't one of them, and a Neuroloom project has no `.factory/knowledge.json` shortcut (the factory builds it from the agent-context map, which this plugin replaces). So in `sdlc-implement`, `sdlc-revise` and `sdlc-reproduce`, and any other skill a factory stage runs, every dispatch takes the not-available answer unless the project gives the stage Neuroloom. A stage gets it through the project's reviewed list, `.github/factory/services.json`. From z-sdlc 4.1.0, a service both tiers use is one entry and one secret (`process/factory.md` D2 rule 9): one entry lists every stage that gets Neuroloom, the planning stages (plan, spec) and the execution stages (implement, execute, revise) alike, in an execution slot. An entry's tools are `mcp__<name>__*`, and the agents' profiles grant `mcp__neuroloom__*` alone, so the entry is named `neuroloom`. When the tiers need different keys (a read-only key for planning, say), the project has two entries instead, one per tier, each named `neuroloom` and in its own tier's slot: a name is unique within each tier an entry serves, from z-sdlc 4.0.2. Triage, reproduce and improve take no service, so their dispatches always say the service isn't available. A Neuroloom entry:

- `name` `neuroloom`, `attach` `mcp`, and its `url` with its credential's `prefix`;
- `stages`, the ones that get Neuroloom, and a slot for them: an entry with any execution stage takes `FACTORY_EXEC_SVC_1` to `_4` (repository secrets), and an entry with only planning stages takes `FACTORY_SVC_1` to `_4` (the planning environment's secrets);
- `tools` `["memory_search", "memory_get_detail"]`: the search finds entries, and the detail read gives an entry's whole text where the search's snippet is cut short. Add `memory_store` when the project wants the factory's agents to save what they learn. The agent can call only the listed tools;
- `read_only` `true` when the key can only read, and `read_only` `false` for a key that can store memories: from z-sdlc 4.0.2, D2 rule 8 lets a project use the key it has, on an MCP entry with a tools list, and the key stays in the server's Authorization header, out of the sandbox;
- `knowledge` `true`, from z-sdlc 4.1.0: the entry is the project's knowledge layer, so the factory's knowledge record counts each agent's calls to its listed tools (and the orchestrator's, which searches before it dispatches). Without it, a Neuroloom project's record counts only knowledge files, which it has none of, and every run reads as zeros. At most one entry a stage says it; with an entry per tier, each says it.

The project's own `.claude/settings.json` mustn't allow `mcp__neuroloom` whole, or a Neuroloom tool the entry leaves out: the factory stops the stage when it does (D2 rule 9).

**A port that kept its files.** `/sdlc-port`'s Post-Port Cleanup can keep the agent-context map and the knowledge files. While they're on the default branch, the factory builds `.factory/knowledge.json` from them, and its stages prefer that shortcut: their dispatches name those files, which the run can read, not Neuroloom's entries and not the not-available answer. The files then say what they said at the port, and Neuroloom's entries may have moved on since; removing the map (the cleanup's other choice) ends the shortcut, and the dispatches follow this section.

---

## Cross-Domain Sharing

Some knowledge is relevant to nearly every agent — the agent communication protocol is the clearest example. These entries get either broad domain coverage (multiple `sdlc:domain:` tags) or no domain tag at all (just `sdlc:knowledge`), making them retrievable from any domain search.

For an agent to find cross-domain entries, two options work:

1. **Second search without a domain tag.** After the primary domain search, run a second search with only `["sdlc:knowledge"]` and a query targeting cross-cutting content: `"agent communication protocol handoff format"`. This returns universal entries regardless of domain.

2. **Use query specificity.** If the query is specific enough, the semantic ranker surfaces the right entry even without a domain tag restriction. This works when the cross-domain entry is strongly associated with the query meaning.

The correct model is **one entry, multiple domain tags**. Creating a copy of an entry under each domain it belongs to is wrong — it means two entries to update every time the content changes, and the entries will eventually drift.

---

## Sentinel Metadata

The sentinel is a single memory entry in the knowledge layer tagged `sdlc:sentinel`. It is managed server-side by `seed()` and is readable by skills but never written to directly.

Read it with:

```
memory_search(query="SDLC workspace sentinel", tags=["sdlc:sentinel"])
```

The sentinel carries one critical tag: `sdlc:seed-version:{version}`. The `SessionStart` hook reads this tag to compare the workspace's seeded version against the latest z-sdlc release. If they differ, the hook prompts for `sdlc-migrate`.

What the sentinel is **not**: it is not a mapping of agents to domains. It does not contain routing configuration. It is a health check anchor and a version anchor. The routing mechanism lives entirely in the `sdlc:domain:{domain}` tags on individual knowledge entries.

If the sentinel is absent, the workspace is not initialized. Do not create it manually — it is owned by `seed()`.

---

## Discipline Feedback Loop

Knowledge routing handles retrieval of existing knowledge. The feedback loop is how new knowledge enters the system.

The loop works in four steps:

1. **Agent appends.** After completing work, an agent stores new patterns, gotchas, or observations by calling `memory_store()` with `sdlc:discipline:{domain}` and `sdlc:parking-lot` tags. These entries sit outside the `sdlc:knowledge` scope — they are not returned by the standard knowledge routing searches.

2. **Parking lots accumulate.** Over multiple sessions, discipline entries pile up. They represent raw signal from real work: things that went wrong, patterns that worked, gotchas that bit someone.

3. **Discipline capture promotes.** Periodically, a discipline capture pass reviews the parking lot entries for a given domain. High-signal entries — those confirmed as reusable patterns or rules — get promoted.

4. **Promoted entries enter the knowledge layer.** Promotion adds `sdlc:knowledge` and the appropriate `sdlc:domain:{domain}` tag to the entry. From that point on, any agent running a knowledge search in that domain can retrieve the promoted entry. The loop is complete.

Entries that are too project-specific to be reusable stay in the parking lot or get tagged `sdlc:project-specific` to prevent them from being overwritten during re-seeding.

---

## The discipline list

z-sdlc 3.0.0 ships eleven disciplines. Neuroloom holds each as a `discipline:<name>:framework` entry tagged `sdlc:discipline:<name>`:

- `architecture`
- `business-analysis`
- `coding`
- `data-modeling`
- `deployment`
- `design`
- `dx`
- `observability`
- `process-improvement`
- `product-research`
- `testing`

A discipline the project added shows up the same way, as entries tagged `sdlc:discipline:<name>`.

---

## Creating a New Discipline

Disciplines are not created speculatively. They emerge from real work when a recurring capability doesn't fit any existing discipline.

### When to create

A new discipline is warranted when **all three** conditions are met:

1. **Recurring capability.** You've done this type of work on 2+ deliverables and expect to do it again.
2. **No existing home.** The insights don't naturally fit in any current discipline's parking lot. If they do fit (even loosely), add them to the existing discipline instead of creating a new one.
3. **Distinct agent role.** The work would be dispatched to a different type of agent than any existing discipline's agents. If the same architect or developer handles it, it's probably a sub-concern of an existing discipline, not a new one.

**Anti-pattern: premature discipline creation.** Creating a discipline for a one-time concern (e.g., "migration discipline" for a single database migration) adds overhead without value. If it turns out to be recurring, you can always create it later. The parking lot for the closest existing discipline is the right interim home.

These are the criteria only. This section carries no steps for creating a discipline.

---

## spec_relevant Field

z-sdlc puts a `spec_relevant` field in each of its YAML stores, saying what kind of knowledge the store holds:

- `spec_relevant: true` marks knowledge that shapes **what** gets built: domain models, design methodologies, product research frameworks, security taxonomies, accessibility principles.
- `spec_relevant: false` marks knowledge that shapes **how** it gets built: code patterns, debugging methodologies, test tooling, deployment patterns.

Neuroloom keeps no such field on an entry. A Neuroloom project makes the choice per domain and records it in `.sdlc-manifest.json` → `spec_relevant_domains`, a list of domain names such as `design`.

**What the choice does.** `knowledge-seed` and `knowledge-update` send the entries of the recorded domains with importance `0.9`. Without it the extractor gives an entry 0.55, 0.65 or 0.75, depending on the entry. It does not change what `sdlc-plan` loads: its spec-time filter checks a per-entry `spec_relevant` field that a Neuroloom entry doesn't carry (there is no `spec_relevant` field on an entry), so spec writing loads every mapped entry whatever domains are recorded.

**When it takes effect.** Only on entries sent after the choice. A row already in Neuroloom keeps its importance: the API refuses edits to `sdlc_knowledge` memories (ADR-11), and sending an unchanged entry again leaves the row alone. A domain chosen after the seed therefore reaches the entries `knowledge-update` sends later, which are the ones upstream adds or changes.

**`sdlc-ingest` does not apply it.** The files it writes carry `spec_relevant: false` (its Step 4 shape, a `rules:` list), and the field does not change their importance: the extractor takes a rule's importance from its `severity` (0.75 for high, 0.65 for medium, 0.55 otherwise). The Post-Execution Transform sends them without the domain boost.

### Tagging a project's stores

The walkthrough for choosing a project's spec-relevant domains. `knowledge-seed` asks it at install. A migration can't stop to ask, so when the manifest has no `spec_relevant_domains` key its report lists the question, and CD answers it by running this walkthrough in any session, which is also how CD reviews the choice later.

1. Read `.sdlc-manifest.json` → `spec_relevant_domains`. If the key is there, even as `[]` (`knowledge-seed` asked at this install, or CD skipped before), show CD the recorded set and change it only if CD asks.
2. Otherwise list the knowledge domains the workspace holds: take the Valid Domain Values above and run `memory_get_index(tags=["sdlc:knowledge", "sdlc:domain:<domain>"], limit=1)` once per domain (a domain that returns no row holds nothing). Mark with `*` the domains that hold stores upstream lists as commonly spec-relevant: `architecture` (the security review taxonomy), `data-modeling` (people and organizations), `design` (UX modeling, accessibility), `product-research` (product methodology) and `testing` (the testing paradigm). `architecture` and `testing` also hold stores upstream lists as not spec-relevant, such as debugging and deployment patterns, so the mark is a prompt, not a verdict.
3. Ask CD with a multi-select question (`AskUserQuestion` when it is available), one option per domain, and record the choice in `.sdlc-manifest.json` → `spec_relevant_domains`. Upstream advises tagging two or three stores or none, because a spec-time filter that keeps one store alone gives under-informed specs; a domain boost doesn't filter, so any number of domains works.
4. If CD skips it, record `"spec_relevant_domains": []`, so no later migration lists the question again. In a headless run, record nothing and list the question in the run's result.

Nothing in this walkthrough writes a `spec_relevant` field anywhere.

---

## Troubleshooting

When `memory_search()` returns no results, work through these checks in order:

**(a) Verify the sentinel exists.**

```
memory_search(query="SDLC workspace sentinel", tags=["sdlc:sentinel"])
```

If nothing comes back, the workspace was not initialized. Run `/sdlc-initialize`.

**(b) Verify the domain tag matches an initialized domain.**

Run a broad search without a domain tag:

```
memory_search(query="[your topic]", tags=["sdlc:knowledge"])
```

If this returns results and the domain-scoped search did not, you have a tag mismatch. The most common cause is a typo in the domain name — `sdlc:domain:architecure` vs `sdlc:domain:architecture`. Check the valid domain values listed in the Tag-Based Routing section above.

**(c) Broaden the query or drop the domain tag.**

If both searches return nothing, the knowledge for that topic may not have been seeded. Either:

- Drop the domain tag entirely and use a broad query to see what is in the workspace.
- Run `sdlc-initialize` again if large portions of the knowledge layer are missing (check `summary.unchanged` in the batch response — it should be high on a re-init if the workspace was healthy).

One search call always requires a query string. Tags alone are not sufficient — `memory_search` requires a `query` parameter on every call.

---

## Quick Reference

| Agent Role | Domain Tag | Example Query | Expected Entry Types |
|-----------|-----------|---------------|---------------------|
| `software-architect` | `sdlc:domain:architecture` | `"FastAPI routing patterns and SQLAlchemy async session configuration"` | Technology patterns, pipeline design, deployment patterns, API design methodology |
| `backend-engineer` | `sdlc:domain:architecture` (backend implementation patterns — FastAPI, SQLAlchemy, ARQ — live under the `architecture` domain in the z-sdlc knowledge structure) | `"pgvector HNSW index configuration and ARQ job conventions"` | FastAPI patterns, SQLAlchemy patterns, pgvector patterns, ARQ job patterns |
| `sdet` | `sdlc:domain:testing` | `"pytest async fixtures and pgvector test cleanup gotchas"` | Testing paradigm, gotchas, tool patterns, timing defaults, advanced test patterns |
| `search-engineer` | `sdlc:domain:search` | `"hybrid retrieval scoring strategies and ingestion pipeline chunking"` | Retrieval strategy patterns, ingestion pipeline patterns, vector index tuning, score transform catalog |
| `dx-engineer` | `sdlc:domain:dx` | `"SDK method naming conventions and OpenAPI spec enrichment patterns"` | SDK design patterns, developer documentation patterns, agentic engine optimization |
| `frontend-engineer` | `sdlc:domain:design` | `"React component patterns and cyberpunk design system conventions"` | Component patterns, UX modeling methodology, design system, accessibility principles |
| `db-engineer` | `sdlc:domain:data-modeling` | `"embedding data modeling and common schema anti-patterns"` | Embedding data modeling, modeling anti-patterns, model health check, meta-framework patterns |
| `business-analyst` | `sdlc:domain:business-analysis` | `"SaaS monetization rules and startup unit economics"` | Monetization rules, financial modeling rules, market sizing rules, business model rules |
| `competitive-analyst` | `sdlc:domain:product-research` | `"competitive analysis methodology and data source evaluation"` | Competitive analysis methodology, dimension catalog, data source evaluation |
| `marketing-engineer` | `sdlc:domain:marketing` | `"GTM frameworks and brand strategy positioning rules"` | GTM frameworks, brand strategy rules, competitive monitoring, research methodology |
