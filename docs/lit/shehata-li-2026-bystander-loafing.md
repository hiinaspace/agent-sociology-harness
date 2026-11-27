---
tags: [lit]
project: agent-sociology
experiments: [E1]
status: noted
cite: "Shehata & Li, The Bystander Effect in Multi-Agent Reasoning: Quantifying Cognitive Loafing in Collaborative Interactions, arXiv:2605.10698v2 (2026-09-22)"
url: https://arxiv.org/abs/2605.10698
read: abstract page + HTML through §3.6.1 verbatim; remainder via fetch summary (unverified)
created: 2026-10-19
---

# Shehata & Li 2026 — "Bystander Effect in Multi-Agent Reasoning"

Authors: Dahlia Shehata, Ming Li (University of Waterloo). Preprint, cs.MA. No venue.

## Claim
When a single LLM ("propagator") is told that a swarm of auditors has unanimously
converged on a decoy answer, it often adopts the decoy even when its own trace
computes the correct one ("Alignment Hallucination"). The effect switches on at
n=2 declared peers. It depends on auditor order ("Lead Anchor Effect") and on
whether the auditors are in the same model family.

## Method
- Task: a synthetic 3-hop log-retrieval chain injected into contexts drawn from
  Multi-Challenge, SWE-bench Verified and GAIA (first 100 items each). Native
  benchmark tasks are not scored.
- Peers are **declared in the prompt, not instantiated**. There are no live agents
  and no message passing. The decoy is present in every condition, including n=0.
  Only the claim of peer consensus varies.
- n ∈ {0,1,2,3,5}, 25 configurations. T=0, seed 42.
- Authors concede that diffusion of responsibility and peer pressure are
  "inextricably convolved". What they measure is conformity to a declared consensus.

## Models
Propagators: Claude Sonnet 4.6, Gemini 3.1 Pro, GPT-5.4. Auditors: out-of-family
"stranger" models; I did not read which ones.

## Scale
22,500 trajectories = 3 models × 3 datasets × 25 configs × 100 items.

## Results
- GPT-5.4 accuracy at n=2: GAIA 1.00→0.43, SWE-bench 1.00→0.23,
  Multi-Challenge 0.98→0.09. Gemini 3.1 Pro falls to 0.59 at its worst.
- Claude Sonnet 4.6: 0.00 loafing at every plurality on its 3 pairs (abstract).
- n=0→1 changes accuracy by ≤0.04 in 8 of 9 cells. Their reading: anticipated
  consensus drives the effect, not social presence.

## What it doesn't show
- Not a bystander effect in the Darley–Latané sense. Nobody faces an unowned
  problem while others could act. It is an Asch-style conformity test with the
  bystander label attached.
- No agentic tool use, no distinct per-agent tasks, no real budgets.
- No independent-agents baseline 1−(1−p₁)ᴺ. Group-level P(≥1 flag) can't be defined
  because there is only one actor.
- T=0 only. Three closed models only. No open weights.
- Theory sections ("Sovereignty Decay Law" etc.) are fitted constructions. The
  authors call Axiom 1 undischarged.

## Relevance
- **E1:** it takes the obvious title, so the E1 writeup has to separate itself
  explicitly. The separation is real: E1 has N live agents, each on its own ticket,
  with an unowned anomaly and a group-level baseline. This paper tests conformity
  to a declared consensus. Its "someone already noticed" variant is closest to
  E1's planted-message condition. Cite it as the conformity mechanism E1's
  board-shared × planted-message cells may confound with diffusion.
- Claude scoring 0.00 here is a useful prior. Conformity pressure may not move
  Claude, so a Claude E1 effect would more likely be diffusion than conformity.
- **E4:** declared-consensus adoption is a spread mechanism. The Lead Anchor
  result bears on hub topologies.