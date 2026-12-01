import type { ReactElement } from "react";
import { AUTONOMY_HELP, AUTONOMY_LEVELS, DEFAULT_CRITICAL_SCOPES, HARD_STOP_NOTE, validateForm } from "./model";
import type { Autonomy, Backend, KiroModels, ProjectForm } from "./model";

export interface ProjectEditorProps {
  form: ProjectForm;
  /** Null when creating. */
  projectId: string | null;
  error: string | null;
  /** Models and effort levels kiro-cli offers; null while loading or when unavailable (the fields then take free text). */
  models?: KiroModels | null;
  onChange: (form: ProjectForm) => void;
  onSave: () => void;
  onCancel: () => void;
}

export function ProjectEditor({ form, projectId, error, models = null, onChange, onSave, onCancel }: ProjectEditorProps): ReactElement {
  const problems = validateForm(form);
  const set = <K extends keyof ProjectForm>(key: K, value: ProjectForm[K]): void => {
    onChange({ ...form, [key]: value });
  };
  const setFolder = (i: number, field: "path" | "label", value: string): void => {
    set(
      "source_folders",
      form.source_folders.map((f, j) => (j === i ? { ...f, [field]: value } : f)),
    );
  };
  const modelId = form.kiro_model !== "" ? form.kiro_model : (models?.default_model ?? "");
  const chosen = models?.models.find((m) => m.id === modelId);
  const levels = chosen?.effort_levels ?? [];
  const effort = form.kiro_effort !== "" ? form.kiro_effort : (models?.default_effort ?? "medium");
  const pickModel = (id: string): void => {
    const next = models?.models.find((m) => m.id === id);
    // Keep the chosen effort when the new model offers it, else fall back to medium, else the model's own default.
    const keep = next?.effort_levels.includes(effort) === true ? effort : next?.effort_levels.includes("medium") === true ? "medium" : (next?.default_effort ?? "");
    onChange({ ...form, kiro_model: id, kiro_effort: keep });
  };
  return (
    <form
      aria-label={projectId === null ? "New project" : "Edit project"}
      data-testid="project-editor"
      onSubmit={(e) => {
        e.preventDefault();
        if (problems.length === 0) onSave();
      }}
    >
      <label>
        Name
        <input value={form.name} maxLength={80} onChange={(e) => { set("name", e.target.value); }} />
      </label>
      <label>
        Root folder
        <input value={form.root} onChange={(e) => { set("root", e.target.value); }} />
      </label>
      <label>
        Default backend
        <select value={form.default_backend} onChange={(e) => { set("default_backend", e.target.value as Backend); }}>
          <option value="KIRO_ACP">KIRO_ACP</option>
          <option value="DIRECT">DIRECT</option>
        </select>
      </label>
      <label>
        Model
        {models === null ? (
          <input value={form.kiro_model} placeholder="qwen3-coder-next (default)" onChange={(e) => { set("kiro_model", e.target.value); }} />
        ) : (
          <select data-testid="model-picker" value={modelId} onChange={(e) => { pickModel(e.target.value); }}>
            {models.models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.id}{m.credits !== null ? ` (${String(m.credits)}x credits)` : ""}{m.id === models.default_model ? " - default" : ""}
              </option>
            ))}
          </select>
        )}
      </label>
      <label>
        Effort
        {models === null ? (
          <input value={form.kiro_effort} placeholder="medium (default)" onChange={(e) => { set("kiro_effort", e.target.value); }} />
        ) : levels.length === 0 ? (
          <select data-testid="effort-picker" disabled value="">
            <option value="">Not adjustable for this model</option>
          </select>
        ) : (
          <select data-testid="effort-picker" value={effort} onChange={(e) => { set("kiro_effort", e.target.value); }}>
            {levels.map((l) => <option key={l} value={l}>{l}</option>)}
          </select>
        )}
      </label>
      <fieldset data-testid="approval-mode">
        <legend>Approval mode</legend>
        <label>
          Mode
          <select data-testid="autonomy-picker" value={form.autonomy} onChange={(e) => { set("autonomy", e.target.value as Autonomy); }}>
            {AUTONOMY_LEVELS.map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
        </label>
        <p data-testid="autonomy-help">{AUTONOMY_HELP[form.autonomy]}</p>
        <p>{HARD_STOP_NOTE}</p>
        {form.autonomy === "ROUTINE" && (
          <label>
            Allowed commands (one pattern per line, for example <code>pytest *</code>)
            <textarea data-testid="routine-commands" value={form.routine_commands} onChange={(e) => { set("routine_commands", e.target.value); }} />
          </label>
        )}
      </fieldset>
      <fieldset>
        <legend>Source folders</legend>
        {form.source_folders.map((f, i) => (
          <div key={i} data-testid="source-folder">
            <input aria-label="Folder path" value={f.path} onChange={(e) => { setFolder(i, "path", e.target.value); }} />
            <input aria-label="Folder label" value={f.label} onChange={(e) => { setFolder(i, "label", e.target.value); }} />
            <button type="button" data-action="remove-folder" onClick={() => { set("source_folders", form.source_folders.filter((_, j) => j !== i)); }}>
              Remove
            </button>
          </div>
        ))}
        <button type="button" data-action="add-folder" onClick={() => { set("source_folders", [...form.source_folders, { path: "", label: "" }]); }}>
          Add folder
        </button>
      </fieldset>
      <fieldset>
        <legend>Critical scopes</legend>
        <p>Defaults (always applied, read-only):</p>
        <ul data-testid="default-scopes">
          {DEFAULT_CRITICAL_SCOPES.map((s) => (
            <li key={s}>
              <code>{s}</code>
            </li>
          ))}
        </ul>
        <label>
          Additional scopes (one per line)
          <textarea value={form.critical_scopes} onChange={(e) => { set("critical_scopes", e.target.value); }} />
        </label>
      </fieldset>
      <label>
        Check commands (one per line)
        <textarea value={form.check_commands} onChange={(e) => { set("check_commands", e.target.value); }} />
      </label>
      <label>
        Budgets (name=number, one per line)
        <textarea value={form.budgets} onChange={(e) => { set("budgets", e.target.value); }} />
      </label>
      <label>
        Diff ignore patterns (one per line)
        <textarea value={form.diff_ignore} onChange={(e) => { set("diff_ignore", e.target.value); }} />
      </label>
      {problems.length > 0 && (
        <ul role="alert" data-testid="form-problems">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      {error !== null && <p role="alert" data-testid="save-error">{error}</p>}
      <button type="submit" disabled={problems.length > 0}>
        Save
      </button>
      <button type="button" data-action="cancel" onClick={onCancel}>
        Cancel
      </button>
    </form>
  );
}
