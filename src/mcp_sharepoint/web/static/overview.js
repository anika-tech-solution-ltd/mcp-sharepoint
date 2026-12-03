import { McpClient, badge, el, pretty, tokenStore, wireEnvBadge } from "./mcp-client.js";

const infoList = document.getElementById("server-info");
const tokenBox = document.getElementById("token");
const status = document.getElementById("conn-status");
const output = document.getElementById("conn-output");
const authHelp = document.getElementById("auth-help");

function row(label, value) {
  return [el("dt", {}, label), el("dd", {}, value)];
}

async function loadInfo() {
  const health = await fetch("/healthz").then((r) => r.json()).catch(() => null);
  const info = await wireEnvBadge();
  if (!info) {
    infoList.replaceChildren(...row("Status", badge("bad", "unreachable")));
    return;
  }
  const c = info.config;
  infoList.replaceChildren(
    ...row("Health", health?.status === "ok" ? badge("ok", "ok") : badge("bad", "failing")),
    ...row("Version", info.version),
    ...row("MCP endpoint", `${location.origin}${info.mcp_endpoint}`),
    ...row("Tools", info.tools.join(", ")),
    ...row("Backend", c.backend),
    ...row("Inbound auth", c.auth_mode),
    ...row("Allowed email domains", c.allowed_email_domains.join(", ") || "—"),
    ...row("Allowed origins", c.allowed_origins.join(", ") || "—"),
  );

  if (c.auth_mode === "entra") {
    authHelp.replaceChildren(
      "This server requires a Microsoft Entra ID token for ",
      el("code", {}, `${c.auth_audience}/${c.auth_scope}`),
      ", signed in as a user from an allowed domain. Get one with ",
      el("code", {}, "python scripts/get_token.py"),
      ".",
    );
  } else {
    authHelp.textContent = "Inbound auth is off (local mode). No token needed - just test the connection.";
  }
}

async function testConnection() {
  tokenStore.set(tokenBox.value);
  status.replaceChildren(badge("idle", "connecting…"));
  const client = new McpClient();
  try {
    const init = await client.initialize();
    const tools = await client.listTools();
    status.replaceChildren(badge("ok", `connected · ${init.elapsedMs} ms`));
    output.textContent = pretty({
      serverInfo: init.result.serverInfo,
      protocolVersion: init.result.protocolVersion,
      tools: tools.result.tools.map((t) => t.name),
    });
  } catch (err) {
    status.replaceChildren(badge("bad", err.status === 401 ? "unauthorised" : "failed"));
    output.textContent = pretty({ error: err.message, status: err.status, challenge: err.challenge, body: err.body });
  }
}

tokenBox.value = tokenStore.get();
document.getElementById("save-token").addEventListener("click", testConnection);
document.getElementById("clear-token").addEventListener("click", () => {
  tokenStore.set("");
  tokenBox.value = "";
  status.replaceChildren();
});
loadInfo();
