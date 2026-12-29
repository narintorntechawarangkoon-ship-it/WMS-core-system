---
name: plan-and-build
description: "Adaptive All-in-One lifecycle (/vibe, /design, /approve, /code, /simplify, /finalize) auto-routing Coding, Visual & Video, and Docs & Data Analysis with @planner, auto-boost, and auto-learn."
---

# Skill: plan-and-build (All-in-One Profile)

> **Core Rules:** Reference [AGENTS.md](../../../AGENTS.md) and [rules.md](../../rules/rules.md).

## 1. Domain Auto-Detection & Proportional Triage (`/vibe`)
1. **Detect Domain per Request:**
   - **Coding:** Code changes, APIs, tests, refactoring -> enforce Allowed Files, Pre-Action Backup, Reuse-First, Zero In-Code Comments, real Test/Lint/Dependency/Secret checks, migration/benchmark gates, and `@lead` -> `browser` subagent for live frontend UI.
   - **Visual & Video:** Scripts, storyboards, Image/Video prompts -> enforce Brand Voice, aspect ratio, safe zones, pacing, locked continuity anchors, **Proxy/Draft-First** + batch cost `/approve`, Asset Manifest, and `image-generator` subagent when generating actual images.
   - **Docs & Data Analysis:** Datasets, spreadsheets, executive reports -> mandate Python computation (no mental math), PII masking & large-table profiling guard, Executive Summary (**Fact / Assumption / Recommendation**), Reproducible Audit Trail, and source citations.
2. **Dynamic 5-Role Routing & Tier Scaling:**
   - Flow: `[User] -> @lead -> (if facts missing) @researcher -> @planner -> @builder -> @verifier` (skip `@researcher`/`@planner` on small, clear tasks).
   - **Tier 0:** 1–2 line fixes, 1–3 standalone prompts, or short summaries/Q&A (`<= 3` reads).
   - **Tier 1 + `auto-boost`:** `1–10` files/deliverables; trigger or suggest [auto-boost](../auto-boost/SKILL.md) for complex bugs/cross-file code, `>= 4` scene storyboards, or multi-file datasets. Recommend native `/boost` only if unresolved after `3` attempts.
   - **Tier 2 (`swarm` / `run_workflow`):** Only when `auto_features.auto_swarm` is enabled AND `.agents/ck/context.json` `swarm_criteria` are met (default `standard`: `>= 11` non-artifact modified files/deliverables or `>= 2` disjoint workstreams; configurable via `conservative`/`aggressive`), invoke `swarm` honoring `swarm_pool` (`gemini-first` / `claude-first` / `gemini-only`) per [agents-and-handoff.md](../../rules/agents-and-handoff.md) §5 (`workspace:"inherit"` on dirty trees; never edit before `/approve`).

## 2. Strategy, Approval & Build (`/design`, `/approve`, `/code`, `/simplify`)
- Offer clickable choices recommending native `/grill-me` (fuzzy goals) or `/plan` (rough plan ready); `@planner` writes domain-matched blueprints under `artifacts/blueprints/`.
- `@lead` completes the `4`-step clickable `/approve` gate before edits (offering an opt-in **working-example demonstration** via `generative_ui` or session `scratch/` with a higher-token-usage warning and text-only recommendation when Context `≥60%` for complex/visual proposals); `@builder` runs Pre-Action Backup before protected edits and applies Minimal Diff + `/simplify` (`Behavior > Performance > Size`, stop size-only optimization once checks pass) or domain-verified drafts.

## 3. Auto-Fix & Closure (`/finalize`)
- **Auto-Feature Toggles (`context.json`):** Only auto-trigger `auto_swarm`, `auto_boost`, `auto_learn`, `auto_fix`, and `auto_sibling_recheck` when enabled in `.agents/ck/context.json` `auto_features` (manual user invocation still works anytime).
- Allow `Post-Approval Auto-Fix` inside approved scope up to Circuit Breaker ($N \ge 3$ -> halt & recommend native `/boost`).
- **Optional Similar Root-Cause / Sibling Re-check (`2-Step ask_question`):** When `auto_features.auto_sibling_recheck` is enabled (or requested by the user), before closing complex work or `>= 11` non-artifact modified files (excluding `artifacts/`/`.agents/ck/` — `workflow_ops.py diff` emits `[SiblingRecheck]` on `stderr` only when enabled), run a **2-step `ask_question` flow**: Step 1 offers **Optional Similar Root-Cause / Sibling Re-check**; if selected, Step 2 asks to choose **(1) `Perform standard verification`** (Read-Only scan reporting `Sibling Risks` for `/approve`) OR **(2) `Continue fixing until the bug count reaches 0 and the pass rate reaches 100%`** (Per-Run Opt-In Iterative Fix Loop — even if persistent `auto_fix=false` without changing saved settings — with Read-Only `@verifier`, Pre-Action Backup, Fresh Re-Verification, Zero Reward Hacking, halt on external core/Enhancements/conflicts/breaking contract or schema/security or PII policy/paid batch cost expansion, Circuit Breaker $N \ge 3$ per root cause, and Checkpoint Pause at round `6` or Context `≥60%`).
- **4-Pillar ADR Check:** For architectural, schema, hook, or workflow changes, record an ADR via `python .agents/scripts/workflow_ops.py adr --title "<t>" --context "<c>" --decision "<d>"` before or alongside closure (`log-turn` emits `[ADR Reminder]` and `verify_workflow.py` warns on ADR drift if omitted).
- Verify criteria (`Verified / Not Verified / N/A`), run `workflow_ops.py diff` when `save_diff` is enabled, suggest [auto-learn](../auto-learn/SKILL.md) on recurring fixes or rule changes, and run `workflow_ops.py log-turn`.

## Default Domain Stacks (`rules.md` §5)
- Apply the active domain's Standard Stack & Foundational Skills from `rules.md` §5 (`Coding`, `Visual & Video`, or `Docs & Data Analysis`) automatically while still respecting custom `Python 3.12, FastAPI, SQLModel, SQLite/PostgreSQL, Streamlit, pytest` project settings.
