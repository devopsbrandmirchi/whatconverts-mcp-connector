"""
WhatConverts API client — full coverage of documented v1 resources.

Auth: HTTP Basic (API Token as username, API Secret as password)
Base: https://app.whatconverts.com/api/v1/

Resources: accounts, profiles, leads, recordings, tracking, users, roles

Env:
  WHATCONVERTS_API_TOKEN
  WHATCONVERTS_API_SECRET
  WHATCONVERTS_ACCOUNT_ID   (optional default / agency filter)
  WHATCONVERTS_PROFILE_ID   (optional default / agency filter)
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from typing import Any, Optional

import httpx

WC_API_BASE = (
    os.environ.get("WHATCONVERTS_API_BASE", "").strip().rstrip("/")
    or "https://app.whatconverts.com/api/v1"
)


class WhatConvertsApiError(RuntimeError):
    """Raised when the WhatConverts API returns an error or unexpected payload."""


def _clean(d: Optional[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (d or {}).items():
        if v is None or v == "":
            continue
        out[k] = v
    return out


class WhatConvertsClient:
    def __init__(self) -> None:
        self.api_token = os.environ.get("WHATCONVERTS_API_TOKEN", "").strip()
        self.api_secret = os.environ.get("WHATCONVERTS_API_SECRET", "").strip()
        self.default_account_id = os.environ.get("WHATCONVERTS_ACCOUNT_ID", "").strip()
        self.default_profile_id = os.environ.get("WHATCONVERTS_PROFILE_ID", "").strip()
        self._client: Optional[httpx.Client] = None

    def validate_config(self) -> None:
        missing: list[str] = []
        if not self.api_token:
            missing.append("WHATCONVERTS_API_TOKEN")
        if not self.api_secret:
            missing.append("WHATCONVERTS_API_SECRET")
        if missing:
            raise WhatConvertsApiError(
                "Missing WhatConverts credentials in .env:\n  "
                + "\n  ".join(missing)
                + "\n\nGenerate keys in WhatConverts → Tracking → Integrations → API Keys."
            )

    def _http(self) -> httpx.Client:
        if self._client is None:
            self.validate_config()
            self._client = httpx.Client(
                base_url=WC_API_BASE + "/",
                auth=(self.api_token, self.api_secret),
                timeout=90.0,
                headers={"Accept": "application/json"},
            )
        return self._client

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        json_body: Any = None,
        raw: bool = False,
    ) -> Any:
        path = path.lstrip("/")
        clean_params = _clean(params)
        clean_data = _clean(data) if data is not None else None
        try:
            res = self._http().request(
                method.upper(),
                path,
                params=clean_params or None,
                data=clean_data,
                json=json_body,
            )
        except httpx.HTTPError as exc:
            raise WhatConvertsApiError(f"WhatConverts request failed: {exc}") from exc

        if res.status_code == 401:
            raise WhatConvertsApiError(
                "WhatConverts auth failed (401). Check WHATCONVERTS_API_TOKEN / "
                "WHATCONVERTS_API_SECRET."
            )
        if res.status_code >= 400:
            detail = (res.text or "").strip()[:800]
            raise WhatConvertsApiError(
                f"WhatConverts API error {res.status_code} on {path}: "
                f"{detail or res.reason_phrase}"
            )

        if raw:
            return res

        if not res.content:
            return {}
        ctype = (res.headers.get("content-type") or "").lower()
        if "application/json" in ctype or (res.text[:1] in ("{", "[")):
            try:
                return res.json()
            except Exception:
                return {"raw": res.text, "content_type": ctype}
        return {
            "content_type": ctype,
            "content_length": len(res.content),
            "raw_preview": (res.text or "")[:200],
        }

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params=params)

    def post_form(self, path: str, **data: Any) -> Any:
        return self.request("POST", path, data=data)

    def post_json(self, path: str, body: Any) -> Any:
        return self.request("POST", path, json_body=body)

    def delete(self, path: str, **params: Any) -> Any:
        return self.request("DELETE", path, params=params)

    def resolve_account_id(self, account_id: Optional[str] = None) -> Optional[str]:
        return (account_id or self.default_account_id or "").strip() or None

    def resolve_profile_id(self, profile_id: Optional[str] = None) -> Optional[str]:
        return (profile_id or self.default_profile_id or "").strip() or None

    # ------------------------------------------------------------------
    # Accounts (agency / master key)
    # ------------------------------------------------------------------

    def list_accounts(
        self,
        *,
        page_number: int = 1,
        accounts_per_page: int = 25,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        order: str = "desc",
    ) -> dict[str, Any]:
        return self.get(
            "accounts",
            page_number=page_number,
            accounts_per_page=min(max(accounts_per_page, 1), 250),
            start_date=start_date,
            end_date=end_date,
            order=order,
        )

    def get_account(self, account_id: str | int) -> dict[str, Any]:
        return self.get(f"accounts/{account_id}")

    def create_account(
        self, account_name: str, *, create_profile: bool = False
    ) -> dict[str, Any]:
        return self.post_form(
            "accounts",
            account_name=account_name,
            create_profile="true" if create_profile else "false",
        )

    def update_account(self, account_id: str | int, account_name: str) -> dict[str, Any]:
        return self.post_form(f"accounts/{account_id}", account_name=account_name)

    def delete_account(self, account_id: str | int) -> dict[str, Any]:
        return self.delete(f"accounts/{account_id}")

    # ------------------------------------------------------------------
    # Profiles (agency / master key)
    # ------------------------------------------------------------------

    def list_profiles(
        self,
        account_id: str | int,
        *,
        page_number: int = 1,
        profiles_per_page: int = 25,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        order: str = "desc",
    ) -> dict[str, Any]:
        return self.get(
            f"accounts/{account_id}/profiles",
            page_number=page_number,
            profiles_per_page=min(max(profiles_per_page, 1), 250),
            start_date=start_date,
            end_date=end_date,
            order=order,
        )

    def get_profile(self, account_id: str | int, profile_id: str | int) -> dict[str, Any]:
        return self.get(f"accounts/{account_id}/profiles/{profile_id}")

    def create_profile(self, account_id: str | int, profile_name: str) -> dict[str, Any]:
        return self.post_form(
            f"accounts/{account_id}/profiles", profile_name=profile_name
        )

    def update_profile(
        self, account_id: str | int, profile_id: str | int, profile_name: str
    ) -> dict[str, Any]:
        return self.post_form(
            f"accounts/{account_id}/profiles/{profile_id}",
            profile_name=profile_name,
        )

    def delete_profile(self, account_id: str | int, profile_id: str | int) -> dict[str, Any]:
        return self.delete(f"accounts/{account_id}/profiles/{profile_id}")

    # ------------------------------------------------------------------
    # Leads
    # ------------------------------------------------------------------

    def list_leads(self, **filters: Any) -> dict[str, Any]:
        params = dict(filters)
        if "leads_per_page" in params and params["leads_per_page"] is not None:
            params["leads_per_page"] = min(max(int(params["leads_per_page"]), 1), 2500)
        params["account_id"] = self.resolve_account_id(params.pop("account_id", None))
        params["profile_id"] = self.resolve_profile_id(params.pop("profile_id", None))
        return self.get("leads", **params)

    def get_lead(
        self, lead_id: str | int, *, customer_journey: bool = False
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if customer_journey:
            params["customer_journey"] = "true"
        return self.get(f"leads/{lead_id}", **params)

    def create_lead(self, **fields: Any) -> dict[str, Any]:
        if "profile_id" not in fields or fields.get("profile_id") in (None, ""):
            fields["profile_id"] = self.resolve_profile_id()
        return self.post_form("leads", **fields)

    def update_lead(self, lead_id: str | int, **fields: Any) -> dict[str, Any]:
        return self.post_form(f"leads/{lead_id}", **fields)

    def iter_leads(
        self,
        *,
        start_date: str,
        end_date: str,
        max_leads: int = 500,
        **filters: Any,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        page = 1
        per_page = min(250, max(25, max_leads))
        while len(out) < max_leads:
            payload = self.list_leads(
                start_date=start_date,
                end_date=end_date,
                page_number=page,
                leads_per_page=per_page,
                **filters,
            )
            batch = payload.get("leads") or []
            if not batch:
                break
            out.extend(batch)
            total_pages = int(payload.get("total_pages") or 1)
            if page >= total_pages:
                break
            page += 1
        return out[:max_leads]

    # ------------------------------------------------------------------
    # Recordings
    # ------------------------------------------------------------------

    def get_recording_meta(self, lead_id: str | int) -> dict[str, Any]:
        """HEAD/GET recording endpoint — returns metadata (not raw MP3 bytes in chat)."""
        res = self.request("GET", "recording", params={"lead_id": lead_id}, raw=True)
        ctype = (res.headers.get("content-type") or "").lower()
        return {
            "lead_id": lead_id,
            "status_code": res.status_code,
            "content_type": ctype,
            "content_length": len(res.content),
            "is_audio": "audio" in ctype or "mpeg" in ctype or "mp3" in ctype,
            "note": (
                "Binary MP3 retrieved successfully. "
                "Use play_recording / recording URLs from get_lead for playback links."
                if res.content
                else "Empty recording response."
            ),
        }

    # ------------------------------------------------------------------
    # Tracking (numbers + forms)
    # ------------------------------------------------------------------

    def list_tracking_numbers(
        self,
        *,
        page_number: int = 1,
        numbers_per_page: int = 25,
        account_id: Optional[str] = None,
        profile_id: Optional[str] = None,
    ) -> dict[str, Any]:
        return self.get(
            "tracking/numbers",
            page_number=page_number,
            numbers_per_page=min(max(numbers_per_page, 1), 250),
            account_id=self.resolve_account_id(account_id),
            profile_id=self.resolve_profile_id(profile_id),
        )

    def delete_tracking_number(self, phone_number_id: str | int) -> dict[str, Any]:
        return self.delete(f"tracking/numbers/{phone_number_id}")

    def list_tracking_forms(
        self,
        *,
        page_number: int = 1,
        forms_per_page: int = 25,
        account_id: Optional[str] = None,
        profile_id: Optional[str] = None,
    ) -> dict[str, Any]:
        return self.get(
            "tracking/forms",
            page_number=page_number,
            forms_per_page=min(max(forms_per_page, 1), 250),
            account_id=self.resolve_account_id(account_id),
            profile_id=self.resolve_profile_id(profile_id),
        )

    def delete_tracking_form(self, form_id: str | int) -> dict[str, Any]:
        return self.delete(f"tracking/forms/{form_id}")

    # ------------------------------------------------------------------
    # Users (agency / master key)
    # ------------------------------------------------------------------

    def list_users(
        self,
        *,
        page_number: int = 1,
        users_per_page: int = 25,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        order: str = "desc",
        user_type: Optional[str] = None,
    ) -> dict[str, Any]:
        return self.get(
            "users",
            page_number=page_number,
            users_per_page=min(max(users_per_page, 1), 250),
            start_date=start_date,
            end_date=end_date,
            order=order,
            user_type=user_type,
        )

    def get_user(self, user_id: str | int) -> dict[str, Any]:
        return self.get(f"users/{user_id}")

    def create_user(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.post_json("users", body)

    def update_user(self, body: dict[str, Any]) -> dict[str, Any]:
        """WhatConverts documents POST /users for editing as well."""
        return self.post_json("users", body)

    # ------------------------------------------------------------------
    # Roles (agency / master key)
    # ------------------------------------------------------------------

    def list_roles(
        self,
        *,
        page_number: int = 1,
        roles_per_page: int = 25,
        order: str = "asc",
        role_type: Optional[str] = None,
    ) -> dict[str, Any]:
        return self.get(
            "roles",
            page_number=page_number,
            roles_per_page=min(max(roles_per_page, 1), 250),
            order=order,
            role_type=role_type,
        )

    def get_role(self, role_id: str | int) -> dict[str, Any]:
        return self.get(f"roles/{role_id}")

    # ------------------------------------------------------------------
    # Escape hatch
    # ------------------------------------------------------------------

    def raw_request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        form: Optional[dict[str, Any]] = None,
        json_body: Any = None,
    ) -> Any:
        return self.request(
            method, path, params=params, data=form, json_body=json_body
        )

    def ping(self) -> dict[str, Any]:
        today = date.today().isoformat()
        return self.list_leads(
            start_date=today,
            end_date=today,
            leads_per_page=1,
            page_number=1,
        )


_client: Optional[WhatConvertsClient] = None


def whatconverts_client() -> WhatConvertsClient:
    global _client
    if _client is None:
        _client = WhatConvertsClient()
    return _client


def reset_client() -> None:
    global _client
    _client = None


def parse_iso_date(value: str, *, default: Optional[date] = None) -> date:
    raw = (value or "").strip()
    if not raw:
        if default is None:
            raise ValueError("date required (YYYY-MM-DD)")
        return default
    lowered = raw.lower()
    today = date.today()
    if lowered == "today":
        return today
    if lowered == "yesterday":
        return today - timedelta(days=1)
    return datetime.strptime(raw[:10], "%Y-%m-%d").date()
