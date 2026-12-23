import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api.js";
import { Async, Badge, Button, Card, CaseLink, Empty, ErrorBox, Loading, Spinner, useAction, useFetch, useShell } from "../ui.jsx";
import { FLAG_TEXT, INTENTS, fmtDate } from "../format.js";

function Tool({ title, text, children }) {
  return (
    <Card title={title}>
      <p className="text-slate-500 mb-3">{text}</p>
      {children}
    </Card>
  );
}

// "x sent via Gmail, y kept in mock inbox" from pipeline run results (summed over several runs).
// y = emails sent in the run minus the ones that went via Gmail; fell = Gmail was tried and failed.
function EmailRunLine({ runs }) {
  const list = (runs || []).filter((r) => r && r.email);
  if (!list.length) return null;
  const gmail = list.reduce((a, r) => a + (r.email.gmail_sent || 0), 0);
  const fell = list.reduce((a, r) => a + (r.email.mock_fallback || 0), 0);
  const total = list.reduce((a, r) => a + (r.notices || 0) + (r.reminders || 0), 0);
  if (list[0].email.mode !== "gmail" && !gmail) return null;
  return (
    <span> Email: {gmail} sent via Gmail, {Math.max(0, total - gmail)} kept in mock inbox{fell > 0 ? ` (${fell} fell back because Gmail was not available)` : ""}.</span>
  );
}

const POLL_RESULT = {
  classified: ["Reply classified", "text-emerald-700"],
  not_waiting: ["Saved, case not waiting", "text-amber-700"],
  unmatched: ["No matching case", "text-slate-500"],
  own: ["Own email, ignored", "text-slate-400"],
  error: ["Error", "text-red-600"],
};
const MATCHED_BY = { thread: "thread", subject: "case no. in subject", to: "+tag in address", stale: "old thread" };

function GmailSection({ onDone }) {
  const res = useFetch("/api/gmail/status");
  const { busy, run } = useAction();
  const [last, setLast] = useState(null);
  const s = res.data;
  const poll = async () => {
    const r = await run(() => api("/api/gmail/poll", {}), (d) => `Checked ${d.checked} new email${d.checked === 1 ? "" : "s"}, ${d.classified} classified`);
    if (r) setLast(r);
    res.reload();
    onDone();
  };
  const stateText = { ok: "Connected", needs_reauth: "Sign in again needed", not_configured: "Not set up", error: "Error", off: "Off" };
  const stateColor = { ok: "text-emerald-700", needs_reauth: "text-amber-700", not_configured: "text-red-700", error: "text-red-700", off: "text-slate-500" };
  return (
    <Card title="Gmail" className="lg:col-span-2 scroll-mt-4" id="gmail">
      {res.error && !s ? (
        <ErrorBox error={res.error} onRetry={res.reload} />
      ) : !s ? (
        <Loading />
      ) : (
        <div className="space-y-3">
          <div className="grid gap-x-8 gap-y-2 sm:grid-cols-2 lg:grid-cols-4">
            <div><span className="text-slate-500">Mode</span><div className="font-semibold">{s.mode === "gmail" ? "Gmail" : "Mock inbox"}</div></div>
            <div><span className="text-slate-500">State</span><div className={`font-semibold ${stateColor[s.state] || ""}`}>{s.mode === "gmail" ? (stateText[s.state] || s.state) : "Off (mock mode)"}</div></div>
            <div><span className="text-slate-500">Account</span><div className="font-semibold break-all">{s.account || "-"}</div></div>
            <div><span className="text-slate-500">Test inbox</span><div className="font-semibold break-all">{s.sandbox_to || "-"}</div></div>
            {s.mode === "gmail" && (
              <>
                <div><span className="text-slate-500">Live cases today</span><div className="font-semibold">{s.live_cases_today} / {s.live_cases_cap}</div></div>
                <div><span className="text-slate-500">Emails sent today</span><div className="font-semibold">{s.sends_today} / {s.sends_cap}</div></div>
                <div><span className="text-slate-500">Last inbox check</span><div className="font-semibold">{s.last_poll_at ? fmtDate(s.last_poll_at, true) : "never"}</div></div>
                <div><span className="text-slate-500">Automatic check</span><div className="font-semibold">every {s.poll_seconds} s</div></div>
              </>
            )}
          </div>
          {s.error && <div className="rounded border border-red-200 bg-red-50 text-red-700 px-3 py-2 break-words">{s.error}</div>}
          {s.mode === "gmail" ? (
            <p className="text-slate-500">
              Every email goes to the test inbox{s.sandbox_to ? <> <b className="font-medium text-slate-700">{s.sandbox_to}</b></> : ""}, never to the real client.
              Up to {s.live_cases_cap} new case{s.live_cases_cap === 1 ? "" : "s"} a day {s.live_cases_cap === 1 ? "is" : "are"} sent through Gmail; the rest stay in the mock inbox.
            </p>
          ) : (
            <p className="text-slate-500">Emails stay in the built-in mock inbox. To send real emails to a test Gmail inbox, follow <code className="bg-slate-100 rounded px-1">prototype-v2\GMAIL_SETUP.md</code>.</p>
          )}
          {s.mode === "gmail" && !s.working && (
            <p className="text-slate-500">Gmail is not working right now. Setup steps are in <code className="bg-slate-100 rounded px-1">prototype-v2\GMAIL_SETUP.md</code>.</p>
          )}
          {s.mode === "gmail" && s.working && (
            <div>
              <div className="flex flex-wrap items-center gap-3">
                <Button onClick={poll} disabled={busy}>{busy && <Spinner />} {busy ? "Checking..." : "Check Gmail inbox now"}</Button>
                {busy && <span className="text-slate-500">Reading the inbox and classifying replies. With the LLM on this can take 10-30 s.</span>}
              </div>
              {last && (
                <div className="mt-4">
                  <p className="text-slate-600 mb-2">
                    Checked {last.checked}, matched {last.matched}, classified {last.classified}, case not waiting {last.not_waiting}, unmatched {last.unmatched}, errors {last.errors}.
                  </p>
                  {last.items.length === 0 ? (
                    <Empty>No new emails in the inbox.</Empty>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full">
                        <thead><tr><th>Case</th><th>Result</th><th>Matched by</th><th>Intent</th><th>New status</th></tr></thead>
                        <tbody>
                          {last.items.map((r) => {
                            const [label, color] = POLL_RESULT[r.result] || [r.result, ""];
                            return (
                              <tr key={r.gmail_id}>
                                <td><CaseLink id={r.case_id} /></td>
                                <td className={color} title={r.error || ""}>{label}</td>
                                <td>{MATCHED_BY[r.matched_by] || r.matched_by || "-"}</td>
                                <td>{r.intent || "-"}</td>
                                <td>{r.status || "-"}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function RunPipeline({ onDone }) {
  const { busy, run } = useAction();
  const [last, setLast] = useState(null);
  const go = async () => {
    const r = await run(() => api("/api/pipeline/run", {}), (d) => d.summary || "Pipeline finished");
    if (r) { setLast(r); onDone(); }
  };
  return (
    <Tool title="Run pipeline" text="Scans for policies due for renewal, creates cases, sends notices and reminders, and escalates cases with no reply.">
      <Button onClick={go} disabled={busy}>{busy && <Spinner />} {busy ? "Running..." : "Run pipeline"}</Button>
      {last && (
        <p className="mt-3 text-slate-600">
          Created {last.created}, notices {last.notices}, blocked {last.blocked}, reminders {last.reminders}, escalated (no reply) {last.escalated_no_reply}. Took {last.duration_ms} ms. Date {fmtDate(last.sim_date)}.
          <EmailRunLine runs={[last]} />
        </p>
      )}
    </Tool>
  );
}

function AdvanceClock({ onDone }) {
  const { busy, run } = useAction();
  const [days, setDays] = useState(1);
  const [last, setLast] = useState(null);
  const go = async () => {
    const r = await run(() => api("/api/clock/advance", { days: Number(days) }), (d) => d.summary);
    if (r) { setLast(r); onDone(); }
  };
  return (
    <Tool title="Advance clock" text="Moves the simulated date forward and runs the pipeline for each day, so reminders and escalations happen on time.">
      <div className="flex items-center gap-2">
        <input type="number" min="1" max="60" value={days} onChange={(e) => setDays(e.target.value)} className="w-20" aria-label="Days" />
        <span className="text-slate-500">day(s)</span>
        <Button onClick={go} disabled={busy || !(days >= 1 && days <= 60)}>{busy && <Spinner />} {busy ? "Running..." : "Advance"}</Button>
      </div>
      {last && (
        <p className="mt-3 text-slate-600">
          {last.summary}. New date {fmtDate(last.sim_date)}.
          <EmailRunLine runs={last.runs} />
        </p>
      )}
    </Tool>
  );
}

function SimulateReplies({ onDone }) {
  const { busy, run } = useAction();
  const [count, setCount] = useState(10);
  const [last, setLast] = useState(null);
  const go = async () => {
    const r = await run(() => api("/api/demo/simulate-replies", { count: Number(count) }), (d) => `Processed ${d.processed} repl${d.processed === 1 ? "y" : "ies"}`);
    if (r) { setLast(r); onDone(); }
  };
  return (
    <Card title="Simulate client replies" className="lg:col-span-2">
      <p className="text-slate-500 mb-3">
        Picks cases that are waiting for a reply and gives each a random sample reply, then shows what the classifier made of it.
        With the LLM on, each reply can take 10-30 s.
      </p>
      <div className="flex items-center gap-2">
        <input type="number" min="1" value={count} onChange={(e) => setCount(e.target.value)} className="w-20" aria-label="Number of replies" />
        <span className="text-slate-500">repl(ies)</span>
        <Button onClick={go} disabled={busy || !(count >= 1)}>{busy && <Spinner />} {busy ? "Classifying..." : "Simulate"}</Button>
      </div>
      {last && (
        <div className="mt-4">
          <p className="text-slate-600 mb-2">
            Requested {last.requested}, processed {last.processed}. Classifier: {last.llm_enabled ? "LLM" : "keyword fallback"}. Samples from {last.source}.
          </p>
          {last.note && <div className="rounded border border-amber-300 bg-amber-50 text-amber-900 px-3 py-2 mb-2">{last.note}</div>}
          {last.items.length === 0 ? (
            <Empty>No cases were waiting for a reply. Run the pipeline first.</Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead><tr><th>Case</th><th>Client</th><th>Reply</th><th>Source</th><th>Expected</th><th>Predicted</th><th>Confidence</th><th>Match</th><th>New status</th></tr></thead>
                <tbody>
                  {last.items.map((r) => (
                    <tr key={r.case_id}>
                      <td><CaseLink id={r.case_id} /></td>
                      <td>{r.client_name}</td>
                      <td className="min-w-64 max-w-md">{r.text}{r.language && <span className="text-xs text-slate-400"> [{r.language}]</span>}</td>
                      <td>
                        {r.planned ? (
                          <span className="text-xs rounded-full px-2 py-0.5 bg-violet-100 text-violet-700 whitespace-nowrap" title="Planned for this case on its page">Planned</span>
                        ) : r.custom ? (
                          <span className="text-xs rounded-full px-2 py-0.5 bg-sky-100 text-sky-700 whitespace-nowrap" title="One of My replies">My reply</span>
                        ) : (
                          <span className="text-xs text-slate-400">Sample</span>
                        )}
                      </td>
                      <td>{r.expected_intent || "-"}</td>
                      <td>{r.intent}</td>
                      <td>{r.confidence != null ? Number(r.confidence).toFixed(2) : "-"}</td>
                      <td>{r.match ? <span className="text-emerald-600">Yes</span> : <span className="text-red-600">No</span>}</td>
                      <td><Badge value={r.badge} /><div className="text-xs text-slate-400">{r.status}</div></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="text-xs text-slate-500 mt-2">
                Matched {last.items.filter((r) => r.match).length} of {last.items.length}. A mismatch is not always wrong: low-confidence replies go to staff on purpose.
              </p>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function MyReplies({ version }) {
  const res = useFetch("/api/sample-replies?limit=500");
  const { busy, run } = useAction();
  const [text, setText] = useState("");
  const [intent, setIntent] = useState("");
  const [language, setLanguage] = useState("");
  const mine = res.data?.items.filter((s) => s.custom) || [];
  useEffect(() => { if (version) res.reload(); }, [version]); // eslint-disable-line react-hooks/exhaustive-deps

  const add = async () => {
    const body = { text, ...(intent ? { expected_intent: intent } : {}), ...(language.trim() ? { language: language.trim() } : {}) };
    const r = await run(() => api("/api/sample-replies", body), "Reply saved");
    if (r) { setText(""); setLanguage(""); res.reload(); }
  };
  const del = async (id) => {
    const r = await run(() => api(`/api/sample-replies/${id}`, undefined, "DELETE"), "Reply deleted");
    if (r) res.reload();
  };
  return (
    <Card title="My replies" className="lg:col-span-2">
      <p className="text-slate-500 mb-3">
        Your own sample replies. Simulate replies picks from these as well as the built-in ones, and the case page lists them under "My replies". A demo reset deletes them.
      </p>
      <div className="flex flex-wrap items-start gap-2 mb-3">
        <textarea className="flex-1 min-w-64" rows={2} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} placeholder="Type a client reply..." aria-label="New reply text" />
        <select value={intent} onChange={(e) => setIntent(e.target.value)} aria-label="Expected intent">
          <option value="">Expected intent (optional)</option>
          {INTENTS.map((i) => <option key={i} value={i}>{i}</option>)}
        </select>
        <input className="w-28" value={language} maxLength={20} onChange={(e) => setLanguage(e.target.value)} placeholder="Language" aria-label="Language" />
        <Button onClick={add} disabled={busy || !text.trim()}>{busy && <Spinner />} Add reply</Button>
      </div>
      {res.error && !res.data ? (
        <ErrorBox error={res.error} onRetry={res.reload} />
      ) : !res.data ? (
        <Loading />
      ) : mine.length === 0 ? (
        <Empty>No custom replies yet.</Empty>
      ) : (
        <table className="tbl" style={{ minWidth: 640 }}>
          <colgroup><col style={{ width: 84 }} /><col /><col style={{ width: 170 }} /><col style={{ width: 90 }} /><col style={{ width: 80 }} /></colgroup>
          <thead><tr><th>ID</th><th>Reply</th><th>Expected intent</th><th>Language</th><th></th></tr></thead>
          <tbody>
            {mine.map((s) => (
              <tr key={s.id}>
                <td className="id">{s.id}</td>
                <td title={s.text}>{s.text}</td>
                <td>{s.expected_intent || "-"}</td>
                <td>{s.language || "-"}</td>
                <td><button type="button" className="text-red-600 hover:underline" disabled={busy} onClick={() => del(s.id)}>Delete</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function ResetData({ onDone }) {
  const { busy, run } = useAction();
  const [confirming, setConfirming] = useState(false);
  const go = async () => {
    const r = await run(() => api("/api/demo/reset", {}), (d) => (d.ok ? `Demo data reset. ${d.import.policies_imported} policies imported.` : "Reset done, but the data file was not imported."));
    setConfirming(false);
    if (r) onDone();
  };
  return (
    <Tool title="Reset demo data" text="Deletes every case, email, escalation, audit entry and config change, resets the clock, and re-imports the data file.">
      {!confirming ? (
        <Button variant="danger" onClick={() => setConfirming(true)}>Reset demo data...</Button>
      ) : (
        <div role="alertdialog" aria-label="Confirm reset" className="rounded-lg border border-red-300 bg-red-50 p-3">
          <p className="text-red-800 font-medium mb-2">This wipes everything and cannot be undone. Continue?</p>
          <div className="flex gap-2">
            <Button variant="danger" onClick={go} disabled={busy}>{busy && <Spinner />} Yes, wipe and reset</Button>
            <Button variant="secondary" onClick={() => setConfirming(false)} disabled={busy}>Cancel</Button>
          </div>
        </div>
      )}
    </Tool>
  );
}

function ImportReport() {
  const res = useFetch("/api/import-report");
  return (
    <Card title="Import report">
      <Async res={res}>
        {(r) => (
          <div className="space-y-3">
            {!r.ok && <div className="rounded border border-red-200 bg-red-50 text-red-700 px-3 py-2">Import failed: {r.error}</div>}
            <div className="grid gap-x-8 gap-y-1 sm:grid-cols-2 lg:grid-cols-4">
              <div><span className="text-slate-500">Rows read</span><div className="text-lg font-semibold">{(r.rows_read ?? 0).toLocaleString("en-US")}</div></div>
              <div><span className="text-slate-500">Policies imported</span><div className="text-lg font-semibold">{(r.policies_imported ?? 0).toLocaleString("en-US")}</div></div>
              <div><span className="text-slate-500">Clients created</span><div className="text-lg font-semibold">{(r.clients_created ?? 0).toLocaleString("en-US")}</div></div>
              <div><span className="text-slate-500">Clients without email</span><div className="text-lg font-semibold">{r.clients_without_email ?? 0}</div><span className="text-xs text-slate-400">{r.clients_without_email_in_window ?? 0} in the scan window</span></div>
            </div>
            <p className="text-xs text-slate-500">
              File {r.file ? r.file.split(/[\\/]/).pop() : "-"}{r.sheet ? `, sheet ${r.sheet}` : ""}. Imported {r.imported_at ? fmtDate(r.imported_at, true) : "-"} in {r.duration_ms ?? 0} ms. Blank rows skipped: {r.blank_rows_skipped ?? 0}.
            </p>
            {r.flags && (
              <table className="w-full max-w-2xl">
                <thead><tr><th>Data flag</th><th>Meaning</th><th className="text-right">Rows</th></tr></thead>
                <tbody>
                  {Object.entries(r.flags).map(([f, n]) => (
                    <tr key={f}><td className="whitespace-nowrap">{FLAG_TEXT[f] || f}</td><td className="text-slate-600">{r.flag_descriptions?.[f]}</td><td className="text-right">{n}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
            <div className="grid gap-4 md:grid-cols-3">
              <ColumnList title="Columns used" items={r.used_columns} />
              <ColumnList title="Columns skipped (not used)" items={r.skipped_columns} />
              <ColumnList title="Columns missing from file" items={r.missing_columns} />
            </div>
          </div>
        )}
      </Async>
    </Card>
  );
}

function ColumnList({ title, items }) {
  return (
    <div>
      <h3 className="text-slate-500 mb-1">{title} ({items?.length || 0})</h3>
      {items && items.length ? (
        <div className="flex flex-wrap gap-1">
          {items.map((c) => <span key={c} className="text-xs bg-slate-100 rounded px-1.5 py-0.5">{c}</span>)}
        </div>
      ) : (
        <span className="text-slate-400">None</span>
      )}
    </div>
  );
}

function WorkflowDiagram() {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState({ loading: false, error: null, svg: "", text: "" });
  const started = useRef(false);

  useEffect(() => {
    if (!open || started.current) return;
    started.current = true;
    setState((s) => ({ ...s, loading: true }));
    (async () => {
      let text = "";
      try {
        text = (await api("/api/graph")).mermaid;
        try {
          const mermaid = (await import("mermaid")).default; // loaded only when this section opens
          mermaid.initialize({ startOnLoad: false, securityLevel: "strict" });
          const { svg } = await mermaid.render("workflow-graph", text);
          setState({ loading: false, error: null, svg, text });
        } catch {
          setState({ loading: false, error: null, svg: "", text }); // fall back to the text
        }
      } catch (e) {
        started.current = false;
        setState({ loading: false, error: e, svg: "", text: "" });
      }
    })();
  }, [open]);

  return (
    <Card title="Workflow diagram" right={<Button variant="secondary" onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"}</Button>}>
      {!open && <p className="text-slate-500">The LangGraph workflow the agent follows, drawn from the running code.</p>}
      {open && state.loading && <Loading text="Drawing diagram..." />}
      {open && state.error && <ErrorBox error={state.error} />}
      {open && state.svg && <div className="overflow-x-auto" dangerouslySetInnerHTML={{ __html: state.svg }} />}
      {open && !state.svg && state.text && (
        <>
          <p className="text-slate-500 mb-2">Could not draw the diagram, showing the Mermaid source instead.</p>
          <pre className="bg-slate-50 border border-slate-200 rounded p-3 overflow-x-auto text-xs">{state.text}</pre>
        </>
      )}
    </Card>
  );
}

export default function DemoTools() {
  const refreshShell = useShell();
  const [version, setVersion] = useState(0); // bump to reload the import report after a reset
  const [params] = useSearchParams();
  const wantGmail = params.get("section") === "gmail";
  useEffect(() => {
    if (wantGmail) setTimeout(() => document.getElementById("gmail")?.scrollIntoView({ block: "start" }), 50);
  }, [wantGmail]);
  return (
    <>
      <div className="rounded-lg border-2 border-dashed border-amber-400 bg-amber-50 px-4 py-3 mb-5">
        <h1 className="text-xl font-semibold text-amber-900">Demo tools</h1>
        <p className="text-amber-900">Prototype only, not part of the staff dashboard. These controls fake time and client replies so the workflow can be shown in a short demo.</p>
        <p className="text-amber-900 mt-1">New here? Run the pipeline first, then <Link to="/cases" className="underline">open the cases</Link>.</p>
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <GmailSection onDone={refreshShell} />
        <RunPipeline onDone={refreshShell} />
        <AdvanceClock onDone={refreshShell} />
        <SimulateReplies onDone={refreshShell} />
        <MyReplies key={version} />
        <ResetData onDone={() => { refreshShell(); setVersion(version + 1); }} />
        <div className="lg:col-span-2 space-y-5">
          <ImportReport key={version} />
          <WorkflowDiagram />
        </div>
      </div>
    </>
  );
}
