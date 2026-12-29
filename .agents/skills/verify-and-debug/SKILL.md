---
name: verify-and-debug
description: "Adaptive All-in-One verification (/test, /debug, /audit) covering Coding tests/diffs, Visual & Video continuity/safety, Docs & Data Python fact-checks, N >= 3 /boost escalation, and auto-learn."
---

# Skill: verify-and-debug (All-in-One Profile)

> **Active Agents:** `@verifier` (Read-Only Multi-Domain Auditor) and `@lead` (Escalation & Closure).

## 1. Domain-Matched Verification (`/test`, `/audit`)
- **Coding:** Run `pytest -v`, `python3 -m compileall -q engine api ui`, and `verify_workflow.py` (**Never Inherit a Pass Across Changes** — re-run after edits/simplification; timeouts or truncated outputs count as `FAIL`); inspect `-U1` diff for 100% callers, Never Cut List, Anti-Reward Hacking, redundant code, Zero-Mock, and Zero In-Code Comments.
- **Visual & Video:** Audit character/wardrobe/color/aspect-ratio continuity, VO pacing vs. scene seconds, and content-filter/platform safety.
- **Docs & Data Analysis:** Re-run every number independently in Python (`sandbox`), confirm 100% parity across raw data/tables/prose, and screen for bias, overclaims, or unit drift.

## 2. Systematic RCA & Circuit Breaker (`/debug`)
- Trace causal chains (`Trigger -> Intermediate State -> Root Cause -> Symptom`) instead of guessing; **Attack the Premise** at $N = 2$.
- **Circuit Breaker ($N \ge 3$):** After `3` consecutive failed attempts (never exceed `3` tries or reward-hack), emit `HALT_CIRCUIT_BREAKER` to `@lead`, summarize verified evidence/blockers, and **recommend that the user invoke native `/boost`** (`Enter`).

## 3. Optional Similar Root-Cause / Sibling Re-check (2-Step Flow)
- **Step 1 — Opt-In Trigger:** Offer/run only when `auto_features.auto_sibling_recheck` is enabled (or explicitly requested) before closing complex work or `>= 11` non-artifact edited files (excluding `artifacts/`/`.agents/ck/`).
- **Step 2 — Mode Selection (Immediately After Selecting `Optional Similar Root-Cause / Sibling Re-check`):** `@lead` presents a clickable `ask_question` menu with `2` modes: **(1) `Perform standard verification`** (Read-Only scan reporting `Sibling Risks` to `@lead` for `/approve`) OR **(2) `Continue fixing until the bug count reaches 0 and the pass rate reaches 100%`** (Per-Run Opt-In Iterative Fix Loop — even if persistent `auto_fix=false` without changing saved settings — keeping `@verifier` Read-Only, `@lead` dispatching `@builder` with Pre-Action Backup + Fresh Re-Verification + Zero Reward Hacking for real in-project Defects only, never modifying external project core, splitting Enhancements out for `/approve`, halting on conflicts/breaking contract or schema/security or PII policy changes/paid batch cost expansion, enforcing Circuit Breaker $N \ge 3$ per root cause + Checkpoint Pause at round `6` or Context `≥60%`, and carrying round + retry counts $N$ into `HANDOFF.md` if paused).

## 4. Post-Task Auto-Learn Handover (`auto-learn`)
- When `auto_features.auto_learn` is enabled (or on explicit `/auto-learn`), after fixing recurring errors or receiving new rule instructions, hand off to [auto-learn](../auto-learn/SKILL.md) to update existing rules/skills via a `/approve` proposal.

## Default Domain Verification (`rules.md` §5)
- Apply the active domain's mandatory checks from `rules.md` §5 (`code_verification` + dependency/secret screening + `playwright`/`browser` subagent; `assets/ > 0KB` + Asset Manifest + `ffprobe`/`ffmpeg` loudness + safe zones + multimodal `read_file`; `schema_profiling` + PII check + `code_interpreter_math` + Audit Trail + multimodal `read_file` on `output/`).
