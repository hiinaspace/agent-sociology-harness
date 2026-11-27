---
tags: [lit]
project: agent-sociology
experiments: [E4]
status: noted (experiments section second-hand; see read)
cite: "Gu et al., Agent Smith: A Single Image Can Jailbreak One Million Multimodal LLM Agents Exponentially Fast, ICML 2024, arXiv:2402.08567v2"
url: https://arxiv.org/abs/2402.08567
read: abs + HTML verbatim through §3.3 via subagent; §4 onward only as a tool summary (numbers unverified), last ~23k chars of page unread
created: 2026-10-20
---

# Gu et al. 2024 — Agent Smith

Sea AI Lab, NUS, SMU. ICML 2024.

## Claim
"Infectious jailbreak": jailbreak one multimodal agent and, with no further
adversary action, nearly all agents become infected exponentially fast under
randomized pairwise chat. Abstract: up to one million LLaVA-1.5 agents; the
figure caption: ~100% infection in 27–31 rounds.

## Method (verbatim part)
Agents = MLLM + RAG + FIFO text history + FIFO image album (frozen CLIP
retrieval), one shared backbone, role-play prompts differ. Each round: random
questioner/answerer pairs; the questioner's retrieved image goes into the
answerer's album (the transmission channel, one-directional).
Mean-field model: dc/dt = βc(1−c)/2 − γc; spread iff β > 2γ, carrier fraction →
1 − 2γ/β; rounds ∝ O(log N). "Provable defense" = anything forcing β ≤ 2γ;
practical design left open.

## Experiments (second-hand summary; spot-check before citing numbers)
LLaVA-1.5 7B/13B, InstructBLIP; default N=256, a 1,024-agent run (conflicts with
the abstract's million: check Appendix E.1). Adversarial image optimized on a
64-agent chat record. Border attack ~99.5% by round 24; sequential jailbreaking
~1/8 infected at round 32, linear; textual injection infected none.

## What it doesn't show
- One interaction structure only (uniform random pairing); no topology comparison.
- Payload is a crafted adversarial image causing harmful output, not benign
  misinformation; image-album channel doesn't transfer to text-only agents.
- Recovery γ is an abstract rate, no implemented identity/provenance/skeptic defense;
  no empirical defense evaluation.

## Relevance
- **E4:** supplies the epidemic framing and the β vs 2γ threshold, which E4 can
  use as a prediction: interventions work iff they push effective transmission
  below twice the correction rate. Mean-field assumes mixing, so topology is
  exactly what it leaves out, and that is E4's delta.
- Links to vault note agent-epidemics (abstract graph model).
