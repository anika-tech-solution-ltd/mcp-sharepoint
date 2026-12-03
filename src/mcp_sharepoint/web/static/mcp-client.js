// Minimal MCP Streamable HTTP client for the test console (JSON responses, stateless server).

const TOKEN_KEY = "mcpsp.bearer";
export const PROTOCOL_VERSION = "2025-06-18";

export const tokenStore = {
  get: () => sessionStorage.getItem(TOKEN_KEY) || "",
  set: (value) => {
    const v = (value || "").trim().replace(/^Bearer\s+/i, "");
    if (v) sessionStorage.setItem(TOKEN_KEY, v);
    else sessionStorage.removeItem(TOKEN_KEY);
  },
};

export class McpError extends Error {
  constructor(message, { status, body, challenge } = {}) {
    super(message);
    this.status = status;
    this.body = body;
    this.challenge = challenge;
  }
}

export class McpClient {
  constructor(endpoint = "/mcp", { token = tokenStore.get() } = {}) {
    this.endpoint = endpoint;
    this.token = token;
    this.nextId = 1;
  }

  async rpc(method, params) {
    const request = { jsonrpc: "2.0", id: this.nextId++, method };
    if (params !== undefined) request.params = params;
    const headers = {
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      "Mcp-Protocol-Version": PROTOCOL_VERSION,
    };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;

    const started = performance.now();
    const response = await fetch(this.endpoint, { method: "POST", headers, body: JSON.stringify(request) });
    const elapsedMs = Math.round(performance.now() - started);
    const text = await response.text();
    let body;
    try { body = text ? JSON.parse(text) : null; } catch { body = text; }

    if (!response.ok) {
      const challenge = response.headers.get("WWW-Authenticate");
      const msg = body?.error?.message || body?.error_description || body?.error || `HTTP ${response.status}`;
      throw new McpError(`${response.status}: ${typeof msg === "string" ? msg : JSON.stringify(msg)}`,
        { status: response.status, body, challenge });
    }
    if (body?.error) {
      throw new McpError(`JSON-RPC ${body.error.code}: ${body.error.message}`, { status: response.status, body });
    }
    return { request, response: body, result: body?.result, elapsedMs, status: response.status };
  }

  initialize() {
    return this.rpc("initialize", {
      protocolVersion: PROTOCOL_VERSION,
      capabilities: {},
      clientInfo: { name: "mcp-sharepoint-test-console", version: "0.1" },
    });
  }

  listTools() { return this.rpc("tools/list"); }

  callTool(name, args) { return this.rpc("tools/call", { name, arguments: args }); }
}

export async function serverInfo() {
  const r = await fetch("/console/api/info");
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function badge(kind, text) { return el("span", { class: `badge ${kind}` }, text); }

export function pretty(value) { return JSON.stringify(value, null, 2); }

export async function wireEnvBadge() {
  const slot = document.querySelector("[data-env]");
  if (!slot) return null;
  try {
    const info = await serverInfo();
    const env = info.config.environment;
    slot.replaceChildren(
      badge(env === "production" ? "warn" : "idle", `${env} · ${info.config.backend} · auth: ${info.config.auth_mode}`),
    );
    return info;
  } catch {
    slot.replaceChildren(badge("bad", "server unreachable"));
    return null;
  }
}
