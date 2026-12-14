"""Sending through the WhatsApp Cloud API (Graph API). Media upload/download come in step 7/8."""

from __future__ import annotations

import contextlib
import contextvars
import logging
import re
import time
from typing import Any

import httpx

from app.core.phone import mask_phone, to_wa_id

log = logging.getLogger(__name__)

MAX_TEXT_CHARS = 4096  # WhatsApp's limit for a text message body
MAX_MEDIA_BYTES = 16 * 1024 * 1024  # WhatsApp's own limit for audio
MAX_DOCUMENT_BYTES = 25 * 1024 * 1024  # Safe document upload limit (Meta max is 100 MB)
MEDIA_TIMEOUT_S = 60.0
SEND_RETRY_PAUSES_S = (2.0, 5.0)  # pauses before the 2nd and 3rd try of a send Meta couldn't take
TEMPLATE_CACHE_TTL_S = 300.0
_PLACEHOLDER_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")


class WhatsAppError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, code: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code  # Graph error code, e.g. 131047 = outside the 24 h window


class MultiWhatsApp:
    """Several WhatsApp numbers behind one object. Code keeps calling send_text / send_template / ... as before;
    while a customer's message is being handled (`with wa.use(number_id)`), replies go out from the number they
    wrote to. Anywhere else (alerts, staff messages) the main number is used."""

    def __init__(self, main_id: str, clients: dict[str, "WhatsAppClient"]) -> None:
        self._main, self._clients = main_id, clients
        self._current: contextvars.ContextVar[str | None] = contextvars.ContextVar("wa_number", default=None)

    @contextlib.contextmanager
    def use(self, number_id: str | None):
        if not number_id or number_id not in self._clients:
            raise WhatsAppError(f"Unknown or missing WhatsApp number_id: {number_id!r}")
        token = self._current.set(number_id)
        try:
            yield self
        finally:
            self._current.reset(token)

    def __getattr__(self, name: str):
        return getattr(self._clients[self._current.get() or self._main], name)


class WhatsAppClient:
    def __init__(self, phone_number_id: str, access_token: str, *, api_version: str = "v25.0",
                 timeout_s: float = 15.0, http: httpx.Client | None = None, waba_id: str = "") -> None:
        self.phone_number_id = phone_number_id
        self._token = access_token
        self._waba_id = waba_id.strip()
        self._graph = f"https://graph.facebook.com/{api_version}"
        self._url = f"{self._graph}/{phone_number_id}/messages"
        self._media_url = f"{self._graph}/{phone_number_id}/media"
        self._headers = {"Authorization": f"Bearer {access_token}"}
        self._http = http or httpx.Client(timeout=timeout_s)
        self._templates_cache: tuple[float, list[dict[str, Any]]] | None = None

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        """Send one Graph API message. Meta's temporary "(#2) Service temporarily unavailable"
        (and 5xx) means the message was NOT sent, so those are retried with a short pause.
        Other errors fail at once, so a message is never sent twice."""
        for attempt, pause in enumerate((*SEND_RETRY_PAUSES_S, None), start=1):
            try:
                resp = self._http.post(self._url, json={"messaging_product": "whatsapp", **body},
                                       headers=self._headers)
            except httpx.HTTPError as exc:
                raise WhatsAppError(f"request failed: {exc!r}") from exc
            if resp.status_code == 200:
                return resp.json()
            try:
                error = resp.json().get("error", {})
            except ValueError:
                error = {}
            temporary = resp.status_code >= 500 or error.get("code") == 2
            if temporary and pause is not None:
                log.warning("Meta was busy (attempt %d, HTTP %d), retrying in %.1fs", attempt, resp.status_code, pause)
                time.sleep(pause)
                continue
            raise WhatsAppError(f"HTTP {resp.status_code}: {error.get('message') or resp.text[:300]}",
                                status=resp.status_code, code=error.get("code"))
        raise WhatsAppError("unreachable")  # the loop always returns or raises

    def send_text(self, to: str, text: str) -> str:
        """Send a free-form text (only allowed within 24 h of the customer's last message).
        Returns the WhatsApp message id."""
        if len(text) > MAX_TEXT_CHARS:
            text = text[: MAX_TEXT_CHARS - 1] + "…"
        data = self._post({"recipient_type": "individual", "to": to_wa_id(to), "type": "text",
                           "text": {"preview_url": False, "body": text}})
        message_id = data["messages"][0]["id"]
        log.info("WhatsApp text sent to %s (%s)", mask_phone(to), message_id)
        return message_id

    def upload_media(self, data: bytes, mime_type: str = "audio/ogg", filename: str = "voice.ogg") -> str:
        """Upload a file for sending; returns its media id (WhatsApp keeps it ~30 days)."""
        try:
            resp = self._http.post(self._media_url, headers=self._headers,
                                   files={"file": (filename, data, mime_type)},
                                   data={"messaging_product": "whatsapp", "type": mime_type},
                                   timeout=MEDIA_TIMEOUT_S)
        except httpx.HTTPError as exc:
            raise WhatsAppError(f"media upload failed: {exc!r}") from exc
        if resp.status_code != 200 or "id" not in resp.text:
            raise WhatsAppError(f"media upload HTTP {resp.status_code}: {resp.text[:300]}", status=resp.status_code)
        return resp.json()["id"]

    def send_audio(self, to: str, media_id: str, *, voice: bool = True) -> str:
        """Send uploaded audio; voice=True shows it as a voice note (needs mono OGG/Opus)."""
        data = self._post({"recipient_type": "individual", "to": to_wa_id(to), "type": "audio",
                           "audio": {"id": media_id, "voice": voice}})
        message_id = data["messages"][0]["id"]
        log.info("WhatsApp voice note sent to %s (%s)", mask_phone(to), message_id)
        return message_id

    def send_image(self, to: str, media_id: str, caption: str = "") -> str:
        """Send an uploaded JPEG/PNG with an optional caption (max 1024 chars)."""
        image: dict[str, str] = {"id": media_id}
        if caption:
            image["caption"] = caption[:1024]
        data = self._post({"recipient_type": "individual", "to": to_wa_id(to), "type": "image", "image": image})
        return data["messages"][0]["id"]

    def send_document(self, to: str, media_id: str, filename: str = "document", caption: str = "") -> str:
        """Send an uploaded PDF/office/text document with filename and optional caption."""
        doc: dict[str, str] = {"id": media_id, "filename": (filename or "document")[:240]}
        if caption:
            doc["caption"] = caption[:1024]
        data = self._post({"recipient_type": "individual", "to": to_wa_id(to), "type": "document", "document": doc})
        message_id = data["messages"][0]["id"]
        log.info("WhatsApp document sent to %s (%s)", mask_phone(to), message_id)
        return message_id

    def send_template(self, to: str, name: str, language: str, body_params: list[str], *,
                      header_image_id: str | None = None) -> str:
        """Send an approved template (alerts, staff notices). header_image_id fills an image
        header (an uploaded JPEG/PNG), e.g. the car photo in tc_car_alert_1."""
        components: list[dict[str, Any]] = []
        if header_image_id:
            components.append({"type": "header", "parameters": [{"type": "image", "image": {"id": header_image_id}}]})
        if body_params:
            components.append({"type": "body", "parameters": [{"type": "text", "text": p} for p in body_params]})
        tpl: dict[str, Any] = {"name": name, "language": {"code": language}}
        if components:
            tpl["components"] = components
        data = self._post({"to": to_wa_id(to), "type": "template", "template": tpl})
        return data["messages"][0]["id"]

    def discover_waba_id(self) -> str:
        """Resolve the WhatsApp Business Account ID from config or via Graph debug_token."""
        if self._waba_id:
            return self._waba_id
        try:
            resp = self._http.get(
                f"{self._graph}/debug_token",
                params={"input_token": self._token},
                headers=self._headers,
            )
            if resp.status_code == 200:
                scopes = ((resp.json().get("data") or {}).get("granular_scopes")) or []
                for item in scopes:
                    if item.get("scope") in ("whatsapp_business_management", "whatsapp_business_messaging"):
                        targets = item.get("target_ids") or []
                        if targets:
                            self._waba_id = str(targets[0])
                            return self._waba_id
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Could not discover WABA id via debug_token: %r", exc)
        return ""

    def list_approved_templates(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Fetch ONLY templates actually approved on the connected WhatsApp Business Account."""
        now = time.monotonic()
        if not force_refresh and self._templates_cache and now - self._templates_cache[0] < TEMPLATE_CACHE_TTL_S:
            return list(self._templates_cache[1])
        waba_id = self.discover_waba_id()
        if not waba_id:
            raise WhatsAppError("WABA ID is not configured (set TRUECHOICE_WHATSAPP_WABA_ID or use a token with whatsapp_business_management scope).")
        try:
            resp = self._http.get(
                f"{self._graph}/{waba_id}/message_templates",
                params={"status": "APPROVED", "limit": 100, "fields": "name,language,status,category,components"},
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise WhatsAppError(f"template lookup failed: {exc!r}") from exc
        if resp.status_code != 200:
            try:
                err = resp.json().get("error", {})
            except ValueError:
                err = {}
            raise WhatsAppError(
                f"HTTP {resp.status_code}: {err.get('message') or resp.text[:250]}",
                status=resp.status_code,
                code=err.get("code"),
            )
        raw_items = resp.json().get("data") or []
        approved: list[dict[str, Any]] = []
        for item in raw_items:
            if str(item.get("status", "")).upper() != "APPROVED":
                continue
            header_type = "NONE"
            header_text = ""
            body_text = ""
            footer_text = ""
            for comp in item.get("components") or []:
                ctype = str(comp.get("type") or "").upper()
                if ctype == "HEADER":
                    header_type = str(comp.get("format") or "TEXT").upper()
                    header_text = comp.get("text") or ""
                elif ctype == "BODY":
                    body_text = comp.get("text") or ""
                elif ctype == "FOOTER":
                    footer_text = comp.get("text") or ""
            indices = [int(m) for m in _PLACEHOLDER_RE.findall(body_text)]
            param_count = max(indices) if indices else 0
            approved.append({
                "name": item.get("name", ""),
                "language": item.get("language", "en"),
                "category": item.get("category", "UTILITY"),
                "header_type": header_type,
                "header_text": header_text,
                "body_text": body_text,
                "footer_text": footer_text,
                "param_count": param_count,
            })
        self._templates_cache = (now, approved)
        return list(approved)

    def inspect_coexistence(self, app_secret: str = "") -> dict[str, Any]:
        """Read-only inspection of the connected number and Meta webhook subscriptions (never modifies settings)."""
        info: dict[str, Any] = {
            "phone_number_id": self.phone_number_id,
            "number": None,
            "subscribed_fields": [],
            "coexistence_fields": {
                "messages": False,
                "smb_message_echoes": False,
                "history": False,
                "smb_app_state_sync": False,
            },
            "errors": [],
        }
        try:
            num_resp = self._http.get(
                f"{self._graph}/{self.phone_number_id}",
                params={"fields": "display_phone_number,verified_name,quality_rating,platform_type,is_on_biz_app"},
                headers=self._headers,
            )
            if num_resp.status_code == 200:
                info["number"] = num_resp.json()
            else:
                info["errors"].append(f"phone lookup HTTP {num_resp.status_code}")
        except (httpx.HTTPError, ValueError) as exc:
            info["errors"].append(f"phone lookup failed: {exc!r}")

        if app_secret:
            try:
                dbg = self._http.get(
                    f"{self._graph}/debug_token",
                    params={"input_token": self._token},
                    headers=self._headers,
                )
                app_id = (dbg.json().get("data") or {}).get("app_id") if dbg.status_code == 200 else None
                if app_id:
                    subs = self._http.get(
                        f"{self._graph}/{app_id}/subscriptions",
                        params={"access_token": f"{app_id}|{app_secret}"},
                    )
                    if subs.status_code == 200:
                        fields = sorted({
                            f.get("name", "")
                            for sub in subs.json().get("data") or []
                            if sub.get("object") == "whatsapp_business_account"
                            for f in sub.get("fields") or []
                            if f.get("name")
                        })
                        info["subscribed_fields"] = fields
                        for k in info["coexistence_fields"]:
                            info["coexistence_fields"][k] = k in fields
                    else:
                        info["errors"].append(f"subscriptions lookup HTTP {subs.status_code}")
            except (httpx.HTTPError, ValueError) as exc:
                info["errors"].append(f"subscriptions lookup failed: {exc!r}")
        return info

    def download_media(self, media_id: str, *, max_bytes: int = MAX_MEDIA_BYTES) -> tuple[bytes, str]:
        """(content, mime type) of an inbound voice note / image. Two calls: the media id
        gives a short-lived URL, which is fetched with the same token. Kept in memory only."""
        try:
            meta = self._get_with_retry(f"{self._graph}/{media_id}")
            if meta.status_code != 200:
                raise WhatsAppError(f"media lookup HTTP {meta.status_code}: {meta.text[:200]}",
                                    status=meta.status_code)
            info = meta.json()
            if int(info.get("file_size") or 0) > max_bytes:
                raise WhatsAppError(f"media too large ({info.get('file_size')} bytes)")
            resp = self._get_with_retry(info["url"])
        except httpx.HTTPError as exc:
            raise WhatsAppError(f"media download failed: {exc!r}") from exc
        except (KeyError, ValueError) as exc:
            raise WhatsAppError(f"unexpected media lookup response: {exc!r}") from exc
        if resp.status_code != 200:
            raise WhatsAppError(f"media download HTTP {resp.status_code}", status=resp.status_code)
        if len(resp.content) > max_bytes:
            raise WhatsAppError(f"media too large ({len(resp.content)} bytes)")
        return resp.content, info.get("mime_type") or resp.headers.get("content-type", "")

    def _get_with_retry(self, url: str) -> httpx.Response:
        """Media fetches: Meta's CDN is sometimes slow (a 15 s timeout failed live on
        2026-10-18), so allow MEDIA_TIMEOUT_S and try a second time on a timeout/connection error."""
        try:
            return self._http.get(url, headers=self._headers, timeout=MEDIA_TIMEOUT_S)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            log.warning("Media fetch failed (%r), retrying once", exc)
            return self._http.get(url, headers=self._headers, timeout=MEDIA_TIMEOUT_S)

    def mark_read(self, message_id: str, *, typing: bool = True) -> bool:
        """Blue ticks, plus a "typing…" bubble while the agent thinks. Best effort only."""
        body: dict[str, Any] = {"status": "read", "message_id": message_id}
        if typing:
            body["typing_indicator"] = {"type": "text"}
        try:
            self._post(body)
            return True
        except WhatsAppError as exc:
            log.warning("mark_read failed: %s", exc)
            return False
