# Requirements Document

## Introduction

CAPME Agent Front End makes CAPME the presentation and control layer for agentic backends. The user runs real projects (software, research, document audits, anything an agent can do in a folder) from the desktop and the phone, by text, voice or glance. The agent does the work. CAPME shows what the agent is doing in the form that fits the user's Cognitive_Mode and Device_Class, gates every action the agent wants to take through the deterministic Mutation_Risk_Gate, and checks what the agent says it did against a record of what it actually did.

This spec builds on the `capme-engine` spec (`.kiro/specs/capme-engine/`), which is implemented through its Wave 3. "Engine Req N.M" below means Requirement N, criterion M of `capme-engine/requirements.md`. Every engine requirement keeps applying unless a criterion here says it is extended.

This is production software for daily use by one operator on their own machines. It is not a demo.

Locked decisions:

- The first agent backend is kiro-cli over the Agent Client Protocol (`kiro-cli acp`). The Agent_Backend interface allows other backends later.
- The language model for CAPME's own LLM work (question answering and turn summaries) is Meta's Model API through a Muse_Provider. The engine's Anthropic provider stays available. Engine Req 2.2 is unchanged: Muse is selected by configuration.
- CAPME does not sandbox the agent. It gates what the agent asks permission for, and detects after the fact any change the agent made without asking.
- The truth rule of the engine extends to agent work: claims about what the agent did are verified against the Turn_Record and Work_Checks, never taken from agent text.
- Approval summaries, risk inputs and Critical_Scope decisions are computed by deterministic code from the agent's structured request, never from model-written text.
- Linux is the only supported host OS. The phone is the existing Android_App; the desk is the existing Desktop_Client.
- Engine Waves 4 and 5 are on hold while this spec is built.

Evidence: `acp-spike.md` in this directory records a kiro-cli 3.1.0 ACP run on 2026-11-11 (one sample). Facts used here from that run: write permission requests arrive before the write with the full content; rejecting prevents the write; a one-word reply took about 7 s; credits are reported per turn.

Out of scope:

- More than one human user per CAPME install; cloud hosting; sharing.
- CAPME editing project files itself (the agent edits, CAPME approves).
- Backends other than kiro-cli and the Direct_Backend in the first release.
- Engine Waves 4 and 5 (learning layers, vanilla baseline, Showcase_Report).
- Windows and macOS hosts.

Subsystems by requirement:

1. Projects.
2. Agent_Backend interface.
3. Kiro_ACP_Backend: process and protocol.
4. Agent sessions, modes and resume.
5. Direct_Backend and the Muse_Provider.
6. Agent events on the Wire_Protocol.
7. Turn_Record.
8. Presenter: verified turn summaries.
9. Permission_Bridge: agent permission requests through the Mutation_Risk_Gate.
10. Ungated action detection.
11. Work verification: diffs and Check_Commands.
12. Source folders and the SourceStore.
13. Span_Tool: the read-only sources MCP server.
14. Agent_View rendering per Render_Cell.
15. Voice and kinetic operation.
16. Phone and desk on one agent session.
17. Hydration, audit trail and export.
18. Budgets and resource limits.
19. Reliability and recovery.
20. Security.
21. Spec_Inspector.
22. Observability and the Doctor.
23. Configuration.
24. Multi-spec verification pipeline.

## Glossary

- **Agent_Gateway**: The backend component that owns Projects, Agent_Sessions, and Agent_Backend instances, and routes Agent_Events to clients.
- **Agent_Backend**: The interface through which CAPME starts and drives an agent. Implementations: Kiro_ACP_Backend, Direct_Backend.
- **Kiro_ACP_Backend**: The Agent_Backend that runs one `kiro-cli acp` child process per running Agent_Session and speaks ACP over its stdio.
- **Direct_Backend**: The Agent_Backend that answers a prompt with the engine CSP_Pipeline through the configured LLM_Provider, with retrieval from the Project's SourceStore and no tools.
- **ACP**: Agent Client Protocol, JSON-RPC 2.0 over newline-delimited stdio, protocol version 1.
- **Muse_Provider**: The LLM_Provider (engine Req 2) for Meta's Model API.
- **Project**: A named working folder with its configuration: root folder, source folders, default backend, Critical_Scopes, Check_Commands and budgets.
- **Project_Root**: The absolute path of a Project's working folder; the agent's working directory.
- **Source_Folder**: A folder whose files a Project uses as citable evidence through the SourceStore.
- **Agent_Session**: One conversation with one Agent_Backend for one Project, identified by a CAPME `agent_session_id` (version-4 UUID) and holding the backend's own session id.
- **Agent_Turn**: One user prompt and everything the agent does until the backend reports the turn ended.
- **Agent_Event**: A backend-neutral event produced by an Agent_Backend: MESSAGE_CHUNK, THOUGHT_CHUNK, PLAN, TOOL_CALL, TOOL_CALL_UPDATE, PERMISSION_REQUEST, STATUS, USAGE, TURN_END, BACKEND_ERROR, or RAW (an upstream message with no mapping).
- **Session_Status**: One of STARTING, IDLE, RUNNING, WAITING_ON_USER, STALLED, SUSPENDED, INTERRUPTED, FAILED, CLOSED.
- **Turn_Record**: The immutable, hash-chained record of one Agent_Turn: the prompt, every Agent_Event and raw upstream message in order, every permission decision, usage, and the stop reason.
- **Turn_Facts**: Facts about an Agent_Turn computed by deterministic code from the Turn_Record and Work_Checks: files changed, commands run and exit codes, approvals and declines, ungated actions, credits, duration.
- **Presenter**: The component that asks an LLM_Provider for one CSP summarising an Agent_Turn, with the Turn_Record and Work_Check outputs as its sources, and runs it through the engine verification path.
- **Agent_Action**: The deterministic description of a permission request: `action_kind`, `target_resource`, `target_scope`, `state_before`, `state_after`.
- **Action_Kind**: One of FILE_WRITE, FILE_DELETE, FILE_MOVE, COMMAND_EXEC, NETWORK, MCP_TOOL, OTHER.
- **Permission_Bridge**: The component that turns each PERMISSION_REQUEST into a HITL_Proposal, sends it through the Mutation_Risk_Gate, and answers the agent.
- **Max_Hold**: The longest time a permission request may stay unanswered while deferred to the desk.
- **Ungated_Action**: A completed agent tool call, or a change under the Project_Root, that changed state without a CAPME approval and without an allow decision of the Autonomy_Policy.
- **Work_Verifier**: The component that computes Work_Diffs and runs Check_Commands.
- **Work_Check**: A deterministic check of the agent's work: a Work_Diff or a Check_Run.
- **Work_Diff**: The set of paths under the Project_Root that changed during an Agent_Turn, with content hashes before and after.
- **Check_Command**: A command configured on a Project at the desk (for example a test suite) that CAPME runs to verify work.
- **Check_Run**: One execution of a Check_Command with its exit code and captured output.
- **SourceStore**: The engine design component 1 store: unique `source_title`s mapping to immutable content snapshots keyed by `source_id = sha256(content)`.
- **Span_Tool**: The read-only MCP server `capme-sources` that lets an agent search and read spans of the Project's SourceStore with exact byte offsets.
- **Agent_View**: The rendered view of an Agent_Session for one Render_Cell.
- **Agent_View_Compiler**: The deterministic compiler from Agent_Session state to an Agent_View, with a TypeScript port (Desktop_Client) and a Kotlin port (Android_App).
- **Audit_Bundle**: A self-contained export of an Agent_Session: Turn_Records, CSPs, cited snapshots, Work_Checks and a manifest of hashes.
- **Budget**: A per-Project daily limit on Kiro credits or on Muse tokens.
- **Budget_Guard**: The component that sums usage against Budgets and blocks prompts when a Budget is spent.
- **Spec_Inspector**: The read-only component that reports progress of Kiro specs found under a Project_Root.
- **Doctor**: The `capme doctor` command and its desktop page that check every dependency and report PASS or FAIL per item.
- **CAPME_Data_Dir**: The directory holding CAPME's databases, snapshots, Project configuration and logs (default `data/` in the CAPME install).
- **Autonomy_Level**: A Project's setting for how much the agent may do without asking: ASK (every state-changing action asks), ROUTINE (writes under the Project_Root and listed commands run without asking), or YOLO (everything runs without asking except Hard_Stops).
- **Autonomy_Policy**: The deterministic CAPME function that decides ALLOW, ASK or DENY for an Agent_Action from the Project's Autonomy_Level, Hard_Stops and command lists; it is the single source of the Policy_Profile and of the policy decisions used by the Permission_Bridge and ungated detection.
- **Policy_Profile**: The kiro-cli agent profile that CAPME generates from the Autonomy_Policy for a Project and selects as the session mode, so that kiro-cli itself allows and denies actions without a permission request.
- **Hard_Stop**: An action the Autonomy_Policy denies at Autonomy_Level ROUTINE and YOLO and that no Project setting can allow (Requirement 25 criterion 4).
- **Policy_Allowed**: Said of an agent action that ran without a permission request, or was answered, because the Autonomy_Policy decided ALLOW for it.
- **Trusted_Tools**: The per-Project list of agent tool names whose permission requests the Permission_Bridge answers `allow_once` automatically (Requirement 3 criterion 2); only tools in CAPME's read-only tool table may appear.
- **View_Spec**: A versioned JSON document that describes a data-centric view as a tree of View_Components with bindings to Data_Catalog entries; it holds layout, titles and labels, never data values.
- **View_Component**: One node of a View_Spec, of a `kind` declared in the Component_Registry.
- **Component_Registry**: The table of View_Component kinds with, for each kind, the View_Data shapes it accepts, the schema of its layout properties and its renderer.
- **Data_Catalog**: The set of named resolvers that compute View_Data from stored records by deterministic code.
- **View_Data**: A typed value produced by a Data_Catalog entry, of one of the shapes `scalar`, `metrics`, `series`, `table`, `list`, `timeline`, `file_changes`, `graph` or `text`.
- **View_Template**: A View_Spec shipped and reviewed with the code.
- **View_Compiler**: The pure TypeScript function from a View_Spec, its resolved View_Data and a Render_Cell to a render plan of the Desktop_Client.
- **Project_Report**: A stored, combined data-centric report over all Agent_Sessions of a Project for one time window.
- **Last_Viewed_Marker**: The time, per Project and per Desktop_Client, up to which the user has marked agent work as seen.
- **Report_Arranger**: The component that asks an LLM_Provider to arrange a Project_Report from a View_Template and to write its section narratives.
- **Arrangement**: The validated output of the Report_Arranger: the View_Template, the section order, the hidden sections, the chosen alternative kinds, and one narrative per section.
- **Evidence_Digest**: A short text built by code from the stored records of a Project window, one record per line, registered as a source so that a CSP can cite its lines as spans.
- **Verified_Narrative**: The claims of a CSP written by an LLM_Provider about a Project window, each kept only after code has checked it against the stored records (Requirement 28).
- **Record_Verified**: Said of a narrative claim whose `fact_assertion` matches the stored records and whose numbers, paths and ids all appear verbatim in the spans it cites.
- **Text_Supported**: Said of a narrative claim that is not Record_Verified and whose cited spans pass the Jev_Classifier entailment check; the check is not calibrated.
- **Session_Brief**: A view of one Agent_Session built from its stored records: the last ask, the last result, and what is open.

## Requirements

### Requirement 1: Projects

**User Story:** As the operator, I want each piece of work to be a Project with its own folder, sources, risk settings and budget, so that I can run several real projects without them affecting each other.

#### Acceptance Criteria

1. THE Agent_Gateway SHALL store each Project with the fields `project_id` (version-4 UUID), `name` (1 to 80 characters, unique among non-archived Projects), `root` (absolute path), `source_folders` (list of absolute paths, each with a label), `default_backend` ∈ {KIRO_ACP, DIRECT}, `kiro_mode` (default `vibe`), `kiro_agent` (nullable), `kiro_model` (nullable), `trusted_tools`, `critical_scopes`, `check_commands`, `budgets`, `autonomy` (Autonomy_Level, default ASK), `routine_commands`, `hard_stop_commands`, `unlisted_action` ∈ {HOLD, ALLOW} (default HOLD), `max_turn_min`, `archived` (boolean), `created_at`, and `updated_at`.
2. THE Agent_Gateway SHALL store Projects in Memory_Tier L3 so that they survive backend restarts.
3. WHEN a Project is created or edited, THE Agent_Gateway SHALL accept it only if `root` and every `source_folders` entry exist, are directories, and are readable by the CAPME process, and SHALL otherwise reject it with a reason naming the failing path.
4. IF a Project is created or edited with a `root` equal to the `root` of another non-archived Project, THEN THE Agent_Gateway SHALL reject it.
5. THE Agent_Gateway SHALL apply these Critical_Scopes to every Project in addition to its configured `critical_scopes`, and SHALL NOT allow them to be removed: any path outside the Project_Root, `.git/**`, `**/.env*`, `**/*secret*`, `**/*.pem`, `**/*.key`, `~/.ssh/**`, `~/.config/**`, `~/.kiro/**`, the CAPME_Data_Dir, the CAPME configuration and secrets files, and every Source_Folder.
6. THE Desktop_Client SHALL provide create, edit, archive and unarchive for Projects; THE Android_App SHALL list non-archived Projects and start or open Agent_Sessions in them, and SHALL NOT create or edit Projects.
7. WHEN a Project is archived, THE Agent_Gateway SHALL close its running Agent_Sessions under Requirement 4 criterion 9, keep all its records, and hide it from the Android_App.
8. FOR ALL Project edits, an edit SHALL NOT change the Critical_Scopes, Check_Commands or Budgets of an Agent_Turn already running; the new values SHALL apply from the next Agent_Turn.

### Requirement 2: Agent_Backend interface

**User Story:** As a CAPME developer, I want one backend-neutral interface and event set for agents, so that renderers, the gate and the audit trail work the same for every agent platform.

#### Acceptance Criteria

1. THE Agent_Gateway SHALL perform all agent work through the Agent_Backend interface, with the operations `capabilities`, `start_session`, `load_session`, `prompt`, `cancel`, `answer_permission`, `set_mode`, and `close_session`.
2. THE Agent_Backend SHALL report `capabilities` as the booleans `tools`, `permissions`, `resume`, `modes`, and `usage`, and the list of available modes when `modes` is true.
3. THE Agent_Backend SHALL emit only Agent_Events, each carrying `agent_session_id`, `turn_index`, a per-session sequence number `seq` starting at 1 and increasing by 1, `received_at` (epoch milliseconds when CAPME received the upstream message), and a kind-specific payload.
4. THE Agent_Backend SHALL map STATUS payloads to a Session_Status, TURN_END payloads to a `stop_reason` ∈ {END_TURN, CANCELLED, MAX_TOKENS, REFUSAL, BACKEND_CRASHED, BACKEND_ERROR}, and USAGE payloads to `credits` (number, nullable), `input_tokens` and `output_tokens` (integers, nullable), and `context_percent` (number, nullable).
5. IF an Agent_Backend receives an upstream message it cannot map, THEN THE Agent_Backend SHALL emit it as a RAW Agent_Event holding the message unchanged, and THE Agent_View_Compiler SHALL NOT render RAW events outside the DEEP_AUDIT raw-event panel.
6. THE first release SHALL provide the Kiro_ACP_Backend and the Direct_Backend.
7. WHEN an Agent_Session starts, THE Agent_Gateway SHALL fix its Agent_Backend for the lifetime of the session.
8. WHERE a capability is false, THE Desktop_Client and the Android_App SHALL hide the controls that need it.

### Requirement 3: Kiro_ACP_Backend process and protocol

**User Story:** As the operator, I want CAPME to run kiro-cli for me with the least authority and to fail clearly when kiro-cli is missing or misbehaves, so that the agent never gets more power than I gave it.

#### Acceptance Criteria

1. WHEN an Agent_Session on the Kiro_ACP_Backend starts or resumes, THE Kiro_ACP_Backend SHALL spawn `kiro-cli acp` as a child process in its own process group, with working directory set to the Project_Root.
2. THE Kiro_ACP_Backend SHALL launch the child with exactly the argv `kiro-cli acp --agent-engine v3` and SHALL NOT pass `--model`, `--agent`, `--effort`, `--trust-tools`, `--trust-all-tools` or `-a`; after `session/new` or `session/load` and before the first prompt, THE Kiro_ACP_Backend SHALL use `session/set_config_option` to set the `model` option to the Project's `kiro_model` when it is set and the `autopilot` option to `on`, and SHALL apply the Project's `kiro_agent`, when it is set, as the session mode in place of `kiro_mode` under Requirement 4 criterion 3, except that WHERE the Project's `autonomy` is ROUTINE or YOLO the session mode SHALL be the Policy_Profile under Requirement 25 criterion 2; WHEN the agent sends a permission request for a tool in the Project's `trusted_tools`, THE Permission_Bridge SHALL answer it with the option of kind `allow_once` without a HITL_Proposal and SHALL record the answer in the Turn_Record.
3. THE Kiro_ACP_Backend SHALL NOT pass `--trust-all-tools` or its short form `-a` under any configuration.
4. WHEN a Project is saved, THE Agent_Gateway SHALL reject a `trusted_tools` entry that is not in CAPME's read-only tool table; the read-only tool table SHALL be fixed in code, SHALL list the Span_Tool tools, and SHALL list no tool that writes files, deletes files, runs commands, or sends network requests.
5. THE Kiro_ACP_Backend SHALL start the child with an environment containing only `HOME`, `PATH`, `LANG`, `LC_ALL`, `TERM`, `XDG_*` variables, and variables whose names start with `KIRO_`, and SHALL exclude every variable holding a configured secret.
6. WHEN the child starts, THE Kiro_ACP_Backend SHALL send `initialize` with `protocolVersion` 1 and client capabilities `fs.readTextFile` false, `fs.writeTextFile` false, and `terminal` false.
7. IF the `initialize` response carries a `protocolVersion` other than 1, or no response arrives within 30 s, THEN THE Kiro_ACP_Backend SHALL stop the child, set the Agent_Session to FAILED, and send a `notice` with code AGENT_PROTOCOL_UNSUPPORTED or AGENT_UNAVAILABLE respectively.
8. IF `kiro-cli` is not on `PATH`, exits before `initialize` completes, or reports that no user is logged in, THEN THE Kiro_ACP_Backend SHALL set the Agent_Session to FAILED and send a `notice` with code AGENT_UNAVAILABLE whose text names the failed condition and the fix (install kiro-cli, or run `kiro-cli login`).
9. THE Kiro_ACP_Backend SHALL map `session/update` kinds as: `agent_message_chunk` → MESSAGE_CHUNK, `agent_thought_chunk` → THOUGHT_CHUNK, `plan` → PLAN, `tool_call` → TOOL_CALL, `tool_call_update` → TOOL_CALL_UPDATE, `session_info_update` with a Kiro focus status → STATUS, Kiro `turn_completion` and `session_usage` → USAGE, and every other kind → RAW.
10. WHEN the agent sends a `session/request_permission` request, THE Kiro_ACP_Backend SHALL emit a PERMISSION_REQUEST Agent_Event carrying the request id, the tool call (`toolCallId`, `title`, `kind`, `rawInput`, `locations`, `content`), the offered options with their `optionId` and `kind`, and the request `_meta` unchanged.
11. WHEN the agent sends any other request, THE Kiro_ACP_Backend SHALL answer with JSON-RPC error code -32601 and emit a RAW Agent_Event holding the request.
12. THE Kiro_ACP_Backend SHALL write the child's stderr to the session log after redaction under engine Req 23.9, and SHALL show the user at most the last 20 redacted stderr lines, and only when the child exits unexpectedly.
13. IF a stdout line from the child is not valid JSON, THEN THE Kiro_ACP_Backend SHALL log it after redaction and ignore it; IF 20 consecutive stdout lines are not valid JSON, THEN THE Kiro_ACP_Backend SHALL treat the child as crashed under Requirement 19 criterion 1.
14. WHILE an Agent_Turn is RUNNING, IF no upstream message arrives for the Project's stall timeout (default 300 s, range 30 to 3600 s), THEN THE Kiro_ACP_Backend SHALL set the Agent_Session to STALLED and send a `notice` with code AGENT_STALLED without cancelling the turn, and WHEN the next upstream message arrives, THE Kiro_ACP_Backend SHALL set the session back to RUNNING.
15. FOR ALL ACP JSON-RPC messages that the Kiro_ACP_Backend emits or parses, serializing then parsing SHALL produce an equal message (round-trip property).

### Requirement 4: Agent sessions, modes and resume

**User Story:** As the operator, I want to start, steer, stop, leave and come back to agent sessions from any device, so that long work survives my day.

#### Acceptance Criteria

1. WHEN an Agent_Session starts, THE Agent_Gateway SHALL create a session record with `agent_session_id`, `backend_session_id`, `project_id`, `backend`, `mode`, `title`, `status`, `created_at`, and `last_activity_at`, stored in Memory_Tier L3 before the first prompt is sent.
2. WHERE the backend reports a session title, THE Agent_Gateway SHALL use it as `title`; otherwise THE Agent_Gateway SHALL use the first 80 characters of the first prompt.
3. WHEN a session starts on the Kiro_ACP_Backend, THE Kiro_ACP_Backend SHALL apply the Project's `kiro_mode` before the first prompt, and SHALL reject a requested mode that is not in the list the backend advertised for that session, with a `notice` naming the advertised modes.
4. THE Agent_Gateway SHALL run at most one Agent_Turn per Agent_Session at a time and SHALL queue further prompts first-in first-out, up to 5 queued prompts.
5. IF a prompt arrives while 5 prompts are queued, THEN THE Agent_Gateway SHALL reject it with a `notice` of code PROMPT_QUEUE_FULL.
6. WHEN the user stops a turn, THE Agent_Gateway SHALL send `session/cancel` for a Kiro_ACP_Backend session, clear the prompt queue only if the user chose "stop and clear", and handle every pending permission request of that session under Requirement 9 criterion 9.
7. WHEN the user opens an Agent_Session whose child process is not running and the backend capability `resume` is true, THE Kiro_ACP_Backend SHALL spawn a child and call `session/load` with the `backend_session_id`, and SHALL NOT append upstream messages replayed by the load to any Turn_Record.
8. WHILE an Agent_Session is IDLE for the Project's idle timeout (default 15 min, range 1 to 240 min), THE Agent_Gateway SHALL stop its child process and set the session to SUSPENDED, so that it can be resumed under criterion 7.
9. WHEN the user closes an Agent_Session, THE Agent_Gateway SHALL cancel a running turn under criterion 6, stop the child process, set the session to CLOSED, and keep every record of the session.
10. WHEN the user deletes an Agent_Session at the Desktop_Client and confirms, THE Agent_Gateway SHALL delete its CAPME records and the snapshots no longer cited by another record, and SHALL delete the kiro-cli session only if the user ticked "also delete in kiro-cli".
11. THE Agent_Gateway SHALL list a Project's Agent_Sessions ordered by `last_activity_at`, newest first.
12. FOR ALL sequences of start, prompt, cancel, suspend, resume and close operations, each Agent_Session SHALL have at most one running Agent_Turn and at most one child process (session exclusivity invariant).

### Requirement 5: Direct_Backend and the Muse_Provider

**User Story:** As the operator, I want quick questions answered directly by Meta's Muse models with the engine's verification, and I want my existing Muse sign-in to supply the key, so that I do not manage a second credential.

#### Acceptance Criteria

1. WHEN the Direct_Backend receives a prompt, THE Direct_Backend SHALL retrieve candidate spans from the Project's SourceStore under Requirement 12 criterion 6 and run the engine CSP_Pipeline (engine Req 1, 2, 11, 12) through the configured LLM_Provider, with those spans' sources available to the provenance splice.
2. THE Muse_Provider SHALL implement the LLM_Provider interface of engine Req 2 for Meta's Model API, including streaming.
3. WHEN `CAPME_LLM_PROVIDER` is `muse`, THE CSP_Pipeline and the Presenter SHALL use the Muse_Provider with the model named by `CAPME_LLM_MODEL`.
4. THE Muse_Provider SHALL take its API key from the environment variable `MODEL_API_KEY` when set, and otherwise from the field `providers.meta.api_key` of the JSON file named by `CAPME_MUSE_AUTH_FILE` (default `~/.config/muse/auth.json`).
5. THE Muse_Provider SHALL NOT use the `access_token` field of the auth file.
6. IF at startup the provider is `muse` and no key is found, the auth file cannot be parsed, or the auth file is readable by group or others, THEN THE CAPME SHALL refuse to start and report the condition and the file path without printing any secret value.
7. THE Muse_Provider SHALL send requests only to the HTTPS base URL in `CAPME_MUSE_BASE_URL`, with a default fixed in configuration, and SHALL refuse to start if the configured URL does not use HTTPS.
8. IF the Model API answers HTTP 401 or 403, THEN THE Muse_Provider SHALL raise an error that the CSP_Pipeline does not retry, and THE CAPME_Bridge SHALL send a `notice` with code LLM_AUTH_FAILED.
9. IF the Model API answers HTTP 429 or 5xx, THEN THE Muse_Provider SHALL raise an error that the CSP_Pipeline counts against the engine Req 2.9 retry limit, waiting at least the `Retry-After` value when present.
10. THE Muse_Provider SHALL add the API key to the configured secret values used for redaction under engine Req 23.9 before making any request.
11. THE Muse_Provider SHALL report input and output token counts for each completion as USAGE for Budget accounting under Requirement 18.

### Requirement 6: Agent events on the Wire_Protocol

**User Story:** As a CAPME client developer, I want agent activity carried on the same acknowledged, replayable protocol as CSPs, so that no agent event or approval is lost or applied twice across reconnects.

#### Acceptance Criteria

1. THE Wire_Protocol SHALL carry agent traffic in the engine Req 3.1 envelope with the same `ack`, journal, replay, deduplication and validation rules (engine Req 3.4 to 3.12), keeping the protocol version `v` unchanged and adding only new event types and optional fields.
2. THE Wire_Protocol SHALL define the backend-to-client events `project.list` {`projects`}, `agent.session` {`session`}, `agent.event` {`agent_session_id`, `seq`, `event`}, `agent.facts` {`agent_session_id`, `turn_index`, `facts`}, and `desk.open` {`agent_session_id`, `turn_index`}.
3. THE Wire_Protocol SHALL define the client-to-backend events `agent.prompt` {`agent_session_id`, `text`, `input` ∈ {TEXT, VOICE}}, `agent.control` {`action` ∈ {start, cancel, cancel_and_clear, set_mode, resume, close}, `agent_session_id` (null for start), `project_id` (for start), `backend` (for start, nullable), `mode` (for set_mode)}, `agent.subscribe` {`agent_session_id`, `from_seq`}, and `desk.open.request` {`agent_session_id`, `turn_index`}.
4. THE Wire_Protocol SHALL extend `hitl.request` with the optional fields `agent_session_id` and `action` (the Agent_Action and its approval view), and SHALL allow `message_id` to be null only when `agent_session_id` is present.
5. WHEN a client sends `agent.subscribe`, THE CAPME_Bridge SHALL send every stored Agent_Event of that session with `seq` ≥ `from_seq` in `seq` order, then live events.
6. WHEN a client receives an `agent.event` whose `seq` is greater than the last applied `seq` plus 1 for that session, THE client SHALL send `agent.subscribe` with `from_seq` equal to the last applied `seq` plus 1 and apply no event out of order.
7. THE CAPME_Bridge SHALL merge consecutive MESSAGE_CHUNK and THOUGHT_CHUNK events of one session into at most 10 `agent.event` envelopes per second per client, preserving text order, and SHALL NOT merge events of any other kind.
8. FOR ALL valid envelopes of the event types in criteria 2 and 3, serializing then parsing SHALL produce an equal envelope (round-trip property).

### Requirement 7: Turn_Record

**User Story:** As the operator auditing agent work, I want an immutable, tamper-evident record of everything an agent did in each turn, so that every claim and decision can be traced to what actually happened.

#### Acceptance Criteria

1. WHEN an Agent_Turn starts, THE Agent_Gateway SHALL open a Turn_Record holding `agent_session_id`, `turn_index` (starting at 1 per session), the prompt text, the prompt `input` kind, the prompting client's Device_Class, and `started_at`.
2. WHILE an Agent_Turn runs, THE Agent_Gateway SHALL append to its Turn_Record every Agent_Event in `seq` order, every raw upstream message, and every permission decision with its HITL_Proposal id, surface, and the option sent to the agent.
3. WHEN an Agent_Turn ends, THE Agent_Gateway SHALL append the TURN_END event, the USAGE totals and `ended_at`, serialize the Turn_Record canonically, and store it in Memory_Tier L3 with `record_sha256` and `prev_record_sha256` (the hash of the previous Turn_Record of the same session, or 64 zeros for turn 1).
4. THE Agent_Gateway SHALL reject every change to a stored Turn_Record.
5. WHEN a Turn_Record is stored, THE SourceStore SHALL register its canonical serialization as a source titled `turn/<agent_session_id>/<turn_index>`.
6. THE Agent_Gateway SHALL replace configured secret values in every Turn_Record field with a redaction marker before storage (engine Req 23.9).
7. IF one Agent_Event payload exceeds 1 MiB, THEN THE Agent_Gateway SHALL store its first 1 MiB with a truncation marker and the full byte length.
8. THE Agent_Gateway SHALL index stored Turn_Records in Memory_Tier L4 for full-text search across a Project's sessions.
9. FOR ALL sessions, recomputing each stored Turn_Record's hash and comparing it with the next record's `prev_record_sha256` SHALL detect any changed, removed or reordered record (hash-chain invariant).

### Requirement 8: Presenter: verified turn summaries

**User Story:** As the operator, I want each agent turn summarised as a verified CSP, with the facts computed by code shown beside it, so that I see what the agent did, not only what it says it did.

#### Acceptance Criteria

1. WHEN an Agent_Turn ends with any `stop_reason`, THE Agent_Gateway SHALL compute its Turn_Facts by deterministic code from the Turn_Record and the turn's Work_Checks, and send them as `agent.facts` within 1 s of the Work_Diff being computed.
2. THE Turn_Facts SHALL contain: approved, declined and deferred Agent_Actions; paths in the Work_Diff with change type; COMMAND_EXEC actions with exit codes where reported; Check_Runs with exit codes and whether each is STALE under Requirement 11 criterion 6; Ungated_Actions; credits and tokens; duration; and `stop_reason`.
3. WHEN an Agent_Turn ends with `stop_reason` END_TURN, CANCELLED or MAX_TOKENS and the Project's presenter setting is `always` (the default), THE Presenter SHALL request one CSP from the configured LLM_Provider whose only sources are the Turn_Record source, the turn's Work_Check sources, and the spans the agent obtained through the Span_Tool in that turn.
4. THE Presenter SHALL run that CSP through the engine CSP_Pipeline validation, provenance splice, claim derivation, Belnap aggregation, and Allen checks (engine Req 1, 2, 11, 12) before release.
5. IF a claim in the Presenter CSP states that a file changed, a command ran, a command or check passed or failed, or an approval was given, and that statement contradicts the Turn_Facts, THEN THE Presenter SHALL set that claim's derivation to CONFLICT_DETECTED.
6. IF the Presenter CSP is a SYSTEM_ERROR, THEN THE Agent_View SHALL show the Turn_Facts and the agent's final message labelled as unverified, and SHALL NOT show any Presenter claim for that turn.
7. THE Agent_View SHALL label agent message text as agent text and SHALL NOT style it with the styling of any EpistemicDerivation.
8. WHERE the Project's presenter setting is `on_demand`, THE Presenter SHALL run only when the user asks for a summary of a turn.

### Requirement 9: Permission_Bridge

**User Story:** As the operator approving agent actions from my phone or desk, I want every action the agent asks to take to go through the same deterministic risk gate as any other change, shown as the real diff or command, so that a misheard "yes" or a persuasive agent can never execute a dangerous change.

#### Acceptance Criteria

1. WHEN a PERMISSION_REQUEST arrives, THE Permission_Bridge SHALL build an Agent_Action by deterministic code from the tool call `kind`, `rawInput`, `locations`, `content` and the request `_meta`, with no model call and no use of agent message text.
2. THE Permission_Bridge SHALL set `action_kind` from the tool call: `edit` → FILE_WRITE, `delete` → FILE_DELETE, `move` → FILE_MOVE, `execute` → COMMAND_EXEC, `fetch` → NETWORK, a tool served by an MCP server → MCP_TOOL, and anything else → OTHER.
3. THE Permission_Bridge SHALL set `target_resource` to the absolute normalized path with symlinks resolved, the full command line with working directory, the URL, or the MCP server and tool name; `target_scope` to that path relative to the Project_Root or `outside:<absolute path>`; `state_before` to the SHA-256 and content (up to 1 MiB) of the existing file, or ABSENT; and `state_after` to the proposed content or command.
4. THE Permission_Bridge SHALL submit each Agent_Action, except a request for a Trusted_Tools tool answered under Requirement 3 criterion 2 and a request decided by the Autonomy_Policy under Requirement 25 criterion 6, as a HITL_Proposal with `human_rationale` generated from a fixed template of the Agent_Action fields, and the engine Mutation_Risk_Gate (engine Req 13) SHALL assign the risk tier and route it.
5. THE Permission_Bridge SHALL raise the assigned risk tier to at least MEDIUM for FILE_DELETE, FILE_MOVE, COMMAND_EXEC, NETWORK and MCP_TOOL actions, and to HIGH_CRITICAL for OTHER actions and for any action whose `target_resource` intersects a Critical_Scope of Requirement 1 criterion 5 or of the Project.
6. WHEN the Mutation_Risk_Gate executes the HITL_Proposal under engine Req 13, THE Permission_Bridge SHALL answer the agent with the option of kind `allow_once`; WHEN it is declined, THE Permission_Bridge SHALL answer with the option of kind `reject_once`.
7. THE Permission_Bridge SHALL NOT select an option of kind `allow_always` or `reject_always`.
8. WHILE a HITL_Proposal from a PERMISSION_REQUEST is deferred to the Continuity_Ledger under engine Req 13.8, 13.16 or 13.19, THE Permission_Bridge SHALL keep the agent's request unanswered for up to the Project's Max_Hold (default 30 min, range 1 to 240 min); IF Max_Hold passes, THEN THE Permission_Bridge SHALL answer `reject_once`, set the ledger entry to DECLINED, and send a `notice` with code APPROVAL_HOLD_EXPIRED.
9. WHEN the turn is cancelled, or the child process exits, while a permission request is unanswered, THE Permission_Bridge SHALL answer with outcome `cancelled` if the process is alive, execute nothing, and set the matching ledger entry to SUPERSEDED.
10. THE Permission_Bridge SHALL answer each permission request at most once, and SHALL discard any `hitl.answer` for a request already answered and send a `notice` (engine Req 13.18).
11. WHEN a permission request is answered from one client, THE CAPME_Bridge SHALL withdraw the request on every other client of that session within 1 s.
12. THE approval view SHALL show, for FILE_WRITE, a diff between `state_before` and `state_after`; for FILE_DELETE and FILE_MOVE, the paths and the before hash; for COMMAND_EXEC, the full command line and working directory; for NETWORK, the full URL and method; and for MCP_TOOL, the server, tool and arguments.
13. FOR ALL PERMISSION_REQUEST sequences and all `hitl.answer` sequences, THE Permission_Bridge SHALL send `allow_once` for an action whose final risk tier is HIGH_CRITICAL only after an APPROVE that meets none of the rejection conditions of engine Req 13.9 (desk-only invariant).

### Requirement 10: Ungated action detection

**User Story:** As the operator, I want to know at once if the agent changed anything without asking, so that the lack of a sandbox cannot hide unapproved changes.

#### Acceptance Criteria

1. WHEN an Agent_Turn ends, THE Agent_Gateway SHALL record as an Ungated_Action every TOOL_CALL whose tool kind is `edit`, `delete`, `move`, `execute` or `fetch`, whose final status is `completed`, and for which the Permission_Bridge sent no `allow_once` and the Autonomy_Policy in force for that turn does not decide ALLOW (Requirement 25 criterion 8).
2. WHEN an Agent_Turn ends and a Work_Diff is available under Requirement 11, THE Agent_Gateway SHALL record as an Ungated_Action every changed path that is not the target of an approved or Policy_Allowed FILE_WRITE, FILE_DELETE or FILE_MOVE in that turn, is not explained by an approved or Policy_Allowed COMMAND_EXEC in that turn, and is not matched by the Project's diff-ignore patterns.
3. WHEN an Ungated_Action is recorded, THE Agent_Gateway SHALL create a Continuity_Ledger entry with status PINNED_UNRESOLVED and `defer_reason` UNGATED_ACTION (a new Defer_Reason), send a `notice` with code UNGATED_ACTION, and THE Earcon_Engine SHALL play ALERT_CONFLICT.
4. WHERE the Project's `on_ungated` setting is `suspend` (the default), WHEN an Ungated_Action is recorded, THE Agent_Gateway SHALL send no further prompt to that session until the user marks every UNGATED_ACTION entry of the session resolved at the Desktop_Client.
5. WHERE the Project's `on_ungated` setting is `alert`, THE Agent_Gateway SHALL continue the session after criterion 3.
6. THE Agent_View SHALL show Ungated_Actions in every Render_Cell, including KINETIC by speech.

### Requirement 11: Work verification

**User Story:** As the operator, I want CAPME itself to measure what changed and to run my checks, so that "tests pass" and "file updated" are facts, not agent claims.

#### Acceptance Criteria

1. WHEN an Agent_Turn starts and the Project_Root is a git work tree, THE Work_Verifier SHALL snapshot `HEAD`, the porcelain status, and the SHA-256 of every modified and untracked file not ignored by git; WHEN the turn ends, THE Work_Verifier SHALL compute the Work_Diff against that snapshot.
2. WHERE the Project_Root is not a git work tree, THE Work_Verifier SHALL snapshot path, size, modification time and SHA-256 of every file under the root up to the Project's file limit (default 20,000 files and 512 MiB), and IF the limit is exceeded, THEN THE Work_Verifier SHALL mark the Work_Diff unavailable for that turn and say so in the Turn_Facts.
3. THE Work_Verifier SHALL store each Work_Diff, with a unified diff of changed UTF-8 text files up to 1 MiB per file, as a source titled `workdiff/<agent_session_id>/<turn_index>`.
4. THE Work_Verifier SHALL run a Check_Command only when the user requests it, or after an Agent_Turn when that Check_Command has `run_after_turn` true, and only from the Check_Commands stored on the Project.
5. THE Work_Verifier SHALL run each Check_Command with its configured argv (no shell), a working directory inside the Project_Root, its timeout (default 600 s, range 1 to 7200 s) and its memory cap (default 4 GiB, applied with a systemd user scope), one Check_Run at a time across all Projects, and SHALL store exit code, duration, and the last 1 MiB of stdout and stderr as a source titled `check/<agent_session_id>/<check_run_id>`.
6. THE Work_Verifier SHALL mark a Check_Run STALE when an approved FILE_WRITE, FILE_DELETE, FILE_MOVE or COMMAND_EXEC, or an Ungated_Action, happened in the same session after the Check_Run started.
7. IF a systemd user scope cannot be created, THEN THE Work_Verifier SHALL refuse to run the Check_Command and send a `notice` with code CHECK_UNCAPPED, unless the Project setting `allow_uncapped_checks` is true.
8. IF a Check_Run exceeds its timeout or memory cap, THEN THE Work_Verifier SHALL stop its process group and record the result as TIMEOUT or OUT_OF_MEMORY.

### Requirement 12: Source folders and the SourceStore

**User Story:** As the operator, I want my documents usable as citable evidence with exact spans, so that answers and agent claims about them can be checked.

#### Acceptance Criteria

1. THE SourceStore SHALL implement engine design component 1 (`SourceStore`, `LocalFileSourceStore`): unique `source_title`s, immutable snapshots keyed by `source_id = sha256(content)`, and byte offsets that stay valid after the file changes.
2. THE SourceStore SHALL index files under each Source_Folder with the extensions `.txt`, `.md`, `.markdown`, `.rst`, `.csv`, `.json`, `.yaml`, `.yml`, `.toml`, and the source-code extensions listed in configuration, as UTF-8 text, and `.pdf` files as their extracted UTF-8 text with a page marker line before each page.
3. THE SourceStore SHALL title each file with its path relative to its Source_Folder, prefixed by the folder's label when the Project has more than one Source_Folder.
4. IF a file is not valid UTF-8, has no extractable text, exceeds the per-file limit (default 20 MiB), or would push the Project over its source limit (default 2 GiB), THEN THE SourceStore SHALL skip it and list it with the reason on the Project's source page.
5. THE SourceStore SHALL skip `.git`, `node_modules`, every Critical_Scope of Requirement 1 criterion 5 other than the Source_Folders themselves, and the Project's ignore patterns.
6. THE SourceStore SHALL index snapshot text in Memory_Tier L4 with full-text search and return, for a query, at most the configured number of spans (default 12) as (`source_title`, `byte_start`, `byte_end`) with `byte_start` and `byte_end` on UTF-8 character boundaries.
7. WHEN a file's size or modification time changes, THE SourceStore SHALL hash it, and IF the hash differs, THEN THE SourceStore SHALL add a new snapshot and point the title at it, keeping earlier snapshots.
8. THE SourceStore SHALL keep every snapshot cited by any stored CSP or Turn_Record.
9. THE SourceStore SHALL open Source_Folders read-only and SHALL NOT write, move or delete any file in them.
10. FOR ALL snapshots and all spans returned under criterion 6, reading bytes [`byte_start`, `byte_end`) of the snapshot SHALL return valid UTF-8 equal to the span text returned (span fidelity property).

### Requirement 13: Span_Tool

**User Story:** As the operator, I want the agent to cite my sources with exact spans, so that its answers pass the same provenance checks as CAPME's own answers.

#### Acceptance Criteria

1. THE Span_Tool SHALL be a stdio MCP server named `capme-sources` that THE Kiro_ACP_Backend passes in `mcpServers` of every `session/new` and `session/load`.
2. THE Span_Tool SHALL provide the tools `list_sources` {} → titles with `source_id` and size, `search_sources` {`query`, `limit` ≤ 20} → spans with `source_title`, `source_id`, `byte_start`, `byte_end`, `text`, and `read_span` {`source_title`, `byte_start`, `byte_end`} → `text`, refusing ranges longer than 64 KiB.
3. THE Span_Tool SHALL serve only the sources of the Project bound at launch and that Project's Turn_Records, Work_Diffs and Check_Runs, and SHALL refuse every other title.
4. THE Span_Tool SHALL open CAPME's stores read-only and make no network request and no model call.
5. WHEN the Span_Tool returns a span, THE Agent_Gateway SHALL record the returned (`source_title`, `source_id`, `byte_start`, `byte_end`) in the Turn_Record so that the Presenter can cite it.
6. THE read-only tool table of Requirement 3 criterion 4 SHALL list the three Span_Tool tools, so that a Project may trust them.

### Requirement 14: Agent_View rendering per Render_Cell

**User Story:** As the operator, I want agent work shown in the form that fits where I am, so that I can follow and steer it at the desk, at a glance, or by ear.

#### Acceptance Criteria

1. THE Agent_View_Compiler SHALL compute each Agent_View by deterministic code from the Agent_Session state, the Turn_Facts, the Presenter CSPs and the Render_Cell, with a TypeScript port and a Kotlin port that produce equal output on a shared fixture set.
2. WHILE the Render_Cell is DEEP_AUDIT_DESKTOP, THE Agent_View SHALL show the session timeline (prompts, agent text, plan entries, tool calls with status), the pending approvals with the approval view of Requirement 9 criterion 12, the Turn_Facts, each Presenter CSP through the engine DEEP_AUDIT_DESKTOP renderer with spans linked to their source bytes, Check_Runs, and USAGE including context percent.
3. WHILE the Render_Cell is DEEP_AUDIT_MOBILE, THE Agent_View SHALL show the content of criterion 2 in the engine bottom-sheet layout, with unified rather than side-by-side diffs and tool output collapsed by default.
4. WHILE the Render_Cell is GLANCEABLE_MOBILE or GLANCEABLE_DESKTOP, THE Agent_View SHALL show the Session_Status as a status label, the `bluf_headline` of the latest Presenter CSP, the counts of changed files, pending approvals, Ungated_Actions, and passing, failing and STALE Check_Runs, and, for the oldest pending approval whose `allowed_surfaces` include TAP, the engine thumb-zone Approve, Decline and Pin for Desk controls.
5. WHILE the Render_Cell is KINETIC_MOBILE or KINETIC_DESKTOP, THE Agent_View SHALL present the session by speech and earcons under Requirement 15 and show only the Session_Status label.
6. THE Agent_View SHALL satisfy the engine viewport non-occlusion and thumb-zone rules (engine Req 8) in every mobile Render_Cell.
7. THE Desktop_Client and the Android_App SHALL render agent and tool text as plain text or sanitized Markdown with no raw HTML, no script execution, and no automatic loading of remote content.
8. THE Desktop_Client SHALL provide a project home showing each Project's sessions, their Session_Status, pending approvals, and the Spec_Inspector verdict when one exists.

### Requirement 15: Voice and kinetic operation

**User Story:** As the operator on the move, I want to start and steer agent work by voice and hear only what matters, so that I can keep projects moving with my hands and eyes busy.

#### Acceptance Criteria

1. WHILE an Agent_Session is open on the client, WHEN a Transcript is not dispatched as an engine voice intent (engine Req 15), THE Voice_Intent_Resolver SHALL read the prompt back as "Sending: <prompt>" and send it as `agent.prompt` with `input` VOICE 2 s after the read-back ends, unless the user says a stop phrase before then.
2. WHEN a voice prompt is sent, THE CAPME SHALL speak a fixed acknowledgement chosen by deterministic code, with no model call, within the engine Req 15.15 dispatch budget.
3. THE CAPME SHALL speak, in KINETIC, only these milestones: a permission request (its risk tier and the template summary of Requirement 9 criterion 4), turn end (the Presenter `bluf_headline`, or a Turn_Facts sentence from a fixed template if the Presenter CSP is not released within 20 s of turn end), STALLED, FAILED, Budget warnings, and Ungated_Actions.
4. THE CAPME SHALL NOT speak streamed agent text in KINETIC, and SHALL space milestones other than permission requests and Ungated_Actions at least 15 s apart, keeping only the latest pending one.
5. WHILE an Agent_Session is open, THE Voice_Intent_Resolver SHALL map the stop phrases to `agent.control` cancel, "status" to a Session_Status and Turn_Facts sentence from a fixed template, and the approve, decline and pin intents to the engine Req 13 and Req 14 flows.
6. THE Earcon set SHALL be extended with AGENT_DONE and AGENT_FAILED, synthesised on both clients under engine Req 9; THE Earcon_Engine SHALL play PROMPT_HITL for a permission request, AGENT_DONE for a turn ending with END_TURN, AGENT_FAILED for FAILED, BACKEND_CRASHED or BACKEND_ERROR, and ALERT_CONFLICT for an Ungated_Action.
7. WHILE no Agent_Session is open on the client, THE CAPME SHALL handle a voice question through the Direct_Backend of the client's last-used Project.

### Requirement 16: Phone and desk on one agent session

**User Story:** As the operator, I want to start work on my phone and audit it at my desk, or the reverse, so that the device never decides what I can do with a session.

#### Acceptance Criteria

1. THE CAPME_Bridge SHALL deliver every Agent_Event of a session to every client subscribed to it, with each client choosing its own Render_Cell from its own Cognitive_Mode and Device_Class.
2. THE Agent_Gateway SHALL accept prompts for a session from every subscribed client into the single queue of Requirement 4 criterion 4.
3. WHEN the Android_App sends `desk.open.request`, THE CAPME_Bridge SHALL send `desk.open` to every connected Desktop_Client, and THE Desktop_Client SHALL show a banner that opens that session and turn in DEEP_AUDIT_DESKTOP when selected.
4. WHEN an approval is pinned for the desk on any client, THE Desktop_Client SHALL show it under engine Req 14.15 with its approval view.
5. WHEN the Android_App starts without a stored connection, THE Android_App SHALL show a connect screen that asks for the backend address (an `https://` URL) and the bearer token, and SHALL NOT open any other screen until a connection test succeeds.
6. THE Android_App SHALL store the bearer token only encrypted with a key held in the Android Keystore, SHALL NOT write it to logs, backups or the clipboard, and SHALL show it masked.
7. WHEN the user runs the connection test, THE Android_App SHALL report one of CONNECTED, UNREACHABLE, TLS_FAILED, TOKEN_REJECTED (HTTP 401) or NOT_CAPME (a reply that is not the CAPME_Bridge), and SHALL accept only `https://` addresses with certificate validation by the platform trust store.
8. WHILE the Android_App has a stored connection, THE Android_App SHALL let the user change or delete it from a settings screen, and deleting it SHALL remove the stored token and return to the connect screen.

### Requirement 17: Hydration, audit trail and export

**User Story:** As the operator, I want every past answer and agent turn to be reopenable in any mode and traceable down to source bytes, so that I can audit work weeks later or hand it to someone else.

#### Acceptance Criteria

1. THE CAPME SHALL store every released CSP in full in Memory_Tier L3 under its `message_id` (engine Req 20.6), with the `source_id` of every snapshot it cites.
2. WHEN the user opens a stored CSP or Agent_Turn in any Render_Cell, THE Desktop_Client and the Android_App SHALL render it from stored data only, with no model call.
3. FOR ALL stored CSPs and a fixed compiler version, compiling the CSP for a Render_Cell twice SHALL produce equal output (rehydration determinism).
4. THE Desktop_Client SHALL let the user navigate from a Continuity_Ledger entry to its CSP, from a claim to its spans, from a span to the snapshot bytes, and from an Agent_Action to the permission request, the decision, and the resulting file hash in the Work_Diff.
5. WHEN the user exports an Agent_Session, THE CAPME SHALL write an Audit_Bundle containing its Turn_Records, CSPs, cited snapshots, Work_Diffs, Check_Runs, ledger entries, and a manifest with the SHA-256 of every file, with secrets redacted.
6. THE CAPME SHALL provide `python -m capme.audit verify <bundle or agent_session_id>`, which checks the Turn_Record hash chain, the manifest hashes, and that every cited span's bytes match its snapshot, makes no network request and no model call, and exits non-zero on any failure.
7. THE CAPME SHALL keep records until the user deletes them, and on deletion SHALL remove snapshots no longer cited by any remaining record.

### Requirement 18: Budgets and resource limits

**User Story:** As the operator on one machine with a credit allowance, I want CAPME to stop before it overspends or runs the machine out of memory, so that one runaway session cannot hurt everything else.

#### Acceptance Criteria

1. THE Budget_Guard SHALL sum USAGE credits per Project per local calendar day from Kiro_ACP_Backend turns, and Muse input and output tokens per Project per day from the Direct_Backend and the Presenter.
2. WHEN a Project's daily spend reaches 80% of a Budget, THE Budget_Guard SHALL send a `notice` with code BUDGET_WARNING once per day per Budget.
3. WHILE a Project's daily spend is at or above a Budget, THE Agent_Gateway SHALL send no new prompt to a backend governed by that Budget and SHALL send a `notice` with code BUDGET_EXHAUSTED, until the next day or until the user raises the Budget at the Desktop_Client.
4. THE Agent_Gateway SHALL run at most the configured number of kiro-cli child processes at once (default 2, range 1 to 4), and SHALL refuse a further start or resume with a `notice` of code AGENT_LIMIT_REACHED.
5. WHERE a systemd user scope can be created, THE Kiro_ACP_Backend SHALL run each child under a memory cap (default 2 GiB) with swap disabled for the scope.
6. IF the host's available memory is below the configured floor (default 2 GiB) when a child or Check_Run is about to start, THEN THE CAPME SHALL refuse to start it and send a `notice` with code LOW_MEMORY stating the available amount.
7. WHEN a session's reported context use reaches 80%, THE Agent_View SHALL show a warning, and THE Desktop_Client SHALL offer compaction through the backend's compaction method when the backend advertises one.

### Requirement 19: Reliability and recovery

**User Story:** As the operator, I want crashes and restarts to leave a clear, consistent state with nothing silently approved or lost, so that I can trust the system with real work.

#### Acceptance Criteria

1. IF a kiro-cli child exits while an Agent_Turn runs, THEN THE Agent_Gateway SHALL end the turn with `stop_reason` BACKEND_CRASHED, store the Turn_Record, set the session to FAILED, handle pending permission requests under Requirement 9 criterion 9, and send a `notice` with code AGENT_CRASHED and the redacted stderr tail.
2. THE Agent_Gateway SHALL NOT resend a prompt automatically after a crash or restart.
3. WHEN the CAPME backend starts, THE Agent_Gateway SHALL set every session recorded as RUNNING, WAITING_ON_USER or STALLED to INTERRUPTED, set their unanswered permission ledger entries to SUPERSEDED, and stop every kiro-cli process recorded in its process table as started by CAPME that is still running.
4. WHEN the CAPME backend shuts down, THE Agent_Gateway SHALL cancel running turns, answer pending permission requests with outcome `cancelled`, wait up to 10 s for children to exit, and then kill their process groups.
5. IF a write of a session record, Turn_Record or permission decision to Memory_Tier L3 fails, THEN THE Agent_Gateway SHALL send no `allow_once` that depends on the failed write, answer the request with `reject_once` when the process is alive, pause the session, and send a `notice` with code AGENT_RECORD_WRITE_FAILED.
6. WHEN a client disconnects, THE Agent_Gateway SHALL continue the session, and WHEN it reconnects, the client SHALL catch up under Requirement 6 criterion 5.
7. FOR ALL interleavings of permission requests, answers, cancels, crashes and restarts, THE Permission_Bridge SHALL send at most one answer per permission request and SHALL never send `allow_once` for a request whose HITL_Proposal the Mutation_Risk_Gate did not execute (no-orphan-approval invariant).

### Requirement 20: Security

**User Story:** As the operator, I want the agent front end to add no new way in to my machine or my secrets, so that running agents from my phone is safe.

#### Acceptance Criteria

1. THE CAPME SHALL apply engine Req 23 to every endpoint, event and log line introduced by this spec.
2. THE CAPME SHALL treat agent text, tool output, source text and Turn_Record content as untrusted data: render it as text, never execute it, and never use it to build approval summaries, risk inputs, Critical_Scope decisions or Check_Commands.
3. THE Agent_Gateway SHALL accept Project and Check_Command changes only from a Desktop_Client connection, and SHALL reject them from the Android_App and from any agent-originated path.
4. THE CAPME SHALL store Project configuration in the CAPME_Data_Dir, which is a Critical_Scope of every Project under Requirement 1 criterion 5.
5. THE Presenter SHALL mark the Turn_Record and Work_Check sources as data in its prompt, and its output SHALL pass the engine verification path of Requirement 8 criterion 4 regardless of content.
6. THE Audit_Bundle export SHALL contain no configured secret value.

### Requirement 21: Spec_Inspector

**User Story:** As a project owner, I want to see how far a Kiro spec project has got and whether its checks pass, so that I know what is done and what is open without reading the files.

#### Acceptance Criteria

1. WHEN a Project_Root contains one or more `.kiro/specs/<name>/tasks.md` files, THE Spec_Inspector SHALL report per spec and per top-level section: tasks done, open and optional, tiers where `_Tier: N_` lines exist, and sections marked on hold by a line starting with `> ON HOLD`.
2. WHERE `verification/gate_status.json` and `verification/tier_registry.json` exist under the Project_Root, THE Spec_Inspector SHALL report gate entries by status and whether the Tier_Registry is stale relative to `tasks.md`.
3. THE Spec_Inspector SHALL print one verdict with its reasons: NOT READY if a ticked Tier 2 task has no gate entry or an entry other than PASSED or WAIVED, or the Tier_Registry is stale; READY WITH GAPS if none of those hold and there are WAIVED entries or open optional tasks in a section whose required tasks are all done; READY otherwise.
4. THE Spec_Inspector SHALL report each malformed task or metadata line with file and line number.
5. THE Spec_Inspector SHALL read files only, make no network request and no model call, and write nothing.
6. THE CAPME SHALL provide the Spec_Inspector as the command `python -m capme.inspect <path>` and as the project-home panel of Requirement 14 criterion 8.

### Requirement 22: Observability and the Doctor

**User Story:** As the operator, I want measured numbers for how the system behaves and one command that tells me what is broken, so that I can rely on it day to day.

#### Acceptance Criteria

1. THE Agent_Gateway SHALL record per Agent_Turn: prompt to first Agent_Event, prompt to first MESSAGE_CHUNK, turn duration, the time each permission request waited, Presenter latency, credits and tokens, and store them in Memory_Tier L3.
2. THE Desktop_Client SHALL show p50 and p95 of each criterion 1 metric over the last 100 turns per Project and per backend.
3. THE CAPME SHALL write structured JSON logs with redaction under engine Req 23.9.
4. THE Doctor SHALL check and report PASS or FAIL with a fix hint for each of: kiro-cli on PATH and its version, kiro-cli login, an ACP `initialize` round trip, the Muse key source and file permissions, a Model API model-list call, Ollama and `tev1` reachability, available memory against the configured floor, free disk in the CAPME_Data_Dir, systemd user scope support, the bind address and bearer token rules (engine Req 23.4 to 23.7), and the paths of every Project.
5. THE Doctor SHALL print no secret value and SHALL make no model generation call.

### Requirement 23: Configuration

**User Story:** As the operator, I want all settings in one validated file with documented defaults, so that a typo cannot silently change behaviour.

#### Acceptance Criteria

1. THE CAPME SHALL read the settings of this spec from the existing CAPME configuration file under the sections `[agent]`, `[muse]`, `[budgets]` and `[limits]`, with secrets only from environment variables or the files named in Requirement 5 criterion 4 (engine Req 23.6).
2. IF the configuration contains an unknown key or a value outside its range, THEN THE CAPME SHALL refuse to start and report the key and its line.
3. THE example configuration file SHALL list every setting of this spec with its default and range.
4. THE CAPME SHALL store per-Project settings with the Project under Requirement 1 and use the configuration file values as defaults for new Projects.

### Requirement 24: Multi-spec verification pipeline

**User Story:** As the developer building this spec, I want the verification pipeline to handle a second spec without mixing its tasks with the engine's, so that Tier 2 tasks here get the same locked-harness gate.

#### Acceptance Criteria

1. THE Verification_MCP, the task hooks, the Tier_Registry and the Gate_Status_File SHALL key every task by (`spec`, `task_id`), where `spec` is the directory name under `.kiro/specs/`.
2. WHEN the pipeline first runs after this change, THE Verification_MCP SHALL migrate existing Tier_Registry and Gate_Status_File entries to `spec` `capme-engine` without changing any status, timestamp, or hash.
3. THE spec slicer (`scripts/spec_slice.py`) SHALL accept `--spec <name>` with `capme-engine` as the default.
4. THE workflow step script and the Verifier_Compiler, Vanilla_Baseline_Agent and Arbiter_Agent definitions SHALL read the requirements, design and tasks files of the spec named by the task.
5. THE locked harness of a task in this spec SHALL live in the existing per-language harness directory under an added `<spec>` path segment before the task id, and the engine harness paths SHALL stay unchanged.
6. FOR ALL engine tasks, the gate result after this change SHALL equal the gate result before it (backward compatibility).
7. WHEN a defect is found in a task's code after that task's Tier 2 gate is PASSED (by the vanilla baseline, by a live test, or by a later task), THE Verification_MCP SHALL record a HARDENED_FALSE_NEGATIVE event in the Verification_Log with `spec`, `task_id`, the violated requirement criterion, a one-line defect summary, the finder (`vanilla`, `live_test` or `later_task`) with the test or task id, and the task id of the fix, through a Verification_MCP tool and not by a hand edit of the log.
8. THE Showcase_Report SHALL include a "hardened false negatives" row in each Tier 2 task table and one section per HARDENED_FALSE_NEGATIVE event, built only from the Verification_Log, and SHALL remain byte-identical when generated twice from the same inputs.

### Requirement 25: Autonomy levels

**User Story:** As the operator running long agent work unattended, I want to choose per Project how much the agent may do without asking, with fixed hard stops that no setting removes, so that a long run does not need me every minute and still cannot do the few things that must never happen unattended.

#### Acceptance Criteria

1. THE Agent_Gateway SHALL accept a change of a Project's `autonomy`, `routine_commands`, `hard_stop_commands`, `unlisted_action` and `max_turn_min` only from a Desktop_Client connection (Requirement 20 criterion 3), and the change SHALL apply from the next Agent_Turn (Requirement 1 criterion 8).
2. WHERE a Project's `autonomy` is ROUTINE or YOLO, WHEN a Kiro_ACP_Backend session starts or resumes, and again before each Agent_Turn after an autonomy change, THE Kiro_ACP_Backend SHALL write the Project's Policy_Profile, select it with `session/set_config_option` (`mode`), and check that the reported current mode equals it; IF the profile cannot be written, is not advertised as a mode, or is not applied, THEN THE Kiro_ACP_Backend SHALL send no prompt, set the Agent_Session to FAILED, and send a `notice` with code AGENT_POLICY_UNAVAILABLE.
3. THE Autonomy_Policy SHALL decide, for each Agent_Action and Autonomy_Level: at ASK, ASK for every Action_Kind except Trusted_Tools requests; at ROUTINE, ALLOW for FILE_WRITE, FILE_DELETE and FILE_MOVE whose targets are under the Project_Root and outside every Critical_Scope, ALLOW for COMMAND_EXEC that matches `routine_commands` or a Check_Command, and ASK otherwise; at YOLO, ALLOW for every action that is not a Hard_Stop and does not intersect a Project-configured `critical_scopes` entry, and ASK for an action that intersects one; and at ROUTINE and YOLO, DENY for every Hard_Stop.
4. THE Autonomy_Policy SHALL treat as Hard_Stops, in addition to the Project's `hard_stop_commands`, and SHALL NOT allow any of them to be removed: a FILE_WRITE, FILE_DELETE or FILE_MOVE that intersects a Critical_Scope of Requirement 1 criterion 5 (which covers paths outside the Project_Root, secret and credential files, `~/.kiro/**` and the CAPME_Data_Dir); a COMMAND_EXEC that runs `sudo`, runs `git push` with `--force`, `-f` or `--force-with-lease` or with `main` or `master` as the target ref, pipes a download (`curl`, `wget`) into a shell or interpreter, or runs a recursive `rm` on a path that resolves outside the Project_Root; and any action while a Budget governing the session is exhausted under Requirement 18 criterion 3.
5. THE Autonomy_Policy SHALL split compound commands on `;`, `&&`, `||` and `|`, and SHALL unwrap `sh -c`, `bash -c`, `env`, `nohup`, `timeout` and `xargs`, before it matches a COMMAND_EXEC against Hard_Stops, `routine_commands` and Check_Commands.
6. WHEN a permission request arrives for a Project at ROUTINE or YOLO, THE Permission_Bridge SHALL answer `reject_once` without a HITL_Proposal and send a `notice` with code HARD_STOP_BLOCKED if the Autonomy_Policy decides DENY; SHALL answer `allow_once` without a HITL_Proposal if it decides ALLOW, or if it decides ASK for an action whose risk tier is below HIGH_CRITICAL while `unlisted_action` is ALLOW; and SHALL otherwise use Requirement 9, sending a `notice` with code RUN_NEEDS_YOU when the request is deferred.
7. THE Agent_Gateway SHALL record every Autonomy_Policy decision used for a turn in the Turn_Record, with the Autonomy_Level, the SHA-256 of the Policy_Profile in force, the decision and the matched rule.
8. WHEN an Agent_Turn of a Project at ROUTINE or YOLO ends, THE Agent_Gateway SHALL classify every completed TOOL_CALL of kind `edit`, `delete`, `move`, `execute` or `fetch` as exactly one of BRIDGE_APPROVED, POLICY_ALLOWED or UNGATED by re-evaluating its tool call input with the Autonomy_Policy in force for that turn, and SHALL record each UNGATED call, each call that matches a Hard_Stop, and each Work_Diff path inside a Project-configured `critical_scopes` entry that no approved FILE_WRITE, FILE_DELETE or FILE_MOVE targeted, as an Ungated_Action under Requirement 10 criteria 3 and 4; at ROUTINE and YOLO a Policy_Allowed COMMAND_EXEC SHALL NOT explain a change inside a Project-configured `critical_scopes` entry under Requirement 10 criterion 2.
9. THE Agent_Gateway SHALL NOT send a `notice` for a Policy_Allowed action; WHERE a Project's `autonomy` is ROUTINE or YOLO, THE Agent_Gateway SHALL send a `notice` with code RUN_FINISHED when an Agent_Turn ends and the prompt queue is empty, except as criterion 13 says.
10. WHERE a Project's `autonomy` is ROUTINE or YOLO, IF an Agent_Turn runs longer than the Project's `max_turn_min` (default 120 min, range 5 to 1440 min), not counting time the session spends WAITING_ON_USER, THEN THE Agent_Gateway SHALL cancel the turn under Requirement 4 criterion 6 and send a `notice` with code TURN_TIME_LIMIT.
11. THE Kiro_ACP_Backend SHALL write the Policy_Profile only to a path inside a Critical_Scope of Requirement 1 criterion 5, so that the agent's own writes to it are Hard_Stops.
12. FOR ALL Projects, Autonomy_Levels and Agent_Actions, the Autonomy_Policy SHALL NOT decide ALLOW for a Hard_Stop, and its decision SHALL be a deterministic function of the Project configuration and the Agent_Action (hard-stop invariant).
13. WHERE a Project's `autonomy` is ROUTINE or YOLO, WHEN an Agent_Turn ends with `stop_reason` END_TURN, the prompt queue is empty, and the last non-empty line of the agent's final message text ends with a question mark, THE Agent_Gateway SHALL send a `notice` with code RUN_NEEDS_YOU and reason AGENT_QUESTION in place of RUN_FINISHED; the notice text SHALL be fixed and SHALL NOT contain agent text (Requirement 20 criterion 2).
14. WHERE a Project's `autonomy` is ROUTINE or YOLO, THE Agent_Gateway SHALL accept a Max_Hold of up to 1440 min for that Project (default 720 min at those levels) in place of the range of Requirement 9 criterion 8, and SHALL send the RUN_NEEDS_YOU notice of criterion 6 again when half of the Max_Hold has passed without an answer.

### Requirement 26: Data-centric views on the desk

Added 2026-11-13 (user-approved): a minimal, extensible generative view layer for the Desktop_Client. The Android_App is not changed by this requirement.

**User Story:** As the operator at the desk, I want agent work shown in the form that fits the data (tables and charts for numbers, diffs for changes, timelines for events, diagrams for relationships), so that I understand a lot of work quickly, and I want new kinds of view to be addable later without rewriting the screens.

#### Acceptance Criteria

1. THE CAPME SHALL describe each data-centric view as a View_Spec: a versioned JSON document holding a tree of View_Components, each with a `kind` from the Component_Registry, layout properties, an optional title, and at most one binding that names a Data_Catalog entry; a View_Spec SHALL carry no data value other than titles and labels.
2. THE Data_Catalog SHALL compute each entry by deterministic code from stored records only (Turn_Records, Turn_Facts, Work_Checks, ledger entries, usage and Budget records), with no model call, and SHALL type each entry as one View_Data shape.
3. THE Component_Registry SHALL declare for each View_Component kind the View_Data shapes it accepts and the schema of its layout properties; the kinds SHALL include `stack`, `grid`, `section`, `metric`, `metric_tiles`, `table`, `file_list`, `timeline`, `bar_chart`, `line_chart`, `sparkline`, `graph` and `text`.
4. WHEN the backend serves a view, THE CAPME SHALL validate the View_Spec against its schema, the Component_Registry and the limits of design A26, resolve every binding, and send the View_Spec with the resolved View_Data and the SHA-256 of that data; IF validation fails, THEN THE CAPME SHALL serve the built-in default View_Template for the same scope instead and log the reason.
5. THE View_Compiler SHALL be a pure function of the View_Spec, the resolved View_Data, the Render_Cell and the display settings, and every value it shows in a data-bound View_Component SHALL come from that component's binding through the formatting functions of design A26.
6. IF a binding is not resolved, THEN THE View_Compiler SHALL show that View_Component as unavailable with the binding name and SHALL NOT show a substitute value; IF a View_Component kind is not in the client's Component_Registry, THEN THE View_Compiler SHALL show the component's bound data in the generic fallback table.
7. WHILE the Render_Cell is GLANCEABLE_DESKTOP, THE View_Compiler SHALL show View_Components marked `full` collapsed to their title and item count; WHILE the Render_Cell is DEEP_AUDIT_DESKTOP, THE View_Compiler SHALL show every View_Component expanded.
8. THE View_Components SHALL offer only the actions open turn, open source span, open Work_Diff entry and run Check_Command, through the existing routes; THE View_Compiler SHALL NOT produce an approve, decline or pin control, and approvals SHALL stay in the Agent_View of Requirement 14.
9. THE View_Compiler SHALL render `text` View_Data as sanitized Markdown under Requirement 14 criterion 7, and SHALL label text written by an agent or a model with its author.
10. THE CAPME SHALL ship the View_Template `session_summary` (Turn_Facts tiles, files changed, Check_Runs, usage per turn, timeline, Ungated_Actions); THE Desktop_Client session view SHALL show it as a Summary tab beside the Agent_View.
11. FOR ALL View_Specs, resolved View_Data, Render_Cells and display settings, compiling twice SHALL produce equal output (view determinism).
12. THE Android_App SHALL keep the Agent_View of Requirement 14 and SHALL NOT be required to render View_Specs.

### Requirement 27: Catch-up report

Added 2026-11-13 (user-approved).

**User Story:** As the operator coming back to the desk after unattended agent work, I want one combined report of everything I have not seen across a Project's sessions (what was done, what failed and was fixed, what needs me, what it cost), arranged to fit the content, so that I do not have to open each turn.

#### Acceptance Criteria

1. THE CAPME SHALL keep a Last_Viewed_Marker per Project and per Desktop_Client, and SHALL move it only forward and only when the user marks a Project_Report as seen.
2. WHEN the user opens a Project at the desk, THE Desktop_Client SHALL show how many Agent_Turns, failing Check_Runs, Ungated_Actions and pending approvals are newer than its Last_Viewed_Marker, and SHALL offer a Project_Report for that window or for a date range the user picks.
3. THE Data_Catalog SHALL provide, for a Project and a time window, entries for: turns per session, files changed per session, Check_Run results over time, the fail-then-pass chain of each Check_Command as a `graph`, crashed and FAILED sessions, Ungated_Actions, approvals by outcome with wait times, credits and tokens per day, Budget warnings, and open items (failing Check_Runs, pending approvals, and RUN_NEEDS_YOU notices with no later Agent_Turn).
4. THE CAPME SHALL ship the Project_Report View_Templates `catch_up` (the default), `failures_and_fixes`, `what_changed` and `cost`.
5. WHEN a Project_Report is generated, THE Report_Arranger SHALL request one Arrangement from the LLM_Provider configured for the Presenter, giving it only the View_Template's section keys, the shapes and allowed alternative kinds of its View_Components, and item counts computed by code, with all record text treated as data and not as instructions (Requirement 20 criterion 5).
6. THE Report_Arranger SHALL accept an Arrangement only if it validates against its schema, names only sections and alternatives of the chosen View_Template, and every narrative is at most 600 characters with no digit outside inline code spans; IF the Arrangement is rejected, the LLM_Provider fails, or a Budget governing the Project is exhausted, THEN THE CAPME SHALL use the deterministic default arrangement of design A27 and label the Project_Report "default layout".
7. THE Desktop_Client SHALL label every Project_Report narrative as model-written and SHALL NOT style it with the styling of any EpistemicDerivation.
8. THE CAPME SHALL store each Project_Report with its window, View_Spec, Arrangement, resolved View_Data and the SHA-256 of that data; opening a stored Project_Report SHALL render it from the stored data with no recomputation and no model call.
9. THE Desktop_Client SHALL link every row, point and node of a Project_Report to its Agent_Turn, Check_Run, Work_Diff entry or ledger entry through the navigation of Requirement 17 criterion 4.
10. WHERE an agent message contains a fenced `mermaid` block, THE Desktop_Client SHALL render it as a diagram labelled as drawn by the agent, with the renderer's strict security level and no HTML labels, and SHALL show the block as code if rendering fails.
11. FOR ALL Projects, time windows and stored records, a Project_Report SHALL include exactly the records of that Project whose timestamp lies inside the window, and the Arrangement SHALL NOT change the resolved View_Data (report soundness).

### Requirement 28: Verified catch-up narrative, evidence drill-down and session brief

Added 2026-11-20 (user-approved, additive: Requirement 27 is unchanged and its Arrangement narrative stays the fallback layout).

**User Story:** As the operator returning to the desk after a long gap, I want a catch-up that says in plain sentences what was asked, what was done and what is open, where every sentence has been checked against the stored records and I can open the exact evidence behind it, so that I can recover the thread of the work and audit it.

#### Acceptance Criteria

1. THE CAPME SHALL store one `permission_requests` row for every permission request it receives, including requests answered by Trusted_Tools and requests for reads inside the Project (these carry no proposal id), and SHALL move the row to its terminal state and set `answered_at` in the same write that records the answer; IF that write fails, THEN THE CAPME SHALL follow Requirement 19 criterion 5.
2. WHEN an Agent_Turn ends, THE CAPME SHALL run each Check_Command of the Project as a background task through the Work_Verifier, SHALL NOT delay the end of the turn for it, and SHALL store one `check_runs` row per run, including runs that end TIMEOUT, OUT_OF_MEMORY or REFUSED.
3. WHEN the Budget_Guard reaches a warning level, THE CAPME SHALL store one `budget_warnings` row for that Project, local day and budget key, and SHALL NOT store a second row for the same key.
4. THE Project_Report SHALL contain, computed from stored records only and with no model call, for each Agent_Turn in the window: the prompt, the stop reason, the files changed, the commands, the approval decisions with their consent capability and resource, the Check_Runs, and an excerpt of the agent's final message labelled as unverified agent text; WHERE the window holds no record, THE Project_Report SHALL say so.
5. WHEN an LLM_Provider is available, THE CAPME SHALL build an Evidence_Digest of the window with each span of at most 1 KiB, SHALL request one CSP whose claims cite spans of that digest, and SHALL accept it only if it passes the CSP validation of Requirement 1, has at most 8 claims, and each claim has at most 3 propositions and cites at most 2 spans.
6. THE CAPME SHALL keep a claim as Record_Verified only if its `fact_assertion` matches the stored records and every number, path and identifier in its statement appears verbatim in a span it cites; this decision SHALL NOT depend on the Jev_Classifier.
7. THE CAPME SHALL keep a claim that is not Record_Verified as Text_Supported only if its derivation under Requirement 11 is DIRECT_EXTRACTION or MULTI_HOP_INFERENCE with at least one cited span, and SHALL label it "model check, uncalibrated".
8. IF the stored records contradict a claim's `fact_assertion`, THEN THE CAPME SHALL show the claim as CONFLICT_DETECTED through the conflict marking of Requirement 11, labelled contradicted by records, and SHALL NOT present it as verified.
9. THE CAPME SHALL drop every other claim, SHALL show how many were dropped, and WHILE the Jev_Classifier is not ready SHALL keep only Record_Verified claims and SHALL say that the model check was unavailable.
10. IF the LLM_Provider fails, takes longer than 30 seconds, a Budget governing the Project is exhausted, or no claim survives, THEN THE CAPME SHALL show the deterministic content of criterion 4 alone and SHALL say why there is no narrative.
11. THE CAPME SHALL store the CSP of the narrative so that the audit navigation of Requirement 17 criterion 4 applies to it, and SHALL store with the Project_Report the claims, the basis of each claim and the number dropped; opening a stored Project_Report SHALL NOT call a model or the Jev_Classifier.
12. THE Desktop_Client SHALL offer, in addition to the actions of Requirement 26 criterion 8, the actions open ledger entry and open claim; every row, chart point and graph node of a Project_Report and of a Session_Brief SHALL link to its Agent_Turn, Check_Run, Work_Diff entry, ledger entry or claim, and following a link SHALL open the audit page at that item and leave the browser Back button returning to the report.
13. WHEN the user opens an Agent_Session, THE Desktop_Client SHALL show its Session_Brief above the session tabs: the last prompt, the last result and stop reason, the pending approvals, the failing Check_Runs, the open Ungated_Actions and the files changed since the last prompt, each linked under criterion 12; the Session_Brief SHALL NOT need a model call, and a summary added to it SHALL follow criteria 5 to 10.
14. THE narrative engine SHALL accept an optional question and SHALL treat it as data and not as instructions; no desk screen asks one under this requirement.
15. FOR ALL windows, stored records and narratives, every claim shown as Record_Verified or Text_Supported SHALL meet criterion 6 or 7, no Record_Verified claim SHALL contain a number, path or identifier absent from its cited spans, and the content of criterion 4 SHALL be equal with and without a provider.
