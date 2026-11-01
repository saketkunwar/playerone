# Context-Adaptive Presentation & Modality Engine (CAPME v1.1)
**Reference Architecture, HCI Theoretical Specification, Affective Sensor Calibration, and Layered Self-Evolving Agent Plan**  
**Document ID:** `CAPME-ARCH-SPEC-v1.1`  
**Status:** Production Architecture & Self-Evolution Blueprint  

---

## 1. Executive Summary & Architectural Thesis

Standard Large Language Model (LLM) interfaces suffer from a fundamental human-computer interaction (HCI) bottleneck: **they conflate epistemic reasoning with presentation syntax**. By streaming uniform Markdown prose into a linear chat scroll, legacy interfaces force the human operator to absorb a high **Verification Tax** (parsing fluent sentences to separate grounded facts from probabilistic inferences) while ignoring the user's immediate **physical context** (running, driving, commuting, or seated at a workstation) and **device viewport constraints** (6-inch portrait touchscreen vs. 27-inch widescreen monitor).

The **Context-Adaptive Presentation & Modality Engine (CAPME v1.1)** resolves this bottleneck through four architectural pillars:

1. **Decoupled Epistemic State:** The LLM never writes UI layout code or conversational filler. It emits a schema-validated **Canonical Semantic Payload (CSP)** that separates bottom-line conclusions, structural topologies, span-level source provenance, and state-mutation diffs.
2. **2D Orthogonal Modality Routing:** A deterministic client-side Presentation Compiler projects the CSP across two independent axes:
   * **Axis 1 — User Cognitive & Attentional Mode:** *Kinetic / Eyes-Free* (Mode 1), *Glanceable / Hybrid* (Mode 2), and *Deep Audit* (Mode 3).
   * **Axis 2 — Device Capability Envelope:** *Mobile Handheld (Portrait Touch)* vs. *Desktop Workstation (Landscape Pointer + Keyboard)*.
3. **Cross-Modal State Continuity ("Pin for Desk"):** Every verbal command, skipped branch, or deferred high-risk approval during an eyes-free session mutates a persistent **Continuity Ledger**, which automatically hydrates into a multi-pane visual audit workspace at the desktop.
4. **Bi-Level Cybernetic Self-Evolution (§5.4 & §5.5):** When the system serves one operator, that operator is the ground truth. Explicit feedback acts as the primary supervisor, calibrating passive psychophysiological/affective sensors ($\mathbf{E}_t$) and evolving presentation, salience (`criticality_weight`, `priority_rank`), and retrieval layers without ever allowing approval ratings to corrupt truth-bearing claims or suppress disconfirming evidence.

---

## 2. Theoretical & HCI Foundations

### 2.1 Wickens’ Multiple Resource Theory (MRT)
Christopher Wickens’ Multiple Resource Theory models human attention across four dimensions: Processing Stages (Perception vs. Action), Processing Codes (Spatial vs. Verbal), Modalities (Visual vs. Auditory), and Visual Channels (Focal vs. Ambient). When trail running or driving, the operator's **Visual-Focal**, **Visual-Ambient**, and **Spatial-Motor** channels are saturated. CAPME's Mode 1 (Kinetic) compiler translates spatial structures into **shallow conversational state trees** and uses **non-speech audio earcons** so visual and spatial channels remain 100% unencumbered.

### 2.2 Sweller’s Cognitive Load Theory & Auditory Working Memory Decay
By Cowan’s capacity limit and Baddeley’s phonological loop model, human auditory working memory holds only **3 to 4 discrete chunks** for roughly **15 to 20 seconds** before rapid decay occurs. Any spoken output in Mode 1 (Kinetic) or Mode 2 (Glanceable) is hard-capped at **less than 15 seconds of speech (maximum 28–32 words)** per turn, followed by at most **3 actionable branching primitives**.

### 2.3 In-Motion Visual Glance Budgets (NHTSA / ISO 15007)
Any single visual glance away from a primary physical task exceeding **2.0 seconds** degrades situational awareness and biomechanical stability. In **Mode 2 (Glanceable Speech + Key Diagrams)**, complex graphs are **topologically pruned** to at most **3 to 4 high-contrast nodes** with synchronized audio-visual pulsing.

### 2.4 Epistemic Ergonomics & AI-Resilient Interfaces
Building on Harvard SEAS research into *AI-Resilient Interfaces* (Glassman et al., 2024–2025), fluent prose exhibits uniform surface plausibility. CAPME enforces **Epistemic Scaffolding** at the data-contract level: every claim or node carries an explicit `EpistemicDerivation` (`DIRECT_EXTRACTION`, `MULTI_HOP_INFERENCE`, `CONFLICT_DETECTED`, or `SPECULATIVE_EXTRAPOLATION`) and verbatim `provenance_span_ids`.

### 2.5 Fitts’s Law & Viewport Topology Reflow
By Fitts’s Law ($T = a + b \log_2(2D/W)$), target acquisition on a mobile phone in one hand requires large thumb-zone targets and cannot rely on `:hover`. CAPME performs **Semantic Component Reflow**: rotating `Left-to-Right` desktop graphs into `Top-Down` folded trees on mobile, converting multi-column tables into swipeable single-entity cards, and swapping hover inspectors for **50% Bottom-Sheet Drawers**.

---

## 3. Complete 2D Component Mapping Registry

| CSP Data Archetype | Mode 1: Kinetic (Mobile or Desktop) | Mode 2: Glanceable + Mobile Portrait | Mode 2: Glanceable + Desktop Screen | Mode 3: Deep Audit + Mobile Portrait | Mode 3: Deep Audit + Desktop Screen |
|---|---|---|---|---|---|
| **`epistemic_summary`** | **200ms Pre-Speech Earcon** (Double-click = Verified; Low tone = Inferred; Amber chime = Conflict). | **Full-Width Top Banner Pill** (Green/Amber/Red) with 18pt bold status label. | **HUD Corner Status Badge** + synchronized audio cue. | **Tappable Header Summary Bar**; tap opens conflict summary sheet. | **Persistent Epistemic Telemetry Header** with filter toggles by derivation type. |
| **`spoken_projection`** | **Active Bidirectional Voice Loop:** Plays `bluf_headline` + `voice_options_prompt`; opens mic for barge-in commands. | **Synchronized TTS + Subtitle Bar:** Speaks `bluf_headline` while pulsing matching visual node. | **Synchronized TTS + HUD Caption:** Speaks `bluf_headline` while highlighting primary node. | **Muted by Default:** `bluf_headline` rendered as top callout box. | **Muted by Default:** `bluf_headline` rendered as executive summary banner. |
| **`visual_topology` (Graphs)** | **Suppressed Visually:** Converted into verbal causal summary. | **Pruned Vertical (`TD`) Micro-Stack:** Max 3 critical nodes, 100% portrait width, zero pan/zoom. | **Pruned Horizontal (`LR`) Flow:** Max 4 critical nodes with large KPI badges. | **Vertical (`TD`) Folded DAG:** Nominal branches collapsed into `[+N Nominal]` pills. | **Full Multi-Branch (`LR`) Interactive Canvas:** Pan/zoom, inline edge metrics, live filtering. |
| **`comparative_matrix` (Tables)** | **Verbal Top-Delta Summary:** Reads only the anomalous row and top 1 metric. | **Single Hero KPI Card:** Shows only `priority_rank: 1` metric for the critical entity. | **Dual KPI Delta Cards:** Side-by-side cards for top 2 entities and top 2 metrics. | **Swipeable Entity Deck:** 1 full-width card per entity; swipe left/right to compare attributes. | **Full Multi-Column Sortable Matrix:** All rows and columns visible simultaneously. |
| **`provenance_ledger` (Citations)** | **On-Demand Voice Readback:** User says *"Source?"* to hear `source_title` and timestamp. | **Badge Count Only:** Shows `[2 Sources Verified]`; tapping pins item or reads source title aloud. | **Badge + Source Title:** Shows primary document name under the hero card. | **Tappable Epistemic Chips:** Tapping a claim slides up a **50% Bottom-Sheet Drawer**. | **Hover-Linked Split Inspector:** Hovering any claim highlights the verbatim span in <100ms. |
| **`hitl_proposal` (State Mutation)** | **Voice Confirmation Gate:** High-risk mutations auto-deferred via *"Pinned for desk"*; low-risk allows verbal *"Approve"*. | **Thumb-Zone Binary Dock:** Bottom 25% of screen holds giant 64dp `[Swipe to Approve]` and `[Pin for Desk]`. | **HUD Action Bar:** Large `[Spacebar: Approve]` and `[P: Pin for Desk]` controls. | **Unified Inline Diff Card:** Toggle pill (`[Before]` vs. `[After]`) + swipe-to-confirm. | **Side-by-Side Split Diff Modal:** Full JSON/state diff (`Before` left, `After` right). |

---

## 4. Core Subsystems: Graph Pruning & Prosodic Audio Engine

### 4.1 Algorithmic Graph Pruning & Topological Rotation
1. **Criticality Filtering:** Retain all nodes where `status` is `"CRITICAL"`, `"CONFLICT"`, or `"WARNING"`, or where `criticality_weight >= 0.75`.
2. **Causal Bridge Preservation:** Collapse intermediate `"NOMINAL"` nodes along directed paths between retained critical nodes into synthetic bridge edges (`"via +k steps"`).
3. **Hard Budget Cap ($K_{\max}$):** $K_{\max} = 3$ (`TD` vertical) on Mobile Mode 2; $K_{\max} = 4$ (`LR` horizontal) on Desktop Mode 2.

### 4.2 Web Audio API Earcon Taxonomy
* `CHIME_VERIFIED` (`DIRECT_EXTRACTION`): Dual sine-wave harmonic interval $C_5 \rightarrow E_5$ (160 ms).
* `TONE_INFERRED` (`MULTI_HOP_INFERENCE`): Warm triangle wave at $E_4$ (220 ms).
* `ALERT_CONFLICT` (`CONFLICT_DETECTED`): Two-pulse dissonant tritone $A_4 \leftrightarrow D^\#_5$ (300 ms).
* `PROMPT_HITL` (Human decision required): Rising triad $C_5 \rightarrow E_5 \rightarrow G_5$ (280 ms).

---

## 5. Self-Evolving Agent Architecture, Affective Sensing & Layered Learning

![Figure 1: Bi-Level Cybernetic Self-Evolving Control Topology](figures/fig1_bilevel_cybernetic_loop.png)

### 5.4 Explicit Feedback Supervisor & Affect-Calibrated Sensor Loop

When CAPME serves a single operator, **that operator is the ground truth**. Explicit feedback serves as the primary supervisor, while passive behavioural and psychophysiological signals act as sensors calibrated by explicit feedback.

#### Seven Operational Rules for Feedback & Affective Calibration
1. **Nearly Free & Attached to a Decision:** Generic thumbs-up/down is useless because it confounds length, ordering, timing, and accuracy. CAPME binds 1-gesture micro-tags to the specific presentation element: `"too long"`, `"too short"`, `"wrong time"`, `"wrong mode"`. In **Mode 1 (Kinetic)**, this is a single voice primitive (*"Shorter next time"*) or queued via *"Pin for desk"*.
2. **Strict Separation of Presentation vs. Correctness Feedback:** Saying *"This claim is wrong"* routes exclusively to the **Truth & Calibration Gate** (`TRUTH_EVALUATION` channel) to penalize source trust and Brier calibration—it **never** teaches the stance policy to make headlines shorter.
3. **Explicit Scoping (`JUST_NOW_SESSION` | `IN_THIS_CONTEXT` | `ALWAYS_PINNED_RULE`):**
   * `"Just now"` applies an intra-session override that decays exponentially when the session ends.
   * `"In this context"` (e.g., `MODE_1_KINETIC:RUNNING`) updates the policy entry for that specific mode/activity tuple.
   * `"Always"` writes a deterministic pinned rule that bypasses statistical learning entirely.
4. **Reconciling Stated vs. Revealed Preferences:** Users frequently state *"Keep it terse"* but tap `Expand` on 80% of items. CAPME tracks the divergence ratio between stated rules and revealed actions without silently overriding either. Once the divergence crosses threshold, it queues a desk prompt: *"You expanded 8 of the last 10 glanceable diagrams. Increase default Mobile Glanceable nodes from 3 to 4?"*
5. **Closing the Loop Immediately:** Every explicit adjustment triggers an immediate, terse confirmation (*"Okay, capped at 16 words while running"*) and logs a reversible entry in the **Policy Evolution Diff Drawer** with a 1-click `[Revert]` button.
6. **Affective State De-Confounding ($\mathbf{E}_t$):** Passive sensors estimate the real-time **Affective-Cognitive State Vector**:
   $$\mathbf{E}_t = \langle \text{Arousal}_{\text{phys}}, \text{Frustration}_{\text{ui}}, \text{Urgency}_{\text{task}}, \text{Fatigue}_{\text{cog}} \rangle \in [0, 1]^4$$
   As illustrated in **Figure 2**, when $\text{Arousal}_{\text{phys}}$ is high (e.g., heavy respiration during a steep trail climb in Mode 1), an implicit `"Skip"` reflects **attentional bandwidth saturation**, not low topic value. The Affective De-Confounder scales the salience negative-update weight by $w_{\text{skip}} = \max(0, 1 - \text{Arousal}_{\text{phys}}^{1.5})$, preventing false salience decay while dynamically compressing the spoken headline budget toward the 12-word floor.
7. **Question Budgeting & Desk Queueing:** Proactive calibration questions are capped at $B_{\text{daily}} = 2$ per day and are **strictly blocked** whenever $\text{Arousal}_{\text{phys}} > 0.55$, $\text{Frustration}_{\text{ui}} > 0.40$, or $\text{Urgency}_{\text{task}} > 0.60$. During Mode 1 sessions, candidate policy changes accumulate silently in the Continuity Ledger for end-of-day desk review: *"Three policy adjustments staged today — keep them?"*

![Figure 2: Affective State Vector De-Confounding & Corridor Modulation Curves](figures/fig2_affective_deconfounding_curves.png)

---

### 5.5 The 5-Layer Preference-vs-Truth Self-Evolution Hierarchy

The dividing line in a self-evolving epistemic architecture is not "presentation vs. content"—it is **Preference vs. Truth**. What to surface, how to order it, and what background basics to skip can adapt to the operator's preferences; whether a claim is true or whether sources conflict cannot.

![Figure 3: The 5-Layer Preference vs. Truth Self-Evolution Hierarchy](figures/fig3_preference_vs_truth_layers.png)

| Architectural Layer | Learnable? | Primary Supervisory Signals | Cadence, Mechanism & Safety Gate |
|---|---|---|---|
| **L1: Presentation Stance** (`bluf_headline` length, TTS pacing, node count) | **Yes** | Explicit stance tags (`"too long"`, `"wrong mode"`) + affect-calibrated implicit signals | **Fast Online (~10ms):** Scoped deterministic rules + Linear Thompson Sampling bandit inside hard safety corridors ($[12, 32]$ words). |
| **L2: Selection & Salience** (`criticality_weight`, `priority_rank`, BLUF inclusion) | **Yes** | `"Not useful"` (precision error), `"You missed X"` (recall error) | **Slow Offline Batch:** Self-Evolving Context Engineering (SECE) / TextGrad credit assignment; validated against historical replay before activation. |
| **L3: Inputs & Knowledge Model** (Source weights, retrieval queries, personal familiarity $\mathcal{M}_{\text{know}}$) | **Yes** | `"Already knew this"`, source ratings, recurring project entities | **Medium Session Consolidation:** Local human-editable JSON graph with exponential forgetting curves ($F_k(t) = F_k(t_0)e^{-\lambda_k \Delta t}$). |
| **L4: Generation & Compiler Prompts** (Exemplars, salience rubrics, local model adapters) | **Yes** | Accepted outputs, verified audit resolutions | **Periodic & Versioned:** Blocked by counterfactual regression suite verifying §2.4 conflict disclosure and §2.2 word caps. |
| **L5: Truth-Bearing Layer** (`audit_claims`, `EpistemicDerivation`, `provenance_ledger`, `overall_confidence`) | **Calibration Only (Never Preference)** | Verified ground-truth outcomes & `"This claim is wrong"` flags (never thumbs-up) | **Strictly Gated:** Isotonic / Brier score calibration only. Disconfirming evidence and `CONFLICT_DETECTED` flags can never be suppressed by learning. |

#### Exponential Forgetting in the Local Knowledge Model ($\mathcal{M}_{\text{know}}$)
To prevent `"Already knew this"` feedback from permanently blinding the system to context you haven't touched in months, every concept node $k \in \mathcal{M}_{\text{know}}$ decays exponentially according to its volatility class (**Figure 4**):

$$F_k(t) = F_k(t_0) \cdot e^{-\lambda_k (t - t_{\text{last\_touched}})}$$

* **Core Domain Expertise ($\lambda_{\text{core}} = 0.002\text{/day}$, half-life $\approx 346$ days):** Deep foundational knowledge (e.g., RCC-8 topological relations, LLM architectures) stays suppressed from basic explanation unless explicitly requested.
* **Active Architecture Context ($\lambda_{\text{arch}} = 0.015\text{/day}$, half-life $\approx 46$ days):** Project-specific schemas and service topologies.
* **Transient Incident / Metric State ($\lambda_{\text{transient}} = 0.055\text{/day}$, half-life $\approx 12.6$ days):** Specific gauge anomalies or temporary patches. Once $F_k(t) < 0.50$, the compiler automatically restores brief contextual grounding.

![Figure 4: Per-User Knowledge Model Exponential Forgetting Curves](figures/fig4_knowledge_decay_curves.png)
