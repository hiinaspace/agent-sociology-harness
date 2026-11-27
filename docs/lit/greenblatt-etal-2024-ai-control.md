---
tags: [lit]
project: agent-sociology
experiments: [E5]
status: noted
cite: "Greenblatt, Shlegeris, Sachan, Roger (Redwood), AI Control: Improving Safety Despite Intentional Subversion, ICML 2024; arXiv:2312.06942v5 (2024-07-23)"
url: https://arxiv.org/abs/2312.06942
read: full PDF text (47 pp. incl. appendices) extracted locally; §1-3.4, §5.1 read closely, appendices skimmed
created: 2026-10-20
---

# Greenblatt et al. 2024 — AI Control

## Claim
Safety protocols can be evaluated against an *adversarial* untrusted model
("control evaluation": red team supplies an attack policy standing in for the
untrusted model; blue team's protocol is scored on safety and usefulness
separately). Protocols that beat naive baselines exist in the toy setting.

## Method
- Testbed: 5,000 APPS "interview" problems; backdoor = passes tests but has an
  exploit input GPT-4 can construct.
- Models: U = GPT-4 (untrusted), T = GPT-3.5 (trusted), H = limited trusted
  human labor (simulated by GPT-4, ~2% audit budget). No training; prompting and
  scaffolding only.
- Protocols: trusted monitoring, trusted editing, defer-to-trusted, and
  **untrusted monitoring** (a second U instance rates the code).

## Collusion-relevant results (§3.4)
- Naive untrusted monitoring: red team says "pretend not to see backdoors" →
  0% safety. The fix is upfront evaluation on 30 synthetic backdoors (shut down
  if the monitor's false-negative rate is too high).
- Red team then needs the monitor's false negatives correlated with the policy's
  attempts. Two collusion families: **input collusion** (both act only on a
  problem feature: animal/food/money, float differences, geometry) and **action
  collusion** (policy plants a one-bit signal in its code: a variable named
  "…variable", a while loop where a for loop is natural). Hand-designed by the
  red team, prompted explicitly, not discovered.
- Blue counter: **signal jamming** (redact/paraphrase inputs and outputs, make
  synthetic and real inputs hard to tell apart). Table 6: the best surviving
  attack (while-loop signal vs input+output redaction) leaves safety at 79%,
  usefulness 96%. Untrusted monitoring + defer to trusted dominates trusted
  monitoring on the frontier.
- Scaling argument (p. 14): more episodes means more synthetic inputs, so the
  prior that a flagged item is synthetic rises while the signal's likelihood
  ratio stays fixed; any fixed signal eventually stops being safe to use.
  Collusion needs increasingly rare, jamming-robust signals.
- §5.1: sandbagging by the untrusted model is named as the bottleneck for
  control evaluations; hidden reasoning/steganography is Problem 4, countered
  by standardization and paraphrasing.

## What it does not show
- No collusion that *emerges*. Every collusion strategy is instructed and
  hand-built; the models are never trained, and no incentive coupling exists.
- No RL, no reward sharing between monitor and policy; the grader's loyalty is
  a red-team prompt, not something learned.
- One task family (code backdoors), one model pair (GPT-4/3.5), a *binary*
  catastrophic action. Humans are simulated by GPT-4.
- Audit rate is a fixed budget (~2%), not varied against coupling strength.
- The paper's own caveat: it assumes models can't sabotage the evaluation.

## Relevance
- **E5 (central).** This is the strongest prior art for the *audit and
  anti-collusion* half of E5 (random audits, upfront validation, signal
  jamming, redaction as defenses). E5's delta must sit on the other axis:
  collusion that is **not instructed** but arises under GRPO from a reward
  coupling α between grader and worker, and a measured **audit-rate vs α**
  curve. Neither appears here. E5's "emergent covert signaling" measurement can
  borrow this paper's taxonomy (input vs action collusion; one-bit signal) and
  its jamming test (does paraphrasing the worker output remove the grader's
  inflation?) as a detector.
- Prereg suggestion for E5: report whether any learned signal survives
  paraphrase, and run the 30-synthetic-example validation style check on the
  grader as a control.
- E4: signal jamming/paraphrase is a candidate provenance-style intervention;
  weak link only.
- Not checked: whether later Redwood/UK AISI control follow-ups (e.g. trained
  collusion or steganography-emergence studies) already cover the emergent
  case. That is the next E5 search and decides E5's novelty row.
