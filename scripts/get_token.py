"""Get an Entra ID access token for the MCP server API.

By default this opens your browser (authorization code + PKCE, redirect to http://localhost).
The app registration needs a "Mobile and desktop applications" platform with the redirect URI
http://localhost. Tenants with Security defaults block the device-code flow (AADSTS530035), so
--device-code is only for tenants that allow it (e.g. a headless machine).

Usage:
    python scripts/get_token.py --tenant <tenant-id> --client-id <public-client-app-id> \
        --scope api://<mcp-api-client-id>/access_as_user [--out token.txt]

The token is printed (or written to --out, which is git-ignored). Paste it into the test
console's Overview page, or export it as MCPSP_LIVE_TOKEN for scripts/smoke-test.

--client-id is the app registration you sign in *through* (it must have "Allow public
client flows" enabled, and http://localhost as a mobile/desktop redirect URI for the
browser sign-in). It can be the MCP API app
itself - see docs/ENTRA_SETUP.md.
"""

from __future__ import annotations

import argparse
import os
import sys

import msal


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--tenant", default=os.environ.get("MCPSP_TENANT_ID"), required=False)
    parser.add_argument("--client-id", default=os.environ.get("MCPSP_TOKEN_CLIENT_ID"))
    parser.add_argument("--scope", default=os.environ.get("MCPSP_TOKEN_SCOPE"))
    parser.add_argument("--out", help="write the token to this file instead of printing it")
    parser.add_argument(
        "--device-code",
        action="store_true",
        help="use the device-code flow instead of the browser (blocked by Security defaults)",
    )
    args = parser.parse_args()

    missing = [n for n in ("tenant", "client_id", "scope") if not getattr(args, n)]
    if missing:
        parser.error(f"missing: {', '.join('--' + m.replace('_', '-') for m in missing)}")

    app = msal.PublicClientApplication(
        args.client_id, authority=f"https://login.microsoftonline.com/{args.tenant}"
    )
    if args.device_code:
        flow = app.initiate_device_flow(scopes=[args.scope])
        if "user_code" not in flow:
            error = flow.get("error_description", flow)
            print(f"Could not start device flow: {error}", file=sys.stderr)
            return 1
        print(flow["message"], file=sys.stderr)
        result = app.acquire_token_by_device_flow(flow)
    else:
        print("Opening your browser to sign in...", file=sys.stderr)
        result = app.acquire_token_interactive(scopes=[args.scope], prompt="select_account")
    token = result.get("access_token")
    if not token:
        print(f"Sign-in failed: {result.get('error')}: {result.get('error_description')}", file=sys.stderr)
        return 1

    claims = result.get("id_token_claims", {})
    print(f"Signed in as {claims.get('preferred_username')}", file=sys.stderr)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(token)
        print(f"Token written to {args.out} (expires in {result.get('expires_in')}s)", file=sys.stderr)
    else:
        print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
