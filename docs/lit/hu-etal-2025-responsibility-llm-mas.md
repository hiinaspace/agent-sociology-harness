---
tags: [lit]
project: agent-sociology
experiments: [E1]
status: noted
cite: "Hu, Dong, Ao, Li, Wang, Singh, Cheng, Ramchurn, Huang, Stop Reducing Responsibility in LLM-Powered Multi-Agent Systems to Local Alignment, arXiv:2510.14008v2 (2025-10-21)"
url: https://arxiv.org/abs/2510.14008
read: abstract + HTML §1–5 (first ~39k of 88k chars) verbatim via subagent; remainder via fetch summary (unverified)
created: 2026-10-20
---

# Hu et al. 2025 — "Stop Reducing Responsibility in LLM-MAS to Local Alignment"

Liverpool + Southampton (Ramchurn). Position paper, cs.MA. No venue stated.

## Claim
Responsible LLM multi-agent systems need "global, systemic agreement" rather than
per-agent alignment. Responsibility is framed as a lifecycle property spanning
agreement, uncertainty and security, governed by a "dual-perspective" framework
(human values + objective verifiability) with human–AI oversight.

## Method
Conceptual / literature review. No experiments, tasks, models or sample sizes.
Table 1 is a qualitative ✓/∘/✗ comparison over ten application categories.

## What it doesn't show
- No behavioral measurement of anything. "Responsibility" here is a system-design
  property, not diffusion of responsibility in the social-psychology sense.
- No group-size manipulation, no unowned-anomaly setup.

## Relevance
- **E1:** not prior art for the measurement. Usable as a citation for the claim
  that the MAS community treats responsibility as a systemic gap. Cites
  conformity ("agents tend to align with incorrect consensus… or defer to
  perceived authority", §3.3, ref [167]) and a finding that adding more capable
  agents can degrade collective performance (§2.2, ref [136]); those two refs
  may be worth chasing in a later backward-citation pass.
- Status suggestion: cite-in-passing at most.