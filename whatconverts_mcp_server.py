"""
WhatConverts MCP connector — plain-language access to leads via the WhatConverts API.

Users ask in natural language about accounts, profiles, leads, and attribution.
Data is fetched live using WHATCONVERTS_API_TOKEN + WHATCONVERTS_API_SECRET.

Run:
  python whatconverts_mcp_server.py           # stdio (Claude Desktop / Cursor)
  python whatconverts_mcp_server.py --http    # http://127.0.0.1:8001/mcp
"""

from __future__ import annotations

import logging
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Optional

try:
    from dotenv import load_dotenv
except ImportError:  # optional
    def load_dotenv(*_a, **_k):  # type: ignore
        return False

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    from mcp.server import MCPServer as FastMCP

from whatconverts_api import WhatConvertsApiError, parse_iso_date, whatconverts_client
from whatconverts_tools import register_tools

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(_SCRIPT_DIR, ".env"))

SCOPE = "whatconverts"


def _metadata_get(path: str) -> str:
    """Read Cloud Run / GCE metadata (empty string when not on GCP)."""
    try:
        import httpx

        res = httpx.get(
            f"http://metadata.google.internal/computeMetadata/v1/{path.lstrip('/')}",
            headers={"Metadata-Flavor": "Google"},
            timeout=2.0,
        )
        if res.is_success:
            return (res.text or "").strip()
    except Exception:
        pass
    return ""


def _resolve_public_url() -> str:
    for key in ("MCP_PUBLIC_URL", "BASE_URL", "SERVICE_URL"):
        raw = os.environ.get(key, "").strip().rstrip("/")
        if raw:
            return raw

    service = os.environ.get("K_SERVICE", "").strip()
    if not service:
        return ""

    region = (
        os.environ.get("CLOUD_RUN_REGION", "").strip()
        or os.environ.get("GOOGLE_CLOUD_REGION", "").strip()
    )
    project_number = (
        os.environ.get("CLOUD_RUN_PROJECT_NUMBER", "").strip()
        or os.environ.get("GCP_PROJECT_NUMBER", "").strip()
        or os.environ.get("GOOGLE_CLOUD_PROJECT_NUMBER", "").strip()
    )

    if not project_number:
        project_number = _metadata_get("project/numeric-project-id")
    if not region:
        meta_region = _metadata_get("instance/region")
        if "/" in meta_region:
            region = meta_region.rsplit("/", 1)[-1]

    if service and region and project_number:
        return f"https://{service}-{project_number}.{region}.run.app"
    return ""


MCP_PUBLIC_URL = _resolve_public_url()
MCP_OAUTH_PASSWORD = os.environ.get("MCP_OAUTH_PASSWORD", "").strip() or None
MCP_RESOURCE_URL = f"{MCP_PUBLIC_URL}/mcp" if MCP_PUBLIC_URL else ""


def _patch_claude_oauth_compat(scope: str = SCOPE) -> None:
    """
    Claude.ai MCP OAuth requirements (see anthropics/claude-ai-mcp issues #5, #82, #214):

    1. Advertise token_endpoint_auth_methods_supported including \"none\".
    2. Treat DCR clients as public (PKCE) even when they request client_secret_post.
    3. Expose scopes_supported and CIMD support in authorization-server metadata.
    4. Strip unsupported jwt-bearer grant from Claude CIMD registration payloads.
    5. Preserve HTTPS client_id values during DCR (Claude CIMD).
    """
    import json

    import mcp.server.auth.handlers.register as register_mod
    import mcp.server.auth.routes as auth_routes

    if getattr(auth_routes, "_wc_claude_patch", False):
        return

    original_build = auth_routes.build_metadata

    def build_metadata(*args, **kwargs):
        metadata = original_build(*args, **kwargs)
        methods = list(metadata.token_endpoint_auth_methods_supported or [])
        if "none" not in methods:
            methods.insert(0, "none")
        metadata.token_endpoint_auth_methods_supported = methods
        if not metadata.scopes_supported:
            metadata.scopes_supported = [scope]
        metadata.client_id_metadata_document_supported = True
        from pydantic import AnyHttpUrl

        metadata.issuer = AnyHttpUrl(str(metadata.issuer).rstrip("/"))
        return metadata

    auth_routes.build_metadata = build_metadata

    original_create_pr = auth_routes.create_protected_resource_routes

    def create_protected_resource_routes(
        resource_url, authorization_servers, scopes_supported=None, **kwargs
    ):
        from pydantic import AnyHttpUrl

        normalized = [
            AnyHttpUrl(str(url).rstrip("/")) for url in authorization_servers
        ]
        return original_create_pr(
            resource_url,
            normalized,
            scopes_supported=scopes_supported,
            **kwargs,
        )

    auth_routes.create_protected_resource_routes = create_protected_resource_routes

    register_mod._meta_cimd_client_id = None
    original_uuid4 = register_mod.uuid4

    class _CimdClientId:
        def __init__(self, value: str) -> None:
            self._value = value

        def __str__(self) -> str:
            return self._value

    def uuid4_with_cimd():
        cimd = register_mod._meta_cimd_client_id
        if cimd:
            register_mod._meta_cimd_client_id = None
            return _CimdClientId(cimd)
        return original_uuid4()

    register_mod.uuid4 = uuid4_with_cimd

    original_handle = register_mod.RegistrationHandler.handle

    async def handle(self, request):
        try:
            body = await request.body()
            data = json.loads(body)
            if data.get("token_endpoint_auth_method") in (
                None,
                "client_secret_post",
                "client_secret_basic",
            ):
                data["token_endpoint_auth_method"] = "none"
            grants = data.get("grant_types")
            if isinstance(grants, list):
                data["grant_types"] = [
                    g
                    for g in grants
                    if g != "urn:ietf:params:oauth:grant-type:jwt-bearer"
                ]
            client_id = data.get("client_id")
            if isinstance(client_id, str) and client_id.startswith("https://"):
                register_mod._meta_cimd_client_id = client_id
            from starlette.requests import Request as StarletteRequest

            async def receive():
                return {"type": "http.request", "body": json.dumps(data).encode(), "more_body": False}

            request = StarletteRequest(request.scope, receive)
        except Exception:
            register_mod._meta_cimd_client_id = None
        return await original_handle(self, request)

    register_mod.RegistrationHandler.handle = handle
    auth_routes._wc_claude_patch = True


def _build_mcp():
    if not MCP_PUBLIC_URL:
        return FastMCP("whatconverts")

    _patch_claude_oauth_compat()

    from pydantic import AnyHttpUrl

    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions

    from whatconverts_oauth import ClaudeOAuthProvider

    provider = ClaudeOAuthProvider(
        base_url=MCP_PUBLIC_URL,
        password=MCP_OAUTH_PASSWORD,
        scope=SCOPE,
    )
    auth = AuthSettings(
        issuer_url=AnyHttpUrl(MCP_PUBLIC_URL),
        resource_server_url=AnyHttpUrl(MCP_RESOURCE_URL),
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=None,
            default_scopes=[SCOPE],
        ),
        required_scopes=[SCOPE],
    )
    return FastMCP(
        "whatconverts",
        auth_server_provider=provider,
        auth=auth,
    )


mcp = _build_mcp()


def _wc():
    return whatconverts_client()


def _ensure_wc() -> None:
    client = _wc()
    client.validate_config()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_date(value: str, *, default: Optional[date] = None) -> date:
    return parse_iso_date(value, default=default)


def _fmt_int(n: Any) -> str:
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "0"


def _fmt_float(n: Any, *, decimals: int = 2) -> str:
    try:
        return f"{float(n):,.{decimals}f}"
    except (TypeError, ValueError):
        return "0.00"


def _fmt_money(n: Any) -> str:
    return f"${_fmt_float(n)}"


def _table_lines(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [" | ".join(headers), "-|-".join("-" * max(3, len(h)) for h in headers)]
    for row in rows:
        lines.append(" | ".join(str(c) for c in row))
    return "\n".join(lines)


def _date_range(start_date: str, end_date: str = "") -> tuple[date, date]:
    start = _parse_date(start_date, default=date.today() - timedelta(days=7))
    end = _parse_date(end_date, default=date.today()) if end_date else start
    if end < start:
        start, end = end, start
    return start, end


def _lead_money(lead: dict, field: str) -> float:
    try:
        return float(lead.get(field) or 0)
    except (TypeError, ValueError):
        return 0.0


def _contact_label(lead: dict) -> str:
    name = (lead.get("contact_name") or lead.get("caller_name") or "").strip()
    email = (lead.get("contact_email_address") or lead.get("email_address") or "").strip()
    phone = (lead.get("contact_phone_number") or lead.get("phone_number") or lead.get("caller_number") or "").strip()
    parts = [p for p in (name, email, phone) if p]
    return " · ".join(parts) if parts else "(no contact)"


# ---------------------------------------------------------------------------
# Tools (full WhatConverts API surface)
# ---------------------------------------------------------------------------

TOOL_NAMES = register_tools(mcp)


# ---------------------------------------------------------------------------
# HTTP helpers / pages
# ---------------------------------------------------------------------------


def _cors_headers() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }


@mcp.custom_route("/.well-known/openid-configuration", methods=["GET", "OPTIONS"])
async def openid_configuration(request):
    """Claude falls back to OIDC discovery when RFC 8414 metadata is unavailable."""
    from starlette.responses import JSONResponse, Response

    if request.method == "OPTIONS":
        return Response(status_code=204, headers=_cors_headers())
    if not MCP_PUBLIC_URL:
        return JSONResponse({"error": "oauth_disabled"}, status_code=404)

    from pydantic import AnyHttpUrl

    from mcp.server.auth.routes import build_metadata
    from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions

    metadata = build_metadata(
        AnyHttpUrl(MCP_PUBLIC_URL.rstrip("/") + "/"),
        None,
        ClientRegistrationOptions(
            enabled=True,
            valid_scopes=None,
            default_scopes=[SCOPE],
        ),
        RevocationOptions(),
    )
    return JSONResponse(
        metadata.model_dump(mode="json", exclude_none=True),
        headers={"Cache-Control": "public, max-age=3600", **_cors_headers()},
    )


@mcp.custom_route("/health", methods=["GET"])
async def health_check(request):
    """Public health check (no auth) — used to verify Cloud Run / OAuth readiness."""
    from starlette.responses import JSONResponse

    oauth_ready = bool(MCP_PUBLIC_URL)
    return JSONResponse(
        {
            "status": "ok",
            "service": "whatconverts",
            "oauth_enabled": oauth_ready,
            "public_url": MCP_PUBLIC_URL or None,
            "mcp_url": MCP_RESOURCE_URL or None,
            "oauth_discovery": (
                f"{MCP_PUBLIC_URL}/.well-known/oauth-authorization-server"
                if oauth_ready
                else None
            ),
            "protected_resource_metadata": (
                f"{MCP_PUBLIC_URL}/.well-known/oauth-protected-resource/mcp"
                if oauth_ready
                else None
            ),
        }
    )


@mcp.custom_route("/api/leads-summary", methods=["GET", "OPTIONS"])
async def api_leads_summary(request):
    """JSON endpoint for leads-dashboard.html."""
    from starlette.responses import JSONResponse, Response

    if request.method == "OPTIONS":
        return Response(status_code=204, headers=_cors_headers())

    raw_start = (request.query_params.get("start_date") or "").strip()
    raw_end = (request.query_params.get("end_date") or "").strip()
    try:
        if raw_start or raw_end:
            start, end = _date_range(raw_start, raw_end)
        else:
            end = date.today()
            start = end - timedelta(days=6)
    except ValueError as e:
        return JSONResponse(
            {"error": str(e)},
            status_code=400,
            headers=_cors_headers(),
        )

    try:
        _ensure_wc()
        page = _wc().list_leads(
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            leads_per_page=100,
            page_number=1,
        )
        leads = page.get("leads") or []
        by_type: dict[str, int] = defaultdict(int)
        sales = 0.0
        for lead in leads:
            by_type[str(lead.get("lead_type") or "unknown")] += 1
            sales += _lead_money(lead, "sales_value")
        return JSONResponse(
            {
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "total_leads": page.get("total_leads"),
                "sample_size": len(leads),
                "sales_value_sample": round(sales, 2),
                "by_type": dict(by_type),
                "leads": leads,
            },
            headers=_cors_headers(),
        )
    except (WhatConvertsApiError, RuntimeError, ValueError) as e:
        return JSONResponse(
            {"error": str(e)},
            status_code=500,
            headers=_cors_headers(),
        )


@mcp.custom_route("/leads-dashboard", methods=["GET"])
async def leads_dashboard_page(request):
    from starlette.responses import FileResponse

    return FileResponse(
        os.path.join(_SCRIPT_DIR, "leads-dashboard.html"),
        media_type="text/html",
    )


@mcp.custom_route("/api/accounts", methods=["GET", "OPTIONS"])
async def api_list_accounts(request):
    """JSON for test-accounts.html (agency key). Falls back to lead ping for profile keys."""
    from starlette.responses import JSONResponse, Response

    if request.method == "OPTIONS":
        return Response(status_code=204, headers=_cors_headers())

    try:
        limit = int(request.query_params.get("limit", "100"))
    except ValueError:
        limit = 100
    limit = max(1, min(limit, 250))

    try:
        _ensure_wc()
        try:
            payload = _wc().list_accounts(accounts_per_page=limit)
            return JSONResponse(
                {
                    "mode": "agency",
                    "count": payload.get("total_accounts"),
                    "accounts": payload.get("accounts") or [],
                },
                headers=_cors_headers(),
            )
        except WhatConvertsApiError:
            ping = _wc().ping()
            return JSONResponse(
                {
                    "mode": "profile",
                    "count": 0,
                    "accounts": [],
                    "note": "Profile API key — accounts list requires a master/agency key.",
                    "leads_today": ping.get("total_leads"),
                },
                headers=_cors_headers(),
            )
    except (WhatConvertsApiError, RuntimeError, ValueError) as e:
        return JSONResponse(
            {"error": str(e), "accounts": []},
            status_code=500,
            headers=_cors_headers(),
        )


@mcp.custom_route("/test-accounts", methods=["GET"])
async def test_accounts_page(request):
    from starlette.responses import FileResponse

    return FileResponse(
        os.path.join(_SCRIPT_DIR, "test-accounts.html"),
        media_type="text/html",
    )


@mcp.custom_route("/setup", methods=["GET"])
async def setup_page(request):
    from starlette.responses import FileResponse

    return FileResponse(
        os.path.join(_SCRIPT_DIR, "setup.html"),
        media_type="text/html",
    )


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    on_cloud = bool(os.environ.get("K_SERVICE"))
    default_http = (
        os.environ.get("MCP_TRANSPORT", "").lower() == "http" or on_cloud
    )
    default_host = os.environ.get("HOST") or (
        "0.0.0.0" if (default_http or on_cloud) else "127.0.0.1"
    )
    default_port = int(os.environ.get("PORT", "8080" if on_cloud else "8001"))

    parser = argparse.ArgumentParser(
        description="WhatConverts MCP connector."
    )
    parser.add_argument("--http", action="store_true", default=default_http)
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args()

    print("WhatConverts MCP → WhatConverts API", file=sys.stderr, flush=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    if MCP_PUBLIC_URL:
        print(f"OAuth for Claude: enabled (issuer={MCP_PUBLIC_URL})", file=sys.stderr, flush=True)
    elif on_cloud:
        print(
            "WARNING: MCP_PUBLIC_URL not set — Claude OAuth DCR is disabled. "
            "Set MCP_PUBLIC_URL=https://YOUR-SERVICE.run.app on Cloud Run.",
            file=sys.stderr,
            flush=True,
        )
    try:
        _ensure_wc()
        print("WhatConverts credentials loaded.", file=sys.stderr, flush=True)
    except (RuntimeError, WhatConvertsApiError) as e:
        print(f"WARNING: WhatConverts credentials not ready: {e}", file=sys.stderr, flush=True)

    print("Tools: " + ", ".join(TOOL_NAMES), file=sys.stderr, flush=True)

    try:
        if args.http:
            endpoint = f"http://{args.host}:{args.port}/mcp"
            public = f"{MCP_PUBLIC_URL}/mcp" if MCP_PUBLIC_URL else endpoint
            print(
                f"\nHTTP mode\n"
                f"  MCP endpoint:    {public}\n"
                f"  Leads dashboard: http://{args.host}:{args.port}/leads-dashboard\n"
                f"  Test accounts:   http://{args.host}:{args.port}/test-accounts\n"
                f"  Setup guide:     http://{args.host}:{args.port}/setup\n"
                f"  Stop: Ctrl+C\n",
                file=sys.stderr,
                flush=True,
            )
            from mcp.server.transport_security import TransportSecuritySettings

            mcp.run(
                transport="streamable-http",
                host=args.host,
                port=args.port,
                transport_security=TransportSecuritySettings(
                    enable_dns_rebinding_protection=False
                ),
            )
        else:
            mcp.run()
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
