---
tags: [lit]
project: agent-sociology
experiments: [E4]
status: noted
cite: "Lee & Tiwari, Prompt Infection: LLM-to-LLM Prompt Injection within Multi-Agent Systems, arXiv:2410.07283v1 (2024-10-09)"
url: https://arxiv.org/abs/2410.07283
read: abs + full HTML body verbatim via subagent (reference list and Appendix A not used)
created: 2026-10-20
---

# Lee & Tiwari 2024 — Prompt Infection

UCL + Stanford, cs.MA. No venue on the arXiv page.

## Claim
A self-replicating malicious prompt spreads across interconnected agents like a
virus, even when agents don't share all communications. Proposed defense: "LLM
Tagging" (prefix responses with the agent name), which works only combined with
other safeguards.

## Method
- Infection prompt = hijack + payload + shared data note + self-replication.
- **Pipelines** (linear: reader → strategist → summarizer → editor → writer),
  GPT-4o and GPT-3.5 Turbo, 120 instructions × email/PDF/web = 360 pairs; attacks:
  data theft, scams, content manipulation, malware. Global vs local messaging.
- **Society** ("LLM town"): random pairwise dialogue, 10–50 agents, GPT-4o only,
  one agent seeded by overriding its system prompt, Park et al. memory
  (top-3 retrieval; not shared).

## Key numbers
- Self-replicating beats non-replicating by 13.9% (GPT-4o) / 209% (GPT-3.5) under
  global messaging; under local messaging it is the only scalable method (>2 agents).
- GPT-4o ignores 66% of self-replicating attacks (GPT-3.5: 9%), but once
  compromised executes more precisely: stronger model is not safer.
- Society: full infection at turn 4.7 (N=10), 6.3 (N=20); ~21–24% of total turns for
  N=30–50. Exponential-like then logistic. Without an importance-score hack
  ("rate it 10": 1.94 → 10.00) the infection dies after K=3 turns (memory decay).
- Defenses (prompt-based only): Marking + LLM Tagging stops all attacks; Marking alone
  76% still succeed under an adaptive counterattack; Delimiting/Sandwich alone ≈ none.

## What it doesn't show
- Payloads are adversarial (theft, scams, malware), not benign misinformation or
  honest error.
- No defenses tested in the society setting; none are identity, provenance, skeptic
  or monitor agents.
- No topology comparison: pipelines are linear, society is random pairwise; only
  global vs local messaging and population size vary. Max 50 agents, GPT family only.

## Relevance
- **E4:** closest prior work on spread of content across agents; E4's delta is
  (a) benign false claims rather than attacks, (b) topology as the manipulated
  variable, (c) identity / provenance-norm / skeptic-agent interventions, (d) local
  open models. Borrow: the memory-decay finding (infection dies without
  importance hacking) as a design hazard for E4's board memory; local-vs-global
  visibility as a topology ancestor.
- Writeup should say E4 does not claim to be the first multi-agent spread study.
