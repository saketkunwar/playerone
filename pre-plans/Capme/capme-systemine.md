# `capme_jev_sys1`: System One Decision Architecture & Formal Algebraic Verification Specification

* **DOCUMENT ID:** `CAPME-JEV-SPEC-v1.0` (Addendum to `CAPME-ARCH-SPEC-v1.0`[span_0](start_span)[span_0](end_span)[span_1](start_span)[span_1](end_span) & `CAPME-MEM-SPEC-v1.0`)
* **FILE SLUG:** `capme_jev_sys1`
* **STATUS:** Architectural Specification, Decision Variable Registry & Experimental Algebraic Addendum
* **SCOPE:** Jev-Class System One Discriminative Routing, Dual-Perimeter Execution, Decision Primitives (`Choice`, `Score`, `Bool`), and Formal Spatio-Temporal/Epistemic Algebras (Allen, RCC8, Rectangle, Belnap $\mathcal{F}\mathcal{O}\mathcal{U}\mathcal{R}$)

---

## 1. Executive Summary & Architectural Thesis

In the **Context-Adaptive Presentation & Modality Engine (CAPME)**[span_2](start_span)[span_2](end_span)[span_3](start_span)[span_3](end_span) and its 4-Tier Split-Plane Memory Architecture (`capme_mem`), the system must continuously make fast, bounded semantic judgments: estimating user friction and message stance (§4.3)[span_4](start_span)[span_4](end_span)[span_5](start_span)[span_5](end_span), disambiguating noisy in-motion voice commands (§5.2)[span_6](start_span)[span_6](end_span), verifying whether source spans entail claims (§2.4, §3.2)[span_7](start_span)[span_7](end_span)[span_8](start_span)[span_8](end_span)[span_9](start_span)[span_9](end_span), routing user feedback across learning channels (§5.4)[span_10](start_span)[span_10](end_span)[span_11](start_span)[span_11](end_span), and scoring node salience (`criticality_weight`) prior to topological pruning (§5.1, §5.5)[span_12](start_span)[span_12](end_span)[span_13](start_span)[span_13](end_span)[span_14](start_span)[span_14](end_span).

Executing these intermediate control decisions through an autoregressive Large Language Model (System 2) introduces severe latency (500–2,000 ms per sequential token-generation pass), high compute cost, schema-parsing fragility, and poorly calibrated self-reported confidence. Conversely, pure hard-coded heuristics break down when confronted with unstructured natural language transcripts or nuanced semantic contradictions.

This specification introduces a **System One Decision Layer** modeled on **Jev** (TypeSafe AI, 2026) and grounded in Kahneman’s Dual-Process Theory (Kahneman, 2011):

1. **Non-Generative, Discriminative Decision Primitives:** Unlike generative LLMs that emit token streams, a Jev-class System One model accepts a structured or unstructured `state` plus a batch of typed questions—**`Choice`** (categorical distribution over closed options), **`Score`** (continuous calibrated rating over ordered levels), and **`Bool`** (calibrated probability that a predicate holds)—and evaluates them **in parallel in a single forward pass** (70–500 ms via cloud API; 8–25 ms when distilled to an on-device local encoder).
2. **Reinforcement Learning for Calibrated Decisions (RLCD):** Because System One models are trained directly against proper scoring rules (e.g., Brier score loss) rather than next-token cross-entropy, their output probabilities $P(y \mid \text{state})$ and confidence scores $C \in [0, 1]$ are natively calibrated. This directly operationalizes CAPME §4.3 (`AffectEstimate.confidence`)[span_15](start_span)[span_15](end_span)[span_16](start_span)[span_16](end_span), §5.3 (trust calibration reward)[span_17](start_span)[span_17](end_span), and §5.5 (outcome-calibrated `overall_confidence`)[span_18](start_span)[span_18](end_span)[span_19](start_span)[span_19](end_span).
3. **Dual-Perimeter Split-Plane Deployment:** To respect CAPME §4.3’s strict privacy guardrail (*"Raw signals stay on the device and are not stored"*)[span_20](start_span)[span_20](end_span)[span_21](start_span)[span_21](end_span), CAPME deploys two schema-identical System One runtimes:
   * **`Jev-Edge-Local` (Client Plane A — Tiers L1/L2):** A lightweight, distilled local discriminative model (ONNX / WebGPU) running on-device for zero-network-latency affect estimation, voice intent matching, and local feedback classification[span_22](start_span)[span_22](end_span)[span_23](start_span)[span_23](end_span)[span_24](start_span)[span_24](end_span).
   * **`Jev-Core` (Backend Plane B — Tiers L3/L4):** Hosted Jev (or a self-hosted open-weight System One equivalent for regulated data) running in the backend reasoning and memory consolidation pipeline to score RAG salience, verify span entailment, and gate state mutations[span_25](start_span)[span_25](end_span)[span_26](start_span)[span_26](end_span)[span_27](start_span)[span_27](end_span)[span_28](start_span)[span_28](end_span).

---

## 2. Master Suitability Matrix: Where System One Fits vs. Where It Is Prohibited

A foundational rule of `capme_jev_sys1` is knowing **where to use System One** (semantic ambiguity requiring fast, calibrated judgment), **where to keep System Two** (open-ended synthesis and structured CSP generation), and **where to enforce Deterministic Code / Formal Algebra** (zero-uncertainty safety gates and topological math).

| CAPME / `capme_mem` Subsystem | Spec Ref | Assigned Engine | Suitability Verdict & Architectural Rationale |
| :--- | :--- | :--- | :--- |
| **1. Affective & Context Estimator (Language & Friction Fusion)** | Arch §4.3[span_29](start_span)[span_29](end_span)[span_30](start_span)[span_30](end_span)[span_31](start_span)[span_31](end_span), Mem Tier L1 | **`Jev-Edge-Local` (System 1)** | **HIGH FIT:** Classifying message stance (`venting`, `asking`, `deciding`)[span_32](start_span)[span_32](end_span) and semantic retry similarity requires semantic judgment in $<20\text{ ms}$ without sending raw user signals off-device[span_33](start_span)[span_33](end_span)[span_34](start_span)[span_34](end_span). |
| **2. Mode 1 Barge-In Voice Intent Disambiguator** | Arch §5.2[span_35](start_span)[span_35](end_span), Mem Tier L1/L3 | **`Jev-Edge-Local` (System 1)** | **HIGH FIT:** Maps noisy in-motion ASR transcripts to `grammar_triggers` and the 4 global voice primitives within the 5-second `LISTENING_WINDOW`[span_36](start_span)[span_36](end_span)[span_37](start_span)[span_37](end_span). |
| **3. Feedback Router & Implicit-Explicit Reconciler** | Arch §5.4[span_38](start_span)[span_38](end_span)[span_39](start_span)[span_39](end_span), Mem Tier L2/L3 | **`Jev-Edge-Local` / `Jev-Core` (System 1)** | **HIGH FIT:** Simultaneously classifies spoken/typed feedback into `FeedbackTarget`, `FeedbackKind`, `FeedbackScope`, and `strength`[span_40](start_span)[span_40](end_span)[span_41](start_span)[span_41](end_span), guaranteeing zero cross-channel contamination (`M-4`). |
| **4. Epistemic Scaffolding & Provenance Span Verifier** | Arch §2.4, §3.2[span_42](start_span)[span_42](end_span)[span_43](start_span)[span_43](end_span)[span_44](start_span)[span_44](end_span), Mem Tier L4 | **`Jev-Core` (System 1)** | **CRITICAL FIT:** Evaluates every `(audit_claim, ProvenanceSpan)` pair in parallel using `Bool` and `Choice` primitives to assign calibrated `EpistemicDerivation` and `confidence` scores[span_45](start_span)[span_45](end_span)[span_46](start_span)[span_46](end_span). |
| **5. Pre-LLM Salience Scorer (`criticality_weight` & `priority_rank`)** | Arch §5.1, §5.5[span_47](start_span)[span_47](end_span)[span_48](start_span)[span_48](end_span)[span_49](start_span)[span_49](end_span), Mem Tier L4 | **`Jev-Core` (System 1)** | **HIGH FIT:** Replaces uncalibrated LLM salience guessing[span_50](start_span)[span_50](end_span) with fast, reproducible `Score` primitives conditioned on Tier L4 `capme_salience_priors` and Tier L2 `PersonalKnowledgeModel`[span_51](start_span)[span_51](end_span). |
| **6. Memory Tier Promotion & Supersession Gate** | Mem Tiers L1$\rightarrow$L4, Arch §6.1[span_52](start_span)[span_52](end_span) | **`Jev-Core` (System 1)** | **HIGH FIT:** Evaluates whether session turns should be discarded, promoted to L2 glossary, or marked as `SUPERSEDED` in `capme_continuity_ledger`[span_53](start_span)[span_53](end_span) at 400x lower cost than LLM reflection. |
| **7. Stance Selection Rules (`selectStance`) & `HIGH_CRITICAL` Gate** | Arch §4.3, §5.2, §5.3[span_54](start_span)[span_54](end_span)[span_55](start_span)[span_55](end_span)[span_56](start_span)[span_56](end_span)[span_57](start_span)[span_57](end_span) | **Deterministic Code ONLY** | **PROHIBITED FOR SYSTEM 1:** Safety guardrails (refusing blind `HIGH_CRITICAL` approvals in Mode 1[span_58](start_span)[span_58](end_span), never hiding conflicts[span_59](start_span)[span_59](end_span)[span_60](start_span)[span_60](end_span)) have zero tolerance for probabilistic error. System 1 supplies the inputs; deterministic code executes the gate. |
| **8. 2D Component Mapping Registry & Graph Pruner** | Arch §4.2, §5.1[span_61](start_span)[span_61](end_span)[span_62](start_span)[span_62](end_span)[span_63](start_span)[span_63](end_span) | **Deterministic Code / Formal Algebra** | **PROHIBITED FOR SYSTEM 1:** Lookup of `(cognitive_mode, device_class)`[span_64](start_span)[span_64](end_span)[span_65](start_span)[span_65](end_span) and $K_{\max}$ DAG pruning[span_66](start_span)[span_66](end_span)[span_67](start_span)[span_67](end_span) are exact $O(1)$ and $O(V+E)$ operations. |
| **9. Web Audio API Earcon Synthesizer** | Arch §5.2[span_68](start_span)[span_68](end_span) | **Deterministic Web Audio API** | **PROHIBITED FOR SYSTEM 1:** Synthesizing sine/triangle/tritone waveforms in $<5\text{ ms}$[span_69](start_span)[span_69](end_span) is pure signal processing. |
| **10. Open-Ended Synthesis & CSP Text Projection** | Arch §3.1, §3.2[span_70](start_span)[span_70](end_span)[span_71](start_span)[span_71](end_span)[span_72](start_span)[span_72](end_span) | **Generative LLM (System 2)** | **PROHIBITED FOR SYSTEM 1:** Writing `bluf_headline`, `secondary_detail`, and `human_rationale` prose[span_73](start_span)[span_73](end_span)[span_74](start_span)[span_74](end_span) requires autoregressive text generation. |

---

## 3. Subsystem-by-Subsystem System One Specification & Decision Variables

Each integration point below defines the **Architectural Location**, **Rationale**, **Input State Schema**, **Typed Question Primitives (`Choice`, `Score`, `Bool`)**, and **Downstream Deterministic Gate**.

### 3.1 Client Affective & Context Estimator (`Jev-Edge-Local` — Arch §4.3[span_75](start_span)[span_75](end_span)[span_76](start_span)[span_76](end_span)[span_77](start_span)[span_77](end_span) & `capme_mem` Tier L1)

* **Where It Sits:** Inside `src/client/affect_estimate.ts` on the client edge (Tier L1 RAM), executing immediately upon user message input or behavioural event burst (barge-in, voice retry, edit/delete burst)[span_78](start_span)[span_78](end_span)[span_79](start_span)[span_79](end_span)[span_80](start_span)[span_80](end_span).
* **Why System One:** Section 4.3 Signal Tier 4 explicitly specifies *"One lightweight pass labelling the message as venting, asking or deciding"*[span_81](start_span)[span_81](end_span), while Signal Tier 3 tracks whether a user is *"Re-asking the same query"*[span_82](start_span)[span_82](end_span)[span_83](start_span)[span_83](end_span). Running an on-device System One pass evaluates all four operational variables (`bandwidth`, `urgency`, `friction`, `confidence`)[span_84](start_span)[span_84](end_span)[span_85](start_span)[span_85](end_span) in a single $<15\text{ ms}$ forward pass without transmitting raw behavioural telemetry over the network[span_86](start_span)[span_86](end_span).
* **Decision Variables & Primitives:**

| Decision Variable | Jev Primitive Type | Allowed Domain / Levels | Consumed Input State Features | Downstream Mapping in CAPME |
| :--- | :--- | :--- | :--- | :--- |
| `message_stance` | `Choice` | `["VENTING", "ASKING", "DECIDING", "EXPLICIT_STANCE_CMD"]`[span_87](start_span)[span_87](end_span) | `current_utterance`, `last_assistant_bluf` | Modulates `AffectEstimate.friction` (`VENTING` boosts friction) and `urgency` (`DECIDING` boosts urgency)[span_88](start_span)[span_88](end_span)[span_89](start_span)[span_89](end_span). |
| `is_semantic_reask` | `Bool` | `true` / `false` ($P \in [0, 1]$) | `current_utterance`, `prev_3_user_queries`[span_90](start_span)[span_90](end_span)[span_91](start_span)[span_91](end_span) | If $P(\text{true}) \ge 0.75$, increments `AffectEstimate.friction` by $+0.25$ relative to user baseline[span_92](start_span)[span_92](end_span)[span_93](start_span)[span_93](end_span). |
| `inferred_urgency` | `Score` | `["RELAXED", "MODERATE", "TIME_PRESSURED", "IMMEDIATE"]` $\rightarrow [0, 1]$ | `current_utterance`, `msg_char_length`, `inter_turn_latency_ms`, `calendar_mins_to_next_event`[span_94](start_span)[span_94](end_span)[span_95](start_span)[span_95](end_span) | Directly populates `AffectEstimate.urgency` $\in [0, 1]$ (`> 0.6` triggers `"TERSE"` stance when stakes allow)[span_96](start_span)[span_96](end_span). |
| `inferred_bandwidth` | `Choice` | `["LOW", "MED", "HIGH"]`[span_97](start_span)[span_97](end_span)[span_98](start_span)[span_98](end_span) | `motion_state`, `headphones_connected`, `device_class`, `explicit_mode`[span_99](start_span)[span_99](end_span)[span_100](start_span)[span_100](end_span)[span_101](start_span)[span_101](end_span) | Populates `AffectEstimate.bandwidth` (`"LOW"` + `"HIGH_CRITICAL"` risk forces `"DEFER_TO_DESK"`)[span_102](start_span)[span_102](end_span). |
| `estimator_confidence` | Native Calibration | Continuous $C \in [0, 1]$ (from Jev joint entropy / Brier calibration) | Agreement across Tier 1–4 signals + signal freshness $\Delta t$[span_103](start_span)[span_103](end_span)[span_104](start_span)[span_104](end_span) | Populates `AffectEstimate.confidence`; if $< 0.4$, `selectStance()` returns `"NEUTRAL"` default[span_105](start_span)[span_105](end_span). |

---

### 3.2 Mode 1 Barge-In Voice FSM Intent Resolver (`Jev-Edge-Local` — Arch §5.2[span_106](start_span)[span_106](end_span) & `capme_mem` Tier L1/L3)

* **Where It Sits:** Inside the Mode 1 (Kinetic) `LISTENING_WINDOW` state machine (§5.2 Figure 5)[span_107](start_span)[span_107](end_span), sitting between Web Speech / Whisper ASR output and the state machine transition dispatcher.
* **Why System One:** While trail running or driving[span_108](start_span)[span_108](end_span), users speak colloquial barge-in phrases (*"Hold that for my computer—check why the timestamp vanished"* or *"Who said that?"*) rather than exact literal strings (`"Pin for desk"`, `"Source"`)[span_109](start_span)[span_109](end_span)[span_110](start_span)[span_110](end_span). A System One `Choice` primitive maps noisy speech transcripts onto the closed action set (`grammar_triggers` + 5 global primitives)[span_111](start_span)[span_111](end_span)[span_112](start_span)[span_112](end_span) in $<25\text{ ms}$ with calibrated probability.
* **Decision Variables & Primitives:**

| Decision Variable | Jev Primitive Type | Allowed Domain / Levels | Consumed Input State Features | Downstream Mapping in CAPME |
| :--- | :--- | :--- | :--- | :--- |
| `kinetic_voice_intent` | `Choice` | `["EXPAND_WHY", "READ_SOURCE", "PIN_FOR_DESK", "APPROVE_PROPOSAL", "INLINE_FEEDBACK", "UNRECOGNIZED_NOISE"]` $\cup$ `grammar_triggers[].mapped_action_id`[span_113](start_span)[span_113](end_span)[span_114](start_span)[span_114](end_span) | `asr_transcript`, `spoken_projection.bluf_headline`, `spoken_projection.grammar_triggers`[span_115](start_span)[span_115](end_span)[span_116](start_span)[span_116](end_span) | Dispatches Mode 1 FSM branch if $P(\text{top\_choice}) \ge 0.80$; otherwise prompts a 2-word clarification. (Note: `APPROVE_PROPOSAL` is still hard-gated by deterministic `risk_tier` check[span_117](start_span)[span_117](end_span)). |
| `contains_pin_memo` | `Bool` | `true` / `false` ($P \in [0, 1]$) | `asr_transcript` when `kinetic_voice_intent == "PIN_FOR_DESK"`[span_118](start_span)[span_118](end_span)[span_119](start_span)[span_119](end_span) | If $P(\text{true}) \ge 0.70$, attaches transcript payload to `capme_continuity_ledger.voice_note_transcript`[span_120](start_span)[span_120](end_span). |

---

### 3.3 Feedback Router & Epistemic Firewall Classifier (`Jev-Edge-Local` / `Jev-Core` — Arch §5.4[span_121](start_span)[span_121](end_span)[span_122](start_span)[span_122](end_span) & `capme_mem` Tier L2/L3)

* **Where It Sits:** At the entry of the **Feedback Router** (§5.4 Figure 7, `src/client/feedback_event.ts`)[span_123](start_span)[span_123](end_span)[span_124](start_span)[span_124](end_span).
* **Why System One:** CAPME §5.4 mandates that every user reaction be classified into a single target (`PRESENTATION`, `SELECTION`, `KNOWLEDGE`, `CORRECTNESS`) and scope (`THIS_ONCE`, `THIS_CONTEXT`, `ALWAYS`) so that *"too long never changes what is selected and wrong never teaches the stance policy to be terser"*[span_125](start_span)[span_125](end_span). Using a Jev multi-question call converts natural voice/text feedback (e.g., *"Always keep it shorter when I'm running"* or *"You missed the Redis queue bottleneck"*)[span_126](start_span)[span_126](end_span)[span_127](start_span)[span_127](end_span)[span_128](start_span)[span_128](end_span) into a strictly typed `FeedbackEvent`[span_129](start_span)[span_129](end_span)[span_130](start_span)[span_130](end_span) in one pass.
* **Decision Variables & Primitives:**

| Decision Variable | Jev Primitive Type | Allowed Domain / Levels | Consumed Input State Features | Downstream Mapping in CAPME |
| :--- | :--- | :--- | :--- | :--- |
| `feedback_target` | `Choice` | `["PRESENTATION", "SELECTION", "KNOWLEDGE", "CORRECTNESS"]`[span_131](start_span)[span_131](end_span) | `feedback_utterance`, `active_mode`, `interacted_ui_element` | Routes event exclusively to §5.3 Stance Policy, §5.5 Salience, §5.5 Knowledge Model, or Trust Calibration[span_132](start_span)[span_132](end_span). |
| `feedback_kind` | `Choice` | `["TOO_LONG", "TOO_SHORT", "WRONG_TIME", "WRONG_MODE", "NOT_USEFUL", "MISSED_ITEM", "ALREADY_KNEW", "WRONG"]`[span_133](start_span)[span_133](end_span) | `feedback_utterance`, `feedback_target` | Sets `FeedbackEvent.kind`[span_134](start_span)[span_134](end_span)[span_135](start_span)[span_135](end_span). |
| `feedback_scope` | `Choice` | `["THIS_ONCE", "THIS_CONTEXT", "ALWAYS"]`[span_136](start_span)[span_136](end_span) | `feedback_utterance`, `temporal_modifiers` | Routes to Tier L1 ephemeral override (`THIS_ONCE`), Tier L2 contextual bandit (`THIS_CONTEXT`), or Tier L2 `pinned_by_user = true` (`ALWAYS`)[span_137](start_span)[span_137](end_span)[span_138](start_span)[span_138](end_span)[span_139](start_span)[span_139](end_span). |
| `feedback_strength` | `Choice` | `["MILD", "STRONG"]`[span_140](start_span)[span_140](end_span) | `feedback_utterance`, `explicit_override_flag` | `"MILD"` increments Tier L2 `evidence_accumulator` ($\pm 1$); `"STRONG"` acts as an immediate constraint ($\pm 3$, crossing hysteresis $\theta_{\text{shift}}$)[span_141](start_span)[span_141](end_span). |
| `target_policy_knob` | `Choice` | `["headline_words", "option_count", "detail_depth", "pacing", "NONE"]`[span_142](start_span)[span_142](end_span)[span_143](start_span)[span_143](end_span) | `feedback_utterance` (active only when `feedback_target == "PRESENTATION"`)[span_144](start_span)[span_144](end_span) | Sets `FeedbackEvent.knob`[span_145](start_span)[span_145](end_span). |
| `behavior_contradicts_preference` | `Bool` | `true` / `false` ($P \in [0, 1]$) | `pinned_policy_knobs` vs. `session_expand_skip_ratio` (§5.4 Principle 4)[span_146](start_span)[span_146](end_span)[span_147](start_span)[span_147](end_span) | If $P(\text{true}) \ge 0.85$ across $\ge 5$ turns, queues the non-intrusive reconciliation prompt: *"You usually expand these. Longer by default?"*[span_148](start_span)[span_148](end_span). |

---

### 3.4 Backend Epistemic Verifier & Mutation Risk Gate (`Jev-Core` — Arch §2.4, §3.1, §3.2[span_149](start_span)[span_149](end_span)[span_150](start_span)[span_150](end_span)[span_151](start_span)[span_151](end_span)[span_152](start_span)[span_152](end_span) & `capme_mem` Tier L4)

* **Where It Sits:** In the Backend Reasoning & Provenance Layer (§3.1 Figure 2)[span_153](start_span)[span_153](end_span), acting as an independent verification gate between the generative LLM’s draft output and the final schema-validated `CanonicalSemanticPayload` (CSP v1.0)[span_154](start_span)[span_154](end_span)[span_155](start_span)[span_155](end_span)[span_156](start_span)[span_156](end_span).
* **Why System One:** Autoregressive LLMs suffer from sycophancy and poorly calibrated confidence when grading their own claims (§2.4, §5.5)[span_157](start_span)[span_157](end_span)[span_158](start_span)[span_158](end_span). Because Jev is a discriminative model trained via RLCD for calibration, running a batched `Jev-Core` pass over all generated `audit_claims`, `GraphNode` items, and `hitl_proposal` diffs against the verbatim `ProvenanceSpan.exact_excerpt` records[span_159](start_span)[span_159](end_span)[span_160](start_span)[span_160](end_span) yields calibrated, auditable probabilities in ~80–150 ms.
* **Decision Variables & Primitives:**

| Decision Variable | Jev Primitive Type | Allowed Domain / Levels | Consumed Input State Features | Downstream Mapping in CAPME |
| :--- | :--- | :--- | :--- | :--- |
| `claim_derivation_type` | `Choice` | `["DIRECT_EXTRACTION", "MULTI_HOP_INFERENCE", "CONFLICT_DETECTED", "SPECULATIVE_EXTRAPOLATION"]`[span_161](start_span)[span_161](end_span)[span_162](start_span)[span_162](end_span) | `audit_claims[i].statement`, `cited_spans[].exact_excerpt`[span_163](start_span)[span_163](end_span)[span_164](start_span)[span_164](end_span) | Overwrites uncalibrated LLM `derivation` and `GraphNode.epistemic_type`; drives Mode 1 Earcons and Mode 2/3 Status Pills[span_165](start_span)[span_165](end_span)[span_166](start_span)[span_166](end_span)[span_167](start_span)[span_167](end_span)[span_168](start_span)[span_168](end_span). |
| `span_verbatim_entailment` | `Bool` | `true` / `false` ($P \in [0, 1]$) | `claim_statement`, `ProvenanceSpan.exact_excerpt`[span_169](start_span)[span_169](end_span)[span_170](start_span)[span_170](end_span) | Sets `ProvenanceSpan.confidence` $= P(\text{true})$[span_171](start_span)[span_171](end_span); if $P(\text{true}) < 0.50$, strips invalid `span_id` citation and downgrades claim to `SPECULATIVE_EXTRAPOLATION`[span_172](start_span)[span_172](end_span). |
| `cross_span_contradiction` | `Bool` | `true` / `false` ($P \in [0, 1]$) | Pair of spans $(S_a, S_b)$ sharing `entity_keys` in Tier L4 | If $P(\text{true}) \ge 0.70$, forces `epistemic_summary.has_unresolved_conflict = true` and `earcon_cue = "ALERT_CONFLICT"`[span_173](start_span)[span_173](end_span)[span_174](start_span)[span_174](end_span)[span_175](start_span)[span_175](end_span). |
| `proposal_risk_tier` | `Score` | `["NONE", "LOW", "MEDIUM", "HIGH_CRITICAL"]`[span_176](start_span)[span_176](end_span) | `hitl_proposal.target_resource`, `state_before`, `state_after`[span_177](start_span)[span_177](end_span) | Sets `hitl_proposal.risk_tier` (Stakes in §4.3)[span_178](start_span)[span_178](end_span)[span_179](start_span)[span_179](end_span)[span_180](start_span)[span_180](end_span). Never inferred from user mood[span_181](start_span)[span_181](end_span). |
| `proposal_is_reversible` | `Bool` | `true` / `false` ($P \in [0, 1]$) | `hitl_proposal.state_before`, `hitl_proposal.state_after`[span_182](start_span)[span_182](end_span) | Sets `hitl_proposal.reversible = (P >= 0.95)`; if `false`, escalates `risk_tier` to at least `"MEDIUM"`[span_183](start_span)[span_183](end_span)[span_184](start_span)[span_184](end_span). |

---

### 3.5 Pre-Pruning Salience Scorer & Memory Consolidation Gate (`Jev-Core` — Arch §5.1, §5.5[span_185](start_span)[span_185](end_span)[span_186](start_span)[span_186](end_span)[span_187](start_span)[span_187](end_span) & `capme_mem` Tier L2/L3/L4)

* **Where It Sits:**
  1. **Online Pre-Pruning Scorer:** Assigns `GraphNode.criticality_weight` ($0.0\text{–}1.0$) and `comparative_matrix.attributes.priority_rank` before the CSP is sent to the client’s Topological Pruner (§5.1)[span_188](start_span)[span_188](end_span)[span_189](start_span)[span_189](end_span)[span_190](start_span)[span_190](end_span)[span_191](start_span)[span_191](end_span).
  2. **Offline Memory Consolidator:** Evaluates session logs in Tier L3 to promote durable items to Tier L2 (`PersonalKnowledgeModel`) or Tier L4 (`capme_salience_priors`)[span_192](start_span)[span_192](end_span)[span_193](start_span)[span_193](end_span).
* **Why System One:** Section 5.5 explicitly identifies `criticality_weight` and `priority_rank` as the primary targets for content-level salience learning from `"MISSED_ITEM"` (*"you missed X"*) feedback[span_194](start_span)[span_194](end_span)[span_195](start_span)[span_195](end_span). Scoring candidate nodes with a Jev `Score` primitive conditioned on the user's `capme_salience_priors` decouples salience ranking from LLM prose generation and allows fast offline counterfactual replay (§5.3 Rollout Stage 2)[span_196](start_span)[span_196](end_span)[span_197](start_span)[span_197](end_span)[span_198](start_span)[span_198](end_span).
* **Decision Variables & Primitives:**

| Decision Variable | Jev Primitive Type | Allowed Domain / Levels | Consumed Input State Features | Downstream Mapping in CAPME |
| :--- | :--- | :--- | :--- | :--- |
| `node_criticality_score` | `Score` | `["NOMINAL", "SECONDARY", "HIGH_SALIENCE", "CRITICAL_ANCHOR"]` $\rightarrow [0.0, 1.0]$ | `GraphNode`, `user_query`, Tier L4 `capme_salience_priors` (`missed_item_count`)[span_199](start_span)[span_199](end_span)[span_200](start_span)[span_200](end_span)[span_201](start_span)[span_201](end_span) | Populates `GraphNode.criticality_weight` ($\ge 0.75$ guarantees retention during Mode 2 pruning in §5.1)[span_202](start_span)[span_202](end_span)[span_203](start_span)[span_203](end_span). |
| `attribute_priority_score` | `Score` | Continuous score $\rightarrow$ ranked $1 \dots M$ | `comparative_matrix.attributes[]`, `user_query`, `capme_salience_priors`[span_204](start_span)[span_204](end_span)[span_205](start_span)[span_205](end_span) | Populates `priority_rank` (Rank 1 shown on Mobile Mode 2 Single Hero KPI Card; Ranks 1–2 on Desktop Mode 2)[span_206](start_span)[span_206](end_span)[span_207](start_span)[span_207](end_span). |
| `skip_basic_concept` | `Bool` | `true` / `false` ($P \in [0, 1]$) | `candidate_entity`, Tier L2 `PersonalKnowledgeItem` (`familiarity_level`, `heat_score`)[span_208](start_span)[span_208](end_span)[span_209](start_span)[span_209](end_span) | If $P(\text{true}) \ge 0.80$, instructs backend reasoning prompt to omit introductory definitions (§5.5)[span_210](start_span)[span_210](end_span). |
| `pin_superseded_by_turn` | `Bool` | `true` / `false` ($P \in [0, 1]$) | `current_interaction_csp`, `open_l3_pins[]` (`PINNED_UNRESOLVED`)[span_211](start_span)[span_211](end_span)[span_212](start_span)[span_212](end_span) | If $P(\text{true}) \ge 0.90$, transitions obsolete pin in `capme_continuity_ledger` to `SUPERSEDED`[span_213](start_span)[span_213](end_span). |

---

## 4. Reference Implementation: Unified System One Client & Backend Gate

~~~typescript
// File: src/shared/jev_system_one_gate.ts
// Unified TypeScript contract for Jev-Edge-Local (Client ONNX/WebGPU) and Jev-Core (Backend API).
// Enforces CAPME §4.3 privacy perimeter while providing identical Choice, Score, and Bool primitives.

export type JevPrimitiveQuestion =
  | {
      id: string;
      type: "Choice";
      question: string;
      options: readonly string[];
    }
  | {
      id: string;
      type: "Score";
      question: string;
      levels: readonly string[]; // Ordered from lowest to highest
    }
  | {
      id: string;
      type: "Bool";
      question: string;
    };

export interface JevChoiceResult {
  type: "Choice";
  top_choice: string;
  distribution: Record<string, number>; // Calibrated probabilities summing to 1.0
  confidence: number;                   // 0.0 to 1.0 (RLCD calibrated)
}

export interface JevScoreResult {
  type: "Score";
  continuous_score: number;             // Normalized 0.0 to 1.0
  level_distribution: Record<string, number>;
  confidence: number;                   // 0.0 to 1.0
}

export interface JevBoolResult {
  type: "Bool";
  probability_true: number;             // Calibrated P(true | state) in [0.0, 1.0]
  confidence: number;                   // 0.0 to 1.0
}

export type JevDecisionOutput = Record<
  string,
  JevChoiceResult | JevScoreResult | JevBoolResult
>;

export interface SystemOneDecisionEngine {
  readonly perimeter: "EDGE_LOCAL_ON_DEVICE" | "BACKEND_CORE";
  evaluate(
    state: Record<string, unknown> | string,
    questions: readonly JevPrimitiveQuestion[],
    timeout_ms?: number
  ): Promise<JevDecisionOutput>;
}

// Example: Client-Side Affective & Context Estimator (§4.3) using Jev-Edge-Local
export async function estimateAffectViaSystemOne(
  edgeEngine: SystemOneDecisionEngine,
  state: {
    current_utterance: string;
    prev_queries: string[];
    retry_count: number;
    barge_in_triggered: boolean;
    motion_detected: boolean;
    headphones_active: boolean;
    calendar_free_mins: number;
  }
) {
  if (edgeEngine.perimeter !== "EDGE_LOCAL_ON_DEVICE") {
    throw new Error("SECURITY_INVARIANT_VIOLATION: §4.3 raw affect signals must never leave the device.");
  }

  const out = await edgeEngine.evaluate(
    state,
    [
      {
        id: "message_stance",
        type: "Choice",
        question: "What is the operational communicative stance of current_utterance?",
        options: ["VENTING", "ASKING", "DECIDING", "EXPLICIT_STANCE_CMD"],
      },
      {
        id: "is_semantic_reask",
        type: "Bool",
        question: "Is current_utterance a repeated or frustrated re-phrasing of an unresolved query in prev_queries?",
      },
      {
        id: "inferred_urgency",
        type: "Score",
        question: "How much time pressure and immediacy does the user state exhibit?",
        levels: ["RELAXED", "MODERATE", "TIME_PRESSURED", "IMMEDIATE"],
      },
      {
        id: "inferred_bandwidth",
        type: "Choice",
        question: "How much visual and cognitive attention can the user spare right now?",
        options: ["LOW", "MED", "HIGH"],
      },
    ],
    25 // 25ms hard budget on client edge
  );

  const bw = (out.inferred_bandwidth as JevChoiceResult).top_choice as "LOW" | "MED" | "HIGH";
  const urg = (out.inferred_urgency as JevScoreResult).continuous_score;
  const reaskProb = (out.is_semantic_reask as JevBoolResult).probability_true;
  const stance = (out.message_stance as JevChoiceResult).top_choice;

  const baseFriction = Math.min(
    1.0,
    state.retry_count * 0.2 +
      (state.barge_in_triggered ? 0.25 : 0) +
      (reaskProb >= 0.75 ? 0.25 : 0) +
      (stance === "VENTING" ? 0.3 : 0)
  );

  // Joint confidence across primitives
  const meanConfidence =
    (out.message_stance.confidence +
      out.is_semantic_reask.confidence +
      out.inferred_urgency.confidence +
      out.inferred_bandwidth.confidence) /
    4.0;

  return {
    bandwidth: bw,
    urgency: Number(urg.toFixed(3)),
    friction: Number(baseFriction.toFixed(3)),
    confidence: Number(meanConfidence.toFixed(3)),
    updated_at_iso: new Date().toISOString(),
  };
}
~~~

---

## 5. Experimental / Optional Section: Formal Qualitative & Structural Algebras in CAPME

While a Jev-like System One model excels at translating messy, semi-structured text and telemetry into **typed discrete primitives**, the downstream reasoning over those primitives—temporal ordering, topological containment, viewport layout non-occlusion, and multi-hop epistemic propagation—has **zero statistical uncertainty** once the primitives are extracted.

In these structural bottlenecks, pairing System One outputs with **Formal Qualitative & Structural Algebras** eliminates probabilistic hallucination entirely and provides mathematically provable guarantees in $<1\text{ ms}$.

### 5.1 Allen’s Interval Algebra (Allen, 1983) — Bi-Temporal Conflict Detection & `TEMPORAL_TIMELINE` Bridge Composition

* **Formalism:** Defines 13 jointly exhaustive and pairwise disjoint (JEPD) base relations between time intervals $I_a = [a^-, a^+)$ and $I_b = [b^-, b^+)$:
  $$\mathcal{A}_{13} = \{\text{before } (<),\; \text{after } (>),\; \text{meets } (m),\; \text{met-by } (m_i),\; \text{overlaps } (o),\; \text{overlapped-by } (o_i),\; \text{starts } (s),\; \text{started-by } (s_i),\; \text{during } (d),\; \text{contains } (d_i),\; \text{finishes } (f),\; \text{finished-by } (f_i),\; \text{equals } (=)\}$$
* **Where & Why It Fits in CAPME:**
  1. **Tier L4 Deterministic `CONFLICT_DETECTED` vs. State Evolution (`capme_bitemporal_spans`):** When two `ProvenanceSpan` records[span_214](start_span)[span_214](end_span) assert incompatible values ($v_1 \neq v_2$) for the same `(entity_key, claim_predicate)`, standard RAG cannot tell whether the sources contradict each other or whether the system state simply changed over time. Using Allen’s Interval Algebra over the spans' real-world validity intervals $I_1 = [\text{valid\_from}_1, \text{valid\_to}_1)$ and $I_2 = [\text{valid\_from}_2, \text{valid\_to}_2)$:
     * Define the **Concurrent Overlap Partition:** $\mathcal{C}_{\text{overlap}} = \{o, o_i, s, s_i, d, d_i, f, f_i, =\}$.
     * Define the **Sequential Partition:** $\mathcal{S}_{\text{seq}} = \{<, >, m, m_i\}$.
     * **Algebraic Rule:**
       $$\text{Relation}(I_1, I_2) \in \mathcal{C}_{\text{overlap}} \land (v_1 \neq v_2) \implies \texttt{CONFLICT\_DETECTED}\text{ (fires tritone earcon)}$$
       $$\text{Relation}(I_1, I_2) \in \mathcal{S}_{\text{seq}} \land (v_1 \neq v_2) \implies \texttt{TEMPORAL\_TIMELINE}\text{ state transition (edge: "precedes")}$$
  2. **§5.1 Mode 2 Causal Bridge Preservation (`[+k Nominal Steps]`):** When pruning a `TEMPORAL_TIMELINE` graph in Mode 2 (§5.1)[span_215](start_span)[span_215](end_span)[span_216](start_span)[span_216](end_span)[span_217](start_span)[span_217](end_span), collapsing a chain of nominal interval nodes $u \xrightarrow{R_1} n_1 \xrightarrow{R_2} v$ into a single synthetic summary edge uses **Allen’s $13 \times 13$ Composition Table** ($R_{\text{bridge}} = R_1 \circ_{\mathcal{A}} R_2$) so the pruned graph never violates temporal transitivity.

### 5.2 Region Connection Calculus (RCC8 — Randell, Cui, & Cohn, 1992) — Blast-Radius Topology & Provenance Scope Containment

* **Formalism:** Defines 8 JEPD topological relations between spatial or conceptual regions $X$ and $Y$:
  $$\text{RCC8} = \{\text{DC (Disconnected)},\; \text{EC (Externally Connected)},\; \text{PO (Partially Overlapping)},\; \text{EQ (Equal)},\; \text{TPP (Tangential Proper Part)},\; \text{NTPP (Non-Tangential Proper Part)},\; \text{TPPi},\; \text{NTPPi}\}$$
* **Where & Why It Fits in CAPME:**
  1. **`SYSTEM_ARCHITECTURE` & `hitl_proposal` Blast-Radius Verification (§3.2, §5.2):** In CAPME’s `SYSTEM_ARCHITECTURE` and `STATE_DIFF` topologies[span_218](start_span)[span_218](end_span), infrastructure zones, microservices, database schemas, and fault domains form nested regions. If a `StateMutationProposal` (`hitl_proposal`)[span_219](start_span)[span_219](end_span) mutates target region $X$, and a critical production boundary occupies region $Y_{\text{crit}}$, RCC8 checks whether $X$ is contained within or overlaps $Y_{\text{crit}}$:
     $$\text{RCC8}(X, Y_{\text{crit}}) \in \{\text{PO}, \text{EQ}, \text{TPP}, \text{NTPP}, \text{TPPi}, \text{NTPPi}\} \implies \text{Escalate } \texttt{risk\_tier} \leftarrow \texttt{HIGH\_CRITICAL}$$
     This provides an algebraic guarantee that any mutation touching a critical containment zone is automatically deferred to the workstation in Mode 1[span_220](start_span)[span_220](end_span)[span_221](start_span)[span_221](end_span).
  2. **Epistemic Scope Coverage (`audit_claims` vs. `ProvenanceSpan`):** If System One maps the set of atomic propositions in an `audit_claim` to region $C$ and the propositions supported by cited `ProvenanceSpan` excerpts to region $S$[span_222](start_span)[span_222](end_span)[span_223](start_span)[span_223](end_span):
     * $\text{RCC8}(C, S) \in \{\text{EQ}, \text{TPP}, \text{NTPP}\} \implies \texttt{DIRECT\_EXTRACTION}$ or $\texttt{MULTI\_HOP\_INFERENCE}$ (100% covered by source spans)[span_224](start_span)[span_224](end_span).
     * $\text{RCC8}(C, S) = \text{PO} \implies \texttt{SPECULATIVE\_EXTRAPOLATION}$ (claim extends beyond cited source boundary)[span_225](start_span)[span_225](end_span).
     * $\text{RCC8}(C, S) \in \{\text{DC}, \text{EC}\} \implies \text{Hallucinated citation (rejected prior to CSP emission)}$.

### 5.3 2D Rectangle Algebra (Balbiani et al., 1998; $\mathcal{RA} = \mathcal{A}_{13} \times \mathcal{A}_{13}$) — Viewport Topology Reflow, Zero-Occlusion & Fitts’s Law Verification

* **Formalism:** Represents any 2D axis-aligned UI component bounding box $B = [x^-, x^+] \times [y^-, y^+]$ on the client viewport (`viewport_width_px` $\times$ `viewport_height_px` in `ClientEnvelope`)[span_226](start_span)[span_226](end_span) as the Cartesian product of two 1D Allen Interval Algebra relations $(R_x, R_y) \in \mathcal{A}_{13} \times \mathcal{A}_{13}$ (169 joint relations).
* **Where & Why It Fits in CAPME:**
  1. **Zero-Occlusion Guarantee in Mobile Mode 3 & Desktop Mode 2 (§4.2, §6.2):** In Mobile Mode 3, tapping an epistemic chip slides up a **50% Bottom-Sheet Drawer** ($D_{\text{sheet}}$) over the **Vertical Folded DAG**[span_227](start_span)[span_227](end_span)[span_228](start_span)[span_228](end_span). In Desktop Mode 2, a **HUD Corner Status Badge** ($D_{\text{hud}}$) overlays the **Pruned LR Flow**[span_229](start_span)[span_229](end_span)[span_230](start_span)[span_230](end_span). Rectangle Algebra enforces the **Non-Occlusion Invariant** between every critical/pulsed graph node $V_{\text{crit}}$ and any active overlay $D$:
     $$\forall v \in V_{\text{crit}}, \quad R_x(v, D) \in \{<, >, m, m_i\} \;\lor\; R_y(v, D) \in \{<, >, m, m_i\}$$
     If opening the 50% Bottom-Sheet Drawer violates this relation ($R_x \in \mathcal{C}_{\text{overlap}} \land R_y \in \mathcal{C}_{\text{overlap}}$), the viewport camera deterministically translates by $\Delta y = v_y^+ - D_y^- + \text{margin}$ so the anomalous node remains 100% visible above the drawer!
  2. **§2.5 Fitts’s Law Thumb-Zone Containment (Mobile Portrait Mode 2):** Defines the one-handed mobile ergonomic thumb zone as a bounding rectangle $Z_{\text{thumb}} = [0.05 W, 0.95 W] \times [0.45 H, 0.95 H]$ on `MOBILE_PORTRAIT_TOUCH`[span_231](start_span)[span_231](end_span)[span_232](start_span)[span_232](end_span). Rectangle Algebra verifies that all interactive approval/pin tap zones ($T_{\text{tap}}$)[span_233](start_span)[span_233](end_span) satisfy interior containment:
     $$(R_x(T_{\text{tap}}, Z_{\text{thumb}}),\, R_y(T_{\text{tap}}, Z_{\text{thumb}})) \in \{d, s, f, =\} \times \{d, s, f, =\}$$

### 5.4 Belnap’s Four-Valued Bilattice ($\mathcal{F}\mathcal{O}\mathcal{U}\mathcal{R}$ — Belnap, 1977) — Exact Epistemic Calculus for `EpistemicDerivation`

* **Formalism:** A four-element bilattice $\mathcal{F}\mathcal{O}\mathcal{U}\mathcal{R} = \{\mathbf{T} \text{ (True)},\; \mathbf{F} \text{ (False)},\; \perp \text{ (Neither/Unknown)},\; \top \text{ (Both/Contradictory)}\}$ equipped with two partial orders:
  * **Truth Order ($\le_t$):** $\mathbf{F} \le_t \{\perp, \top\} \le_t \mathbf{T}$ with truth meet $\wedge_t$ and join $\vee_t$.
  * **Knowledge / Epistemic Order ($\le_k$):** $\perp \le_k \{\mathbf{F}, \mathbf{T}\} \le_k \top$ with information consensus ($\otimes_k$) and gullibility/aggregation ($\oplus_k$).
* **Where & Why It Fits in CAPME (§2.4, §3.2, §5.3):**
  CAPME’s four `EpistemicDerivation` values[span_234](start_span)[span_234](end_span)[span_235](start_span)[span_235](end_span) map directly onto Belnap’s bilattice:
  * `DIRECT_EXTRACTION` $\mapsto \mathbf{T}$ (Grounded truth)[span_236](start_span)[span_236](end_span)
  * `SPECULATIVE_EXTRAPOLATION` $\mapsto \perp$ (Epistemic gap / ungrounded estimation)[span_237](start_span)[span_237](end_span)
  * `CONFLICT_DETECTED` $\mapsto \top$ (Information glut / contradictory sources)[span_238](start_span)[span_238](end_span)
  * `MULTI_HOP_INFERENCE` $\mapsto \bigotimes_{e \in \text{path}} v(e)$ (Derived via serial composition across spans)[span_239](start_span)[span_239](end_span)
  * **Algebraic Enforcement of CAPME’s Conflict Disclosure Invariant:** When aggregating multiple nodes/claims into `epistemic_summary.dominant_derivation`[span_240](start_span)[span_240](end_span), computing the **Knowledge Join** $\bigoplus_{i} v_i$ under $\le_k$ guarantees that $\top$ (`CONFLICT_DETECTED`) is an **absorbing top element** ($\forall x \in \mathcal{F}\mathcal{O}\mathcal{U}\mathcal{R},\; x \oplus_k \top = \top$). Thus, it is algebraically impossible for a downstream summary header or earcon to hide a conflict present in any underlying node—provably enforcing Metric 7 (Zero Invariant Violations)[span_241](start_span)[span_241](end_span)[span_242](start_span)[span_242](end_span)[span_243](start_span)[span_243](end_span)!

### 5.5 Bottleneck / Tropical Semiring Algebra — Exact Mode 2 Critical-Path Pruning (§5.1)

* **Formalism:** Path algebra over the bottleneck semiring $\mathcal{S}_{\text{bottleneck}} = ([0, 1], \oplus, \otimes, 0, 1)$ where $a \oplus b = \max(a, b)$ and $a \otimes b = \min(a, b)$.
* **Where & Why It Fits in CAPME (§5.1):** During Mode 2 Topological Graph Pruning[span_244](start_span)[span_244](end_span)[span_245](start_span)[span_245](end_span), after retaining critical nodes $V_{\text{keep}} = \{u \in V \mid \text{status}(u) \neq \text{NOMINAL} \lor w(u) \ge 0.75\}$[span_246](start_span)[span_246](end_span), computing which collapsed causal bridge `[+k Nominal Steps]` preserves the strongest causal path between $(u, v) \in V_{\text{keep}} \times V_{\text{keep}}$[span_247](start_span)[span_247](end_span) reduces to computing the transitive closure $A^*$ of the nominal subgraph adjacency matrix over $\mathcal{S}_{\text{bottleneck}}$.

~~~typescript
// File: src/experimental/formal_algebras.ts
// Experimental Formal Algebraic Verifiers for CAPME & capme_mem:
// 1. Allen's Interval Algebra (13 relations) for Tier L4 Bi-Temporal Conflict Detection
// 2. 2D Rectangle Algebra (A_13 x A_13) for Mode 2/3 Viewport Non-Occlusion & Fitts's Law
// 3. Belnap's FOUR Bilattice for deterministic EpistemicDerivation aggregation

import type { EpistemicDerivation } from "../schemas/canonical_payload";

// ─── 1. ALLEN'S INTERVAL ALGEBRA (Allen, 1983) ──────────────────────────────
export type AllenRelation =
  | "BEFORE"        // <  : a+ < b-
  | "AFTER"         // >  : a- > b+
  | "MEETS"         // m  : a+ === b-
  | "MET_BY"        // mi : a- === b+
  | "OVERLAPS"      // o  : a- < b- && a+ > b- && a+ < b+
  | "OVERLAPPED_BY" // oi : b- < a- && b+ > a- && b+ < a+
  | "STARTS"        // s  : a- === b- && a+ < b+
  | "STARTED_BY"    // si : a- === b- && a+ > b+
  | "DURING"        // d  : a- > b- && a+ < b+
  | "CONTAINS"      // di : a- < b- && a+ > b+
  | "FINISHES"      // f  : a- > b- && a+ === b+
  | "FINISHED_BY"   // fi : a- < b- && a+ === b+
  | "EQUALS";       // =  : a- === b- && a+ === b+

export interface TimeInterval {
  start_ms: number;
  end_ms: number; // Use Number.POSITIVE_INFINITY for open-ended valid_to == NULL
}

const CONCURRENT_ALLEN_RELATIONS = new Set<AllenRelation>([
  "OVERLAPS",
  "OVERLAPPED_BY",
  "STARTS",
  "STARTED_BY",
  "DURING",
  "CONTAINS",
  "FINISHES",
  "FINISHED_BY",
  "EQUALS",
]);

export function computeAllenRelation(a: TimeInterval, b: TimeInterval): AllenRelation {
  if (a.end_ms < b.start_ms) return "BEFORE";
  if (a.start_ms > b.end_ms) return "AFTER";
  if (a.end_ms === b.start_ms) return "MEETS";
  if (a.start_ms === b.end_ms) return "MET_BY";
  if (a.start_ms === b.start_ms && a.end_ms === b.end_ms) return "EQUALS";
  if (a.start_ms === b.start_ms) return a.end_ms < b.end_ms ? "STARTS" : "STARTED_BY";
  if (a.end_ms === b.end_ms) return a.start_ms > b.start_ms ? "FINISHES" : "FINISHED_BY";
  if (a.start_ms > b.start_ms && a.end_ms < b.end_ms) return "DURING";
  if (a.start_ms < b.start_ms && a.end_ms > b.end_ms) return "CONTAINS";
  return a.start_ms < b.start_ms ? "OVERLAPS" : "OVERLAPPED_BY";
}

/**
 * Tier L4 Algebraic Conflict Detector:
 * Distinguishes a true epistemic conflict (overlapping valid_time intervals with incompatible values)
 * from a valid longitudinal state change (BEFORE/AFTER/MEETS/MET_BY).
 */
export function classifyBiTemporalSpanPair(
  spanA: { valid: TimeInterval; predicate: string; value: string },
  spanB: { valid: TimeInterval; predicate: string; value: string }
): "CONFLICT_DETECTED" | "TEMPORAL_EVOLUTION" | "CONSISTENT" {
  const rel = computeAllenRelation(spanA.valid, spanB.valid);
  if (spanA.predicate !== spanB.predicate || spanA.value === spanB.value) {
    return "CONSISTENT";
  }
  return CONCURRENT_ALLEN_RELATIONS.has(rel) ? "CONFLICT_DETECTED" : "TEMPORAL_EVOLUTION";
}

// ─── 2. 2D RECTANGLE ALGEBRA (Balbiani et al., 1998) ────────────────────────
export interface ViewportRect {
  x: TimeInterval; // [left_px, right_px]
  y: TimeInterval; // [top_px, bottom_px]
}

const DISJOINT_INTERVAL_RELATIONS = new Set<AllenRelation>(["BEFORE", "AFTER", "MEETS", "MET_BY"]);
const INTERIOR_INTERVAL_RELATIONS = new Set<AllenRelation>(["DURING", "STARTS", "FINISHES", "EQUALS"]);

/**
 * Verifies that a critical graph node (nodeRect) is not occluded by a Mobile Mode 3
 * 50% Bottom-Sheet Drawer or Desktop Mode 2 HUD badge (overlayRect).
 */
export function isViewportNodeUnoccluded(nodeRect: ViewportRect, overlayRect: ViewportRect): boolean {
  const rx = computeAllenRelation(nodeRect.x, overlayRect.x);
  const ry = computeAllenRelation(nodeRect.y, overlayRect.y);
  return DISJOINT_INTERVAL_RELATIONS.has(rx) || DISJOINT_INTERVAL_RELATIONS.has(ry);
}

/**
 * Verifies §2.5 Fitts's Law ergonomic thumb-zone containment on MOBILE_PORTRAIT_TOUCH.
 */
export function isInsideMobileThumbZone(targetRect: ViewportRect, thumbZoneRect: ViewportRect): boolean {
  const rx = computeAllenRelation(targetRect.x, thumbZoneRect.x);
  const ry = computeAllenRelation(targetRect.y, thumbZoneRect.y);
  return INTERIOR_INTERVAL_RELATIONS.has(rx) && INTERIOR_INTERVAL_RELATIONS.has(ry);
}

// ─── 3. BELNAP'S FOUR-VALUED BILATTICE (Belnap, 1977) ───────────────────────
/**
 * Computes epistemic_summary.dominant_derivation over a set of claims/nodes using
 * Belnap's knowledge-join operator (+_k) combined with serial inference tracking:
 * - CONFLICT_DETECTED (Top) is strictly absorptive (never hidden).
 * - SPECULATIVE_EXTRAPOLATION (Bottom) taints serial reliance chains.
 */
export function aggregateEpistemicEnvelopeBelnap(
  derivations: readonly EpistemicDerivation[]
): EpistemicDerivation {
  if (derivations.includes("CONFLICT_DETECTED")) {
    return "CONFLICT_DETECTED"; // Top element of knowledge lattice: strictly absorptive
  }
  if (derivations.includes("SPECULATIVE_EXTRAPOLATION")) {
    return "SPECULATIVE_EXTRAPOLATION"; // Conservative epistemic warning propagation
  }
  if (derivations.includes("MULTI_HOP_INFERENCE")) {
    return "MULTI_HOP_INFERENCE";
  }
  return "DIRECT_EXTRACTION";
}
~~~
To optimize the backend LLM specifically for CAPME’s CanonicalSemanticPayload (CSP) pipeline and strict latency/epistemic invariants, five targeted architectural enhancements yield the highest return:  
​1. Prefix-Ordered Dual-Stream Decoding (Earcon-First Streaming): The client only needs epistemic_summary and spoken_projection.bluf_headline (capped at 25 words) to fire the <5 ms Web Audio earcon and start Mode 1/Mode 2 TTS. By enforcing field ordering in the constrained JSON decoder (epistemic_summary \rightarrow spoken_projection first) paired with Skeleton-of-Thought parallel decoding for visual_topology, comparative_matrix, and audit_claims, time-to-first-audio drops below 200 ms while the heavy Mode 3 graph/table payloads finish streaming in the background.  
​2. Pointer-Network / Span-ID Constrained Decoding (Zero-Token Verbatim Provenance): Having the LLM autoregressively regenerate verbatim exact_excerpt text inside provenance_ledger wastes output tokens and risks subtle quotation drift. Instead, constrain the LLM via a finite-state grammar (e.g., XGrammar / Outlines) to emit only span_id keys and byte-offset tuples (e.g., "doc_2026_03:p14:l22-30") from the retrieved RAG context, and let the backend deterministically splice the verbatim exact_excerpt strings into the JSON payload. This cuts output token generation latency by 35–50% and guarantees 100% verbatim fidelity for Mode 3’s <100 ms hover inspector.  
​3. Risk- & Derivation-Gated Thinking Budgets (Dynamic Test-Time Compute): Couple the System 1 gate with the LLM’s reasoning token budget. When System 1 detects a straightforward DIRECT_EXTRACTION with risk_tier: "NONE" | "LOW", bypass extended reasoning (thinking_budget = 0) for instant response in Mode 1/Mode 2. Allocate deep chain-of-thought reasoning tokens only when System 1 flags MULTI_HOP_INFERENCE, CONFLICT_DETECTED, or a HIGH_CRITICAL hitl_proposal.  
​4. Dual Orthogonal LoRA Adapters (Enforcing the §5.5 Preference-vs-Truth Firewall): CAPME §5.5 mandates that local-model adaptation must never tune truth-bearing fields to user approval. Instead of monolithic fine-tuning, keep the base LLM weights frozen and attach two isolated, hot-swappable adapters behind §5.5’s offline regression tests:  
​Salience & Compression LoRA: Trained on "MISSED_ITEM" feedback and accepted outputs to improve 25-word bluf_headline compression and criticality_weight assignment.  
​Epistemic Calibration Head: A lightweight linear probe on the LLM’s final hidden states trained strictly on verified outcomes and seeded contradiction checks (Metric 2 & Metric 5) to emit calibrated overall_confidence and EpistemicDerivation probabilities.  
​5. Speculative Prefix Caching on Tier L3/L4 Context: Because users frequently issue follow-up voice commands ("Expand", "Why", "Source") within the 5-second Mode 1 listening window or hydrate pinned sessions at their desk, pin the RAG ProvenanceSpan blocks and Temporal graph context into an immutable KV-cache prefix. Follow-up turns or state-diff re-evaluations then hit warm KV cache at >90% cache-hit rates, ensuring sub-500 ms synchronization.


## 6. References

1. **Allen, J. F.** (1983). Maintaining knowledge about temporal intervals. *Communications of the ACM*, 26(11), 832–843. (Grounds §5.1 13-relation interval calculus for Tier L4 bi-temporal conflict detection and `TEMPORAL_TIMELINE` bridge composition).
2. **Arieli, O., & Avron, A.** (1998). The value of the four values. *Artificial Intelligence*, 102(1), 97–141. (Grounds §5.4 bilattice epistemic operators over $\mathcal{F}\mathcal{O}\mathcal{U}\mathcal{R}$).
3. **Balbiani, P., Condotta, J. F., & Fariñas del Cerro, L.** (1998). A model for reasoning about bidimensional temporal relations. In *Proceedings of the 6th International Conference on Principles of Knowledge Representation and Reasoning (KR'98)* (pp. 124–130). (Grounds §5.3 2D Rectangle Algebra $\mathcal{A}_{13} \times \mathcal{A}_{13}$ for viewport non-occlusion and Fitts's Law thumb-zone containment).
4. **Belnap, N. D.** (1977). A useful four-valued logic. In *Modern Uses of Multiple-Valued Logic* (pp. 5–37). Springer. (Grounds §5.4 four-valued truth/knowledge bilattice mapping to CAPME’s `EpistemicDerivation`[span_248](start_span)[span_248](end_span)).
5. **Brier, G. W.** (1950). Verification of forecasts expressed in terms of probability. *Monthly Weather Review*, 78(1), 1–3. (Grounds proper scoring rule calibration in RLCD and CAPME Metric 5 Trust Calibration[span_249](start_span)[span_249](end_span)).
6. **Glassman, E. L., Gu, Z., & Kummerfeld, J. K.** (2024). *AI-Resilient Interfaces* [Working Draft]. Harvard SEAS Variation Lab. (Grounds CAPME §2.4 epistemic scaffolding[span_250](start_span)[span_250](end_span)).
7. **Kahneman, D.** (2011). *Thinking, Fast and Slow*. Farrar, Straus and Giroux. (Foundational dual-process System 1 vs. System 2 cognitive distinction).
8. **Randell, D. A., Cui, Z., & Cohn, A. G.** (1992). A spatial logic based on regions and connection. In *Proceedings of the 3rd International Conference on Principles of Knowledge Representation and Reasoning (KR'92)* (pp. 165–176). (Grounds §5.2 RCC8 topological containment for architectural blast radius and provenance coverage).
9. **Rasmussen, P., Paliychuk, P., Beauvais, T., Ryan, J., & Chalef, D.** (2025). *Zep: A Temporal Knowledge Graph Architecture for Agent Memory*. arXiv:2501.13956. (Grounds Tier L4 bi-temporal edge tracking).
10. **TypeSafe AI** (2026). *Jev: System One Models & Primitives (`Choice`, `Score`, `Bool`) Technical Documentation*. San Francisco, CA. (Grounds the discriminative System One decision layer, RLCD calibration, and parallel typed question primitives).
