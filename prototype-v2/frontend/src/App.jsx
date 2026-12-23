import { useEffect } from "react";
import { Link, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { ShellCtx, useFetch } from "./ui.jsx";
import { fmtDate } from "./format.js";
import Overview from "./pages/Overview.jsx";
import Cases from "./pages/Cases.jsx";
import CaseDetail from "./pages/CaseDetail.jsx";
import Escalations from "./pages/Escalations.jsx";
import ResolveCase from "./pages/ResolveCase.jsx";
import Policies from "./pages/Policies.jsx";
import PolicyDetail from "./pages/PolicyDetail.jsx";
import Clients from "./pages/Clients.jsx";
import ClientDetail from "./pages/ClientDetail.jsx";
import NewBusiness from "./pages/NewBusiness.jsx";
import AuditLog from "./pages/AuditLog.jsx";
import Configuration from "./pages/Configuration.jsx";
import DemoTools from "./pages/DemoTools.jsx";

const NAV = [
  ["/", "Overview", true],
  ["/cases", "Renewal cases"],
  ["/escalations", "Escalation queue"],
  ["/policies", "Policies"],
  ["/clients", "Clients"],
  ["/new-business", "New business"],
  ["/audit", "Audit log"],
  ["/config", "Configuration"],
];

function initials(name) {
  return String(name || "?").split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
}

// Top bar chip for the email channel. Click goes to the Gmail section of Demo tools.
function EmailChip({ email }) {
  if (!email) return null;
  let text = "Email: mock inbox";
  let cls = "bg-slate-100 text-slate-600";
  if (email.mode === "gmail") {
    if (email.state === "ok") { text = `Gmail: ${email.account || "connected"}`; cls = "bg-emerald-100 text-emerald-700"; }
    else if (email.state === "needs_reauth") { text = "Gmail: sign in again"; cls = "bg-amber-100 text-amber-800"; }
    else if (email.state === "not_configured") { text = "Gmail: not set up"; cls = "bg-red-100 text-red-700"; }
    else { text = "Gmail error"; cls = "bg-red-100 text-red-700"; }
  }
  const tip = email.mode === "gmail"
    ? [`Live Gmail cases today: ${email.live_cases_today}/${email.live_cases_cap}`,
       `Sends today: ${email.sends_today}/${email.sends_cap}`,
       `Last inbox check: ${email.last_poll_at ? fmtDate(email.last_poll_at, true) : "never"}`,
       ...(email.error ? [email.error] : [])].join(" | ")
    : "Emails stay in the built-in mock inbox. Gmail is off.";
  return (
    <Link to="/demo?section=gmail" className={`text-xs rounded-full px-3 py-1 max-w-72 truncate ${cls}`} title={tip}>
      {text}
    </Link>
  );
}

export default function App() {
  const overview = useFetch("/api/overview");
  const o = overview.data;
  const location = useLocation();

  useEffect(() => {
    window.scrollTo(0, 0);
    overview.reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname]);

  const linkClass = ({ isActive }) =>
    `flex items-center gap-2 px-5 py-2 ${isActive ? "bg-slate-700 text-white font-medium" : "text-slate-300 hover:bg-slate-800"}`;

  return (
    <ShellCtx.Provider value={overview.reload}>
      <div className="flex min-h-screen">
        <aside className="w-56 shrink-0 bg-slate-900 text-slate-200 flex flex-col sticky top-0 h-screen">
          <div className="px-5 py-4 border-b border-slate-700">
            <div className="text-white font-semibold text-base">Renewal Agent</div>
            <div className="text-xs text-slate-400">SolarPro policy renewals</div>
          </div>
          <nav className="flex-1 py-2 overflow-y-auto">
            {NAV.map(([to, label, end]) => (
              <NavLink key={to} to={to} end={end} className={linkClass}>
                {label}
                {to === "/escalations" && o && o.totals.open_escalations > 0 && (
                  <span className="ml-auto bg-red-500 text-white text-xs rounded-full px-2">{o.totals.open_escalations}</span>
                )}
              </NavLink>
            ))}
            <div className="mt-4 pt-3 border-t border-slate-700">
              <NavLink to="/demo" className={linkClass}>
                Demo tools
                <span className="ml-auto text-[10px] uppercase bg-amber-400 text-slate-900 rounded px-1.5">prototype</span>
              </NavLink>
            </div>
          </nav>
        </aside>

        <div className="flex-1 min-w-0 flex flex-col">
          <header className="bg-white border-b border-slate-200 px-6 py-2.5 flex items-center gap-x-5 gap-y-1 flex-wrap">
            {o ? (
              <>
                <div className="flex items-center gap-2">
                  <span className="w-8 h-8 rounded-full bg-indigo-500 text-white flex items-center justify-center text-xs font-semibold">{initials(o.staff?.name)}</span>
                  <span>
                    <span className="font-medium">{o.staff?.name}</span>
                    <span className="text-slate-500"> · {o.staff?.role}</span>
                  </span>
                </div>
                <span className="text-slate-600" title="Simulated date">
                  Date: <b>{fmtDate(o.sim_date)}</b>
                  {o.sim_offset > 0 && <span className="text-amber-600"> (+{o.sim_offset}d)</span>}
                </span>
                <span
                  className={`text-xs rounded-full px-3 py-1 ${o.llm.enabled ? "bg-emerald-100 text-emerald-700" : "bg-amber-100 text-amber-800"}`}
                  title="Intent classifier in use"
                >
                  {o.llm.enabled ? `LLM: ${o.llm.model}` : "Keyword fallback"}
                </span>
                <EmailChip email={o.email} />
                <span className="text-slate-500 ml-auto text-xs">
                  Last pipeline run: {o.last_run_at ? fmtDate(o.last_run_at, true) : "never"}
                </span>
              </>
            ) : overview.error ? (
              <span className="text-red-600">Backend unreachable: {overview.error.message}</span>
            ) : (
              <span className="text-slate-400">Loading...</span>
            )}
          </header>

          <main className="p-6 max-w-[1400px] w-full">
            <ShellCtx.Provider value={overview.reload}>
              <Routes>
                <Route path="/" element={<Overview />} />
                <Route path="/cases" element={<Cases />} />
                <Route path="/cases/:id" element={<CaseDetail />} />
                <Route path="/escalations" element={<Escalations />} />
                <Route path="/escalations/:id" element={<ResolveCase />} />
                <Route path="/policies" element={<Policies />} />
                <Route path="/policies/:id" element={<PolicyDetail />} />
                <Route path="/clients" element={<Clients />} />
                <Route path="/clients/:id" element={<ClientDetail />} />
                <Route path="/new-business" element={<NewBusiness />} />
                <Route path="/audit" element={<AuditLog />} />
                <Route path="/config" element={<Configuration />} />
                <Route path="/demo" element={<DemoTools />} />
                <Route path="*" element={<div className="text-slate-500">Page not found.</div>} />
              </Routes>
            </ShellCtx.Provider>
          </main>
        </div>
      </div>
    </ShellCtx.Provider>
  );
}
