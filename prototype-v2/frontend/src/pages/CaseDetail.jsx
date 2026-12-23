import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api.js";
import { Async, AuditTable, Badge, Button, CategoryChip, Card, ClientLink, Dl, EmailThread, FactCards, GmailMark, PageHeader, Spinner, useAction, useFetch, useShell } from "../ui.jsx";
import { INTENTS, fmtDate } from "../format.js";

function SimulateReply({ c, planned, canPlan, reload }) {
  const [text, setText] = useState("");
  const [selected, setSelected] = useState("");
  const [intent, setIntent] = useState("");
  const samples = useFetch("/api/sample-replies?limit=500");
  const { busy, run } = useAction();
  const refreshShell = useShell();
  const canSend = c.status === "Notice Sent";
  const usable = canSend || canPlan;

  // Nothing can be done with this case any more: one short line, no form.
  if (!usable) {
    return (
      <div className="rounded-lg border border-dashed border-amber-400 bg-amber-50 px-4 py-2.5 text-amber-900 flex flex-wrap items-center gap-x-2">
        <span className="font-semibold">Simulate client reply</span>
        <span className="text-[10px] uppercase bg-amber-400 text-slate-900 rounded px-1.5">prototype only</span>
        <span>Not available: this case is {c.status}{c.outcome ? ` (${c.outcome})` : ""}, so it cannot take a reply.</span>
      </div>
    );
  }

  const items = samples.data?.items || [];
  const picked = items.find((s) => String(s.id) === selected);
  const choose = (id) => {
    setSelected(id);
    const s = items.find((x) => String(x.id) === id);
    if (s) setText(s.text);
  };

  const send = async () => {
    const r = await run(
      () => api(`/api/cases/${c.id}/reply`, { text }),
      (d) => `Reply processed: intent ${d.case.intent} (${Number(d.case.confidence).toFixed(2)}), now ${d.case.badge}`
    );
    if (r) {
      setText("");
      setSelected("");
      reload();
      refreshShell();
    }
  };
  const plan = async () => {
    const r = await run(() => api(`/api/cases/${c.id}/planned-reply`, { text }, "PUT"), "Reply planned. The next Simulate replies run will use it for this case.");
    if (r) { setText(""); setSelected(""); reload(); }
  };
  const unplan = async () => {
    const r = await run(() => api(`/api/cases/${c.id}/planned-reply`, undefined, "DELETE"), "Planned reply removed");
    if (r) reload();
  };
  const save = async () => {
    const r = await run(
      () => api("/api/sample-replies", { text, ...(intent ? { expected_intent: intent } : {}) }),
      "Saved to My replies"
    );
    if (r) {
      samples.reload();
      setSelected(String(r.id));
    }
  };
  const remove = async () => {
    const r = await run(() => api(`/api/sample-replies/${picked.id}`, undefined, "DELETE"), "Reply deleted");
    if (r) {
      setSelected("");
      samples.reload();
    }
  };

  const label = (s) => `[${s.expected_intent || "?"}] ${s.text.length > 80 ? s.text.slice(0, 80) + "..." : s.text}`;
  const builtIn = items.filter((s) => !s.custom);
  const mine = items.filter((s) => s.custom);
  const blank = !text.trim();

  return (
    <div className="rounded-xl border-2 border-dashed border-amber-400 bg-amber-50 p-4 self-start">
      <div className="flex items-center gap-2 mb-1.5">
        <h2 className="font-semibold">Simulate client reply</h2>
        <span className="text-[10px] uppercase bg-amber-400 text-slate-900 rounded px-1.5">prototype only</span>
      </div>
      <p className="text-amber-900 mb-2.5">
        In the real system the reply arrives by email. Here you type it in. The classifier can take 10-30 s with the LLM on.
      </p>
      {!canSend && (
        <p className="text-amber-800 mb-2.5">No notice has gone out yet (status: {c.status}), so you can only plan a reply for the next simulation run.</p>
      )}
      {planned && (
        <div className="rounded-lg border border-violet-300 bg-violet-50 text-violet-900 px-3 py-2 mb-2.5">
          <div className="flex items-center gap-2">
            <span className="font-medium">Planned reply</span>
            <span className="text-xs text-violet-700">used by the next Simulate replies run</span>
            <Button variant="secondary" className="ml-auto !py-0.5" onClick={unplan} disabled={busy}>Remove</Button>
          </div>
          <div className="whitespace-pre-wrap mt-1">{planned}</div>
        </div>
      )}
      <div className="flex gap-2 items-center mb-2">
        <select className="flex-1 min-w-0" disabled={busy || !samples.data} value={selected} onChange={(e) => choose(e.target.value)} aria-label="Sample reply">
          <option value="">{samples.data ? "Insert a sample reply..." : "Loading sample replies..."}</option>
          <optgroup label="Sample replies">
            {builtIn.map((s) => <option key={s.id} value={s.id}>{label(s)}</option>)}
          </optgroup>
          {mine.length > 0 && (
            <optgroup label="My replies">
              {mine.map((s) => <option key={s.id} value={s.id}>{label(s)}</option>)}
            </optgroup>
          )}
        </select>
        {picked?.custom && <Button variant="secondary" onClick={remove} disabled={busy}>Delete this reply</Button>}
      </div>
      <textarea
        className="w-full"
        rows={3}
        maxLength={2000}
        value={text}
        disabled={busy}
        onChange={(e) => setText(e.target.value)}
        placeholder="Type what the client replies..."
      />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button disabled={!canSend || busy || blank} onClick={send} title={canSend ? "" : "The case has no notice yet"}>
          {busy && <Spinner />} {busy ? "Working..." : "Send reply now"}
        </Button>
        <Button variant="secondary" disabled={!canPlan || busy || blank} onClick={plan}>Plan this reply</Button>
        <span className="ml-auto flex items-center gap-2">
          <select value={intent} onChange={(e) => setIntent(e.target.value)} aria-label="Expected intent for a saved reply" className="!py-1 text-xs">
            <option value="">Expected intent (optional)</option>
            {INTENTS.map((i) => <option key={i} value={i}>{i}</option>)}
          </select>
          <Button variant="secondary" disabled={busy || blank} onClick={save}>Save as my reply</Button>
        </span>
      </div>
    </div>
  );
}

export default function CaseDetail() {
  const { id } = useParams();
  const res = useFetch(`/api/cases/${id}`);
  return (
    <>
      <PageHeader title={`Case ${id}`} sub={<Link to="/cases" className="text-indigo-600 hover:underline">Back to renewal cases</Link>} />
      <Async res={res}>
        {(d) => {
          const c = d.case;
          return (
            <div className="space-y-5">
              <Card>
                <div className="flex flex-wrap items-center gap-3 mb-3">
                  <span className="text-lg font-semibold">{c.id}</span>
                  <Badge value={c.badge} />
                  {c.status !== c.badge && <span className="text-slate-400">({c.status})</span>}
                  {c.kind === "new_business" && <span className="text-xs bg-slate-100 rounded px-2 py-0.5">New business</span>}
                </div>
                <div className="grid gap-x-10 gap-y-2 md:grid-cols-2">
                  <Dl rows={[
                    ["Client", <ClientLink key="c" id={d.client?.id}>{d.client?.name}</ClientLink>],
                    ["Intent", c.intent ? `${c.intent} (confidence ${Number(c.confidence).toFixed(2)})` : "Not classified yet"],
                    ["Reminders sent", c.reminder_count],
                    ["Email channel", c.email_channel === "gmail" ? <span key="ch" className="inline-flex items-center gap-2">Gmail (live) <GmailMark /></span> : "Mock inbox"],
                    ["Handler", c.handler],
                  ]} />
                  <Dl rows={[
                    ["Opened", fmtDate(c.created_at, true)],
                    ["Last contact", fmtDate(c.last_contact_at, true)],
                    ["Outcome", c.outcome || "-"],
                    ["Resolved", fmtDate(c.resolved_at, true)],
                  ]} />
                </div>
              </Card>

              <FactCards policy={d.policy} client={d.client} insurer={d.insurer} />

              {d.escalations.length > 0 && (
                <Card title="Escalations">
                  <table className="w-full">
                    <thead><tr><th>ID</th><th>Category</th><th>Reason</th><th>Status</th><th>Assigned</th><th>Opened</th><th></th></tr></thead>
                    <tbody>
                      {d.escalations.map((e) => (
                        <tr key={e.id}>
                          <td className="font-medium">{e.id}</td>
                          <td><CategoryChip value={e.category} label={e.category_label} /></td>
                          <td>{e.reason}</td>
                          <td><Badge value={e.status} />{e.outcome && <span className="ml-2 text-xs text-slate-500">{e.outcome}</span>}</td>
                          <td>{e.staff_name || "-"}</td>
                          <td className="whitespace-nowrap">{fmtDate(e.created_at, true)}</td>
                          <td>
                            <Link to={`/escalations/${e.id}`} className="text-indigo-600 hover:underline">
                              {e.status === "Open" ? "Resolve" : "View"}
                            </Link>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </Card>
              )}

              <div className="grid gap-5 lg:grid-cols-2 items-start">
                <Card title="Email history"><EmailThread emails={d.emails} /></Card>
                <SimulateReply c={c} planned={d.planned_reply} canPlan={d.can_plan_reply} reload={res.reload} />
              </div>

              <Card title="Audit trail"><AuditTable rows={d.audit} /></Card>
            </div>
          );
        }}
      </Async>
    </>
  );
}
