import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api.js";
import { ClientForm, PolicyForm } from "../RecordForms.jsx";
import { Async, Badge, Button, CategoryChip, Card, CaseLink, ChangeList, DaysLeft, Dl, Empty, Flags, ListTable, Modal, PageHeader, PolicyLink, Two, useFetch, useShell, useToast } from "../ui.jsx";
import { fmtDate, money } from "../format.js";

export default function ClientDetail() {
  const { id } = useParams();
  const nav = useNavigate();
  const res = useFetch(`/api/clients/${id}`);
  const insurers = useFetch("/api/insurers");
  const states = useFetch("/api/states");
  const [params, setParams] = useSearchParams();
  const editing = params.get("edit") === "1";
  const [adding, setAdding] = useState(false);
  const [changed, setChanged] = useState(null);
  const refreshShell = useShell();
  const toast = useToast();
  const setEditing = (on) => setParams(on ? { edit: "1" } : {}, { replace: true });

  const saveClient = async (body) => {
    const r = await api(`/api/clients/${id}`, body, "PATCH");
    setChanged(r.changed);
    setEditing(false);
    toast(r.changed.length ? `Client ${id} updated` : "Nothing changed", "ok");
    res.reload();
    refreshShell();
  };

  const addPolicy = async (body) => {
    const r = await api("/api/policies", body);
    setAdding(false);
    toast(`Policy ${r.policy_id} added`, "ok");
    res.reload();
    refreshShell();
  };

  return (
    <>
      <PageHeader
        title={res.data ? `${res.data.client.name}` : `Client ${id}`}
        sub={<Link to="/clients" className="text-indigo-600 hover:underline">Back to clients</Link>}
        right={res.data && <Button onClick={() => setEditing(true)}>Edit client</Button>}
      />
      <Async res={res}>
        {(d) => {
          const c = d.client;
          return (
            <div className="space-y-5">
              {changed && <ChangeList title={`Saved. ${changed.length} field${changed.length === 1 ? "" : "s"} changed on ${id}:`} changed={changed} onClose={() => setChanged(null)} />}
              {editing && (
                <Modal title={`Edit client ${id}`} onClose={() => setEditing(false)}>
                  <ClientForm client={c} states={states.data?.items || []} onSave={saveClient} onCancel={() => setEditing(false)} />
                </Modal>
              )}
              {adding && (
                <Modal title={`Add a policy for ${c.name}`} onClose={() => setAdding(false)}>
                  <PolicyForm mode="add" clientId={c.id} insurers={insurers.data?.items || []} states={states.data?.items || []}
                              onSave={addPolicy} onCancel={() => setAdding(false)} />
                </Modal>
              )}

              <Card title="Client details">
                <div className="grid gap-x-10 gap-y-2 md:grid-cols-2">
                  <Dl rows={[["ID", c.id], ["Name", c.name], ["Email", c.email || <span className="text-amber-700">No email on file</span>]]} />
                  <Dl rows={[["Phone", c.phone || "-"], ["State", c.state || "-"], ["Address", c.address || "-"]]} />
                </div>
              </Card>

              {d.open_escalations.length > 0 && (
                <Card title={`Open escalations (${d.open_escalations.length})`}>
                  <p className="text-slate-500 mb-2">
                    Saving client details does not resolve an escalation. Open it and resolve it once the data is fixed.
                  </p>
                  <ListTable widths={[90, 90, 130, null, 100, 80]} flexMin={200}>
                    <thead><tr><th>Escalation</th><th>Case</th><th>Category</th><th>Reason</th><th>Open for</th><th></th></tr></thead>
                    <tbody>
                      {d.open_escalations.map((e) => (
                        <tr key={e.id} className="clickable" onClick={() => nav(`/escalations/${e.id}`)}>
                          <td className="id font-medium text-indigo-600">{e.id}</td>
                          <td className="id" onClick={(ev) => ev.stopPropagation()}><CaseLink id={e.case_id} /></td>
                          <td><CategoryChip value={e.category} label={e.category_label} /></td>
                          <td title={e.reason}>{e.reason}</td>
                          <td>{e.age}</td>
                          <td><Link to={`/escalations/${e.id}`} className="text-indigo-600 hover:underline">Resolve</Link></td>
                        </tr>
                      ))}
                    </tbody>
                  </ListTable>
                </Card>
              )}

              <Card title={`Policies (${d.policies.length})`} right={<Button onClick={() => setAdding(true)}>Add policy</Button>}>
                {d.policies.length === 0 ? (
                  <Empty>This client has no policies yet.</Empty>
                ) : (
                  <ListTable widths={[84, 140, 130, 56, 110, 120, 110, null]} flexMin={140}>
                    <thead><tr><th>ID</th><th>Policy no.</th><th>Insurer</th><th className="num">Plan</th><th className="num">Premium</th><th>End date</th><th>Status</th><th>Flags</th></tr></thead>
                    <tbody>
                      {d.policies.map((p) => (
                        <tr key={p.id}>
                          <td className="id"><PolicyLink id={p.id} /></td>
                          <td title={p.source_policy_no}>{p.source_policy_no || "-"}</td>
                          <td title={p.insurer_name}>{p.insurer_name}</td>
                          <td className="num">{p.plan ?? "-"}</td>
                          <td className="num">{money(p.premium)}</td>
                          <td><Two a={fmtDate(p.end_date)} b={<DaysLeft days={p.days_left} />} /></td>
                          <td><Badge value={p.status} /></td>
                          <td><Flags flags={p.flags} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </ListTable>
                )}
              </Card>
            </div>
          );
        }}
      </Async>
    </>
  );
}
