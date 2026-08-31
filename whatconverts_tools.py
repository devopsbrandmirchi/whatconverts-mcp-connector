"""
Register all WhatConverts MCP tools on a FastMCP instance.

Covers documented API resources:
  accounts, profiles, leads, recordings, tracking (numbers/forms), users, roles
Plus analytics helpers and a raw_api_request escape hatch.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Callable, Optional

from whatconverts_api import WhatConvertsApiError, parse_iso_date, whatconverts_client


def _wc():
    return whatconverts_client()


def _ensure() -> None:
    _wc().validate_config()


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


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [" | ".join(headers), "-|-".join("-" * max(3, len(h)) for h in headers)]
    for row in rows:
        lines.append(" | ".join(str(c) for c in row))
    return "\n".join(lines)


def _date_range(start_date: str, end_date: str = "") -> tuple[date, date]:
    start = parse_iso_date(start_date, default=date.today() - timedelta(days=7))
    end = parse_iso_date(end_date, default=date.today()) if end_date else start
    if end < start:
        start, end = end, start
    return start, end


def _default_range(start_date: str, end_date: str, *, days: int = 6) -> tuple[date, date]:
    if start_date or end_date:
        return _date_range(start_date, end_date)
    end = date.today()
    return end - timedelta(days=days), end


def _money(lead: dict, field: str) -> float:
    try:
        return float(lead.get(field) or 0)
    except (TypeError, ValueError):
        return 0.0


def _contact(lead: dict) -> str:
    name = (lead.get("contact_name") or lead.get("caller_name") or "").strip()
    email = (
        lead.get("contact_email_address") or lead.get("email_address") or ""
    ).strip()
    phone = (
        lead.get("contact_phone_number")
        or lead.get("phone_number")
        or lead.get("caller_number")
        or ""
    ).strip()
    parts = [p for p in (name, email, phone) if p]
    return " · ".join(parts) if parts else "(no contact)"


def _pretty(obj: Any, *, limit: int = 12000) -> str:
    try:
        text = json.dumps(obj, indent=2, default=str)
    except TypeError:
        text = str(obj)
    if len(text) > limit:
        return text[:limit] + f"\n… truncated ({len(text)} chars)"
    return text


def _need_confirm(confirm: bool, action: str) -> Optional[str]:
    if confirm:
        return None
    return (
        f"Refused: destructive action '{action}'. "
        "Re-run with confirm=true to proceed."
    )


def _unwrap_lead(payload: Any) -> dict:
    if isinstance(payload, dict) and payload.get("leads"):
        leads = payload["leads"]
        if isinstance(leads, list) and leads:
            return leads[0]
    return payload if isinstance(payload, dict) else {"value": payload}


def register_tools(mcp: Any) -> list[str]:
    """Attach every WhatConverts tool to mcp. Returns tool name list."""

    # ------------------------------------------------------------------
    # Meta / help
    # ------------------------------------------------------------------

    @mcp.tool()
    def help_whatconverts() -> str:
        """Catalog of WhatConverts MCP tools and example questions."""
        return """WhatConverts MCP — full API coverage.

READ / ANALYZE
  help_whatconverts, get_integration_status
  list_accounts, get_account
  list_profiles, get_profile
  list_leads, get_lead, search_leads
  get_leads_summary, get_daily_trend, get_leads_breakdown
  get_lead_recording, get_recording_file_meta
  list_tracking_numbers, list_tracking_forms
  list_users, get_user
  list_roles, get_role

WRITE
  create_account, update_account
  create_profile, update_profile
  create_lead, update_lead
  create_user, update_user

DELETE (require confirm=true)
  delete_account, delete_profile
  delete_tracking_number, delete_tracking_form

ESCAPE HATCH
  raw_api_request — any method/path if something is missing

Lead types: appointment, chat, email, event, other, phone_call,
  text_message, transaction, web_form
Docs: https://www.whatconverts.com/api/overview/
"""

    @mcp.tool()
    def get_integration_status() -> str:
        """Check API credentials and connectivity."""
        c = _wc()
        lines = [
            "WhatConverts integration status",
            f"API token: {'configured' if c.api_token else 'MISSING'}",
            f"API secret: {'configured' if c.api_secret else 'MISSING'}",
            f"Default account: {c.default_account_id or '(not set)'}",
            f"Default profile: {c.default_profile_id or '(not set)'}",
            "API base: https://app.whatconverts.com/api/v1/",
        ]
        try:
            _ensure()
            ping = c.ping()
            lines.append("Auth: OK")
            lines.append(f"Leads today (API total): {_fmt_int(ping.get('total_leads'))}")
        except (WhatConvertsApiError, RuntimeError, ValueError) as exc:
            lines.append(f"Auth / ping: FAILED — {exc}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------

    @mcp.tool()
    def list_accounts(
        limit: int = 25,
        page_number: int = 1,
        start_date: str = "",
        end_date: str = "",
        order: str = "desc",
    ) -> str:
        """List accounts (agency/master API key)."""
        try:
            _ensure()
            payload = _wc().list_accounts(
                accounts_per_page=min(max(limit, 1), 250),
                page_number=max(page_number, 1),
                start_date=start_date or None,
                end_date=end_date or None,
                order=order or "desc",
            )
        except WhatConvertsApiError as exc:
            return (
                f"Could not list accounts: {exc}\n"
                "Accounts require an Agency/Master API key."
            )
        accounts = payload.get("accounts") or []
        if not accounts:
            return "No accounts returned."
        rows = [
            [
                a.get("account_id"),
                a.get("account_name") or "",
                len(a.get("profiles") or []),
                (a.get("date_created") or "")[:10],
            ]
            for a in accounts
        ]
        return (
            f"Accounts total={_fmt_int(payload.get('total_accounts'))} "
            f"page={payload.get('page_number')}/{payload.get('total_pages')}\n\n"
            + _table(["account_id", "name", "profiles", "created"], rows)
        )

    @mcp.tool()
    def get_account(account_id: str) -> str:
        """Get one account (and nested profiles). Agency key required."""
        if not account_id.strip():
            return "account_id required."
        try:
            _ensure()
            return _pretty(_wc().get_account(account_id.strip()))
        except WhatConvertsApiError as exc:
            return f"get_account failed: {exc}"

    @mcp.tool()
    def create_account(account_name: str, create_profile: bool = False) -> str:
        """Create a new account. Agency key required."""
        if not account_name.strip():
            return "account_name required."
        try:
            _ensure()
            return _pretty(
                _wc().create_account(
                    account_name.strip(), create_profile=create_profile
                )
            )
        except WhatConvertsApiError as exc:
            return f"create_account failed: {exc}"

    @mcp.tool()
    def update_account(account_id: str, account_name: str) -> str:
        """Rename an account. Agency key required."""
        if not account_id.strip() or not account_name.strip():
            return "account_id and account_name required."
        try:
            _ensure()
            return _pretty(
                _wc().update_account(account_id.strip(), account_name.strip())
            )
        except WhatConvertsApiError as exc:
            return f"update_account failed: {exc}"

    @mcp.tool()
    def delete_account(account_id: str, confirm: bool = False) -> str:
        """Delete an account and ALL nested profiles/leads. Requires confirm=true."""
        blocked = _need_confirm(confirm, "delete_account")
        if blocked:
            return blocked
        if not account_id.strip():
            return "account_id required."
        try:
            _ensure()
            return _pretty(_wc().delete_account(account_id.strip()))
        except WhatConvertsApiError as exc:
            return f"delete_account failed: {exc}"

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------

    @mcp.tool()
    def list_profiles(
        account_id: str = "",
        limit: int = 25,
        page_number: int = 1,
        start_date: str = "",
        end_date: str = "",
        order: str = "desc",
    ) -> str:
        """List profiles under an account (agency key). Uses WHATCONVERTS_ACCOUNT_ID if omitted."""
        acct = (account_id or _wc().default_account_id or "").strip()
        if not acct:
            return "account_id required (or set WHATCONVERTS_ACCOUNT_ID)."
        try:
            _ensure()
            payload = _wc().list_profiles(
                acct,
                profiles_per_page=min(max(limit, 1), 250),
                page_number=max(page_number, 1),
                start_date=start_date or None,
                end_date=end_date or None,
                order=order or "desc",
            )
        except WhatConvertsApiError as exc:
            return f"list_profiles failed: {exc}"
        profiles = payload.get("profiles") or []
        if not profiles:
            return f"No profiles for account {acct}."
        rows = [
            [p.get("profile_id"), p.get("profile_name") or "", (p.get("date_created") or "")[:10]]
            for p in profiles
        ]
        return (
            f"Profiles account={acct} total={_fmt_int(payload.get('total_profiles'))}\n\n"
            + _table(["profile_id", "name", "created"], rows)
        )

    @mcp.tool()
    def get_profile(account_id: str, profile_id: str) -> str:
        """Get a single profile. Agency key required."""
        if not account_id.strip() or not profile_id.strip():
            return "account_id and profile_id required."
        try:
            _ensure()
            return _pretty(_wc().get_profile(account_id.strip(), profile_id.strip()))
        except WhatConvertsApiError as exc:
            return f"get_profile failed: {exc}"

    @mcp.tool()
    def create_profile(account_id: str, profile_name: str) -> str:
        """Create a profile under an account. Agency key required."""
        if not account_id.strip() or not profile_name.strip():
            return "account_id and profile_name required."
        try:
            _ensure()
            return _pretty(
                _wc().create_profile(account_id.strip(), profile_name.strip())
            )
        except WhatConvertsApiError as exc:
            return f"create_profile failed: {exc}"

    @mcp.tool()
    def update_profile(account_id: str, profile_id: str, profile_name: str) -> str:
        """Rename a profile. Agency key required."""
        if not account_id.strip() or not profile_id.strip() or not profile_name.strip():
            return "account_id, profile_id, and profile_name required."
        try:
            _ensure()
            return _pretty(
                _wc().update_profile(
                    account_id.strip(), profile_id.strip(), profile_name.strip()
                )
            )
        except WhatConvertsApiError as exc:
            return f"update_profile failed: {exc}"

    @mcp.tool()
    def delete_profile(account_id: str, profile_id: str, confirm: bool = False) -> str:
        """Delete a profile and its numbers/leads. Requires confirm=true."""
        blocked = _need_confirm(confirm, "delete_profile")
        if blocked:
            return blocked
        if not account_id.strip() or not profile_id.strip():
            return "account_id and profile_id required."
        try:
            _ensure()
            return _pretty(
                _wc().delete_profile(account_id.strip(), profile_id.strip())
            )
        except WhatConvertsApiError as exc:
            return f"delete_profile failed: {exc}"

    # ------------------------------------------------------------------
    # Leads
    # ------------------------------------------------------------------

    @mcp.tool()
    def list_leads(
        start_date: str = "",
        end_date: str = "",
        lead_type: str = "",
        lead_status: str = "",
        lead_source: str = "",
        lead_medium: str = "",
        lead_campaign: str = "",
        lead_content: str = "",
        lead_keyword: str = "",
        quotable: str = "",
        phone_number: str = "",
        email_address: str = "",
        user_id: str = "",
        spam: str = "",
        duplicate: str = "",
        quote_value: str = "",
        sales_value: str = "",
        profile_id: str = "",
        account_id: str = "",
        order: str = "desc",
        page_number: int = 1,
        limit: int = 25,
        customer_journey: bool = False,
    ) -> str:
        """
        List leads with full WhatConverts filters.

        lead_type: appointment|chat|email|event|other|phone_call|text_message|transaction|web_form
        lead_status: unique|repeat
        quotable: yes|no|pending|not_set
        quote_value / sales_value: has_value|no_value
        spam / duplicate: true|false (empty = ignore)
        """
        start, end = _default_range(start_date, end_date)

        def _boolish(v: str) -> Optional[bool]:
            s = (v or "").strip().lower()
            if s in ("true", "1", "yes"):
                return True
            if s in ("false", "0", "no"):
                return False
            return None

        try:
            _ensure()
            payload = _wc().list_leads(
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                page_number=max(page_number, 1),
                leads_per_page=min(max(limit, 1), 2500),
                lead_type=lead_type or None,
                lead_status=lead_status or None,
                lead_source=lead_source or None,
                lead_medium=lead_medium or None,
                lead_campaign=lead_campaign or None,
                lead_content=lead_content or None,
                lead_keyword=lead_keyword or None,
                quotable=quotable or None,
                phone_number=phone_number or None,
                email_address=email_address or None,
                user_id=user_id or None,
                spam=_boolish(spam),
                duplicate=_boolish(duplicate),
                quote_value=quote_value or None,
                sales_value=sales_value or None,
                profile_id=profile_id or None,
                account_id=account_id or None,
                order=order or "desc",
                customer_journey="true" if customer_journey else None,
            )
        except (WhatConvertsApiError, ValueError) as exc:
            return f"list_leads failed: {exc}"

        leads = payload.get("leads") or []
        total = payload.get("total_leads", len(leads))
        if not leads:
            return f"No leads from {start} to {end}."
        rows = [
            [
                L.get("lead_id"),
                (L.get("date_created") or "")[:16].replace("T", " "),
                L.get("lead_type") or "",
                L.get("lead_source") or "",
                L.get("lead_medium") or "",
                _contact(L)[:40],
                _fmt_money(_money(L, "sales_value")),
            ]
            for L in leads[: max(limit, 1)]
        ]
        return (
            f"Leads {start}→{end} total={_fmt_int(total)} "
            f"page={payload.get('page_number')}/{payload.get('total_pages')} "
            f"showing={len(rows)}\n\n"
            + _table(["id", "created", "type", "source", "medium", "contact", "sales"], rows)
        )

    @mcp.tool()
    def get_lead(lead_id: str, customer_journey: bool = False) -> str:
        """Full lead detail. Set customer_journey=true for Elite journey data."""
        if not lead_id.strip():
            return "lead_id required."
        try:
            _ensure()
            lead = _unwrap_lead(
                _wc().get_lead(lead_id.strip(), customer_journey=customer_journey)
            )
            return _pretty(lead)
        except WhatConvertsApiError as exc:
            return f"get_lead failed: {exc}"

    @mcp.tool()
    def search_leads(
        email_address: str = "",
        phone_number: str = "",
        user_id: str = "",
        start_date: str = "",
        end_date: str = "",
        limit: int = 25,
    ) -> str:
        """Find leads by email, phone (E.164), and/or WhatConverts user_id."""
        if not any(x.strip() for x in (email_address, phone_number, user_id)):
            return "Provide email_address and/or phone_number and/or user_id."
        if start_date or end_date:
            start, end = _date_range(start_date, end_date)
        else:
            end = date.today()
            start = end - timedelta(days=89)
        try:
            _ensure()
            payload = _wc().list_leads(
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                email_address=email_address.strip() or None,
                phone_number=phone_number.strip() or None,
                user_id=user_id.strip() or None,
                leads_per_page=min(max(limit, 1), 2500),
            )
        except (WhatConvertsApiError, ValueError) as exc:
            return f"search_leads failed: {exc}"
        leads = payload.get("leads") or []
        if not leads:
            return f"No matches ({start}→{end})."
        rows = [
            [
                L.get("lead_id"),
                (L.get("date_created") or "")[:16].replace("T", " "),
                L.get("lead_type") or "",
                _contact(L)[:48],
                L.get("lead_source") or "",
            ]
            for L in leads[:limit]
        ]
        return (
            f"Matches total={_fmt_int(payload.get('total_leads'))}\n\n"
            + _table(["id", "created", "type", "contact", "source"], rows)
        )

    @mcp.tool()
    def create_lead(
        lead_type: str,
        send_notification: bool = False,
        profile_id: str = "",
        date_created: str = "",
        quotable: str = "",
        quote_value: float = -1,
        sales_value: float = -1,
        lead_source: str = "",
        lead_medium: str = "",
        lead_campaign: str = "",
        lead_content: str = "",
        lead_keyword: str = "",
        email_address: str = "",
        phone_number: str = "",
        contact_name: str = "",
        lead_url: str = "",
        landing_url: str = "",
        form_name: str = "",
        phone_name: str = "",
        tracking_number: str = "",
        destination_number: str = "",
        caller_number: str = "",
        caller_name: str = "",
        call_duration_seconds: int = -1,
        answer_status: str = "",
        message: str = "",
        event_category: str = "",
        event_action: str = "",
        event_label: str = "",
        transaction_id: str = "",
        sender_name: str = "",
        email_subject: str = "",
        email_message: str = "",
        city: str = "",
        state: str = "",
        zip: str = "",
        country: str = "",
        gclid: str = "",
        msclkid: str = "",
        fbclid: str = "",
        ip_address: str = "",
        additional_fields_json: str = "",
        custom_fields_json: str = "",
    ) -> str:
        """
        Create a lead. lead_type required.
        Types: appointment|chat|email|event|other|phone_call|text_message|transaction|web_form
        profile_id required for agency keys (optional for profile keys).
        Pass quote_value/sales_value >=0 to set; -1 skips.
        additional_fields_json / custom_fields_json: JSON object string if needed.
        """
        lt = lead_type.strip().lower()
        allowed = {
            "appointment",
            "chat",
            "email",
            "event",
            "other",
            "phone_call",
            "text_message",
            "transaction",
            "web_form",
        }
        if lt not in allowed:
            return f"Invalid lead_type. Use one of: {', '.join(sorted(allowed))}"

        fields: dict[str, Any] = {
            "lead_type": lt,
            "send_notification": "true" if send_notification else "false",
        }
        if profile_id.strip():
            fields["profile_id"] = profile_id.strip()
        for key, val in {
            "date_created": date_created,
            "quotable": quotable,
            "lead_source": lead_source,
            "lead_medium": lead_medium,
            "lead_campaign": lead_campaign,
            "lead_content": lead_content,
            "lead_keyword": lead_keyword,
            "email_address": email_address,
            "phone_number": phone_number,
            "contact_name": contact_name,
            "lead_url": lead_url,
            "landing_url": landing_url,
            "form_name": form_name,
            "phone_name": phone_name,
            "tracking_number": tracking_number,
            "destination_number": destination_number,
            "caller_number": caller_number,
            "caller_name": caller_name,
            "answer_status": answer_status,
            "message": message,
            "event_category": event_category,
            "event_action": event_action,
            "event_label": event_label,
            "transaction_id": transaction_id,
            "sender_name": sender_name,
            "email_subject": email_subject,
            "email_message": email_message,
            "city": city,
            "state": state,
            "zip": zip,
            "country": country,
            "gclid": gclid,
            "msclkid": msclkid,
            "fbclid": fbclid,
            "ip_address": ip_address,
        }.items():
            if val and str(val).strip():
                fields[key] = str(val).strip()
        if quote_value is not None and quote_value >= 0:
            fields["quote_value"] = quote_value
        if sales_value is not None and sales_value >= 0:
            fields["sales_value"] = sales_value
        if call_duration_seconds is not None and call_duration_seconds >= 0:
            fields["call_duration_seconds"] = call_duration_seconds

        # Flatten JSON maps into form-style keys when possible
        for label, raw in (
            ("additional_fields", additional_fields_json),
            ("custom_fields", custom_fields_json),
        ):
            raw = (raw or "").strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        fields[f"{label}[{k}]"] = v
            except json.JSONDecodeError:
                return f"{label}_json must be a JSON object string."

        try:
            _ensure()
            return _pretty(_wc().create_lead(**fields))
        except WhatConvertsApiError as exc:
            return f"create_lead failed: {exc}"

    @mcp.tool()
    def update_lead(
        lead_id: str,
        quotable: str = "",
        quote_value: float = -1,
        sales_value: float = -1,
        lead_url: str = "",
        notes: str = "",
        additional_fields_json: str = "",
        custom_fields_json: str = "",
    ) -> str:
        """
        Edit a lead (quotable, quote_value, sales_value, lead_url, notes, custom fields).
        Pass money fields as >=0 to set; -1 skips.
        """
        if not lead_id.strip():
            return "lead_id required."
        fields: dict[str, Any] = {}
        if quotable.strip():
            fields["quotable"] = quotable.strip().lower()
        if quote_value is not None and quote_value >= 0:
            fields["quote_value"] = quote_value
        if sales_value is not None and sales_value >= 0:
            fields["sales_value"] = sales_value
        if lead_url.strip():
            fields["lead_url"] = lead_url.strip()
        if notes.strip():
            fields["notes"] = notes.strip()
        for label, raw in (
            ("additional_fields", additional_fields_json),
            ("custom_fields", custom_fields_json),
        ):
            raw = (raw or "").strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        fields[f"{label}[{k}]"] = v
            except json.JSONDecodeError:
                return f"{label}_json must be a JSON object string."
        if not fields:
            return "Nothing to update."
        try:
            _ensure()
            return _pretty(_wc().update_lead(lead_id.strip(), **fields))
        except WhatConvertsApiError as exc:
            return f"update_lead failed: {exc}"

    # Keep alias used by earlier docs / chats
    @mcp.tool()
    def update_lead_values(
        lead_id: str,
        quotable: str = "",
        quote_value: float = -1,
        sales_value: float = -1,
        notes: str = "",
    ) -> str:
        """Alias of update_lead for quotable / quote / sales / notes."""
        return update_lead(
            lead_id,
            quotable=quotable,
            quote_value=quote_value,
            sales_value=sales_value,
            notes=notes,
        )

    @mcp.tool()
    def get_leads_summary(
        start_date: str = "",
        end_date: str = "",
        profile_id: str = "",
        account_id: str = "",
        lead_type: str = "",
        max_leads: int = 1000,
    ) -> str:
        """KPI summary: totals, by type, quote/sales (sampled up to max_leads)."""
        start, end = _default_range(start_date, end_date)
        try:
            _ensure()
            filters = {
                "profile_id": profile_id or None,
                "account_id": account_id or None,
                "lead_type": lead_type or None,
            }
            leads = _wc().iter_leads(
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                max_leads=min(max(max_leads, 1), 2500),
                **filters,
            )
            page = _wc().list_leads(
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                leads_per_page=1,
                **filters,
            )
            api_total = int(page.get("total_leads") or len(leads))
        except (WhatConvertsApiError, ValueError) as exc:
            return f"get_leads_summary failed: {exc}"

        by_type: dict[str, int] = defaultdict(int)
        quote_total = sales_total = 0.0
        spam = unique = answered = 0
        for lead in leads:
            by_type[str(lead.get("lead_type") or "unknown")] += 1
            quote_total += _money(lead, "quote_value")
            sales_total += _money(lead, "sales_value")
            if lead.get("spam"):
                spam += 1
            if str(lead.get("lead_status") or "").lower() == "unique":
                unique += 1
            if str(lead.get("answer_status") or "").lower() == "answered":
                answered += 1

        lines = [
            f"Leads summary {start} → {end}",
            f"API total: {_fmt_int(api_total)}",
            f"Sample analyzed: {_fmt_int(len(leads))}"
            + (" (capped)" if api_total > len(leads) else ""),
            f"Unique (sample): {_fmt_int(unique)}",
            f"Spam (sample): {_fmt_int(spam)}",
            f"Answered calls (sample): {_fmt_int(answered)}",
            f"Quote value (sample): {_fmt_money(quote_total)}",
            f"Sales value (sample): {_fmt_money(sales_total)}",
            "",
            "By type:",
        ]
        for t, n in sorted(by_type.items(), key=lambda x: -x[1]):
            lines.append(f"  {t}: {_fmt_int(n)}")
        return "\n".join(lines)

    @mcp.tool()
    def get_daily_trend(
        start_date: str = "",
        end_date: str = "",
        profile_id: str = "",
        account_id: str = "",
        lead_type: str = "",
        max_leads: int = 2000,
    ) -> str:
        """Day-by-day lead counts and sales value."""
        start, end = _default_range(start_date, end_date, days=13)
        try:
            _ensure()
            leads = _wc().iter_leads(
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                max_leads=min(max(max_leads, 1), 2500),
                profile_id=profile_id or None,
                account_id=account_id or None,
                lead_type=lead_type or None,
            )
        except (WhatConvertsApiError, ValueError) as exc:
            return f"get_daily_trend failed: {exc}"

        by_day: dict[str, dict[str, float]] = defaultdict(
            lambda: {"leads": 0, "sales": 0.0, "quote": 0.0}
        )
        for lead in leads:
            day = (lead.get("date_created") or "")[:10] or "unknown"
            by_day[day]["leads"] += 1
            by_day[day]["sales"] += _money(lead, "sales_value")
            by_day[day]["quote"] += _money(lead, "quote_value")
        cur = start
        while cur <= end:
            by_day.setdefault(cur.isoformat(), {"leads": 0, "sales": 0.0, "quote": 0.0})
            cur += timedelta(days=1)
        rows = [
            [d, _fmt_int(v["leads"]), _fmt_money(v["quote"]), _fmt_money(v["sales"])]
            for d, v in sorted(by_day.items())
            if d != "unknown"
        ]
        return (
            f"Daily trend {start}→{end} (n={_fmt_int(len(leads))})\n\n"
            + _table(["date", "leads", "quote", "sales"], rows)
        )

    @mcp.tool()
    def get_leads_breakdown(
        dimension: str = "lead_source",
        start_date: str = "",
        end_date: str = "",
        profile_id: str = "",
        account_id: str = "",
        lead_type: str = "",
        max_leads: int = 2000,
        top_n: int = 25,
    ) -> str:
        """
        Break down leads by dimension.

        dimension: lead_source|lead_medium|lead_campaign|lead_type|lead_keyword|
          lead_content|city|state|country|device_type|browser|profile|quotable|
          answer_status|lead_status|phone_name|form_name
        """
        allowed = {
            "lead_source",
            "lead_medium",
            "lead_campaign",
            "lead_type",
            "lead_keyword",
            "lead_content",
            "city",
            "state",
            "country",
            "device_type",
            "browser",
            "profile",
            "quotable",
            "answer_status",
            "lead_status",
            "phone_name",
            "form_name",
            "operating_system",
            "line_type",
        }
        dim = (dimension or "lead_source").strip()
        if dim not in allowed:
            return f"Unknown dimension. Use: {', '.join(sorted(allowed))}"
        start, end = _default_range(start_date, end_date)
        try:
            _ensure()
            leads = _wc().iter_leads(
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                max_leads=min(max(max_leads, 1), 2500),
                profile_id=profile_id or None,
                account_id=account_id or None,
                lead_type=lead_type or None,
            )
        except (WhatConvertsApiError, ValueError) as exc:
            return f"get_leads_breakdown failed: {exc}"

        buckets: dict[str, dict[str, float]] = defaultdict(
            lambda: {"leads": 0, "sales": 0.0, "quote": 0.0}
        )
        for lead in leads:
            key = str(lead.get(dim) or "(blank)")
            buckets[key]["leads"] += 1
            buckets[key]["sales"] += _money(lead, "sales_value")
            buckets[key]["quote"] += _money(lead, "quote_value")
        ranked = sorted(buckets.items(), key=lambda x: -x[1]["leads"])[
            : max(1, min(top_n, 100))
        ]
        rows = [
            [k, _fmt_int(v["leads"]), _fmt_money(v["quote"]), _fmt_money(v["sales"])]
            for k, v in ranked
        ]
        return (
            f"Breakdown by {dim} · {start}→{end} · n={_fmt_int(len(leads))}\n\n"
            + _table([dim, "leads", "quote", "sales"], rows)
        )

    # ------------------------------------------------------------------
    # Recordings
    # ------------------------------------------------------------------

    @mcp.tool()
    def get_lead_recording(lead_id: str) -> str:
        """Return play/download recording + voicemail URLs from a lead."""
        if not lead_id.strip():
            return "lead_id required."
        try:
            _ensure()
            lead = _unwrap_lead(_wc().get_lead(lead_id.strip()))
        except WhatConvertsApiError as exc:
            return f"get_lead_recording failed: {exc}"
        keys = [
            "lead_id",
            "lead_type",
            "call_duration",
            "call_duration_seconds",
            "answer_status",
            "call_transcription",
            "voicemail_transcription",
            "recording",
            "play_recording",
            "voicemail",
            "play_voicemail",
        ]
        lines = [f"Recording info for lead {lead.get('lead_id', lead_id)}"]
        for k in keys:
            if lead.get(k) not in (None, ""):
                lines.append(f"  {k}: {lead[k]}")
        if len(lines) == 1:
            lines.append("  (no recording fields on this lead)")
        return "\n".join(lines)

    @mcp.tool()
    def get_recording_file_meta(lead_id: str) -> str:
        """Fetch recording endpoint metadata (size/type) for a lead — not raw MP3 bytes."""
        if not lead_id.strip():
            return "lead_id required."
        try:
            _ensure()
            return _pretty(_wc().get_recording_meta(lead_id.strip()))
        except WhatConvertsApiError as exc:
            return f"get_recording_file_meta failed: {exc}"

    # ------------------------------------------------------------------
    # Tracking
    # ------------------------------------------------------------------

    @mcp.tool()
    def list_tracking_numbers(
        limit: int = 25,
        page_number: int = 1,
        account_id: str = "",
        profile_id: str = "",
    ) -> str:
        """List call-tracking phone numbers."""
        try:
            _ensure()
            payload = _wc().list_tracking_numbers(
                numbers_per_page=min(max(limit, 1), 250),
                page_number=max(page_number, 1),
                account_id=account_id or None,
                profile_id=profile_id or None,
            )
        except WhatConvertsApiError as exc:
            return f"list_tracking_numbers failed: {exc}"
        numbers = payload.get("numbers") or []
        if not numbers:
            return "No tracking numbers."
        rows = [
            [
                n.get("phone_number_id"),
                n.get("phone_name") or "",
                n.get("tracking_number") or "",
                n.get("destination_number") or "",
                n.get("trigger") or "",
                n.get("call_recording"),
            ]
            for n in numbers
        ]
        return (
            f"Numbers total={_fmt_int(payload.get('total_numbers'))}\n\n"
            + _table(
                ["id", "name", "tracking", "destination", "trigger", "recording"],
                rows,
            )
        )

    @mcp.tool()
    def delete_tracking_number(phone_number_id: str, confirm: bool = False) -> str:
        """Delete a tracking number. Requires confirm=true."""
        blocked = _need_confirm(confirm, "delete_tracking_number")
        if blocked:
            return blocked
        if not phone_number_id.strip():
            return "phone_number_id required."
        try:
            _ensure()
            return _pretty(_wc().delete_tracking_number(phone_number_id.strip()))
        except WhatConvertsApiError as exc:
            return f"delete_tracking_number failed: {exc}"

    @mcp.tool()
    def list_tracking_forms(
        limit: int = 25,
        page_number: int = 1,
        account_id: str = "",
        profile_id: str = "",
    ) -> str:
        """List tracked web forms."""
        try:
            _ensure()
            payload = _wc().list_tracking_forms(
                forms_per_page=min(max(limit, 1), 250),
                page_number=max(page_number, 1),
                account_id=account_id or None,
                profile_id=profile_id or None,
            )
        except WhatConvertsApiError as exc:
            return f"list_tracking_forms failed: {exc}"
        forms = payload.get("forms") or []
        if not forms:
            return "No tracking forms."
        rows = [
            [
                f.get("form_id"),
                f.get("form_name") or "",
                f.get("attribute_type") or "",
                f.get("attribute_type_value") or "",
                f.get("profile") or "",
            ]
            for f in forms
        ]
        return (
            f"Forms total={_fmt_int(payload.get('total_forms'))}\n\n"
            + _table(["id", "name", "attr", "attr_value", "profile"], rows)
        )

    @mcp.tool()
    def delete_tracking_form(form_id: str, confirm: bool = False) -> str:
        """Delete a tracked web form. Requires confirm=true."""
        blocked = _need_confirm(confirm, "delete_tracking_form")
        if blocked:
            return blocked
        if not form_id.strip():
            return "form_id required."
        try:
            _ensure()
            return _pretty(_wc().delete_tracking_form(form_id.strip()))
        except WhatConvertsApiError as exc:
            return f"delete_tracking_form failed: {exc}"

    # ------------------------------------------------------------------
    # Users / roles
    # ------------------------------------------------------------------

    @mcp.tool()
    def list_users(
        limit: int = 25,
        page_number: int = 1,
        user_type: str = "",
        start_date: str = "",
        end_date: str = "",
        order: str = "desc",
    ) -> str:
        """List users (agency key). user_type: master_account | account."""
        try:
            _ensure()
            payload = _wc().list_users(
                users_per_page=min(max(limit, 1), 250),
                page_number=max(page_number, 1),
                user_type=user_type or None,
                start_date=start_date or None,
                end_date=end_date or None,
                order=order or "desc",
            )
        except WhatConvertsApiError as exc:
            return f"list_users failed: {exc}"
        users = payload.get("users") or []
        if not users:
            return "No users."
        rows = [
            [
                u.get("user_id"),
                u.get("email") or "",
                u.get("user_type") or "",
                u.get("role_name") or "",
                u.get("pending_activation"),
            ]
            for u in users
        ]
        return (
            f"Users total={_fmt_int(payload.get('total_users'))}\n\n"
            + _table(["id", "email", "type", "role", "pending"], rows)
        )

    @mcp.tool()
    def get_user(user_id: str) -> str:
        """Get user details including notification settings. Agency key required."""
        if not user_id.strip():
            return "user_id required."
        try:
            _ensure()
            return _pretty(_wc().get_user(user_id.strip()))
        except WhatConvertsApiError as exc:
            return f"get_user failed: {exc}"

    @mcp.tool()
    def create_user(user_json: str) -> str:
        """
        Create a user. Pass a JSON object string matching WhatConverts docs.

        Required fields typically: user_type (master_account_user|account_user), email.
        Optional: role_id, new_account_notifications, accounts[...].
        """
        try:
            body = json.loads(user_json)
        except json.JSONDecodeError as exc:
            return f"user_json must be valid JSON: {exc}"
        if not isinstance(body, dict):
            return "user_json must be a JSON object."
        try:
            _ensure()
            return _pretty(_wc().create_user(body))
        except WhatConvertsApiError as exc:
            return f"create_user failed: {exc}"

    @mcp.tool()
    def update_user(user_json: str) -> str:
        """Update a user via POST /users with a JSON body (include user_id as documented)."""
        try:
            body = json.loads(user_json)
        except json.JSONDecodeError as exc:
            return f"user_json must be valid JSON: {exc}"
        if not isinstance(body, dict):
            return "user_json must be a JSON object."
        try:
            _ensure()
            return _pretty(_wc().update_user(body))
        except WhatConvertsApiError as exc:
            return f"update_user failed: {exc}"

    @mcp.tool()
    def list_roles(
        limit: int = 50,
        page_number: int = 1,
        role_type: str = "",
        order: str = "asc",
    ) -> str:
        """List roles (agency key). role_type: master_account | account."""
        try:
            _ensure()
            payload = _wc().list_roles(
                roles_per_page=min(max(limit, 1), 250),
                page_number=max(page_number, 1),
                role_type=role_type or None,
                order=order or "asc",
            )
        except WhatConvertsApiError as exc:
            return f"list_roles failed: {exc}"
        roles = payload.get("roles") or []
        if not roles:
            return "No roles."
        rows = [
            [r.get("role_id"), r.get("role_name") or "", r.get("role_type") or ""]
            for r in roles
        ]
        return (
            f"Roles total={_fmt_int(payload.get('total_roles'))}\n\n"
            + _table(["role_id", "name", "type"], rows)
        )

    @mcp.tool()
    def get_role(role_id: str) -> str:
        """Get role details and permissions. Agency key required."""
        if not role_id.strip():
            return "role_id required."
        try:
            _ensure()
            return _pretty(_wc().get_role(role_id.strip()))
        except WhatConvertsApiError as exc:
            return f"get_role failed: {exc}"

    # ------------------------------------------------------------------
    # Escape hatch
    # ------------------------------------------------------------------

    @mcp.tool()
    def raw_api_request(
        method: str,
        path: str,
        params_json: str = "",
        form_json: str = "",
        body_json: str = "",
    ) -> str:
        """
        Call any WhatConverts API path (escape hatch).

        method: GET|POST|DELETE|PUT|PATCH
        path: relative to /api/v1/ e.g. leads or accounts/123/profiles
        params_json / form_json / body_json: optional JSON object strings
        """
        method = (method or "GET").strip().upper()
        path = (path or "").strip().lstrip("/")
        if not path:
            return "path required (e.g. 'leads' or 'tracking/numbers')."

        def _obj(raw: str, label: str) -> Optional[dict]:
            raw = (raw or "").strip()
            if not raw:
                return None
            try:
                val = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{label} invalid JSON: {exc}") from exc
            if not isinstance(val, dict):
                raise ValueError(f"{label} must be a JSON object")
            return val

        try:
            params = _obj(params_json, "params_json")
            form = _obj(form_json, "form_json")
            body = None
            if body_json.strip():
                body = json.loads(body_json)
            _ensure()
            result = _wc().raw_request(
                method, path, params=params, form=form, json_body=body
            )
            return _pretty(result)
        except (WhatConvertsApiError, ValueError, json.JSONDecodeError) as exc:
            return f"raw_api_request failed: {exc}"

    tool_names = [
        "help_whatconverts",
        "get_integration_status",
        "list_accounts",
        "get_account",
        "create_account",
        "update_account",
        "delete_account",
        "list_profiles",
        "get_profile",
        "create_profile",
        "update_profile",
        "delete_profile",
        "list_leads",
        "get_lead",
        "search_leads",
        "create_lead",
        "update_lead",
        "update_lead_values",
        "get_leads_summary",
        "get_daily_trend",
        "get_leads_breakdown",
        "get_lead_recording",
        "get_recording_file_meta",
        "list_tracking_numbers",
        "delete_tracking_number",
        "list_tracking_forms",
        "delete_tracking_form",
        "list_users",
        "get_user",
        "create_user",
        "update_user",
        "list_roles",
        "get_role",
        "raw_api_request",
    ]
    return tool_names
