import { useNavigate } from "react-router-dom";
import { qs } from "../api.js";
import { Card, ClearFilters, Empty, ErrorBox, ListTable, Loading, PageHeader, Pager, SearchBox, SortTh, useFetch, useListParams } from "../ui.jsx";
import { fmtDate } from "../format.js";

const LIMIT = 50;

export default function Clients() {
  const nav = useNavigate();
  const list = useListParams(LIMIT);
  const res = useFetch(`/api/clients${qs(list.query)}`);
  return (
    <>
      <PageHeader title="Clients" sub="Everyone who holds a policy. Open a client to edit details or add a policy." />
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <SearchBox value={list.text} onChange={list.setText} placeholder="Search name, email, phone, ID..." />
        <ClearFilters list={list} />
      </div>
      <Card className="!p-0 overflow-hidden">
        {res.error && !res.data ? (
          <div className="p-4"><ErrorBox error={res.error} onRetry={res.reload} /></div>
        ) : !res.data ? (
          <Loading />
        ) : res.data.items.length === 0 ? (
          <Empty>No clients match.</Empty>
        ) : (
          <>
            <ListTable widths={[84, null, 250, 140, 110, 90, 110]} flexMin={180}>
              <thead>
                <tr>
                  <SortTh field="id" list={list}>ID</SortTh>
                  <SortTh field="name" list={list}>Name</SortTh>
                  <SortTh field="email" list={list}>Email</SortTh>
                  <SortTh field="phone" list={list}>Phone</SortTh>
                  <SortTh field="state" list={list}>State</SortTh>
                  <SortTh field="policy_count" list={list} num>Policies</SortTh>
                  <SortTh field="created_at" list={list}>Created</SortTh>
                </tr>
              </thead>
              <tbody>
                {res.data.items.map((c) => (
                  <tr key={c.id} className="clickable" onClick={() => nav(`/clients/${c.id}`)}>
                    <td className="id font-medium text-indigo-600">{c.id}</td>
                    <td title={c.name}>{c.name}</td>
                    <td title={c.email || ""}>{c.email || <span className="text-amber-700">no email</span>}</td>
                    <td>{c.phone || "-"}</td>
                    <td>{c.state || "-"}</td>
                    <td className="num">{c.policy_count}</td>
                    <td>{fmtDate(c.created_at)}</td>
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
