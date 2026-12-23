// All calls use relative URLs, so the same build works behind FastAPI and behind the Vite proxy.
// api(path) = GET, api(path, body) = POST, api(path, body, "PATCH" | "PUT") or api(path, undefined, "DELETE").
export async function api(path, body, method) {
  const options = {};
  if (body !== undefined || method) options.method = method || "POST";
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, options);
  } catch {
    throw new Error("Cannot reach the server. Is the backend running?");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = res.statusText;
    if (typeof data.detail === "string") msg = data.detail;
    else if (Array.isArray(data.detail)) msg = data.detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return data;
}

// Build "?a=1&b=2" and skip empty values.
export function qs(params) {
  const p = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== "" && v !== null && v !== undefined) p.set(k, v);
  });
  const s = p.toString();
  return s ? `?${s}` : "";
}
