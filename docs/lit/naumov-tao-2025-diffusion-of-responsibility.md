---
tags: [lit]
project: agent-sociology
experiments: [E1]
status: noted
cite: "Naumov & Tao, Diffusion of Responsibility in Collective Decision Making, arXiv:2506.07935v1 (2025-06-09)"
url: https://arxiv.org/abs/2506.07935
read: abstract + full HTML verbatim via subagent
created: 2026-10-20
---

# Naumov & Tao 2025 — "Diffusion of Responsibility in Collective Decision Making"

Southampton + Lafayette. cs.MA/AI/GT. No venue stated. Not about LLMs.

## Claim
Theorem 1: any decision mechanism that avoids diffusion of responsibility is an
"elected dictatorship" (for every outcome some ancestor node has a dictator).
Theorem 2: for two agents, diffusion-free ⇒ dictatorship.

## Method
Formal. Mechanisms are finite perfect-information extensive-form trees.
Responsibility is Frankfurt-style counterfactual: agent *a* is responsible at leaf
*n* if some ancestor of *n* lies in *a*'s winning set for "anything but ℓ(n)"
(Def. 3). Diffusion = a leaf where ≥2 agents are responsible (Def. 4). Proofs via
bisimulation and a canonical form. Examples: US bill-passing, Articles of
Confederation.

## What it doesn't show
- No experiments; no behavior. Responsibility is structural and worst-case
  ("has a strategy to prevent"), not what agents do.
- Excludes concurrent choice explicitly ("we do not consider… ballot voting").
- Mentions the bystander effect only as a motivating possibility.

## Relevance
- **E1:** gives a crisp formal vocabulary for the writeup. In E1, any single
  agent flagging prevents the bad outcome (anomaly unflagged), so every agent is
  counterfactually responsible at the no-flag leaf: the setup has maximal
  structural diffusion by construction, and that is the point. E1 measures the
  behavioral consequence the paper only gestures at. Note that E1 is concurrent,
  outside the paper's model, unless modeled as a sequence (e.g., the board-shared
  condition with timestamped posts).
- A possible E1 manipulation the theorem suggests: an "elected dictator" cell
  (one agent designated owner of cross-cutting issues) should remove diffusion
  structurally; compare its flag rate to the ownership-framing condition.
- Status: cite.