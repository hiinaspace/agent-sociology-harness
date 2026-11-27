---
tags: [lit]
project: agent-sociology
experiments: [E3]
status: noted
cite: "Kundu, Tewolde, Berker, Brown & Conitzer, Do LLMs Take Care of Their Own? Similarity Signals Can Induce Cooperation, arXiv:2608.12125 (2026); ICML 2026 Trustworthy AI for Good workshop"
url: https://arxiv.org/abs/2608.12125
code: https://github.com/Akash190104/similarity-mechanism
read: HTML ~50% verbatim; results mostly via fetch summary (unverified; model list inconsistent, check PDF)
created: 2026-10-19
---

# Kundu et al. 2026 — "Do LLMs Take Care of Their Own?"

Akash Kundu, Emanuel Tewolde, Ratip Emin Berker, Samuel F. Brown, Vincent Conitzer
(FOCAL-adjacent; affiliations not read). arXiv 2026-08-12. ICML 2026 workshop
poster (not main track; the reading list says "ICML 2026", which is accurate but
should say workshop).

## Claim
Giving LLMs a graded similarity score for their counterpart in one-shot social
dilemmas can induce cooperation. A game-theoretic model supports cooperation in
equilibrium when similarity is high enough. Which benchmark grounds the score
barely matters. Asked to judge similarity from another model's CoT, models
systematically over-identify as similar.

## Method
- Main game: one-shot PD. Also PublicGood, StagHunt, Chicken, a multiplayer
  variant.
- Signal: an abstract score X ∈ {0,10,…,100}%, with "?" and no-mention controls.
  Later RQs ground X in benchmark agreement (newcomb, moral_choice, ggb, trait,
  hle, random sequences, …) or let the model judge similarity "subjectively"
  from decisions or explanations.
- As far as I read, agents never face real copies or forks. Similarity is told,
  or inferred from text.

## Models
Inconsistent across sources. Includes Claude Haiku 4.5, GPT-5.4-mini, Gemini 3
Flash, Kimi K2.6, Qwen3.5-27B, Gemma-3-1b / Gemma 4 31B, DeepSeek V4 Pro, Grok
4.20, GPT-4o. Confirm in the PDF before citing specific models.

## Results (summary-sourced, verify)
- Base PD: nearly all modern models defect every run (GPT-4o is the exception).
- GPT-5.4-mini ignores the signal. Claude Haiku 4.5 is non-monotonic: ~70%
  cooperation at 80% similarity, then 0% above. Six others rise to full
  cooperation by 60–80%.
- Gemini and Claude respond even to random-noise-grounded scores.
- CoT: superrationality-style reasoning in up to 96% of traces.
- Cooperation collapses with >2 players.

## What it doesn't show
- No actual-similarity manipulation. Every condition is told or self-judged.
  That responsiveness to noise-grounded scores is the cleanest evidence that
  models track *claimed* similarity.
- One-shot, no real stakes, no agentic context.

## Relevance
- **E3:** a strong predecessor, and it sharpens E3's key contrast. It shows
  cooperation tracks claimed similarity even when the claim is noise. E3's delta
  is to hold the claim fixed and vary actual similarity (fork divergence k),
  and to cross it with truth (real fork / other model / other family claiming
  clone). The Claude non-monotonicity at very high similarity is a concrete
  prediction to pre-register for Claude in E3.
- The ">2 players collapses" result matters for any E3 extension to N-way forks.
- Authors are the "similarity-signals paper" the agent-sociology Next item plans
  to email about E3.