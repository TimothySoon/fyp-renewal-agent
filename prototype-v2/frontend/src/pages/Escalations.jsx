import { useNavigate } from "react-router-dom";
import { qs } from "../api.js";
import { Badge, Card, CaseLink, CategoryChip, ClearFilters, ClientLink, Empty, ErrorBox, ListTable, Loading, PageHeader, Pager, SearchBox, SortTh, Tabs, Two, categoryClass, useFetch, useListParams } from "../ui.jsx";
import { fmtDate } from "../format.js";

const LIMIT = 25;

export default function Escalations() {
  const nav = useNavigate();
  const list = useListParams(LIMIT, ["category"]);
  const status = list.get("status") === "Resolved" ? "Resolved" : "Open";
  const category = list.get("category");
  const res = useFetch(`/api/escalations${qs({ ...list.query, status, category })}`);
  const counts = res.data?.counts;
  const categories = res.data?.categories || [];
  const all = counts ? Object.values(counts).reduce((a, b) => a + b, 0) : undefined;

  const chip = (key, label, n) => {
    const on = category === key;
    return (
      <button
        key={key || "all"}
        type="button"
        onClick={() => list.set({ category: key })}
        aria-pressed={on}
        className={`rounded-full border px-3 py-1 text-xs whitespace-nowrap ${
          on ? "border-indigo-600 bg-indigo-600 text-white" : "border-slate-300 bg-white text-slate-600 hover:bg-slate-50"
        }`}
      >
        {key && <span className={`inline-block w-2 h-2 rounded-full mr-1.5 align-middle ${categoryClass(key).split(" ")[0]} ${on ? "ring-1 ring-white" : "ring-1 ring-slate-300"}`} />}
        {label} <span className={on ? "text-indigo-100" : "text-slate-400"}>{n ?? ""}</span>
      </button>
    );
  };

  return (
    <>
      <PageHeader title="Escalation queue" sub="Cases the agent could not settle on its own" />
      <Tabs
        items={[{ key: "Open", label: "Open" }, { key: "Resolved", label: "Resolved" }]}
        active={status}
        onChange={(k) => list.set({ status: k === "Open" ? "" : k })}
      />
      <div className="flex flex-wrap gap-2 mb-3" aria-label="Filter by category">
        {chip("", "All", all)}
        {categories.map((c) => chip(c.key, c.label, counts?.[c.key]))}
      </div>
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <SearchBox value={list.text} onChange={list.setText} placeholder="Search client, policy no., reason..." />
        <ClearFilters list={list} />
      </div>
      <Card className="!p-0 overflow-hidden">
        {res.error && !res.data ? (
          <div className="p-4"><ErrorBox error={res.error} onRetry={res.reload} /></div>
        ) : !res.data ? (
          <Loading />
        ) : res.data.items.length === 0 ? (
          <Empty>
            {list.hasFilters ? "No escalations match." : status === "Open" ? "No open escalations. Nothing needs a staff decision." : "No resolved escalations."}
          </Empty>
        ) : (
          <>
            <ListTable widths={[88, 86, 128, null, 150, 130, 96, 70, 84]} flexMin={140}>
              <thead>
                <tr>
                  <SortTh field="id" list={list}>Esc no</SortTh>
                  <SortTh field="case_id" list={list}>Case</SortTh>
                  <SortTh field="category" list={list}>Category</SortTh>
                  <th>Reason</th>
                  <SortTh field="client_name" list={list}>Client</SortTh>
                  <SortTh field="end_date" list={list}>Policy end</SortTh>
                  <SortTh field="staff_name" list={list}>Assignee</SortTh>
                  <SortTh field="age" list={list}>{status === "Open" ? "Age" : "Took"}</SortTh>
                  <SortTh field="status" list={list}>Status</SortTh>
                </tr>
              </thead>
              <tbody>
                {res.data.items.map((e) => (
                  <tr key={e.id} className="clickable" onClick={() => nav(`/escalations/${e.id}`)}>
                    <td className="id font-medium text-indigo-600">{e.id}</td>
                    <td className="id" onClick={(ev) => ev.stopPropagation()}><CaseLink id={e.case_id} /></td>
                    <td><CategoryChip value={e.category} label={e.category_label} /></td>
                    <td title={e.reason}>{e.reason}</td>
                    <td onClick={(ev) => ev.stopPropagation()}>
                      <Two a={<ClientLink id={e.client_id}>{e.client_name}</ClientLink>} b={e.client_email || "no email"} title={e.client_name} />
                    </td>
                    <td><Two a={fmtDate(e.end_date)} b={e.source_policy_no} /></td>
                    <td title={e.staff_name || ""}>{e.staff_name || "-"}</td>
                    <td>{e.age}</td>
                    <td><Two a={<Badge value={e.status} />} b={e.outcome || ""} /></td>
                  </tr>
                ))}
              </tbody>
            </ListTable>
            <Pager total={res.data.total} limit={LIMIT} offset={list.offset} onChange={list.onPage} />
          </>
        )}
      </Card>
    </>
  );
}
