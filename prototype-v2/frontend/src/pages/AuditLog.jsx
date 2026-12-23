import { qs } from "../api.js";
import { AuditTable, Card, ClearFilters, Empty, ErrorBox, Loading, PageHeader, Pager, SearchBox, Tabs, useFetch, useListParams } from "../ui.jsx";

const LIMIT = 50;

export default function AuditLog() {
  const list = useListParams(LIMIT, ["case_id", "actor"]);
  const caseId = list.get("case_id");
  const actor = ["System", "Staff"].includes(list.get("actor")) ? list.get("actor") : "All";
  const res = useFetch(`/api/audit${qs({ ...list.query, actor, case_id: caseId })}`);

  return (
    <>
      <PageHeader title="Audit log" sub={caseId ? `Showing case ${caseId} only` : "Every action by the system and by staff, newest first"} />
      <Tabs
        items={["All", "System", "Staff"].map((k) => ({ key: k, label: k }))}
        active={actor}
        onChange={(k) => list.set({ actor: k === "All" ? "" : k })}
      />
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <SearchBox value={list.text} onChange={list.setText} placeholder="Search action, detail, case, policy..." />
        <ClearFilters list={list} />
      </div>
      <Card className="!p-0 overflow-hidden">
        {res.error && !res.data ? (
          <div className="p-4"><ErrorBox error={res.error} onRetry={res.reload} /></div>
        ) : !res.data ? (
          <Loading />
        ) : res.data.items.length === 0 ? (
          <Empty>No audit entries match.</Empty>
        ) : (
          <>
            <AuditTable rows={res.data.items} list={list} />
            <Pager total={res.data.total} limit={LIMIT} offset={list.offset} onChange={list.onPage} />
          </>
        )}
      </Card>
    </>
  );
}
