import { useEffect, useState } from "react";
import { api } from "../api.js";
import { Async, Button, Card, PageHeader, Spinner, useAction, useFetch, useShell } from "../ui.jsx";
import { fmtDate } from "../format.js";

function ConfigForm({ items, onSaved }) {
  const [values, setValues] = useState({});
  const [error, setError] = useState("");
  const { busy, run } = useAction();
  const refreshShell = useShell();

  // Start (and restart after a save) from the saved values.
  useEffect(() => setValues(Object.fromEntries(items.map((i) => [i.key, i.value]))), [items]);

  const changed = items.filter((i) => Number(values[i.key]) !== i.value);

  const save = async () => {
    setError("");
    const body = Object.fromEntries(changed.map((i) => [i.key, Number(values[i.key])]));
    try {
      const r = await run(
        async () => {
          try {
            return await api("/api/config", body);
          } catch (e) {
            setError(items.reduce((m, i) => m.replace(i.key, i.label), e.message));
            throw e;
          }
        },
        (d) => `Saved ${d.changed.length} setting${d.changed.length === 1 ? "" : "s"}`
      );
      if (r) {
        onSaved(r.items);
        refreshShell();
      }
    } catch {
      /* shown above */
    }
  };

  return (
    <div className="space-y-4 max-w-3xl">
      {items.map((i) => {
        const v = values[i.key] ?? i.value;
        const dirty = Number(v) !== i.value;
        return (
          <Card key={i.key}>
            <div className="flex items-baseline justify-between gap-3">
              <h2 className="font-semibold">{i.label}</h2>
              <span className="text-xs text-slate-500">Default {i.default}{i.unit ? ` ${i.unit}` : ""}</span>
            </div>
            <div className="flex items-center gap-4 mt-3">
              <input
                type="range" min={i.min} max={i.max} step={i.step} value={v}
                onChange={(e) => setValues({ ...values, [i.key]: e.target.value })}
                className="flex-1 !p-0 accent-indigo-600" aria-label={i.label}
              />
              <input
                type="number" min={i.min} max={i.max} step={i.step} value={v}
                onChange={(e) => setValues({ ...values, [i.key]: e.target.value })}
                className="w-24"
              />
              <span className="w-20 text-slate-500">{i.unit}</span>
            </div>
            <div className="flex justify-between text-xs text-slate-400 mt-1">
              <span>Allowed {i.min} to {i.max}</span>
              <span>
                {dirty && <span className="text-amber-600 mr-3">Unsaved (was {i.value})</span>}
                {i.updated_at ? `Last changed ${fmtDate(i.updated_at, true)} by ${i.staff_name || i.updated_by || "system"}` : "Never changed"}
              </span>
            </div>
          </Card>
        );
      })}
      {error && <div className="rounded-lg border border-red-200 bg-red-50 text-red-700 px-4 py-3">Not saved: {error}</div>}
      <div className="flex gap-3">
        <Button disabled={busy || changed.length === 0} onClick={save}>{busy && <Spinner />} Save changes</Button>
        <Button variant="secondary" disabled={busy || changed.length === 0} onClick={() => { setError(""); setValues(Object.fromEntries(items.map((i) => [i.key, i.value]))); }}>Discard</Button>
      </div>
    </div>
  );
}

export default function Configuration() {
  const res = useFetch("/api/config");
  return (
    <>
      <PageHeader title="Configuration" sub="Rules the agent follows. Changes apply from the next pipeline run." />
      <Async res={res}>
        {(d) => <ConfigForm items={d.items} onSaved={() => res.reload()} />}
      </Async>
    </>
  );
}
