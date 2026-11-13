import type { ReactElement } from "react";

export interface BudgetRow {
  key: string;
  label: string;
  used: number;
  /** null means unlimited. */
  limit: number | null;
}

export interface BudgetPageProps {
  projectName: string;
  budgets: readonly BudgetRow[];
}

/** Share of the limit used, as a whole percent; null when unlimited or the limit is not positive. */
export function budgetPercent(used: number, limit: number | null): number | null {
  if (limit === null || limit <= 0) return null;
  return Math.floor((used / limit) * 100);
}

/** Daily budget usage and limits (Req 18.2, 18.3). */
export function BudgetPage({ projectName, budgets }: BudgetPageProps): ReactElement {
  return (
    <section aria-label={`Budgets of ${projectName}`} data-testid="budget-page">
      <h2>Budgets</h2>
      <ul>
        {budgets.map((b) => {
          const pct = budgetPercent(b.used, b.limit);
          return (
            <li key={b.key} data-budget={b.key}>
              <span>{b.label}</span>:{" "}
              <span data-testid="budget-usage">
                {b.used} of {b.limit === null ? "unlimited" : b.limit}
                {pct !== null && ` (${String(pct)}%)`}
              </span>
              {pct !== null && pct >= 100 && <strong role="alert"> Exhausted: no new prompts until tomorrow or a higher limit.</strong>}
              {pct !== null && pct >= 80 && pct < 100 && <strong role="status"> Warning: 80% used.</strong>}
            </li>
          );
        })}
      </ul>
      <p data-testid="budget-overrun-note">A turn that is already running can overrun the limit; the limit stops only new prompts.</p>
    </section>
  );
}
