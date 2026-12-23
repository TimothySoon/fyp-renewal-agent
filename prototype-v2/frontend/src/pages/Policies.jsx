import { useNavigate } from "react-router-dom";
import { qs } from "../api.js";
import { Badge, Card, ClearFilters, ClientLink, DaysLeft, Empty, ErrorBox, ListTable, Loading, PageHeader, Pager, SearchBox, SortTh, Two, useFetch, useListParams } from "../ui.jsx";
import { FLAG_TEXT, POLICY_STATUSES, fmtDate, money } from "../format.js";

const LIMIT = 50;

export default function Policies() {
  const nav = useNavigate();
  const list = useListParams(LIMIT, ["insurer", "state", "status", "flag"]);
  const insurer = list.get("insurer");
  const state = list.get("state");
  const status = list.get("status");
  const flag = list.get("flag");

  const insurers = useFetch("/api/insurers");
  const states = useFetch("/api/states");
  const res = useFetch(`/api/policies${qs({ ...list.query, insurer, state, status, flag })}`);
  const counts = res.data?.counts;
  const pick = (key) => (e) => list.set({ [key]: e.target.value });

  return (
    <>
      <PageHeader title="Policies" sub="Every policy imported from the data file" />
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <SearchBox value={list.text} onChange={list.setText} placeholder="Search ID, policy no., client..." />
        <select value={insurer} onChange={pick("insurer")} aria-label="Insurer">
          <option value="">All insurers</option>
          {insurers.data?.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </select>
        <select value={state} onChange={pick("state")} aria-label="State">
          <option value="">All states</option>
          {states.data?.items.map((s) => <option key={s} value={s}>{s}</option>)}
          <option value="Unknown">Unknown</option>
        </select>
        <select value={status} onChange={pick("status")} aria-label="Status">
          <option value="">All statuses</option>
          {POLICY_STATUSES.map((s) => <option key={s} value={s}>{s}{counts ? ` (${counts[s] ?? 0})` : ""}</option>)}
        </select>
        <select value={flag} onChange={pick("flag")} aria-label="Data flag">
          <option value="">Any data flag</option>
          {Object.entries(FLAG_TEXT).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <ClearFilters list={list} />
      </div>
      <Card className="!p-0 overflow-hidden">
        {res.error && !res.data ? (
          <div className="p-4"><ErrorBox error={res.error} onRetry={res.reload} /></div>
        ) : !res.data ? (
          <Loading />
        ) : res.data.items.length === 0 ? (
          <Empty>No policies match these filters.</Empty>
        ) : (
          <>
            <ListTable widths={[84, 140, null, 130, 56, 104, 104, 112, 100, 96, 150]} flexMin={150}>
              <thead>
                <tr>
                  <SortTh field="id" list={list}>ID</SortTh>
                  <SortTh field="source_policy_no" list={list}>Policy no.</SortTh>
                  <SortTh field="client_name" list={list}>Client</SortTh>
                  <SortTh field="insurer" list={list}>Insurer</SortTh>
                  <SortTh field="plan" list={list} num>Plan</SortTh>
                  <SortTh field="premium" list={list} num>Premium</SortTh>
                  <SortTh field="start_date" list={list}>Start</SortTh>
                  <SortTh field="end_date" list={list}>End date</SortTh>
                  <SortTh field="state" list={list}>State</SortTh>
                  <SortTh field="status" list={list}>Status</SortTh>
                  <th>Flags</th>
                </tr>
              </thead>
              <tbody>
                {res.data.items.map((p) => {
                  const flagText = p.flags.map((f) => FLAG_TEXT[f] || f).join(", ");
                  return (
                    <tr key={p.id} className="clickable" onClick={() => nav(`/policies/${p.id}`)}>
                      <td className="id font-medium text-indigo-600">{p.id}</td>
                      <td title={p.source_policy_no}>{p.source_policy_no}</td>
                      <td title={p.client_name}><ClientLink id={p.client_id}>{p.client_name}</ClientLink></td>
                      <td title={p.insurer_name}>{p.insurer_name}</td>
                      <td className="num">{p.plan ?? "-"}</td>
                      <td className="num">{money(p.premium)}</td>
                      <td>{fmtDate(p.start_date)}</td>
                      <td><Two a={fmtDate(p.end_date)} b={<DaysLeft days={p.days_left} />} /></td>
                      <td>{p.state || "-"}</td>
                      <td><Badge value={p.status} /></td>
                      <td className="text-xs text-slate-600" title={flagText}>{flagText}</td>
                    </tr>
                  );
                })}
              </tbody>
            </ListTable>
            <Pager total={res.data.total} limit={LIMIT} offset={list.offset} onChange={list.onPage} />
          </>
        )}
      </Card>
    </>
  );
}
