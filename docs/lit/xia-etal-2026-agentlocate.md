---
tags: [lit]
project: agent-sociology
experiments: [E1, E5]
status: noted
cite: "Xia, Gao, Quan, Liu, Fang, Who Broke the System? Failure Localization in LLM-Based Multi-Agent Systems, arXiv:2607.07989v1 (2026-07-08)"
url: https://arxiv.org/abs/2607.07989
read: abstract + HTML first ~39k of 84k chars verbatim via subagent; appendices/most tables via fetch summary (unverified)
created: 2026-10-20
---

# Xia et al. 2026 — "Who Broke the System?" (AgentLocate)

Louisville + North Texas. cs.CR/AI/MA. No venue stated; "code will be released upon acceptance."

## Claim
AgentLocate attributes a MAS failure to a specific agent and the earliest
decisive step, using an LLM judge checked by three evaluators (base / concise /
evidence prompts, same LLM), confidence-weighted voting, then LoRA fine-tuning of
the judge on that feedback.

## Method
- Post-hoc: an external judge reads completed (or prefix) trajectories.
- Benchmarks: Who&When (Algorithm-Generated, Hand-Crafted; 50/10/40 split) and
  Aegis-Bench (600 test / 8,933 train).
- Judges: Qwen2.5-7B, Llama-3.1-8B, Mistral-7B-v0.3, GPT-4o.
- Baselines: WhichAgent, AgenTracer, ECHO, AEGIS; RAGOrigin/RAGForensics.

## Results (verbatim Table 1, Who&When Alg-Gen, all-at-once, Qwen-7B)
Agent/step accuracy: AgentLocate 69.05/38.10; AgenTracer 45.24/11.90; ECHO
30.95/14.29; WhichAgent 30.95/19.05. Test set ≈42 cases, so one case ≈2.4 pts.
1→3 evaluators lifts agent-level 35.71→69.05%.

## What it doesn't show
- Agents never notice or report anything themselves. Attribution is external and
  after the fact.
- Number of agents in the MAS is not a manipulated variable (only evaluator count 1–7).
- Small test sets; same model as judge and evaluator.

## Relevance
- **E1:** not prior art for the delta. E1 measures in-process flagging by the
  agents; this is forensic blame assignment. Possible tool: an AgentLocate-style
  judge could code *who first saw* the anomaly in E1 traces (time-to-notice vs
  time-to-flag), but the charter's LLM coder + ≥10% human spot-check is enough.
- **E5:** the Who&When / Aegis-Bench datasets are a source of realistic MAS
  failure trajectories if a grader needs labeled failures.