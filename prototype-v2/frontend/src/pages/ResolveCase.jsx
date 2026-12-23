import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api.js";
import { Async, AuditTable, Badge, Button, CategoryChip, Card, CaseLink, ClientLink, Dl, EmailThread, FactCards, PageHeader, Spinner, useAction, useFetch, useShell } from "../ui.jsx";
import { fmtDate } from "../format.js";

const OUTCOMES = [
  ["renewed", "Renewed", "Extends the policy by one year and notifies the insurer."],
  ["declined", "Declined", "Lets the policy lapse. The client is not renewed."],
  ["other", "Other", "Closes the case with no change to the policy."],
];

function ResolveForm({ esc, onDone }) {
  const [outcome, setOutcome] = useState("");
  const [note, setNote] = useState("");
  const { busy, run } = useAction();
  const refreshShell = useShell();

  const submit = async (e) => {
    e.preventDefault();
    const r = await run(
      () => api(`/api/escalations/${esc.id}/resolve`, { outcome, note }),
      `${esc.id} resolved as ${outcome}`
    );
    if (r) {
      refreshShell();
      onDone(r);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <fieldset className="space-y-2">
        <legend className="text-slate-500 mb-1">Outcome</legend>
        {OUTCOMES.map(([value, label, help]) => (
          <label key={value} className={`flex gap-3 rounded-lg border px-3 py-2 cursor-pointer ${outcome === value ? "border-indigo-500 bg-indigo-50" : "border-slate-200"}`}>
            <input type="radio" name="outcome" value={value} checked={outcome === value} onChange={() => setOutcome(value)} className="mt-1" />
            <span><span className="font-medium">{label}</span><br /><span className="text-slate-500">{help}</span></span>
          </label>
        ))}
      </fieldset>
      <label className="block">
        <span className="text-slate-500">Note (kept in the audit log)</span>
        <textarea className="w-full mt-1" rows={3} value={note} onChange={(e) => setNote(e.target.value)} placeholder="What did you agree with the client?" />
      </label>
      <Button type="submit" disabled={!outcome || busy}>{busy && <Spinner />} Resolve case</Button>
    </form>
  );
}

export default function ResolveCase() {
  const { id } = useParams();
  const res = useFetch(`/api/escalations/${id}`);
  const [result, setResult] = useState(null);

  return (
    <>
      <PageHeader title={`Resolve ${id}`} sub={<Link to="/escalations" className="text-indigo-600 hover:underline">Back to escalation queue</Link>} />
      <Async res={res}>
        {(d) => {
          const e = result?.escalation || d.escalation;
          const open = e.status === "Open";
          return (
            <div className="space-y-5">
              {result && (
                <div className="rounded-lg border border-emerald-300 bg-emerald-50 text-emerald-800 px-4 py-3">
                  Resolved as <b>{result.escalation.outcome}</b>. Case {result.case.id} is now <b>{result.case.badge}</b>
                  {result.policy && <> and the policy status is <b>{result.policy.status}</b></>}.{" "}
                  <Link to="/escalations" className="underline font-medium">Back to the queue</Link>
                </div>
              )}

              <div className="grid gap-5 lg:grid-cols-2">
                <Card title="Why it was escalated" right={<Badge value={e.status} />}>
                  <div className="mb-2"><CategoryChip value={e.category} label={e.category_label} /></div>
                  <p className="font-medium mb-2">{e.reason}</p>
                  <Dl rows={[
                    ["Case", <CaseLink key="c" id={e.case_id} />],
                    ["Opened", fmtDate(e.created_at, true)],
                    ["Open for", e.age],
                    ["Assigned to", e.staff_name || "-"],
                  ]} />
                  <h3 className="text-slate-500 mt-4 mb-1">Client reply</h3>
                  {(result?.client_reply || d.client_reply) ? (
                    <blockquote className="border-l-4 border-emerald-400 bg-emerald-50 px-3 py-2 whitespace-pre-wrap">
                      {(result?.client_reply || d.client_reply).text}
                      <div className="text-xs text-slate-500 mt-1">Received {fmtDate((result?.client_reply || d.client_reply).received_at, true)}</div>
                    </blockquote>
                  ) : (
                    <p className="text-slate-500">No client reply is on record for this case.</p>
                  )}
                  {e.detail && !d.client_reply && <p className="text-slate-500 mt-2">{e.detail}</p>}
                  <h3 className="text-slate-500 mt-4 mb-1">Client contact</h3>
                  <Dl rows={[
                    ["Name", <ClientLink key="n" id={e.client_id}>{e.client_name}</ClientLink>],
                    ["Email", e.client_email || "No email on file"],
                    ["Phone", e.client_phone || "-"],
                  ]} />
                </Card>

                <Card title={open ? "Resolve this case" : "Resolution"}>
                  {open ? (
                    <ResolveForm esc={e} onDone={(r) => { setResult(r); res.reload(); }} />
                  ) : (
                    <Dl rows={[
                      ["Outcome", e.outcome],
                      ["Assigned staff", e.staff_name || "-"],
                      ["Resolved at", fmtDate(e.resolved_at, true)],
                      ["Note", e.note || "(no note)"],
                    ]} />
                  )}
                  {!open && <p className="text-xs text-slate-400 mt-3">This escalation is resolved and read-only.</p>}
                </Card>
              </div>

              <FactCards policy={d.policy} client={d.client} insurer={d.insurer} />
              <Card title="Email history"><EmailThread emails={d.emails} /></Card>
              <Card title="Audit trail"><AuditTable rows={d.audit} /></Card>
            </div>
          );
        }}
      </Async>
    </>
  );
}
