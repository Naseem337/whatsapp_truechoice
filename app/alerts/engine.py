"""The alert engine (PLAN.md §5, step 10): tell waiting customers when a matching car arrives.

Who waits: active yard-visitor LEADs (customer said YES) and chat requirements (saved with
consent). Matching is pure code (app.alerts.matcher), so a run costs no AI tokens.

One run:
 1. Expire old leads and requirements.
 2. Read the whole stock. If that fails or returns 0 cars: abort, log an error, change
    nothing (an outage must never look like "every car is new").
 3. Record when each car was first seen. The very first run only records (seeding), so the
    cars already in stock are never alerted.
 4. Outside the send window (09:00–20:00 IST) a real run stops here; the cars stay "new"
    for `new_car_days`, so the next run picks them up.
 5. Per customer (all their wishes together): skip if opted out, paused (a salesperson
    owns the chat), without consent, or after `max_unanswered` alerts with no reply.
    A car counts if it arrived after the wish was made, in the last `new_car_days`, was
    never alerted to them, fits the wish (at most one near match per `max_per_days`) and
    is still available. Best 3 → one template (1/2/3 cars; one car gets its photo).
 6. Each car is claimed in the alert log as 'pending' BEFORE sending, so a crash or a
    second run can never send the same car twice; then marked sent / failed.
 7. Caps: `per_customer_daily` messages per customer and `global_daily_cap` in total.
 --dry-run does every check and writes 'dry_run' rows, but sends nothing.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.alerts.matcher import Fit, car_line, match_car, rank_key, wish_from_requirement
from app.core.client_config import ClientConfig
from app.core.clock import Clock, in_call_hours, in_window, ist_today
from app.core.phone import mask_phone
from app.dashboard.authz import UNRESOLVED_NUMBER_ID
from app.conversation.photos import PhotoSender
from app.inventory import Car, InventoryAdapter, InventoryError
from app.inventory.aliases import ModelAliases
from app.providers.images import ImageError
from app.storage.models import AlertLog, Customer, Lead, LeadRequirement, Message, Requirement, new_id
from app.storage.repository import Repository
from app.whatsapp.client import WhatsAppClient, WhatsAppError

log = logging.getLogger(__name__)

# Cars recorded by the first (seeding) run get this first-seen time: "always in stock".
SEEDED_AT = datetime(2000, 1, 1, tzinfo=timezone.utc)

ALERT_INTRO = {1: "A car matching your saved requirement is now available:",
               2: "2 cars matching your saved requirement are now available:",
               3: "3 cars matching your saved requirement are now available:"}


@dataclass
class Wish:
    key: str  # "lead:<id>" or "req:<id>", stored as the alert's requirement_id
    phone: str
    want: LeadRequirement
    since: datetime  # only cars that arrived after this
    lead: Lead | None = None
    number_id: str = ""


@dataclass
class Pick:
    car: Car
    fit: Fit
    wish: Wish


@dataclass
class AlertReport:
    dry_run: bool
    aborted: str | None = None  # stock unavailable: nothing was changed
    deferred: str | None = None  # e.g. outside the send window: try again later
    seeded: int = 0  # first run: cars recorded, nothing sent
    cars: int = 0
    new_cars: int = 0  # first seen in this run
    recent_cars: int = 0  # arrived within new_car_days
    waiting: int = 0  # customers with an active lead / requirement
    expired: int = 0
    sent: int = 0
    failed: int = 0
    skipped: Counter = field(default_factory=Counter)
    lines: list[str] = field(default_factory=list)  # one per customer acted on, for the CLI


class AlertEngine:
    def __init__(self, config: ClientConfig, repo: Repository, inventory: Callable[[], InventoryAdapter],
                 whatsapp: WhatsAppClient, clock: Clock,
                 photos: Callable[[], PhotoSender | None] = lambda: None) -> None:
        self.config = config
        self.repo = repo
        self._inventory = inventory
        self.whatsapp = whatsapp
        self.clock = clock
        self._photos = photos
        self.rules = config.business_rules.alerts
        self.aliases = ModelAliases(config.business_rules.model_aliases)

    def run(self, *, dry_run: bool = False, pretend_new: frozenset[str] = frozenset()) -> AlertReport:
        """pretend_new: car ids treated as just arrived (for a live test with existing stock)."""
        now, cid = self.clock.now(), self.config.client_id
        report = AlertReport(dry_run=dry_run)
        report.expired = self.repo.expire_leads(cid, now) + self._expire_requirements(now)

        inventory = self._inventory()
        try:
            cars = inventory.list_all_cars()
        except InventoryError as exc:
            cars, report.aborted = [], f"stock unavailable: {exc}"
        if not cars:
            report.aborted = report.aborted or "stock returned 0 cars"
            log.error("ALERT RUN ABORTED for %s: %s. Nothing marked seen.", cid, report.aborted)
            return report
        report.cars = len(cars)

        seen = self.repo.get_seen_cars(cid)
        if not seen:
            self.repo.mark_cars_seen(cid, [c.id for c in cars], SEEDED_AT)
            report.seeded = len(cars)
            log.info("First alert run for %s: recorded %d cars already in stock, sent nothing", cid, len(cars))
            if not pretend_new:
                return report
            seen = {c.id: SEEDED_AT for c in cars}
        new_ids = [c.id for c in cars if c.id not in seen]
        self.repo.mark_cars_seen(cid, new_ids, now)
        seen.update({car_id: now for car_id in [*new_ids, *pretend_new]})
        report.new_cars = len(new_ids)

        window = self.rules.send_window
        if not in_window(now, window.start, window.end):
            report.deferred = f"outside the send window ({window.start}–{window.end} IST)"
            if not dry_run:
                return report

        since = now - timedelta(days=self.rules.new_car_days)
        recent = [c for c in cars if c.is_available and seen.get(c.id, SEEDED_AT) >= since]
        report.recent_cars = len(recent)
        wishes: dict[tuple[str, str], list[Wish]] = defaultdict(list)
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()
        for wish in self._wishes(now):
            key = (wish.phone, wish.number_id if v6 else "")
            wishes[key].append(wish)
        report.waiting = len({k[0] for k in wishes})
        if recent:
            for (phone, nid), customer_wishes in wishes.items():
                self._alert_customer(phone, customer_wishes, recent, seen, inventory, now, report, number_id=nid)
        self._send_expiry_reminders(now, report)
        return report

    def run_for_requirement(self, req_id: str, *, dry_run: bool = False) -> AlertReport:
        """Manually check stock matches for a single active requirement profile."""
        now, cid = self.clock.now(), self.config.client_id
        report = AlertReport(dry_run=dry_run)
        report.expired = self.repo.expire_leads(cid, now) + self._expire_requirements(now)
        req = self.repo.get_requirement(cid, req_id)
        if not req or req.status != "active":
            report.aborted = "requirement is not active"
            return report
        inventory = self._inventory()
        try:
            cars = inventory.list_all_cars()
        except InventoryError as exc:
            report.aborted = f"stock unavailable: {exc}"
            return report
        available = [c for c in cars if c.is_available]
        report.cars = len(cars)
        report.recent_cars = len(available)
        if not available:
            return report
        window = self.rules.send_window
        if not in_window(now, window.start, window.end):
            report.deferred = f"outside the send window ({window.start}–{window.end} IST)"
            if not dry_run:
                return report
        want = wish_from_requirement(req)
        if want.is_empty():
            return report
        wish = Wish(f"req:{req.id}", req.phone, want, req.created_at, number_id=req.number_id)
        report.waiting = 1
        seen_manual = {c.id: max(req.created_at + timedelta(seconds=1), now) for c in available}
        self._alert_customer(req.phone, [wish], available, seen_manual, inventory, now, report, cooldown_days=3, number_id=req.number_id)
        return report

    def run_for_car(self, car: Car, *, dry_run: bool = False) -> AlertReport:
        """Match a single newly added or price-dropped available car against open requirements."""
        now, cid = self.clock.now(), self.config.client_id
        report = AlertReport(dry_run=dry_run)
        report.expired = self.repo.expire_leads(cid, now) + self._expire_requirements(now)
        if not car.is_available:
            report.aborted = "car is not available"
            return report
        report.cars = 1
        report.recent_cars = 1
        self.repo.mark_cars_seen(cid, [car.id], now)
        seen = {car.id: now}

        window = self.rules.send_window
        if not in_window(now, window.start, window.end):
            report.deferred = f"outside the send window ({window.start}–{window.end} IST)"
            if not dry_run:
                return report

        wishes: dict[tuple[str, str], list[Wish]] = defaultdict(list)
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()
        for wish in self._wishes(now):
            key = (wish.phone, wish.number_id if v6 else "")
            wishes[key].append(wish)
        report.waiting = len({k[0] for k in wishes})
        inventory = self._inventory()
        for (phone, nid), customer_wishes in wishes.items():
            self._alert_customer(
                phone, customer_wishes, [car], seen, inventory, now, report, cooldown_days=3, number_id=nid,
            )
        return report

    # ------------------------------------------------------------------ who is waiting

    def _wishes(self, now: datetime) -> list[Wish]:
        cid, wishes = self.config.client_id, []
        for status in ("active", "notified"):  # notified = alerted before; still waiting
            for lead in self.repo.list_leads(cid, status=status, limit=10_000):
                if lead.expires_at > now and not lead.requirement.is_empty():
                    wishes.append(Wish(f"lead:{lead.id}", lead.phone, lead.requirement, lead.created_at, lead))
        for req in self.repo.list_requirements(cid, "active"):
            want = wish_from_requirement(req)
            if req.expires_at > now and not want.is_empty():
                wishes.append(Wish(f"req:{req.id}", req.phone, want, req.created_at, number_id=req.number_id))
        return wishes

    def _expire_requirements(self, now: datetime) -> int:
        expired = 0
        for req in self.repo.list_requirements(self.config.client_id, "active"):
            if req.expires_at <= now:
                req.status, req.updated_at = "expired", now
                self.repo.save_requirement(req)
                expired += 1
        return expired

    def _resolve_alert_number(self, number_id: str) -> str | None:
        """Return validated originating number_id, '' for single-number v1 legacy, or None if unknown/unusable."""
        nid = (number_id or "").strip()
        if nid == UNRESOLVED_NUMBER_ID:
            return None
        if nid:
            return nid if nid in self.config.whatsapp.number_ids() else None
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()
        if v6 and len(self.config.whatsapp.numbers) > 1:
            return None
        return ""

    def _use_whatsapp(self, number_id: str):
        from contextlib import nullcontext
        if number_id and hasattr(self.whatsapp, "use"):
            return self.whatsapp.use(number_id)
        return nullcontext()

    def _send_expiry_reminders(self, now: datetime, report: AlertReport) -> None:
        """Send one 'Are you still looking for a {model}?' template 7 days before expiry."""
        cid = self.config.client_id
        cutoff = now + timedelta(days=self.rules.expiry_reminder_days)
        cool_since = now - timedelta(days=3)
        template = self.config.whatsapp.templates.get("still_looking", "tc_still_looking")
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()
        for req in self.repo.list_requirements(cid, "active"):
            if req.still_looking_sent_at is not None or req.expires_at <= now or req.expires_at > cutoff:
                continue
            eff_num = self._resolve_alert_number(req.number_id)
            if eff_num is None:
                report.skipped["unresolved whatsapp account"] += 1
                continue
            customer = self.repo.get_customer(cid, req.phone)
            if customer is None or customer.opted_out or not customer.consent:
                continue
            if customer.bot_paused and customer.paused_reason != "dashboard_reply":
                continue
            recent_alerts = (
                self.repo.list_conversation_alerts(cid, phone=req.phone, number_id=eff_num, since=cool_since)
                if v6
                else self.repo.list_alerts(cid, phone=req.phone, since=cool_since)
            )
            if any(a.status in ("sent", "pending") and a.kind != "tried_calling" for a in recent_alerts):
                continue
            car_id = f"still_looking:{req.id}"
            alert_obj = AlertLog(cid, req.phone, car_id, f"req:{req.id}", "still_looking", now, batch_id=new_id(), number_id=eff_num)
            claimed_ok = self.repo.claim_conversation_alert(alert_obj) if v6 else self.repo.claim_alert(alert_obj)
            if not claimed_ok:
                continue
            if report.dry_run:
                if v6:
                    self.repo.mark_conversation_alert(cid, eff_num, req.phone, car_id, "dry_run", at=now)
                else:
                    self.repo.mark_alert(cid, req.phone, car_id, "dry_run", at=now)
                continue
            language = self.config.whatsapp.template_languages.get(customer.language, "en")
            model_name = req.model or "car"
            try:
                with self._use_whatsapp(eff_num):
                    wamid = self.whatsapp.send_template(req.phone, template, language, [model_name])
            except WhatsAppError as exc:
                if v6:
                    self.repo.mark_conversation_alert(cid, eff_num, req.phone, car_id, "failed", at=now, reason=str(exc)[:300])
                else:
                    self.repo.mark_alert(cid, req.phone, car_id, "failed", at=now, reason=str(exc)[:300])
                report.failed += 1
                continue
            if v6:
                self.repo.mark_conversation_alert(cid, eff_num, req.phone, car_id, "sent", at=now, wa_message_id=wamid)
            else:
                self.repo.mark_alert(cid, req.phone, car_id, "sent", at=now, wa_message_id=wamid)
            req.still_looking_sent_at = now
            req.updated_at = now
            self.repo.save_requirement(req)
            self.repo.add_message(Message(
                cid, req.phone, "out",
                f"Are you still looking for a {model_name}? Reply YES to keep your search active.",
                now, source="template", id=wamid, wa_id=wamid, status="sent", sender="system",
                meta={"template": template, "requirement_id": req.id, "kind": "still_looking",
                      **({"number_id": eff_num} if eff_num else {})},
                number_id=eff_num,
            ))
            report.sent += 1

    def process_call_retries(self) -> int:
        """Send one tc_tried_calling template (or 24h session text) on the first no-answer within call_hours."""
        cid, now = self.config.client_id, self.clock.now()
        ch = self.config.leads.call_hours
        if not in_call_hours(now, ch.start, ch.end, ch.timezone, ch.weekday_nums(), ch.holidays):
            return 0
        sent_count = 0
        template = self.config.whatsapp.templates.get("tried_calling", "tc_tried_calling")
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()
        for r in self.repo.list_ratings(cid):
            if r.call_attempts != 1 or r.tried_calling_sent_at is not None:
                continue
            if r.stage in ("sold", "lost", "nurture"):
                continue
            customer = self.repo.get_customer(cid, r.phone)
            if customer is None or customer.opted_out or not customer.consent:
                continue
            eff_num = self._resolve_alert_number(customer.number_id or "")
            if eff_num is None:
                continue
            in_24h = customer.last_inbound_at is not None and (now - customer.last_inbound_at) < timedelta(hours=24)
            car_id = f"tried_calling:{r.phone}"
            alert_obj = AlertLog(cid, r.phone, car_id, f"retry:{r.phone}", "tried_calling", now, batch_id=new_id(), number_id=eff_num)
            claimed_ok = self.repo.claim_conversation_alert(alert_obj) if v6 else self.repo.claim_alert(alert_obj)
            if not claimed_ok:
                continue
            cust_name = (customer.name or "").strip() or "there"
            car_name = (r.reason or "").strip() or "car"
            body = f"Hi {cust_name}, we tried calling you about the {car_name} you asked about. When is a good time to call?"
            try:
                with self._use_whatsapp(eff_num):
                    if in_24h:
                        wamid = self.whatsapp.send_text(r.phone, body)
                        src = "system"
                        meta = {"kind": "tried_calling_session"}
                    else:
                        lang = self.config.whatsapp.template_languages.get(customer.language, "en")
                        wamid = self.whatsapp.send_template(r.phone, template, lang, [cust_name, car_name])
                        src = "template"
                        meta = {"template": template, "kind": "tried_calling"}
            except WhatsAppError as exc:
                if v6:
                    self.repo.mark_conversation_alert(cid, eff_num, r.phone, car_id, "failed", at=now, reason=str(exc)[:300])
                else:
                    self.repo.mark_alert(cid, r.phone, car_id, "failed", at=now, reason=str(exc)[:300])
                continue
            if v6:
                self.repo.mark_conversation_alert(cid, eff_num, r.phone, car_id, "sent", at=now, wa_message_id=wamid)
            else:
                self.repo.mark_alert(cid, r.phone, car_id, "sent", at=now, wa_message_id=wamid)
            r.tried_calling_sent_at = now
            self.repo.save_rating(r)
            if eff_num:
                meta["number_id"] = eff_num
            self.repo.add_message(Message(
                cid, r.phone, "out", body, now,
                source=src, id=wamid, wa_id=wamid, status="sent", sender="system", meta=meta,
                number_id=eff_num,
            ))
            sent_count += 1
        return sent_count

    # ------------------------------------------------------------------ one customer

    def _alert_customer(self, phone: str, wishes: list[Wish], recent: list[Car], seen: dict[str, datetime],
                        inventory: InventoryAdapter, now: datetime, report: AlertReport,
                        *, cooldown_days: int | None = None, number_id: str = "") -> None:
        cid, who = self.config.client_id, mask_phone(phone)
        customer = self.repo.get_customer(cid, phone)
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()

        def skip(reason: str) -> None:
            report.skipped[reason] += 1
            report.lines.append(f"{who}: skipped ({reason})")

        eff_num = self._resolve_alert_number(number_id)
        if eff_num is None:
            return skip("unresolved whatsapp account")

        if customer is None or customer.opted_out:
            return skip("opted out")
        if eff_num and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            conv = self.repo.get_or_create_conversation(cid, eff_num, phone, now)
            if bool(conv.get("bot_paused")) and conv.get("paused_reason") != "dashboard_reply":
                return skip("chat is with a salesperson")
        elif customer.bot_paused and customer.paused_reason != "dashboard_reply":
            return skip("chat is with a salesperson")
        wishes = [w for w in wishes if w.lead or customer.consent]  # an active lead carries its own YES
        if not wishes:
            return skip("no consent")
        if cooldown_days is not None and not report.dry_run:
            since_cool = now - timedelta(days=cooldown_days)
            recent_alerts = (
                self.repo.list_conversation_alerts(cid, phone=phone, number_id=eff_num, since=since_cool)
                if v6
                else self.repo.list_alerts(cid, phone=phone, since=since_cool)
            )
            if any(a.status in ("sent", "pending") and a.kind != "tried_calling" for a in recent_alerts):
                return skip(f"already alerted within {cooldown_days} days")

        picks = self._picks(phone, wishes, recent, seen, inventory, now, number_id=eff_num)
        if not picks:
            return
        if self._unanswered(phone, customer, number_id=eff_num) >= self.rules.max_unanswered:
            return skip(f"{self.rules.max_unanswered} alerts with no reply")
        day = ist_today(self.clock).isoformat()
        if not report.dry_run:
            if self.repo.get_counter(cid, f"alert_msgs:{phone}", day) >= self.rules.per_customer_daily:
                return skip("already alerted today")
            if not self.repo.increment_counter(cid, "alert_sends", day, cap=self.rules.global_daily_cap):
                report.deferred = f"daily cap of {self.rules.global_daily_cap} alerts reached"
                return skip("daily cap reached")
            self.repo.increment_counter(cid, f"alert_msgs:{phone}", day)

        batch = new_id()
        claimed = [
            p for p in picks
            if (
                self.repo.claim_conversation_alert(AlertLog(cid, phone, p.car.id, p.wish.key, p.fit, now, batch_id=batch, number_id=eff_num))
                if v6
                else self.repo.claim_alert(AlertLog(cid, phone, p.car.id, p.wish.key, p.fit, now, batch_id=batch))
            )
        ]
        if not claimed:
            return skip("already alerted (another run)")
        ids = [p.car.id for p in claimed]
        lines = [car_line(p.car, p.fit, p.wish.want) for p in claimed]
        if report.dry_run:
            for car_id in ids:
                if v6:
                    self.repo.mark_conversation_alert(cid, eff_num, phone, car_id, "dry_run", at=now)
                else:
                    self.repo.mark_alert(cid, phone, car_id, "dry_run", at=now)
            report.lines.append(f"{who}: would send {len(ids)} car(s): {', '.join(ids)}")
            return
        self._send(customer, claimed, lines, batch, now, report, number_id=eff_num)

    def _picks(self, phone: str, wishes: list[Wish], recent: list[Car], seen: dict[str, datetime],
               inventory: InventoryAdapter, now: datetime, *, number_id: str = "") -> list[Pick]:
        """Best cars for this customer (exact first), at most one near match, still available."""
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()
        already = (
            self.repo.alerted_car_ids_for_number(self.config.client_id, phone, number_id)
            if v6
            else self.repo.alerted_car_ids(self.config.client_id, phone)
        )
        near_allowed = not self._near_recently(phone, now, number_id=number_id)
        best: dict[str, Pick] = {}
        for wish in wishes:
            for car in recent:
                if car.id in already or seen.get(car.id, SEEDED_AT) <= wish.since:
                    continue
                fit = match_car(car, wish.want, self.aliases, self.rules.near_match)
                if fit is None or (fit == "near" and not near_allowed):
                    continue
                if car.id not in best or (fit == "match" and best[car.id].fit == "near"):
                    best[car.id] = Pick(car, fit, wish)
        chosen: list[Pick] = []
        for pick in sorted(best.values(), key=lambda p: rank_key(p.car, p.fit, p.wish.want)):
            if pick.fit == "near" and any(c.fit == "near" for c in chosen):
                continue
            try:
                fresh = inventory.get_car(pick.car.id)  # re-check right before sending
            except InventoryError:
                fresh = None
            if fresh is not None and fresh.is_available:
                chosen.append(Pick(fresh, pick.fit, pick.wish))
            if len(chosen) == self.rules.max_cars_per_message:
                break
        return chosen

    def _unanswered(self, phone: str, customer: Customer, *, number_id: str = "") -> int:
        """Alert messages sent since the customer last wrote to us."""
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()
        alerts = (
            self.repo.list_conversation_alerts(self.config.client_id, phone=phone, number_id=number_id, since=customer.last_inbound_at)
            if v6
            else self.repo.list_alerts(self.config.client_id, phone=phone, since=customer.last_inbound_at)
        )
        return len({a.batch_id for a in alerts if a.status == "sent" and a.kind != "tried_calling"})

    def _near_recently(self, phone: str, now: datetime, *, number_id: str = "") -> bool:
        since = now - timedelta(days=self.rules.near_match.max_per_days)
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()
        alerts = (
            self.repo.list_conversation_alerts(self.config.client_id, phone=phone, number_id=number_id, since=since)
            if v6
            else self.repo.list_alerts(self.config.client_id, phone=phone, since=since)
        )
        return any(a.kind == "near" and a.status == "sent" for a in alerts)

    # ------------------------------------------------------------------ sending

    def _send(self, customer: Customer, picks: list[Pick], lines: list[str], batch: str, now: datetime,
              report: AlertReport, *, number_id: str = "") -> None:
        cid, phone, who = self.config.client_id, customer.phone, mask_phone(customer.phone)
        ids = [p.car.id for p in picks]
        v6 = hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema()

        def fail(reason: str) -> None:
            for car_id in ids:
                if v6:
                    self.repo.mark_conversation_alert(cid, number_id, phone, car_id, "failed", at=now, reason=reason[:300])
                else:
                    self.repo.mark_alert(cid, phone, car_id, "failed", at=now, reason=reason[:300])
            report.failed += 1
            report.lines.append(f"{who}: FAILED ({reason[:120]})")
            log.error("Alert to %s failed: %s", who, reason)

        template = self.config.whatsapp.templates.get(f"car_alert_{len(picks)}")
        if not template:
            return fail(f"no car_alert_{len(picks)} template configured")
        header = None
        if len(picks) == 1:  # tc_car_alert_1 has a photo header
            photos = self._photos()
            if photos is None:
                return fail("photo header needed but ffmpeg is not available")
            try:
                with self._use_whatsapp(number_id):
                    header = photos.media_id(picks[0].car)
            except (ImageError, WhatsAppError) as exc:
                return fail(f"photo header: {exc}")
        language = self.config.whatsapp.template_languages.get(customer.language, "en")
        try:
            with self._use_whatsapp(number_id):
                wamid = self.whatsapp.send_template(phone, template, language, lines, header_image_id=header)
        except WhatsAppError as exc:
            return fail(str(exc))

        for car_id in ids:
            if v6:
                self.repo.mark_conversation_alert(cid, number_id, phone, car_id, "sent", at=now, wa_message_id=wamid)
            else:
                self.repo.mark_alert(cid, phone, car_id, "sent", at=now, wa_message_id=wamid)
        # Stored like a reply, so if the customer answers, the agent sees which cars were offered.
        text = "\n".join([f"[Stock alert] {ALERT_INTRO[len(lines)]}", *(f"{i}. {line}" for i, line in
                                                                          enumerate(lines, 1))])
        meta: dict[str, object] = {"template": template, "cars": ids}
        if number_id:
            meta["number_id"] = number_id
        self.repo.add_message(Message(cid, phone, "out", text, now, source="template", id=wamid, alert_id=batch,
                                      meta=meta, status="sent", wa_id=wamid, sender="system", number_id=number_id))
        for pick in picks:
            if pick.wish.lead and pick.wish.lead.status == "active":
                pick.wish.lead.status, pick.wish.lead.updated_at = "notified", now
                self.repo.update_lead(pick.wish.lead)
        report.sent += 1
        report.lines.append(f"{who}: SENT {template} with {', '.join(ids)}")
        log.info("Alert %s sent to %s: %s", template, who, ", ".join(ids))
