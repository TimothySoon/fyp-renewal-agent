import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "./api.js";
import { FLAG_TEXT, daysText, fmtDate, money, showValue } from "./format.js";

// ---------------------------------------------------------------- data hook

// Loads `path` (null = skip). Ignores stale responses. reload() refetches without blanking the page.
export function useFetch(path) {
  const [state, setState] = useState({ data: null, error: null, loading: !!path });
  const latest = useRef(0);
  const load = useCallback(() => {
    if (!path) return;
    const id = ++latest.current;
    api(path)
      .then((data) => id === latest.current && setState({ data, error: null, loading: false }))
      .catch((error) => id === latest.current && setState((s) => ({ data: s.data, error, loading: false })));
  }, [path]);
  useEffect(() => {
    if (path) setState((s) => ({ ...s, loading: true, error: null }));
    load();
  }, [path, load]);
  return { ...state, reload: load };
}

export function useDebounced(value, ms = 350) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

// List state kept in the URL query string (so Back restores it): q, filters, sort, dir, page.
// filterKeys are the filter params ("q" is always one); `clear` resets them (not sort).
export function useListParams(limit, filterKeys = []) {
  const [params, setParams] = useSearchParams();
  const get = (k) => params.get(k) || "";
  const set = (patch, keepPage = false) =>
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      Object.entries(patch).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
      if (!keepPage) next.delete("page");
      return next;
    }, { replace: true });

  const q = get("q");
  const [text, setText] = useState(q);
  const debounced = useDebounced(text);
  useEffect(() => {
    if (debounced !== get("q")) set({ q: debounced });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);

  const sort = get("sort");
  const dir = sort ? (get("dir") === "desc" ? "desc" : "asc") : "";
  // asc -> desc -> back to the default order
  const onSort = (field) => {
    if (sort !== field) set({ sort: field, dir: "asc" });
    else if (dir === "asc") set({ sort: field, dir: "desc" });
    else set({ sort: "", dir: "" });
  };
  const page = Math.max(1, Number(get("page")) || 1);
  const offset = (page - 1) * limit;
  const keys = ["q", ...filterKeys];
  return {
    get, set, q, text, setText, sort, dir, onSort, offset,
    // query values for the API (dir only when sorting)
    query: { q, sort, dir, limit, offset },
    onPage: (o) => set({ page: o > 0 ? String(o / limit + 1) : "" }, true),
    hasFilters: keys.some((k) => get(k)),
    clear: () => { setText(""); set(Object.fromEntries(keys.map((k) => [k, ""]))); },
  };
}

export function ClearFilters({ list }) {
  if (!list.hasFilters) return null;
  return (
    <button type="button" onClick={list.clear} className="text-indigo-600 hover:underline text-xs">
      Clear filters
    </button>
  );
}

// Pages call useShell()() after an action so the top bar and the sidebar count refresh.
export const ShellCtx = createContext(() => {});
export const useShell = () => useContext(ShellCtx);

// ---------------------------------------------------------------- toasts

const ToastCtx = createContext(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }) {
  const [items, setItems] = useState([]);
  const toast = useCallback((message, kind = "ok") => {
    const id = Math.random();
    setItems((x) => [...x, { id, message, kind }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), kind === "error" ? 7000 : 4000);
  }, []);
  const colors = { ok: "bg-emerald-600", error: "bg-red-600", info: "bg-slate-800" };
  return (
    <ToastCtx.Provider value={toast}>
      {children}
      <div className="fixed bottom-5 right-5 z-50 space-y-2" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`${colors[t.kind]} text-white rounded-lg shadow-lg px-4 py-3 max-w-sm`}>
            {t.message}
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

// Run an action: `busy` is true meanwhile; toasts the success message or the API error.
// Returns the result, or undefined if it failed.
export function useAction() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = async (fn, okMessage) => {
    setBusy(true);
    try {
      const result = await fn();
      const msg = typeof okMessage === "function" ? okMessage(result) : okMessage;
      if (msg) toast(msg, "ok");
      return result;
    } catch (e) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };
  return { busy, run };
}

// ---------------------------------------------------------------- small components

const BADGE_CLASS = {
  Pending: "bg-slate-200 text-slate-700",
  Reminded: "bg-amber-100 text-amber-800",
  Escalated: "bg-red-100 text-red-700",
  Renewed: "bg-emerald-100 text-emerald-700",
  Cancelled: "bg-rose-100 text-rose-700",
  Closed: "bg-sky-100 text-sky-700",
  // policy statuses
  Active: "bg-slate-100 text-slate-600",
  Expiring: "bg-amber-100 text-amber-800",
  "In renewal": "bg-indigo-100 text-indigo-700",
  Declined: "bg-rose-100 text-rose-700",
  Expired: "bg-slate-200 text-slate-500",
  "Invalid date": "bg-orange-100 text-orange-700",
  // escalations
  Open: "bg-red-100 text-red-700",
  Resolved: "bg-emerald-100 text-emerald-700",
};
export const BAR_CLASS = {
  Pending: "bg-slate-400", Reminded: "bg-amber-400", Escalated: "bg-red-500",
  Renewed: "bg-emerald-500", Cancelled: "bg-rose-400", Closed: "bg-sky-400",
};

export function Badge({ value }) {
  if (!value) return null;
  return (
    <span className={`text-xs font-medium rounded-full px-2.5 py-0.5 whitespace-nowrap ${BADGE_CLASS[value] || BADGE_CLASS.Pending}`}>
      {value}
    </span>
  );
}


// Escalation categories: one colour each, used everywhere.
const CATEGORY_CLASS = {
  missing_data: "bg-orange-100 text-orange-700",
  change_request: "bg-violet-100 text-violet-700",
  client_question: "bg-sky-100 text-sky-700",
  low_confidence: "bg-yellow-100 text-yellow-800",
  no_reply: "bg-slate-200 text-slate-700",
  other: "bg-zinc-100 text-zinc-600",
};
export const categoryClass = (key) => CATEGORY_CLASS[key] || CATEGORY_CLASS.other;

export function CategoryChip({ value, label }) {
  if (!value && !label) return null;
  return (
    <span className={`text-xs font-medium rounded-full px-2.5 py-0.5 whitespace-nowrap ${categoryClass(value)}`}>
      {label || value}
    </span>
  );
}

export function Flags({ flags }) {
  if (!flags || !flags.length) return null;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {flags.map((f) => (
        <span key={f} className="text-[11px] rounded border border-slate-300 bg-slate-50 text-slate-600 px-1.5 py-px whitespace-nowrap">
          {FLAG_TEXT[f] || f}
        </span>
      ))}
    </span>
  );
}

export function DaysLeft({ days }) {
  if (days === null || days === undefined) return null;
  const color = days < 0 ? "text-slate-400" : days <= 14 ? "text-red-600" : days <= 30 ? "text-amber-600" : "text-slate-500";
  return <span className={`text-xs ${color}`}>{daysText(days)}</span>;
}

export function Card({ title, right, children, className = "", id }) {
  return (
    <section id={id} className={`bg-white rounded-xl border border-slate-200 shadow-sm ${className}`}>
      {title && (
        <div className="flex items-center justify-between px-5 pt-4 pb-2">
          <h2 className="font-semibold">{title}</h2>
          {right}
        </div>
      )}
      <div className={title ? "px-5 pb-4" : className.includes("!p-0") ? "" : "p-5"}>{children}</div>
    </section>
  );
}

export function Button({ children, variant = "primary", className = "", ...props }) {
  const styles = {
    primary: "bg-indigo-600 hover:bg-indigo-700 text-white",
    secondary: "bg-white hover:bg-slate-50 text-slate-700 border border-slate-300",
    danger: "bg-red-600 hover:bg-red-700 text-white",
  };
  return (
    <button
      type="button"
      {...props}
      className={`${styles[variant]} rounded-lg px-3 py-1.5 text-sm font-medium disabled:opacity-50 disabled:cursor-not-allowed inline-flex items-center gap-2 ${className}`}
    >
      {children}
    </button>
  );
}

export function Spinner() {
  return <span className="spinner" aria-label="loading" />;
}

export function Loading({ text = "Loading..." }) {
  return (
    <div className="flex items-center gap-2 text-slate-500 py-8 justify-center">
      <Spinner /> {text}
    </div>
  );
}

export function ErrorBox({ error, onRetry }) {
  return (
    <div className="rounded-lg border border-red-200 bg-red-50 text-red-700 px-4 py-3 flex items-center gap-3">
      <span className="flex-1">Could not load this: {error.message}</span>
      {onRetry && <Button variant="secondary" onClick={onRetry}>Retry</Button>}
    </div>
  );
}

export function Empty({ children }) {
  return <div className="text-slate-500 text-center py-10">{children}</div>;
}

// Shows loading / error / content for a useFetch result. children(data) renders the page.
export function Async({ res, children }) {
  if (res.error && !res.data) return <ErrorBox error={res.error} onRetry={res.reload} />;
  if (!res.data) return <Loading />;
  return children(res.data);
}

export function Tabs({ items, active, onChange }) {
  // items: [{key, label, count?}]
  return (
    <div className="flex flex-wrap gap-x-1 border-b border-slate-200 mb-3">
      {items.map((t) => (
        <button
          key={t.key}
          onClick={() => onChange(t.key)}
          className={`px-3 py-2 -mb-px border-b-2 whitespace-nowrap ${
            t.key === active ? "border-indigo-600 text-indigo-700 font-medium" : "border-transparent text-slate-500 hover:text-slate-800"
          }`}
        >
          {t.label}
          {t.count !== undefined && <span className="ml-1.5 text-xs text-slate-400">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

// Sortable column header. `list` is the object from useListParams (or any {sort, dir, onSort}).
export function SortTh({ field, list, num = false, className = "", children }) {
  const active = list.sort === field;
  const arrow = list.dir === "desc" ? "\u25BC" : "\u25B2";
  return (
    <th className={`${num ? "num" : ""} ${className}`} aria-sort={active ? (list.dir === "desc" ? "descending" : "ascending") : "none"}>
      <button type="button" onClick={() => list.onSort(field)} title="Click to sort; click again to reverse; a third click restores the default order">
        <span className="truncate">{children}</span>
        <span className={`text-[10px] w-2.5 ${active ? "text-indigo-600" : "text-transparent"}`} aria-hidden="true">{arrow}</span>
      </button>
    </th>
  );
}

// Fixed-layout list table that scrolls sideways inside its card when narrow. widths: px per
// column, null = takes the leftover space (at least flexMin px).
export function ListTable({ widths, flexMin = 160, children }) {
  const min = widths.reduce((a, w) => a + (w ?? flexMin), 0);
  return (
    <div className="overflow-x-auto">
      <table className="tbl" style={{ minWidth: min }}>
        <colgroup>{widths.map((w, i) => <col key={i} style={w ? { width: w } : undefined} />)}</colgroup>
        {children}
      </table>
    </div>
  );
}

// Two-line cell: main text over a smaller grey line, same spacing everywhere.
export function Two({ a, b, title }) {
  return (
    <>
      <span className="l1" title={title ?? (typeof a === "string" ? a : undefined)}>{a ?? "-"}</span>
      <span className="l2" title={typeof b === "string" ? b : undefined}>{b || "\u00A0"}</span>
    </>
  );
}

export function Pager({ total, limit, offset, onChange }) {
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + limit, total);
  return (
    <div className="flex items-center justify-between px-3 py-2 text-xs text-slate-500">
      <span>{total ? `${from}-${to} of ${total.toLocaleString("en-US")}` : "0 results"}</span>
      <span className="flex gap-2">
        <Button variant="secondary" disabled={offset <= 0} onClick={() => onChange(Math.max(0, offset - limit))}>Previous</Button>
        <Button variant="secondary" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Next</Button>
      </span>
    </div>
  );
}

export function SearchBox({ value, onChange, placeholder = "Search..." }) {
  return (
    <input type="search" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} className="w-72 max-w-full" />
  );
}

export function Modal({ title, onClose, children }) {
  useEffect(() => {
    const h = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-40 bg-slate-900/40 overflow-y-auto p-4 sm:p-8 flex items-start justify-center"
         onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-modal="true" aria-label={title} className="bg-white rounded-xl shadow-xl w-full max-w-2xl">
        <div className="flex items-center justify-between px-5 pt-4 pb-2">
          <h2 className="font-semibold text-base">{title}</h2>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-700 text-xl leading-none" aria-label="Close">&times;</button>
        </div>
        <div className="px-5 pb-5">{children}</div>
      </div>
    </div>
  );
}

export function Field({ label, hint, children, className = "" }) {
  return (
    <label className={`block ${className}`}>
      <span className="text-xs text-slate-500">{label}</span>
      {children}
      {hint && <span className="block text-[11px] text-slate-400 mt-0.5">{hint}</span>}
    </label>
  );
}

// After a save: which fields changed. `changed` is [{field, old, new}].
export function ChangeList({ title, changed, onClose }) {
  return (
    <div className="rounded-lg border border-emerald-300 bg-emerald-50 text-emerald-900 px-4 py-3 flex gap-3">
      <div className="flex-1">
        <div className="font-medium">{title}</div>
        {changed.length === 0 ? (
          <div className="text-emerald-800">Nothing changed.</div>
        ) : (
          <ul className="mt-1 space-y-0.5">
            {changed.map((c) => (
              <li key={c.field}><b>{c.field}</b>: {showValue(c.old)} <span className="text-emerald-600">&rarr;</span> {showValue(c.new)}</li>
            ))}
          </ul>
        )}
      </div>
      <button type="button" onClick={onClose} className="text-emerald-700 hover:underline text-xs self-start">Dismiss</button>
    </div>
  );
}

export function PageHeader({ title, sub, right }) {
  return (
    <div className="flex items-start justify-between gap-4 mb-4">
      <div>
        <h1 className="text-xl font-semibold">{title}</h1>
        {sub && <p className="text-slate-500 mt-0.5">{sub}</p>}
      </div>
      {right}
    </div>
  );
}

export function Dl({ rows }) {
  // rows: [[label, value], ...]
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-slate-500">{k}</dt>
          <dd className="break-words">{v ?? "-"}</dd>
        </div>
      ))}
    </dl>
  );
}

export const CaseLink = ({ id }) =>
  id ? <Link to={`/cases/${id}`} className="text-indigo-600 hover:underline font-medium">{id}</Link> : "-";
export const PolicyLink = ({ id, children }) =>
  id ? <Link to={`/policies/${id}`} className="text-indigo-600 hover:underline">{children || id}</Link> : "-";

export const ClientLink = ({ id, children }) =>
  id ? (
    <Link to={`/clients/${id}`} onClick={(e) => e.stopPropagation()} className="text-indigo-600 hover:underline">{children || id}</Link>
  ) : (children || "-");

// Small "Gmail" marker for cases and emails that went through the real Gmail test inbox.
export function GmailMark({ title = "Sent through the Gmail test inbox" }) {
  return (
    <span className="text-[10px] font-medium leading-none rounded px-1 py-0.5 bg-rose-50 text-rose-700 border border-rose-200 whitespace-nowrap align-middle" title={title}>
      Gmail
    </span>
  );
}

export function EmailThread({ emails }) {
  if (!emails || !emails.length) return <Empty>No emails yet.</Empty>;
  const styles = {
    out: "bg-indigo-50 border-indigo-200 mr-10",
    in: "bg-emerald-50 border-emerald-200 ml-10",
    internal: "bg-slate-50 border-slate-300 border-dashed",
  };
  const labels = { out: "Sent to client", in: "Client reply", internal: "Internal" };
  return (
    <div className="space-y-3">
      {emails.map((m) => (
        <div key={m.id} className={`rounded-lg border px-4 py-3 ${styles[m.direction] || styles.internal}`}>
          <div className="flex justify-between gap-3 text-xs text-slate-500 mb-1">
            <span className="font-medium text-slate-700 flex items-center gap-2">
              {labels[m.direction] || m.direction}
              {m.channel === "gmail" && <GmailMark />}
            </span>
            <span>{m.sent_at}</span>
          </div>
          {m.channel === "gmail" && m.direction === "out" ? (
            <div className="text-xs text-slate-500 break-words">
              Sent to test inbox <b className="font-medium text-slate-700">{m.delivered_to || "-"}</b> &middot; intended for {m.intended_recipient || m.recipient}
            </div>
          ) : m.channel === "gmail" && m.direction === "in" ? (
            <div className="text-xs text-slate-500 break-words">
              Received via Gmail{m.delivered_to ? <> at {m.delivered_to}</> : null} &middot; {m.sender} to {m.recipient}
            </div>
          ) : (
            <div className="text-xs text-slate-500">{m.sender} to {m.recipient}</div>
          )}
          <div className="font-medium mt-1">{m.subject}</div>
          <div className="whitespace-pre-wrap mt-1 text-slate-700">{m.body}</div>
        </div>
      ))}
    </div>
  );
}

export function AuditTable({ rows, showCase = false, list = null }) {
  if (!rows || !rows.length) return <Empty>No audit entries.</Empty>;
  const actor = (a) => (
    <span className={`text-[11px] rounded px-1.5 py-px mr-1 ${a.actor_type === "Staff" ? "bg-violet-100 text-violet-700" : "bg-slate-100 text-slate-600"}`}>{a.actor_type}</span>
  );
  if (list) {
    // the Audit log page: sortable, fixed columns, detail text wraps
    return (
      <ListTable widths={[150, 150, 190, null, 90, 90]} flexMin={220}>
        <thead>
          <tr>
            <SortTh field="timestamp" list={list}>Time</SortTh>
            <SortTh field="actor_name" list={list}>Actor</SortTh>
            <SortTh field="action" list={list}>Action</SortTh>
            <th>Detail</th>
            <SortTh field="case_id" list={list}>Case</SortTh>
            <SortTh field="policy_id" list={list}>Policy</SortTh>
          </tr>
        </thead>
        <tbody>
          {rows.map((a) => (
            <tr key={a.id}>
              <td className="text-slate-500 id">{a.timestamp}</td>
              <td className="trunc" title={`${a.actor_type}: ${a.actor_name}`}>{actor(a)}{a.actor_name}</td>
              <td className="font-medium wrap">{a.action}</td>
              <td className="text-slate-600 wrap">{a.detail}</td>
              <td><CaseLink id={a.case_id} /></td>
              <td><PolicyLink id={a.policy_id} /></td>
            </tr>
          ))}
        </tbody>
      </ListTable>
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full">
        <thead>
          <tr><th>Time</th><th>Actor</th><th>Action</th><th>Detail</th>{showCase && <th>Case</th>}</tr>
        </thead>
        <tbody>
          {rows.map((a) => (
            <tr key={a.id}>
              <td className="whitespace-nowrap text-slate-500">{a.timestamp}</td>
              <td className="whitespace-nowrap">{actor(a)}{a.actor_name}</td>
              <td className="font-medium">{a.action}</td>
              <td className="text-slate-600">{a.detail}</td>
              {showCase && <td><CaseLink id={a.case_id} /></td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// Policy / client / insurer cards shared by the case and resolve pages.
export function FactCards({ policy, client, insurer }) {
  return (
    <div className="grid gap-4 md:grid-cols-3">
      <Card title="Policy" right={policy && <Link to={`/policies/${policy.id}?edit=1`} className="text-indigo-600 text-xs hover:underline">Edit policy</Link>}>
        {policy && (
          <Dl rows={[
            ["Internal ID", <PolicyLink key="i" id={policy.id} />],
            ["Policy no.", policy.source_policy_no],
            ["Plan", policy.plan ?? "-"],
            ["Premium", money(policy.premium)],
            ["End date", <span key="e">{fmtDate(policy.end_date)} <DaysLeft days={policy.days_left} /></span>],
            ["State", policy.state || "-"],
            ["Status", <Badge key="s" value={policy.status} />],
            ["Data flags", policy.flags && policy.flags.length ? <Flags key="f" flags={policy.flags} /> : "None"],
          ]} />
        )}
      </Card>
      <Card title="Client" right={client && <Link to={`/clients/${client.id}?edit=1`} className="text-indigo-600 text-xs hover:underline">Edit client</Link>}>
        {client && (
          <Dl rows={[
            ["Name", <ClientLink key="n" id={client.id}>{client.name}</ClientLink>],
            ["ID", client.id],
            ["Email", client.email || "No email on file"],
            ["Phone", client.phone || "-"],
            ["State", client.state || "-"],
          ]} />
        )}
      </Card>
      <Card title="Insurer">
        {insurer && <Dl rows={[["Name", insurer.name], ["Email", insurer.contact_email], ["Phone", insurer.phone]]} />}
      </Card>
    </div>
  );
}
