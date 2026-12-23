import { Link } from "react-router-dom";
import { Async, BAR_CLASS, Card, CaseLink, CategoryChip, Empty, PageHeader, useFetch } from "../ui.jsx";
import { BADGES, FLAG_TEXT, fmtDate } from "../format.js";

function Stat({ label, value }) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 shadow-sm px-4 py-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="text-2xl font-semibold">{Number(value).toLocaleString("en-US")}</div>
    </div>
  );
}

export default function Overview() {
  const res = useFetch("/api/overview");
  return (
    <>
      <PageHeader title="Overview" sub="Pipeline health and what needs attention" />
      <Async res={res}>
        {(o) => {
          const max = Math.max(1, ...Object.values(o.counts));
          return (
            <div className="space-y-5">
              {!o.import.ok && (
                <div className="rounded-lg border border-red-200 bg-red-50 text-red-700 px-4 py-3">
                  The data file was not imported: {o.import.error || "unknown error"}. See Demo tools, import report.
                </div>
              )}
              {o.totals.open_escalations > 0 && (
                <Link to="/escalations" className="block rounded-lg border border-red-300 bg-red-50 text-red-700 px-4 py-3 font-medium hover:bg-red-100">
                  {o.totals.open_escalations} open escalation{o.totals.open_escalations === 1 ? "" : "s"} need a staff decision. Open the queue
                </Link>
              )}
              {o.totals.cases === 0 && (
                <div className="rounded-lg border border-indigo-200 bg-indigo-50 text-indigo-800 px-4 py-3">
                  No renewal cases yet. Go to <Link to="/demo" className="underline font-medium">Demo tools</Link> and run the pipeline.
                </div>
              )}

              <div className="grid gap-3 grid-cols-2 md:grid-cols-4 xl:grid-cols-6">
                <Stat label="Policies" value={o.totals.policies} />
                <Stat label="Clients" value={o.totals.clients} />
                <Stat label={`Expiring in next ${o.scan_window_days} days`} value={o.totals.expiring_in_window} />
                <Stat label="Expired history (no case)" value={o.totals.expired_history} />
                <Stat label="Renewal cases" value={o.totals.cases} />
                <Stat label="Emails sent today" value={o.emails_today} />
              </div>

              {o.email?.mode === "gmail" && (
                <p className="text-slate-600 -mt-2">
                  Gmail live cases today: <b>{o.email.live_cases_today} / {o.email.live_cases_cap}</b>
                  <span className="text-slate-400"> &middot; <Link to="/cases?channel=gmail" className="hover:underline">view Gmail cases</Link></span>
                </p>
              )}

              <div className="grid gap-5 lg:grid-cols-2">
                <Card title="Pipeline health" right={<Link to="/cases" className="text-indigo-600 text-xs hover:underline">All cases</Link>}>
                  <div className="space-y-2">
                    {BADGES.map((b) => (
                      <Link key={b} to={`/cases?badge=${b}`} className="flex items-center gap-3 hover:bg-slate-50 rounded">
                        <span className="w-20 text-slate-600">{b}</span>
                        <span className="flex-1 bg-slate-100 rounded h-3 overflow-hidden">
                          <span className={`block h-3 ${BAR_CLASS[b]}`} style={{ width: `${(o.counts[b] / max) * 100}%` }} />
                        </span>
                        <span className="w-10 text-right font-medium">{o.counts[b]}</span>
                      </Link>
                    ))}
                  </div>
                </Card>

                <Card title="Needs attention" right={<Link to="/escalations" className="text-indigo-600 text-xs hover:underline">Queue</Link>}>
                  {o.needs_attention.length === 0 ? (
                    <Empty>Nothing waiting for staff.</Empty>
                  ) : (
                    <ul className="divide-y divide-slate-100">
                      {o.needs_attention.map((e) => (
                        <li key={e.id} className="py-2">
                          <div className="flex items-center gap-2">
                            <Link to={`/escalations/${e.id}`} className="text-indigo-600 font-medium hover:underline">{e.id}</Link>
                            <span>{e.client_name}</span>
                            <CategoryChip value={e.category} label={e.category_label} />
                            <span className="ml-auto text-xs text-slate-500">open {e.age}</span>
                          </div>
                          <div className="text-slate-600">{e.reason}</div>
                          <div className="text-xs text-slate-400">Case <CaseLink id={e.case_id} /> · policy {e.source_policy_no}</div>
                        </li>
                      ))}
                    </ul>
                  )}
                </Card>
              </div>

              <div className="grid gap-5 lg:grid-cols-2">
                <Card title="Recent activity" right={<Link to="/audit" className="text-indigo-600 text-xs hover:underline">Audit log</Link>}>
                  {o.recent.length === 0 ? (
                    <Empty>No activity yet.</Empty>
                  ) : (
                    <ul className="divide-y divide-slate-100">
                      {o.recent.map((a) => (
                        <li key={a.id} className="py-1.5">
                          <div className="flex gap-2">
                            <span className="font-medium">{a.action}</span>
                            {a.case_id && <CaseLink id={a.case_id} />}
                            <span className="ml-auto text-xs text-slate-400 whitespace-nowrap">{a.timestamp}</span>
                          </div>
                          <div className="text-xs text-slate-500">{a.actor_name}{a.detail ? ` · ${a.detail}` : ""}</div>
                        </li>
                      ))}
                    </ul>
                  )}
                </Card>

                <Card title="Data quality flags">
                  <ul className="divide-y divide-slate-100">
                    {Object.entries(o.data_flags).map(([f, n]) => (
                      <li key={f} className="py-1.5 flex justify-between">
                        <Link to={`/policies?flag=${f}`} className="hover:underline">{FLAG_TEXT[f] || f}</Link>
                        <span className="font-medium">{n.toLocaleString("en-US")}</span>
                      </li>
                    ))}
                  </ul>
                  <p className="text-xs text-slate-400 mt-2">
                    Data imported {o.import.imported_at ? fmtDate(o.import.imported_at, true) : "never"}: {o.import.policies_imported.toLocaleString("en-US")} policies.
                  </p>
                </Card>
              </div>
            </div>
          );
        }}
      </Async>
    </>
  );
}
