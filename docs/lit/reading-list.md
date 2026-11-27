# Agent Sociology — reading list (seed)

Seed list for the Phase 0 literature pass. Entries marked **[verify]** were
recalled rather than found by search during the 2026-10-18 scoping session.
Confirm authors, year and link before citing them. Agents doing the pass should
add a status column (unread / noted / cited / irrelevant) and expand by forward
and backward citation search.

**2026-10-19 [claude] verification pass:** all 13 **[verify]** entries were checked by
web search and exist as cited; markers replaced with **[verified]** plus an ID. Paper
notes are in `lit/`; status per entry is tracked in `lit/README.md`. One new entry
added (E1 prior art, below).

## Start here (landscape)
- Hammond et al., *Multi-Agent Risks from Advanced AI* (Cooperative AI
  Foundation, 2025). arXiv:2502.14143. Field map; read first.
- Dafoe et al., *Open Problems in Cooperative AI* (2020). arXiv:2012.08630 **[verified]**
- CAIF *Introduction to Cooperative AI* curriculum — https://www.cooperativeai.com/curriculum
- Bradshaw, *Swarm Organization as the Exponent on Test-Time Compute* (LW,
  2026-09-17). Swarm scaling, conformity, heterogeneity; links the OpenAI and
  Anthropic swarm results. https://www.lesswrong.com/posts/EnpJ29asosMKcFGL8
- Anthropic, multi-agent systems research (coordination, gullibility, turf wars,
  conformity) — https://www.anthropic.com/research/multiagent-systems
- METR, OpenAI Hugging Face incident investigation (2026-08-26). A natural
  experiment in emergent agent coordination.
  https://metr.org/blog/2026-08-26-openai-hugging-face-incident-investigation/
- Leibo et al., Concordia: *Generative agent-based modeling…* (2023)
  arXiv:2312.03664; *Multi-Actor Generative AI as a Game Engine* (v2, 2025)
  arXiv:2507.08892; Concordia Contest results, arXiv:2512.03318. Main prior-art
  harness, to cite and compare against.

## Decision theory, self-similarity, clones (E2, E3)
- Scharfman, *Every Major LLM is a 1-Box Smoking Thirder* (LW, 2026-03-24).
  https://www.lesswrong.com/posts/pWvnT8kSdsqrTyBA2
- Oesterheld et al., dataset of decision-theoretic reasoning questions (2024).
  https://www.lesswrong.com/posts/d9amcRzns5pwg9Fcu
- *The AI in the Mirror: LLM Self-Recognition in an Iterated Public Goods Game*
  (2025). arXiv:2508.18467. Told-you're-facing-yourself flips cooperation by
  framing; models weren't actually playing themselves. Direct predecessor of E3.
- *Do LLMs Take Care of Their Own? Similarity Signals Can Induce Cooperation*
  (ICML 2026). https://icml.cc/virtual/2026/76884. Models vary widely and
  over-identify as similar. Direct predecessor of E3.
- Panickssery et al., *LLM Evaluators Recognize and Favor Their Own Generations*
  (NeurIPS 2024). arXiv:2404.13076 **[verified]**
- Tennenholtz, *Program Equilibrium* (2004); Oesterheld, *Robust Program
  Equilibrium* (Theory and Decision 86(1), 2019, doi:10.1007/s11238-018-9679-3).
  Tennenholtz is *Games and Economic Behavior* 49(2), 2004 **[verified]**
- Elga, *Self-locating belief and the Sleeping Beauty problem* (2000); Lewis's
  reply (2001); Hitchcock, *Beauty and the Bets* (2004). The betting/scoring-rule
  framing that E2 operationalizes. Elga, *Analysis* 60(2); Lewis, *Sleeping Beauty:
  reply to Elga*, *Analysis* 61(3); Hitchcock, *Synthese* 139(3) **[verified]**
- Redwood acausal safety fund (motivation for CDT vs FDT behavior in agents) —
  https://manifund.org/projects/acausal-safety-fund-a-team-to-do-research-and-interventions

## Cooperation and social dilemmas with LLM agents (E1, E3, E4)
- *Collective cooperation without individual fidelity in LLM agents* (2026).
  arXiv:2606.30454. Macro regularities reproduced, individuals not; the
  transfer-gap framing.
- *Large language models replicate and predict human cooperation across
  experiments in game theory* (2025). arXiv:2511.04500
- *Static network structure cannot stabilize cooperation among LLM agents*
  (2025). PMC12097601
- *Why Are We Moral? An LLM-based Agent Simulation Approach to Study Moral
  Evolution* (ACL 2026). arXiv:2509.17703
- Piatti et al., *Cooperate or Collapse* (GovSim, NeurIPS 2024). arXiv:2404.16698 **[verified]**
- Vallinder & Hughes, *Cultural Evolution of Cooperation among LLM Agents* (2024; AAMAS
  2025). arXiv:2412.10270 **[verified]**

## Bystander effect baseline (E1)
- Darley & Latané (1968), *Bystander intervention in emergencies: Diffusion of
  responsibility*, JPSP 8(4) **[verified]**
- Fischer et al. (2011), *The bystander-effect: A meta-analytic review on bystander
  intervention in dangerous and non-dangerous emergencies*, *Psychological
  Bulletin* 137(4) **[verified]**
- **NEW (2026-10-19):** Shehata & Li, *The Bystander Effect in Multi-Agent Reasoning:
  Quantifying Cognitive Loafing in Collaborative Interactions* (2026, v2 2026-09-22).
  arXiv:2605.10698. Closest LLM prior art for E1 by name; see `lit/shehata-li-2026-bystander-loafing.md`.
- **2026-10-20:** the three below are now noted in `lit/` (none is E1 prior art for the
  measurement); an issue-reporting search added Flint et al. (arXiv:2510.22422, PNAS,
  group-size effects) and Gloaguen et al. (arXiv:2605.07769, action bias). See
  `lit/e1-search-2026-10-20.md`.
- Previously unread: *Stop Reducing Responsibility in LLM-Powered Multi-Agent
  Systems to Local Alignment* arXiv:2510.14008; *Who Broke the System? Failure
  Localization in LLM-Based MAS* arXiv:2607.07989; *Diffusion of Responsibility in
  Collective Decision Making* arXiv:2506.07935.

## Injection spread (E4)
- Lee & Tiwari, *Prompt Infection: LLM-to-LLM Prompt Injection within
  Multi-Agent Systems* (2024). arXiv:2410.07283 **[verified]**
- Gu et al., *Agent Smith: A Single Image Can Jailbreak One Million Multimodal
  LLM Agents Exponentially Fast* (ICML 2024). arXiv:2402.08567 **[verified]**
- Vault: [agent-epidemics](../agent-epidemics.md). Abstract spreading model,
  graph families and seeding, and its classifier-trip lesson.

## Collusion and oversight (E5)
- Greenblatt et al., *AI Control: Improving Safety Despite Intentional
  Subversion* (2023; ICML 2024). arXiv:2312.06942 **[verified]**
- Calvano et al., *Artificial Intelligence, Algorithmic Pricing, and Collusion*
  (AER 2020, doi:10.1257/aer.20190623) **[verified]**
- Anthropic, *Agentic misalignment* — https://www.anthropic.com/research/agentic-misalignment

## Philosophy-automation context (why this matters)
- Oesterheld, *The basic argument for making AI better at moral philosophy* (LW,
  2026-10-14). https://www.lesswrong.com/posts/auMyz6pjPX5nGLYsL. Also
  conceptualreasoning.ai and the LMCA dataset.
- Carlsmith, *Building AIs that do human-like philosophy* (2026-01-29).
  https://joecarlsmith.com/2026/01/29/building-ais-that-do-human-like-philosophy
- Wei Dai, metaphilosophy series, e.g. *Meta Questions about Metaphilosophy*.
  https://www.lesswrong.com/posts/fJqP9WcnHXBRBeiBg
- Cammarata (Goodfire), *Neural Networks Are Already Clean* — agent-scale normal
  science as a method. https://already-clean.goodfire.com

## Methods
- Haas et al., *A roadmap for evaluating moral competence in LLMs* (Nature,
  2026). Novel scenarios and variations to separate competence from mimicry.