import { useState } from "react";
import { Button, Field, Spinner } from "./ui.jsx";

// Forms for editing / adding a policy or editing a client. Each one sends only what the API needs
// (edit = changed fields only) and shows the API's `detail` message when it answers 400.

const same = (a, b, numeric) => {
  const x = a === null || a === undefined ? "" : String(a).trim();
  const y = b === null || b === undefined ? "" : String(b).trim();
  if (numeric && x !== "" && y !== "" && !Number.isNaN(Number(x)) && !Number.isNaN(Number(y))) return Number(x) === Number(y);
  return x === y;
};

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function FormShell({ onSubmit, onCancel, submitLabel, children }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await onSubmit();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} noValidate className="space-y-3">
      <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2">{children}</div>
      {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 text-red-700 px-3 py-2">{error}</div>}
      <div className="flex justify-end gap-2 pt-1">
        <Button variant="secondary" onClick={onCancel} disabled={busy}>Cancel</Button>
        <Button type="submit" disabled={busy}>{busy && <Spinner />} {submitLabel}</Button>
      </div>
    </form>
  );
}

function useValues(initial) {
  const [v, setV] = useState(initial);
  const bind = (k) => ({ value: v[k] ?? "", onChange: (e) => setV((x) => ({ ...x, [k]: e.target.value })) });
  return [v, bind];
}

// ---------------------------------------------------------------- client

const CLIENT_KEYS = ["name", "email", "phone", "address", "state"];

export function ClientForm({ client, states, onSave, onCancel }) {
  const [v, bind] = useValues(Object.fromEntries(CLIENT_KEYS.map((k) => [k, client[k] ?? ""])));
  const submit = async () => {
    const body = {};
    CLIENT_KEYS.forEach((k) => { if (!same(client[k], v[k])) body[k] = v[k]; });
    await onSave(body);
  };
  return (
    <FormShell onSubmit={submit} onCancel={onCancel} submitLabel="Save client">
      <Field label="Name"><input className="w-full" {...bind("name")} required /></Field>
      <Field label="Email" hint="Leave empty to clear it."><input className="w-full" type="text" inputMode="email" {...bind("email")} /></Field>
      <Field label="Phone"><input className="w-full" {...bind("phone")} /></Field>
      <Field label="State">
        <select className="w-full" {...bind("state")}>
          <option value="">(none)</option>
          {states.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </Field>
      <Field label="Address" className="sm:col-span-2"><textarea className="w-full" rows={2} {...bind("address")} /></Field>
    </FormShell>
  );
}

// ---------------------------------------------------------------- policy

const NUMERIC = ["plan", "premium", "gross_premium", "service_tax", "stamp_duty", "capacity_kwp"];
const EDIT_KEYS = ["source_policy_no", "insurer_id", "plan", "premium", "gross_premium", "service_tax",
  "stamp_duty", "start_date", "end_date", "state", "capacity_kwp", "source_note"];
const ADD_KEYS = ["insurer_id", "start_date", "end_date", "plan", "premium", "state", "source_policy_no",
  "capacity_kwp", "source_note"];

// mode "edit": `policy` is the current record, sends changed fields only.
// mode "add": sends the filled fields plus client_id.
export function PolicyForm({ mode, policy, clientId, insurers, states, onSave, onCancel }) {
  const keys = mode === "edit" ? EDIT_KEYS : ADD_KEYS;
  const [v, bind] = useValues(Object.fromEntries(keys.map((k) => [k, policy?.[k] ?? ""])));
  const submit = async () => {
    const body = {};
    if (mode === "edit") {
      keys.forEach((k) => { if (!same(policy[k], v[k], NUMERIC.includes(k))) body[k] = v[k]; });
    } else {
      body.client_id = clientId;
      keys.forEach((k) => { if (String(v[k]).trim() !== "") body[k] = v[k]; });
    }
    await onSave(body);
  };
  const req = mode === "add";
  const date = (k, label, required) => (
    <Field label={label}>
      <input className="w-full" type={DATE_RE.test(v[k] || "") || !v[k] ? "date" : "text"} placeholder="YYYY-MM-DD" required={required} {...bind(k)} />
    </Field>
  );
  const num = (k, label, step = "0.01") => (
    <Field label={label}><input className="w-full" type="number" step={step} min="0" {...bind(k)} /></Field>
  );
  return (
    <FormShell onSubmit={submit} onCancel={onCancel} submitLabel={mode === "edit" ? "Save changes" : "Add policy"}>
      <Field label="Policy no." hint={mode === "edit" ? "Replacing a placeholder number clears its flag." : undefined}>
        <input className="w-full" {...bind("source_policy_no")} />
      </Field>
      <Field label={req ? "Insurer *" : "Insurer"}>
        <select className="w-full" required {...bind("insurer_id")}>
          <option value="">Choose...</option>
          {insurers.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </select>
      </Field>
      {date("start_date", req ? "Start date *" : "Start date", req)}
      {date("end_date", "End date *", true)}
      <Field label="Plan (1-9)"><input className="w-full" type="number" min="1" max="9" step="1" {...bind("plan")} /></Field>
      {num("premium", "Quoted premium (RM)")}
      {mode === "edit" && num("gross_premium", "Gross premium (RM)")}
      {mode === "edit" && num("service_tax", "Service tax (RM)")}
      {mode === "edit" && num("stamp_duty", "Stamp duty (RM)")}
      <Field label="State">
        <select className="w-full" {...bind("state")}>
          <option value="">(none)</option>
          {states.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </Field>
      {num("capacity_kwp", "Capacity (kWp)")}
      <Field label="Source note" className="sm:col-span-2"><textarea className="w-full" rows={2} {...bind("source_note")} /></Field>
    </FormShell>
  );
}
