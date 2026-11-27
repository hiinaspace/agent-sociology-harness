# Phase 0 literature pass: status

Maintained by spare-cycles runs (see `projects/spare-cycles.md`, menu item A).
One note per paper in this folder. Evidence gate: `novelty.md` with the closest 3
prior works and a one-paragraph delta per experiment (E1–E5).

## Citation verification
2026-10-19: all 13 **[verify]** entries in `../reading-list.md` resolved by web
search (title, authors, venue/ID). None were wrong or fabricated. One small
correction: the similarity-signals paper is an ICML 2026 *workshop* poster
(Trustworthy AI for Good), arXiv:2608.12125.

## Status
| Paper | Exp | Status | Note |
|---|---|---|---|
| Shehata & Li 2026, Bystander Effect in Multi-Agent Reasoning (2605.10698) | E1 | noted | shehata-li-2026-bystander-loafing.md |
| Long & Teplica 2025, AI in the Mirror (2508.18467) | E3 | noted | long-teplica-2025-ai-in-the-mirror.md |
| Kundu et al. 2026, Similarity Signals (2608.12125) | E3 | noted | kundu-etal-2026-similarity-signals.md |
| Hu et al. 2025, Stop Reducing Responsibility… (2510.14008) | E1 | noted (position paper; cite in passing) | hu-etal-2025-responsibility-llm-mas.md |
| Xia et al. 2026, Who Broke the System? / AgentLocate (2607.07989) | E1, E5 | noted (post-hoc attribution, not prior art) | xia-etal-2026-agentlocate.md |
| Naumov & Tao 2025, Diffusion of Responsibility (2506.07935) | E1 | noted (formal definition; cite) | naumov-tao-2025-diffusion-of-responsibility.md |
| E1 agentic issue-reporting search (6 abstracts) | E1 | noted | e1-search-2026-10-20.md |
| Lee & Tiwari 2024, Prompt Infection (2410.07283) | E4 | noted (full text) | lee-tiwari-2024-prompt-infection.md |
| Gu et al. 2024, Agent Smith (2402.08567) | E4 | noted (§4+ second-hand) | gu-etal-2024-agent-smith.md |
| Greenblatt et al. 2024, AI Control (2312.06942) | E5 | noted (full text) | greenblatt-etal-2024-ai-control.md |
| everything else in reading-list.md | | unread | |

## Interim findings for novelty.md
- **E1** has new by-name prior art (Shehata & Li). It is a declared-consensus
  conformity test with one actor and no unowned anomaly, so E1's delta holds. The
  writeup must draw the distinction explicitly and should not use "bystander
  effect" in its title without qualification. 
- **E1 (2026-10-20):** the three unread candidates and an agentic
  issue-reporting search are done. No paper found that measures agents reporting
  an unowned anomaly, let alone vs N. Provisional closest three: Shehata & Li;
  Flint et al. (PNAS, group-size effects); Gloaguen et al. (action bias). Naumov &
  Tao give the formal definition. Prereg should code "silently fixed, didn't
  report" separately (see e1-search-2026-10-20.md). E1 is ready for its novelty row.
- **E3:** both predecessors manipulate only *claimed* similarity. Kundu et al.
  find models respond even to noise-grounded similarity scores. That strengthens
  E3's actual-vs-claimed contrast as the delta.

- **E2 (2026-10-20, from spare-cycles studio T1):** the charter's protocol claim
  holds numerically (per-session scoring → 1/3 correct; any per-experiment
  scoring → 1/2) but allocation identifies a (credence, decision-rule) *pair*,
  not a stance: halfer+EDT ≡ thirder+CDT under every protocol. That diagonal is
  the known Dutch-book-free pair (Hitchcock 2004 books CDT halfers; Briggs 2010
  books EDT thirders; Conitzer 2015 and Korzukhin 2020 contest it only in
  generalized setups). E2's prereg needs stated credence × trace-coded decision
  rule, a proper score for the budget split, and at least one per-experiment
  protocol, or the stale-thirder failure is invisible. Table, script and
  pointers: `projects/spare-cycles/notebook/2026-10-19-e2-scoring-map.md`.

- **E4 (2026-10-20):** both papers study adversarial self-replicating payloads
  (theft/jailbreak), with no benign misinformation, no topology comparison, and no
  identity/provenance/skeptic interventions (Prompt Infection's defenses are prompt
  formatting + tagging; Agent Smith's is a theoretical β ≤ 2γ condition). E4's delta
  holds on those three axes; the writeup must not claim first multi-agent spread
  study. Agent Smith §4 numbers are unverified second-hand.

- **E5 (2026-10-20, partial):** Greenblatt et al. is prior art for audits, upfront
  validation and signal jamming against *instructed* collusion (hand-built
  input/action signals, no training, no reward coupling). E5's delta must be
  *emergent* collusion under reward coupling α and an audit-rate vs α curve.
  Not yet searched: later control work on learned/emergent collusion or
  steganography; Calvano unread.

## Next papers (suggested order)
1. ~~E1 candidates + issue-reporting search~~ (done 2026-10-20)
2. ~~E4: Prompt Infection; Agent Smith~~ (done 2026-10-20)
3. E5: ~~Greenblatt et al. AI Control~~ (done 2026-10-20); Calvano et al.; search for emergent-collusion / learned-steganography follow-ups
4. E2: Scharfman LW post; Oesterheld dataset.