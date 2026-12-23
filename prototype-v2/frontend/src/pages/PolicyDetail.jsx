import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api.js";
import { PolicyForm } from "../RecordForms.jsx";
import { Async, AuditTable, Badge, Button, Card, CaseLink, ChangeList, ClientLink, DaysLeft, Dl, Empty, Flags, Modal, PageHeader, PolicyLink, useFetch, useShell, useToast } from "../ui.jsx";
import { fmtDate, money } from "../format.js";

export default function PolicyDetail() {
  const { id } = useParams();
  const res = useFetch(`/api/policies/${id}`);
  const insurers = useFetch("/api/insurers");
  const states = useFetch("/api/states");
  const [params, setParams] = useSearchParams();
  const editing = params.get("edit") === "1";
  const [changed, setChanged] = useState(null);
  const refreshShell = useShell();
  const toast = useToast();
  const setEditing = (on) => setParams(on ? { edit: "1" } : {}, { replace: true });

  const save = async (body) => {
    const r = await api(`/api/policies/${id}`, body, "PATCH");
    setChanged(r.changed);
    setEditing(false);
    toast(r.changed.length ? `Policy ${id} updated` : "Nothing changed", "ok");
    res.reload();
    refreshShell();
  };

  return (
    <>
      <PageHeader
        title={`Policy ${id}`}
        sub={<Link to="/policies" className="text-indigo-600 hover:underline">Back to policies</Link>}
        right={res.data && <Button onClick={() => setEditing(true)}>Edit policy</Button>}
      />
      <Async res={res}>
        {(d) => {
          const p = d.policy;
          return (
            <div className="space-y-5">
              {changed && <ChangeList title={`Saved. ${changed.length} field${changed.length === 1 ? "" : "s"} changed on ${id}:`} changed={changed} onClose={() => setChanged(null)} />}
              {editing && (
                <Modal title={`Edit policy ${id}`} onClose={() => setEditing(false)}>
                  <PolicyForm mode="edit" policy={p} insurers={insurers.data?.items || []} states={states.data?.items || []}
                              onSave={save} onCancel={() => setEditing(false)} />
                </Modal>
              )}
              <div className="grid gap-5 lg:grid-cols-3">
                <Card title="Policy" right={<Badge value={p.status} />}>
                  <Dl rows={[
                    ["Internal ID", p.id],
                    ["Source policy no.", p.source_policy_no],
                    ["Insurer", d.insurer?.name],
                    ["Type", p.type],
                    ["Plan", p.plan ?? "-"],
                    ["Start", fmtDate(p.start_date)],
                    ["End", <span key="e">{fmtDate(p.end_date)} <DaysLeft days={p.days_left} /></span>],
                    ["Period (file)", p.period_text],
                    ["State", p.state || "-"],
                    ["Capacity", p.capacity_kwp ? `${p.capacity_kwp} kWp` : "-"],
                    ["Origin", p.origin],
                    ["Data flags", p.flags.length ? <Flags key="f" flags={p.flags} /> : "None"],
                  ]} />
                </Card>
                <Card title="Premium breakdown">
                  <table className="w-full">
                    <tbody>
                      <tr><td>Gross premium</td><td className="text-right">{money(p.gross_premium)}</td></tr>
                      <tr><td>Service tax</td><td className="text-right">{money(p.service_tax)}</td></tr>
                      <tr><td>Stamp duty</td><td className="text-right">{money(p.stamp_duty)}</td></tr>
                      <tr className="font-semibold"><td>Total payable</td><td className="text-right">{money(p.total_payable)}</td></tr>
                    </tbody>
                  </table>
                  <p className="text-xs text-slate-500 mt-2">Quoted premium shown to client: {money(p.premium)}</p>
                  <h3 className="text-slate-500 mt-4 mb-1">Source note</h3>
                  <p className="whitespace-pre-wrap">{p.source_note || "None"}</p>
                </Card>
                <Card title="Client" right={d.client && <Link to={`/clients/${d.client.id}?edit=1`} className="text-indigo-600 text-xs hover:underline">Edit client</Link>}>
                  <Dl rows={[
                    ["Name", <ClientLink key="n" id={d.client?.id}>{d.client?.name}</ClientLink>],
                    ["ID", d.client?.id],
                    ["Email", d.client?.email || "No email on file"],
                    ["Phone", d.client?.phone || "-"],
                    ["Address", d.client?.address || "-"],
                  ]} />
                </Card>
              </div>

              <Card title="Renewal cases for this policy">
                {d.cases.length === 0 ? (
                  <Empty>No case yet.</Empty>
                ) : (
                  <table className="w-full">
                    <thead><tr><th>Case</th><th>Kind</th><th>Status</th><th>Intent</th><th>Reminders</th><th>Opened</th></tr></thead>
                    <tbody>
                      {d.cases.map((c) => (
                        <tr key={c.id}>
                          <td><CaseLink id={c.id} /></td>
                          <td>{c.kind}</td>
                          <td><Badge value={c.badge} /> <span className="text-xs text-slate-400">{c.status}</span></td>
                          <td>{c.intent || "-"}</td>
                          <td>{c.reminder_count}</td>
                          <td>{fmtDate(c.created_at, true)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </Card>

              <Card title="Client's other policies" right={d.client && <ClientLink id={d.client.id}>All of this client</ClientLink>}>
                {d.other_policies.length === 0 ? (
                  <Empty>This client has no other policies.</Empty>
                ) : (
                  <table className="w-full">
                    <thead><tr><th>ID</th><th>Policy no.</th><th>Plan</th><th>Insurer</th><th>End date</th></tr></thead>
                    <tbody>
                      {d.other_policies.map((o) => (
                        <tr key={o.id}>
                          <td><PolicyLink id={o.id} /></td>
                          <td>{o.source_policy_no}</td>
                          <td>{o.plan ?? "-"}</td>
                          <td>{o.insurer_id}</td>
                          <td>{fmtDate(o.end_date)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </Card>

              <Card title="Audit trail"><AuditTable rows={d.audit} showCase /></Card>
            </div>
          );
        }}
      </Async>
    </>
  );
}
