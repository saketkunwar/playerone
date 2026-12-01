import type { ReactElement } from "react";
import type { UnseenCounts } from "../views/reportApi";
import type { ProjectHomeRow } from "./model";
import { StatusBadge } from "./StatusBadge";

const plural = (n: number, one: string, many: string): string => `${String(n)} ${n === 1 ? one : many}`;

export interface ProjectHomeProps {
  rows: readonly ProjectHomeRow[];
  onCreate: () => void;
  onEdit: (projectId: string) => void;
  onArchive: (projectId: string) => void;
  onUnarchive: (projectId: string) => void;
  onOpenSession: (agentSessionId: string) => void;
  /** Optional controls; a button is shown only when its handler is given. */
  onStartSession?: (projectId: string) => void;
  onSources?: (projectId: string) => void;
  onBudget?: (projectId: string) => void;
  onMetrics?: (projectId: string) => void;
  onInspect?: (projectId: string) => void;
  /** Catch-up report (Req 27.2): unseen counts by project id, and the report button. */
  unseen?: Readonly<Record<string, UnseenCounts>>;
  onReport?: (projectId: string) => void;
}

export function ProjectHome(props: ProjectHomeProps): ReactElement {
  return (
    <section aria-label="Projects" data-testid="project-home">
      <h2>Projects</h2>
      <button type="button" data-action="create-project" onClick={props.onCreate}>
        New project
      </button>
      {props.rows.length === 0 && <p>No projects yet.</p>}
      <ul>
        {props.rows.map(({ project, sessions, pending_approvals }) => (
          <li key={project.project_id} data-project-id={project.project_id} data-archived={String(project.archived)}>
            <h3>
              {project.name}
              {project.archived && <span> (archived)</span>}
            </h3>
            <span data-testid="pending-approvals">
              {pending_approvals} pending {pending_approvals === 1 ? "approval" : "approvals"}
            </span>
            {props.unseen?.[project.project_id] !== undefined && (
              <span data-testid="unseen-counts">
                {(() => {
                  const u = props.unseen[project.project_id] as UnseenCounts;
                  const c = u.counts;
                  return [
                    plural(c.turn ?? 0, "new turn", "new turns"),
                    plural(c.check_run ?? 0, "new check run", "new check runs"),
                    plural(c.ungated ?? 0, "ungated action", "ungated actions"),
                    plural(u.open_items, "open item", "open items"),
                  ].join(", ");
                })()}
              </span>
            )}
            {props.onReport && (
              <button type="button" data-action="report" onClick={() => { props.onReport?.(project.project_id); }}>
                Catch-up report
              </button>
            )}
            <button type="button" data-action="edit" onClick={() => { props.onEdit(project.project_id); }}>
              Edit
            </button>
            {!project.archived && props.onStartSession && (
              <button type="button" data-action="start-session" onClick={() => { props.onStartSession?.(project.project_id); }}>
                Start session
              </button>
            )}
            {props.onSources && (
              <button type="button" data-action="sources" onClick={() => { props.onSources?.(project.project_id); }}>
                Sources
              </button>
            )}
            {props.onBudget && (
              <button type="button" data-action="budget" onClick={() => { props.onBudget?.(project.project_id); }}>
                Budgets
              </button>
            )}
            {props.onMetrics && (
              <button type="button" data-action="metrics" onClick={() => { props.onMetrics?.(project.project_id); }}>
                Metrics
              </button>
            )}
            {props.onInspect && (
              <button type="button" data-action="inspect" onClick={() => { props.onInspect?.(project.project_id); }}>
                Spec inspector
              </button>
            )}
            {project.archived ? (
              <button type="button" data-action="unarchive" onClick={() => { props.onUnarchive(project.project_id); }}>
                Unarchive
              </button>
            ) : (
              <button type="button" data-action="archive" onClick={() => { props.onArchive(project.project_id); }}>
                Archive
              </button>
            )}
            {sessions.length === 0 ? (
              <p>No sessions.</p>
            ) : (
              <ul aria-label={`Sessions of ${project.name}`}>
                {sessions.map((s) => (
                  <li key={s.agent_session_id}>
                    <button type="button" data-action="open-session" onClick={() => { props.onOpenSession(s.agent_session_id); }}>
                      {s.title ?? s.agent_session_id}
                    </button>{" "}
                    <StatusBadge status={s.status} hold={s.hold ?? 0} onReview={() => { props.onOpenSession(s.agent_session_id); }} />
                    {s.verdict != null && <span data-testid="session-verdict"> Spec verdict: {s.verdict}</span>}
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
