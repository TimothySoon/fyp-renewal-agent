import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api.js";
import { Button, Card, ErrorBox, PageHeader, Spinner, useAction, useFetch, useShell } from "../ui.jsx";

const EMPTY = { name: "", email: "", phone: "", insurer_id: "", plan: "1", premium: "", state: "" };

function Field({ label, children, hint }) {
  return (
    <label className="block">
      <span className="text-slate-500">{label}</span>
      <div className="mt-1 [&>*]:w-full">{children}</div>
      {hint && <span className="text-xs text-slate-400">{hint}</span>}
    </label>
  );
}

export default function NewBusiness() {
  const insurers = useFetch("/api/insurers");
  const states = useFetch("/api/states");
  const [form, setForm] = useState(EMPTY);
  const [created, setCreated] = useState(null);
  const { busy, run } = useAction();
  const refreshShell = useShell();
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    const r = await run(
      () => api("/api/new-business", {
        name: form.name,
        email: form.email,
        phone: form.phone.trim() || null,
        insurer_id: form.insurer_id,
        plan: Number(form.plan),
        premium: Number(form.premium),
        state: form.state,
      }),
      (d) => `New business created: case ${d.case_id}`
    );
    if (r) {
      setCreated(r);
      setForm(EMPTY);
      refreshShell();
    }
  };

  return (
    <>
      <PageHeader title="New business" sub="Add a new client with a SolarPro policy. It goes straight to the insurer update and client notice." />
      {(insurers.error || states.error) && <ErrorBox error={insurers.error || states.error} onRetry={() => { insurers.reload(); states.reload(); }} />}
      {created && (
        <div className="rounded-lg border border-emerald-300 bg-emerald-50 text-emerald-800 px-4 py-3 mb-4">
          Created client {created.client_id}, policy {created.policy_id} and case{" "}
          <Link to={`/cases/${created.case_id}`} className="underline font-medium">{created.case_id}</Link>.
        </div>
      )}
      <Card className="max-w-2xl">
        <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
          <Field label="Client name *"><input required value={form.name} onChange={set("name")} /></Field>
          <Field label="Email *"><input required type="email" value={form.email} onChange={set("email")} /></Field>
          <Field label="Phone (optional)"><input value={form.phone} onChange={set("phone")} /></Field>
          <Field label="Insurer *">
            <select required value={form.insurer_id} onChange={set("insurer_id")}>
              <option value="">Select...</option>
              {insurers.data?.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
            </select>
          </Field>
          <Field label="Plan (1-9) *">
            <select value={form.plan} onChange={set("plan")}>
              {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => <option key={n} value={n}>Plan {n}</option>)}
            </select>
          </Field>
          <Field label="Premium (RM) *"><input required type="number" min="0.01" step="0.01" value={form.premium} onChange={set("premium")} /></Field>
          <Field label="State *">
            <select required value={form.state} onChange={set("state")}>
              <option value="">Select...</option>
              {states.data?.items.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </Field>
          <div className="sm:col-span-2">
            <Button type="submit" disabled={busy}>{busy && <Spinner />} Add new business</Button>
          </div>
        </form>
      </Card>
    </>
  );
}
