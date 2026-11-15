import type { ReactElement } from "react";
import type { ProjectHomeRow } from "./model";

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
                    <span data-testid="session-status">{s.status}</span>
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
