import { McpClient, badge, el, pretty, wireEnvBadge } from "./mcp-client.js";

const list = document.getElementById("tool-list");
const form = document.getElementById("tool-form");
const raw = document.getElementById("raw-args");
const runBtn = document.getElementById("run");
const runStatus = document.getElementById("run-status");
const title = document.getElementById("tool-title");
const requestOut = document.getElementById("request");
const responseOut = document.getElementById("response");

let tools = [];
let current = null;
let rawEdited = false;

function schemaType(prop) {
  if (prop.type) return prop.type;
  const variant = (prop.anyOf || []).find((v) => v.type && v.type !== "null");
  return variant ? variant.type : "string";
}

function fieldFor(name, prop, required) {
  const type = schemaType(prop);
  const id = `arg-${name}`;
  const label = el("label", { for: id }, name, required ? " *" : "",
    prop.description ? el("span", { class: "hint" }, ` — ${prop.description}`) : null);
  let input;
  if (type === "boolean") {
    input = el("select", { id, "data-name": name, "data-type": type },
      el("option", { value: "" }, "(default)"), el("option", { value: "true" }, "true"),
      el("option", { value: "false" }, "false"));
  } else {
    input = el("input", {
      id, "data-name": name, "data-type": type,
      type: type === "integer" ? "number" : "text",
      placeholder: type === "array" ? "comma,separated,values" : (prop.default ?? "") === "" ? "" : `default: ${prop.default}`,
    });
  }
  input.addEventListener("input", () => { rawEdited = false; syncRaw(); });
  return [label, input];
}

function collectArgs() {
  const args = {};
  for (const input of form.querySelectorAll("[data-name]")) {
    const v = input.value.trim();
    if (v === "") continue;
    const type = input.dataset.type;
    if (type === "integer") args[input.dataset.name] = Number(v);
    else if (type === "boolean") args[input.dataset.name] = v === "true";
    else if (type === "array") args[input.dataset.name] = v.split(",").map((s) => s.trim()).filter(Boolean);
    else args[input.dataset.name] = v;
  }
  return args;
}

function syncRaw() { if (!rawEdited) raw.value = pretty(collectArgs()); }

function select(tool, button) {
  current = tool;
  for (const b of list.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b === button));
  title.textContent = tool.name;
  const props = tool.inputSchema.properties || {};
  const required = new Set(tool.inputSchema.required || []);
  form.replaceChildren(...Object.entries(props).flatMap(([n, p]) => fieldFor(n, p, required.has(n))));
  rawEdited = false;
  syncRaw();
  runBtn.disabled = false;
}

async function run() {
  let args;
  try { args = JSON.parse(raw.value || "{}"); } catch (e) {
    runStatus.replaceChildren(badge("bad", "arguments are not valid JSON"));
    return;
  }
  runBtn.disabled = true;
  runStatus.replaceChildren(badge("idle", "calling…"));
  const client = new McpClient();
  try {
    const r = await client.callTool(current.name, args);
    requestOut.textContent = pretty(r.request);
    responseOut.textContent = pretty(r.result.structuredContent ?? r.result);
    runStatus.replaceChildren(r.result.isError ? badge("bad", `tool error · ${r.elapsedMs} ms`)
      : badge("ok", `ok · ${r.elapsedMs} ms`));
    if (r.result.isError) responseOut.textContent = pretty(JSON.parse(r.result.content[0].text));
  } catch (err) {
    runStatus.replaceChildren(badge("bad", err.status === 401 ? "unauthorised - set a token on Overview" : "failed"));
    responseOut.textContent = pretty({ error: err.message, body: err.body });
  } finally {
    runBtn.disabled = false;
  }
}

async function load() {
  await wireEnvBadge();
  try {
    const r = await new McpClient().listTools();
    tools = r.result.tools;
    list.replaceChildren(...tools.map((t) => {
      const b = el("button", { type: "button", "aria-pressed": "false" }, t.title || t.name,
        el("span", { class: "desc" }, t.name));
      b.addEventListener("click", () => select(t, b));
      return b;
    }));
    const wanted = new URLSearchParams(location.search).get("tool");
    const idx = Math.max(0, tools.findIndex((t) => t.name === wanted));
    if (tools.length) select(tools[idx], list.querySelectorAll("button")[idx]);
  } catch (err) {
    list.replaceChildren(el("p", { class: "notice" },
      err.status === 401 ? "Unauthorised - set an access token on the Overview page." : `Could not list tools: ${err.message}`));
  }
}

raw.addEventListener("input", () => { rawEdited = true; });
form.addEventListener("submit", (e) => { e.preventDefault(); run(); });
runBtn.addEventListener("click", run);
load();
