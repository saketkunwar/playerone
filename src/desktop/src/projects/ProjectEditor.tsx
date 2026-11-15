import type { ReactElement } from "react";
import { DEFAULT_CRITICAL_SCOPES, validateForm } from "./model";
import type { Backend, ProjectForm } from "./model";

export interface ProjectEditorProps {
  form: ProjectForm;
  /** Null when creating. */
  projectId: string | null;
  error: string | null;
  onChange: (form: ProjectForm) => void;
  onSave: () => void;
  onCancel: () => void;
}

export function ProjectEditor({ form, projectId, error, onChange, onSave, onCancel }: ProjectEditorProps): ReactElement {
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
