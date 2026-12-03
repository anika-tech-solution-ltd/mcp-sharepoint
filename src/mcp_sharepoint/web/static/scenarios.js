import { McpClient, badge, el, pretty, wireEnvBadge } from "./mcp-client.js";

const tbody = document.getElementById("steps");
const summary = document.getElementById("summary");
const runBtn = document.getElementById("run-all");
let info = null;

class Skip extends Error {}

function expect(condition, message) { if (!condition) throw new Error(message); }

function structured(r) {
  expect(r.result, "no result");
  if (r.result.isError) throw new Error(`tool error: ${r.result.content?.[0]?.text}`);
  return r.result.structuredContent;
}

// Each check: [name, async (ctx) => detail]. ctx carries values between steps.
const CHECKS = [
  ["Health endpoint responds", async () => {
    const r = await fetch("/healthz");
    expect(r.ok, `HTTP ${r.status}`);
    return await r.json();
  }],
  ["Unauthenticated call is rejected (when auth is on)", async () => {
    if (info?.config.auth_mode !== "entra") throw new Skip("auth is off on this server");
    try {
      await new McpClient("/mcp", { token: "" }).initialize();
    } catch (err) {
      expect(err.status === 401, `expected 401, got ${err.status}`);
      expect(err.challenge?.includes("resource_metadata"), "WWW-Authenticate lacks resource_metadata");
      return { status: err.status, challenge: err.challenge };
    }
    throw new Error("server accepted a request without a token");
  }],
  ["Forged token is rejected (when auth is on)", async () => {
    if (info?.config.auth_mode !== "entra") throw new Skip("auth is off on this server");
    try {
      await new McpClient("/mcp", { token: "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0." }).initialize();
    } catch (err) {
      expect(err.status === 401, `expected 401, got ${err.status}`);
      return { status: err.status };
    }
    throw new Error("server accepted a forged token");
  }],
  ["Initialize MCP session", async (ctx) => {
    const r = await ctx.client.initialize();
    expect(r.result.serverInfo?.name === "mcp-sharepoint", "unexpected serverInfo");
    return r.result.serverInfo;
  }],
  ["tools/list returns the MVP tools", async (ctx) => {
    const r = await ctx.client.listTools();
    const names = r.result.tools.map((t) => t.name);
    for (const n of ["sharepoint_list_sites", "sharepoint_get_site", "sharepoint_list_lists",
      "sharepoint_list_items", "sharepoint_get_item"]) expect(names.includes(n), `missing ${n}`);
    return names;
  }],
  ["sharepoint_list_sites finds sites", async (ctx) => {
    const data = structured(await ctx.client.callTool("sharepoint_list_sites", { top: 5 }));
    expect(data.sites.length > 0, "no sites returned - check the app's Graph permissions");
    ctx.site = ctx.site || data.sites[0].id;
    return data.sites.map((s) => s.web_url);
  }],
  ["sharepoint_get_site reads the site", async (ctx) => {
    const data = structured(await ctx.client.callTool("sharepoint_get_site", { site: ctx.site }));
    ctx.siteId = data.id;
    return { id: data.id, display_name: data.display_name, web_url: data.web_url };
  }],
  ["sharepoint_list_lists lists libraries", async (ctx) => {
    const data = structured(await ctx.client.callTool("sharepoint_list_lists", { site: ctx.siteId }));
    expect(data.lists.length > 0, "site has no visible lists");
    ctx.list = ctx.list || data.lists[0].id;
    return data.lists.map((l) => `${l.display_name} (${l.template})`);
  }],
  ["sharepoint_list_items reads items", async (ctx) => {
    const data = structured(await ctx.client.callTool("sharepoint_list_items",
      { site: ctx.siteId, list: ctx.list, top: 3 }));
    ctx.itemId = data.items[0]?.id;
    return { count: data.items.length, has_more: Boolean(data.next_page_token) };
  }],
  ["sharepoint_get_item reads one item", async (ctx) => {
    if (!ctx.itemId) throw new Skip("list is empty");
    const data = structured(await ctx.client.callTool("sharepoint_get_item",
      { site: ctx.siteId, list: ctx.list, item_id: ctx.itemId }));
    return { id: data.id, fields: Object.keys(data.fields) };
  }],
  ["Invalid input returns a standard error", async (ctx) => {
    const r = await ctx.client.callTool("sharepoint_get_site", { site: "https://evil.example.com/sites/x" });
    expect(r.result.isError === true, "expected isError");
    const payload = JSON.parse(r.result.content[0].text);
    expect(payload.error?.code === "invalidInput", `unexpected code ${payload.error?.code}`);
    return payload;
  }],
  ["Foreign page_token is refused", async (ctx) => {
    const r = await ctx.client.callTool("sharepoint_list_sites", { page_token: "https://attacker.example/x" });
    expect(r.result.isError === true, "server followed a foreign pagination URL!");
    return JSON.parse(r.result.content[0].text);
  }],
];

function renderRow(index, name) {
  const result = el("td", {}, badge("idle", "pending"));
  const time = el("td", { class: "num" }, "");
  const tr = el("tr", {}, el("td", { class: "num" }, index + 1), el("td", {}, name), result, time);
  const detail = el("tr", { class: "detail", hidden: true },
    el("td", {}), el("td", { colspan: "3" }, el("pre", { class: "json" })));
  tbody.append(tr, detail);
  return { result, time, detail };
}

async function runAll() {
  runBtn.disabled = true;
  tbody.replaceChildren();
  const ctx = {
    client: new McpClient(),
    site: document.getElementById("site").value.trim(),
    list: document.getElementById("list").value.trim(),
  };
  const counts = { pass: 0, fail: 0, skip: 0 };
  for (const [i, [name, fn]] of CHECKS.entries()) {
    const row = renderRow(i, name);
    row.result.replaceChildren(badge("idle", "running…"));
    const started = performance.now();
    let detail;
    try {
      detail = await fn(ctx);
      row.result.replaceChildren(badge("ok", "pass"));
      counts.pass++;
    } catch (err) {
      if (err instanceof Skip) {
        row.result.replaceChildren(badge("warn", "skipped"));
        detail = err.message;
        counts.skip++;
      } else {
        row.result.replaceChildren(badge("bad", "fail"));
        detail = { error: err.message, status: err.status, body: err.body };
        counts.fail++;
      }
    }
    row.time.textContent = `${Math.round(performance.now() - started)} ms`;
    row.detail.hidden = false;
    row.detail.querySelector("pre").textContent = typeof detail === "string" ? detail : pretty(detail);
  }
  summary.replaceChildren(badge(counts.fail ? "bad" : "ok",
    `${counts.pass} passed · ${counts.fail} failed · ${counts.skip} skipped`));
  runBtn.disabled = false;
}

runBtn.addEventListener("click", runAll);
wireEnvBadge().then((i) => { info = i; });
