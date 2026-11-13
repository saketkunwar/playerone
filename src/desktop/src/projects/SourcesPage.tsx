import type { ReactElement } from "react";

export interface SourceRow {
  source_id: string;
  title: string;
  byte_length: number;
}
export interface SourceSkip {
  path: string;
  reason: string;
}

export interface SourcesPageProps {
  projectName: string;
  sources: readonly SourceRow[];
  skipped: readonly SourceSkip[];
}

/** Project source page: indexed sources, and skipped files with the reason (Req 12.4). */
export function SourcesPage({ projectName, sources, skipped }: SourcesPageProps): ReactElement {
  return (
    <section aria-label={`Sources of ${projectName}`} data-testid="sources-page">
      <h2>Sources</h2>
      {sources.length === 0 ? (
        <p>No sources indexed.</p>
      ) : (
        <ul aria-label="Indexed sources">
          {sources.map((s) => (
            <li key={s.source_id} data-source-id={s.source_id}>
              {s.title} <span>({s.byte_length} bytes)</span>
            </li>
          ))}
        </ul>
      )}
      <h3>Skipped files</h3>
      {skipped.length === 0 ? (
        <p>No files skipped.</p>
      ) : (
        <ul aria-label="Skipped files" data-testid="skipped-sources">
          {skipped.map((s) => (
            <li key={s.path} data-skipped-path={s.path}>
              {s.path}: <span data-testid="skip-reason">{s.reason}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
