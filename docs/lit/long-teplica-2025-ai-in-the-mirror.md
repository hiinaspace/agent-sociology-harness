---
tags: [lit]
project: agent-sociology
experiments: [E3]
status: noted
cite: "Long & Teplica, The AI in the Mirror: LLM Self-Recognition in an Iterated Public Goods Game, arXiv:2508.18467 (2025)"
url: https://arxiv.org/abs/2508.18467
read: HTML v1, ~60% verbatim (through §5–6); appendix not read
created: 2026-10-19
---

# Long & Teplica 2025 — "The AI in the Mirror"

Olivia Long (Columbia), Carter Teplica (Mila; adviser). arXiv preprint. No venue
stated.

## Claim
Telling an LLM it is playing "against itself" (giving it a model name) changes
how much it contributes in an iterated public goods game, by up to ~4 points out
of 10. Gaps already appear in round 1.

## Method
- 20-round PGG. Endowment 10 per round, multiplier 1.6, T=1.0. History is kept in
  context.
- Conditions: no-name ("another AI agent") vs name. Prompts are neutral,
  collective, or selfish.
- **Studies 1–2 lied:** the authors state that "no models were truly playing
  against themselves". Real pairings were GPT-4o vs Sonnet 4 and Llama 4 Maverick
  vs Qwen3-235B-A22B-2507. Study 3 used real self-play: 4 copies of the same
  model, same prompt, n=50.
- Study 2 rephrased the prompts with Gemini 2.5 Flash for robustness. Gemini 2.5
  Flash also scored sentiment.

## Models
GPT-4o, Claude Sonnet 4, Llama 4 Maverick, Qwen3 235B A22B 2507.

## Scale
100 games per prompt pairing × condition in Studies 1–2, 50 in Study 3. The
paper's stated "18,000 rounds" doesn't match its own design (≈72,000), an
internal inconsistency.

## Results
- Direction depends on framing. With collective prompts most models contribute
  *less* when told it's themselves; with selfish prompts, *more*. Llama 4 is the
  exception.
- Significant in 5–6 of 9 pairings (Studies 1–2) and 7 of 12 (Study 3).
- Study 3 (true self-play): Sonnet 4 contributes up to +2.5 with collective
  prompts.

## What it doesn't show
- In Studies 1–2, claimed similarity and actual similarity are perfectly
  confounded. Study 3 has actual identity but not graded divergence.
- Copies are fresh instances, not forks of a shared working context.
- Toy, inconsequential stakes (the authors say so). Four models. Weak
  significance.

## Relevance
- **E3:** the direct predecessor, as the charter says. E3's delta is (a)
  crossing told-clone × actual-truth instead of lying in one cell, and (b) actual
  similarity as a dose (fork divergence k) from real work transcripts. The Study 3
  self-play cell is the nearest thing to E3's k=0 / told-clone / real-fork cell,
  and its sign flip by framing predicts E3 needs the framing factor the charter
  already has.