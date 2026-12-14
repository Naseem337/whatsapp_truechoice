"""Handing a chat to the sales team (PLAN.md step 9).

When the agent asks for a handoff, the customer's chat is paused (the bot stays quiet and
only stores their messages), and every staff number gets a short summary. The customer has
already been told by the agent's reply that the team will contact them.

  - Staff who messaged the bot in the last 24 h get a normal text; others need the
    `staff_lead_alert` template (Meta approval pending; a failure is logged).
  - System handoffs (AI outage, guardrail fallback) notify staff but don't pause the bot,
    so it can answer again as soon as it recovers.
  - Staff numbers are never paused: on Meta's test number staff also play the customer.
  - A paused chat resumes after `bot.auto_resume_hours` (24 h), or at once with RESUME.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from app.agent.tools import HandoffRequest
from app.core.client_config import ClientConfig
from app.core.clock import Clock, ist_today, to_ist
from app.core.phone import mask_phone, to_wa_id
from app.leads.service import in_service_window
from app.storage.models import Customer, LeadActivity
from app.storage.repository import Repository
from app.whatsapp.client import WhatsAppClient, WhatsAppError

log = logging.getLogger(__name__)

SYSTEM_REASONS = frozenset({"llm_unavailable", "guardrail"})


class HandoffService:
    def __init__(self, config: ClientConfig, repo: Repository, whatsapp: WhatsAppClient, clock: Clock) -> None:
        self.config = config
        self.repo = repo
        self.whatsapp = whatsapp
        self.clock = clock

    def handle(self, customer: Customer, request: HandoffRequest, profile_name: str | None = None,
               *, number_id: str = "") -> bool:
        """Pause (unless system/staff) and notify authorized recipients. Returns True if the chat was paused."""
        now, cid = self.clock.now(), self.config.client_id
        system = request.reason in SYSTEM_REASONS
        pause = not system and not self.config.is_staff(customer.phone)
        if pause:
            if number_id and hasattr(self.repo, "set_conversation_paused_v2") and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
                self.repo.set_conversation_paused_v2(cid, number_id, customer.phone, True, at=now, reason=request.reason)
            else:
                self.repo.set_bot_paused(cid, customer.phone, True, at=now, reason=request.reason)
        notify_status = "throttled (already notified today)"
        # An outage would otherwise alert staff on every message: one notice per customer per day.
        if not system or self.repo.increment_counter(cid, f"system_notice:{request.reason}:{customer.phone}",
                                                     ist_today(self.clock).isoformat(), cap=1):
            notify_status = self.notify_staff(customer, request, profile_name, paused=pause, number_id=number_id)
        summary_part = f" — {request.summary}" if request.summary else ""
        self.repo.add_activity(LeadActivity(
            cid, customer.phone, "handoff", "bot", now,
            f"Handoff ({request.reason}){summary_part} [{notify_status}]",
        ))
        log.info("Handoff for %s (%s); paused=%s; notify=%s", mask_phone(customer.phone), request.reason, pause, notify_status)
        return pause

    def notify_staff(self, customer: Customer, request: HandoffRequest, profile_name: str | None,
                     *, paused: bool, number_id: str = "") -> str:
        cid, now = self.config.client_id, self.clock.now()
        recipient_phones: list[str] = []
        if hasattr(self.repo, "resolve_and_record_handoff") and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            routing = self.repo.resolve_and_record_handoff(
                client_id=cid,
                number_id=number_id,
                phone=customer.phone,
                reason=request.reason,
                summary=request.summary,
                now=now,
            )
            status = routing.get("routing_status", "")
            recipient_phones = [str(r["phone"]) for r in routing.get("recipients", []) if r.get("phone")]
            if not recipient_phones:
                return f"handoff queued ({status or 'admin_review'})"
        else:
            if not self.config.staff_numbers:
                return "no staff numbers configured"
            recipient_phones = list(self.config.staff_numbers)

        who = customer.name or profile_name or "customer"
        lines = [f"🔔 {who} ({customer.phone}) needs the team.",
                 f"When: {to_ist(now):%d %b %Y, %I:%M %p} IST",
                 f"Reason: {request.reason}"]
        if request.summary:
            lines.append(f"Wants: {request.summary}")
        lines.append(f"Chat: https://wa.me/{to_wa_id(customer.phone)}")
        lines.append(f"The bot is paused for them; reply RESUME {customer.phone} to hand it back." if paused
                     else "The bot keeps answering them.")
        text = "\n".join(lines)
        sent_ok = 0
        failed = 0
        skipped_window = 0
        for staff in recipient_phones:
            staff_record = self.repo.get_customer(cid, staff)
            try:
                if in_service_window(staff_record, now):
                    self.whatsapp.send_text(staff, text)
                    sent_ok += 1
                    continue
                template = self.config.whatsapp.templates.get("staff_lead_alert")
                if not template:
                    log.warning("Staff %s outside 24 h window and no staff template configured", mask_phone(staff))
                    skipped_window += 1
                    continue
                self.whatsapp.send_template(staff, template, "en", [
                    who, customer.phone, (request.summary or "-")[:200], "-", request.reason[:100]])
                sent_ok += 1
            except WhatsAppError as exc:
                failed += 1
                log.error("Staff notification to %s failed (template needed until approved): %s",
                          mask_phone(staff), exc)
        total = len(recipient_phones)
        if sent_ok == total:
            return f"staff notified ({sent_ok}/{total})"
        if sent_ok > 0:
            return f"staff partially notified ({sent_ok}/{total})"
        if failed:
            return "staff notification failed (template pending)"
        if skipped_window:
            return "staff outside 24h window"
        return "not sent"

    def resume_if_due(self, customer: Customer, now: datetime, *, number_id: str = "") -> bool:
        """Auto-resume a paused chat after `bot.auto_resume_hours`. Returns True if resumed."""
        hours = self.config.business_rules.bot.auto_resume_hours
        cid = self.config.client_id
        if number_id and hasattr(self.repo, "get_or_create_conversation") and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            conv = self.repo.get_or_create_conversation(cid, number_id, customer.phone, now)
            paused = bool(conv.get("bot_paused"))
            paused_at_raw = conv.get("paused_at")
            if paused and paused_at_raw:
                paused_at = datetime.fromisoformat(str(paused_at_raw)) if isinstance(paused_at_raw, str) else paused_at_raw
                if now - paused_at >= timedelta(hours=hours):
                    self.repo.set_conversation_paused_v2(cid, number_id, customer.phone, False, at=now, reason="auto_resume")
                    return True
            return False
        if customer.bot_paused and customer.paused_at and now - customer.paused_at >= timedelta(hours=hours):
            self.repo.set_bot_paused(cid, customer.phone, False, at=now, reason="auto_resume")
            customer.bot_paused = False
            log.info("Auto-resumed bot for %s after %d h", mask_phone(customer.phone), hours)
            return True
        return False

    def auto_resume_all(self) -> int:
        """For a scheduled sweep (AWS, step 13): resume every chat paused for too long."""
        now, cid = self.clock.now(), self.config.client_id
        resumed = 0
        if hasattr(self.repo, "list_paused_conversations_v2") and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            for cv in self.repo.list_paused_conversations_v2(cid):
                cust = self.repo.get_customer(cid, cv["phone"])
                if cust and self.resume_if_due(cust, now, number_id=cv["number_id"]):
                    resumed += 1
        resumed += sum(self.resume_if_due(c, now) for c in self.repo.list_paused_customers(cid))
        return resumed
