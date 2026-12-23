import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { qs } from "../api.js";
import { Badge, Card, ClearFilters, DaysLeft, Empty, ErrorBox, GmailMark, ListTable, Loading, PageHeader, Pager, SearchBox, SortTh, Tabs, Two, useFetch, useListParams } from "../ui.jsx";
import { BADGES, FLAG_TEXT, INTENTS, fmtDate, money } from "../format.js";

const LIMIT = 25;

export default function Cases() {
  const nav = useNavigate();
  const list = useListParams(LIMIT, ["badge", "insurer", "intent", "handler", "channel"]);
  const badge = list.get("badge") || "All";
  const insurer = list.get("insurer");
  const intent = list.get("intent");
  const handler = list.get("handler");
  const channel = list.get("channel");

  const insurers = useFetch("/api/insurers");
  const overview = useFetch("/api/overview"); // for the signed-in staff name
  const res = useFetch(`/api/cases${qs({ ...list.query, badge, insurer, intent, handler, channel })}`);
  const counts = res.data?.counts;
  const all = counts ? Object.values(counts).reduce((a, b) => a + b, 0) : undefined;
  const tabs = [{ key: "All", label: "All", count: all }, ...BADGES.map((b) => ({ key: b, label: b, count: counts?.[b] }))];

  // handler options: System, the signed-in staff member, and every handler seen in results so far
  const [seen, setSeen] = useState(["System"]);
  useEffect(() => {
    const names = [...(res.data?.items.map((c) => c.handler) || []), overview.data?.staff?.name, handler].filter(Boolean);
    setSeen((prev) => {
      const next = [...new Set([...prev, ...names])];
      return next.length === prev.length ? prev : next;
    });
  }, [res.data, overview.data, handler]);
  const handlers = ["System", ...seen.filter((h) => h !== "System").sort()];

  return (
    <>
      <PageHeader title="Renewal cases" sub="One case per policy being renewed" />
      <Tabs items={tabs} active={badge} onChange={(k) => list.set({ badge: k === "All" ? "" : k })} />
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <SearchBox value={list.text} onChange={list.setText} placeholder="Search case, policy no., client..." />
        <select value={insurer} onChange={(e) => list.set({ insurer: e.target.value })} aria-label="Insurer">
          <option value="">All insurers</option>
          {insurers.data?.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </select>
        <select value={intent} onChange={(e) => list.set({ intent: e.target.value })} aria-label="Intent">
          <option value="">Any intent</option>
          {INTENTS.map((i) => <option key={i} value={i}>{i}</option>)}
          <option value="none">Not classified yet</option>
        </select>
        <select value={handler} onChange={(e) => list.set({ handler: e.target.value })} aria-label="Handler">
          <option value="">Any handler</option>
          {handlers.map((h) => <option key={h} value={h}>{h}</option>)}
        </select>
        <select value={channel} onChange={(e) => list.set({ channel: e.target.value })} aria-label="Email channel">
          <option value="">All channels</option>
          <option value="gmail">Gmail</option>
          <option value="mock">Mock inbox</option>
        </select>
        <ClearFilters list={list} />
      </div>
      <Card className="!p-0 overflow-hidden">
        {res.error && !res.data ? (
          <div className="p-4"><ErrorBox error={res.error} onRetry={res.reload} /></div>
        ) : !res.data ? (
          <Loading />
        ) : res.data.items.length === 0 ? (
          <Empty>{list.hasFilters ? "No cases match." : "No cases yet. Run the pipeline from Demo tools."}</Empty>
        ) : (
          <>
            <ListTable widths={[120, null, 174, 86, 100, 88, 104, 96, 90]} flexMin={130}>
              <thead>
                <tr>
                  <SortTh field="id" list={list}>Case no</SortTh>
                  <SortTh field="client_name" list={list}>Client</SortTh>
                  <SortTh field="source_policy_no" list={list}>Policy no.</SortTh>
                  <SortTh field="premium" list={list} num>Premium</SortTh>
                  <SortTh field="end_date" list={list}>End date</SortTh>
                  <SortTh field="badge" list={list}>Status</SortTh>
                  <SortTh field="intent" list={list}>Intent</SortTh>
                  <SortTh field="reminder_count" list={list} num>Reminders</SortTh>
                  <SortTh field="handler" list={list}>Handler</SortTh>
                </tr>
              </thead>
              <tbody>
                {res.data.items.map((c) => (
                  <tr key={c.id} className="clickable" onClick={() => nav(`/cases/${c.id}`)}>
                    <td className="id">
                      <span className="l1 font-medium text-indigo-600">
                        {c.id}{c.email_channel === "gmail" && <> <GmailMark /></>}
                      </span>
                      <span className="l2">
                        {c.planned_reply ? (
                          <span className="text-violet-600" title={`Planned reply: ${c.planned_reply}`}>planned reply</span>
                        ) : c.kind === "new_business" ? "new business" : " "}
                      </span>
                    </td>
                    <td><Two a={c.client_name} b={c.client_email || "no email"} title={c.client_name} /></td>
                    <td>
                      <Two a={c.source_policy_no}
                           b={c.flags?.length ? c.flags.map((f) => FLAG_TEXT[f] || f).join(", ") : ""} />
                    </td>
                    <td className="num">{money(c.premium)}</td>
                    <td><Two a={fmtDate(c.end_date)} b={<DaysLeft days={c.days_left} />} /></td>
                    <td><Two a={<Badge value={c.badge} />} b={c.status !== c.badge ? c.status : ""} /></td>
                    <td>
                      <Two a={c.intent || "-"} b={c.intent && c.confidence != null ? Number(c.confidence).toFixed(2) : ""} />
                    </td>
                    <td className="num">{c.reminder_count}</td>
                    <td title={c.handler}>{c.handler}</td>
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
