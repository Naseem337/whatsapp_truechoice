"""What the dashboard shows and what a salesman may do. No web code here, so it is easy to test.

Rules (user, 2026-10-31):
- Leads are shared (user, 2026-11-01): every salesman and the manager sees all leads and can call any of them.
  There is no lead assignment. "Call now" opens the phone's dialer; every call is logged with who made it.
- After a call the salesman can change hot/warm/cold by hand (the bot then never changes it), move the
  stage (contacted, follow-up, visit booked, sold, lost), set a follow-up day and save a comment.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from app.alerts.matcher import match_car, wish_from_requirement
from app.core.clock import IST, Clock, next_call_window, to_ist
from app.core.client_config import ClientConfig
from app.core.phone import mask_phone, try_normalize_phone
from app.dashboard.auth import ADMIN_USERNAME, hash_pin
from app.dashboard.authz import CANONICAL_ROLES, AuthPolicy, normalize_role
from app.inventory.aliases import ModelAliases
from app.inventory.base import clean_plate, format_plate
from app.inventory.composite_adapter import yard_car_to_car
from app.storage.models import (CLOSED_STAGES, DEFAULT_CAPABILITIES, DEFAULT_SECTIONS, SALES_STAGES,
                                TEMPERATURES, LeadActivity, Message, Rating, StaffUser, YardCar, new_id)
from app.storage.repository import Repository

log = logging.getLogger(__name__)
TABS = ("hot", "warm", "cold", "forwarded", "followups", "closed")
REMOVED_ROLES: frozenset[str] = frozenset({"purchase_manager", "purchase_executive", "crm", "technical_staff"})
FORWARD_TYPES = ("converted", "office_visit", "follow_up")
FORWARD_LABELS = {"converted": "Converted", "office_visit": "Office visit", "follow_up": "Follow-up"}
STAGE_LABELS = {
    "new": "New",
    "contacted": "Contacted",
    "follow_up": "Follow-up",
    "waiting_for_stock": "Waiting for Stock",
    "converted": "Converted to Sales",
    "assigned": "Assigned to Executive",
    "test_drive": "Test Drive",
    "negotiation": "Negotiation",
    "finance": "Finance/Docs",
    "visit_booked": "Visit booked",
    "sold": "Sold",
    "lost": "Lost",
    "nurture": "Nurture",
}
PIPELINE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("assigned", "Assigned"),
    ("contacted", "Contacted"),
    ("test_drive", "Test Drive"),
    ("negotiation", "Negotiation"),
    ("finance", "Finance/Docs"),
    ("sold", "Sold"),
    ("lost", "Lost"),
)
PIPELINE_STAGE_MAP: dict[str, str] = {
    "assigned": "assigned",
    "converted": "assigned",
    "visit_booked": "assigned",
    "new": "assigned",
    "contacted": "contacted",
    "follow_up": "contacted",
    "waiting_for_stock": "contacted",
    "nurture": "contacted",
    "test_drive": "test_drive",
    "negotiation": "negotiation",
    "finance": "finance",
    "sold": "sold",
    "lost": "lost",
}
CONVERSATION_MESSAGES = 30


@dataclass
class Card:
    key: str
    name: str
    phone_shown: str
    temp: str
    reason: str
    stage: str
    interest: str
    showroom: str | None
    last_call_at: datetime | None
    last_at: datetime | None
    follow_up_at: datetime | None
    overdue: bool = False
    preview: str = ""
    paused: bool = False
    paused_at: datetime | None = None
    assigned_to: str | None = None
    assigned_name: str = ""
    forwarded_at: datetime | None = None
    forwarded_by: str | None = None
    forwarded_by_name: str = ""
    forward_note: str = ""
    forward_type: str = ""
    accepted_by: str | None = None
    accepted_by_name: str = ""
    accepted_at: datetime | None = None
    sla_breach: str = ""
    days_in_stage: int = 0
    stale: bool = False
    call_attempts: int = 0
    next_retry_at: datetime | None = None
    retry_due: bool = False
    retry_overdue: bool = False
    retry_max_attempts: int = 3


@dataclass
class Detail:
    card: Card
    messages: list[Message] = field(default_factory=list)
    activity: list[LeadActivity] = field(default_factory=list)
    can_call: bool = False
    last_call_by: str = ""
    phone: str = ""  # real number: only given to the call page


@dataclass
class TeamRow:
    user: StaffUser
    called_today: int = 0
    last_at: datetime | None = None


class DashboardError(Exception):
    """A refused action, with a message safe to show the salesman."""


_SALES_PIPELINE_STAGES = frozenset({
    "converted", "assigned", "test_drive", "negotiation", "finance", "visit_booked", "sold", "lost",
})
_MARKETING_ONLY_STAGES = frozenset({"new", "follow_up", "waiting_for_stock", "nurture"})


def _in_sales_pipeline(r: Rating) -> bool:
    """Return True if a lead has been converted/forwarded to sales."""
    return bool(
        r.accepted_by
        or r.assigned_to
        or r.forwarded_at
        or r.stage in _SALES_PIPELINE_STAGES
    )


class DashboardService:
    def __init__(self, config: ClientConfig, repo: Repository, clock: Clock, secret: str) -> None:
        self.config, self.repo, self.clock, self._secret = config, repo, clock, secret
        self.cid = config.client_id
        set_key_fn = getattr(self.repo, "set_lead_key_fn", None)
        if set_key_fn is not None:
            set_key_fn(self.key)
        backfill = getattr(self.repo, "backfill_rating_keys", None)
        if backfill is not None:
            sig = hmac.new(self._secret.encode(), b"lead_key_sig", hashlib.sha256).hexdigest()[:16]
            legacy_sig = hashlib.sha256(self._secret.encode()).hexdigest()[:12]
            get_set = getattr(self.repo, "get_setting", None)
            set_set = getattr(self.repo, "set_setting", None)
            stored_sig = get_set(self.cid, "lead_key_sig") if get_set else None
            if stored_sig == sig:
                backfill(self.cid, self.key, recompute=False)
            elif stored_sig == legacy_sig:
                backfill(self.cid, self.key, recompute=False)
                if set_set:
                    set_set(self.cid, "lead_key_sig", sig, self.clock.now())
            else:
                backfill(self.cid, self.key, recompute=bool(stored_sig))
                if set_set:
                    set_set(self.cid, "lead_key_sig", sig, self.clock.now())
        mig_fn = getattr(self.repo, "migrate_removed_roles", None)
        get_set = getattr(self.repo, "get_setting", None)
        set_set = getattr(self.repo, "set_setting", None)
        if mig_fn is not None and get_set is not None and not get_set(self.cid, "role_cleanup_v1"):
            report = mig_fn(self.cid, REMOVED_ROLES, target_role="marketing_manager")
            if set_set:
                set_set(self.cid, "role_cleanup_v1", "1", self.clock.now())
            if report.get("deactivated_users") or report.get("reassigned_leads"):
                log.warning(
                    "Role cleanup migration for %s: reassigned %d CRM lead(s) to %s; deactivated %s",
                    self.cid, report["reassigned_leads"], report["reassigned_to"], report["deactivated_users"],
                )

    # ------------------------------------------------------------------ users

    def user(self, username: str | None, admin_name: str = "Admin") -> StaffUser | None:
        if username == ADMIN_USERNAME:
            return StaffUser(self.cid, ADMIN_USERNAME, admin_name, self.clock.now(), role="admin")
        user = self.repo.get_staff(self.cid, username) if username else None
        return user if user and user.active else None

    # ------------------------------------------------------------------ keys (the phone never goes in a URL)

    def key(self, phone: str) -> str:
        return hmac.new(self._secret.encode(), phone.encode(), hashlib.sha256).hexdigest()[:16]

    def _rating_for(self, key: str) -> Rating | None:
        by_key = getattr(self.repo, "get_rating_by_key", None)
        if by_key is not None:
            return by_key(self.cid, key)
        return next((r for r in self.repo.list_ratings(self.cid) if self.key(r.phone) == key), None)

    def _save_rating(self, r: Rating) -> None:
        if not r.lead_key:
            r.lead_key = self.key(r.phone)
        self.repo.save_rating(r)

    @staticmethod
    def _visible(user: StaffUser, r: Rating) -> bool:
        if not user.active:
            return False
        role = normalize_role(user.role)
        if role == "admin":
            return True
        if role == "marketing_manager":
            return r.forwarded_by == user.username or (not r.forwarded_by and not r.assigned_to)
        if role == "branch_manager":
            if getattr(user, "requires_branch_assignment", False):
                return False
            branches = set(user.assigned_branches) | ({user.showroom} if user.showroom else set())
            if not branches:
                return False
            return r.showroom in branches
        if role == "sales_executive":
            return r.assigned_to == user.username
        return False

    @staticmethod
    def _sla_breach(r: Rating, now: datetime) -> str:
        if r.stage in CLOSED_STAGES:
            return ""
        if r.forwarded_at and not r.assigned_to and now - r.forwarded_at > timedelta(hours=4):
            return "Unassigned > 4h"
        if not r.last_call_at:
            age = now - r.created_at
            if r.temp == "hot":
                if age > timedelta(hours=1):
                    return "HOT > 1h (Boss alert)"
                if age > timedelta(minutes=15):
                    return "HOT > 15m"
            elif r.temp == "warm" and age > timedelta(hours=2):
                return "WARM > 2h"
            elif r.temp == "cold" and age > timedelta(hours=24):
                return "COLD > 24h"
        return ""

    # ------------------------------------------------------------------ lists

    def _card(
        self,
        user: StaffUser,
        r: Rating,
        today,
        *,
        customer=None,
        enquiries=None,
        lead=None,
        reqs=None,
        recent=None,
        staff_names: dict[str, str] | None = None,
        prefetched: bool = False,
    ) -> Card:
        if not prefetched:
            customer = self.repo.get_customer(self.cid, r.phone)
            enquiries = self.repo.list_enquiries(self.cid, limit=10, phone=r.phone)
            lead = self.repo.find_open_lead(self.cid, r.phone)
            reqs = None if (enquiries and enquiries[0].interest) or lead else self.repo.list_requirements(self.cid, "active", r.phone)
            recent = self.repo.list_messages(self.cid, r.phone, 1)
        mine = enquiries or []
        name = (customer.name if customer else None) or (mine[0].name if mine and mine[0].name else None) \
            or (lead.name if lead else None) or "Customer"
        interest = ""
        if mine and mine[0].interest:
            interest = mine[0].interest + (f", budget ₹{mine[0].budget:,}" if mine[0].budget else "")
        elif lead:
            interest = lead.requirement.summary()
        else:
            if reqs:
                q = reqs[0]
                interest = " ".join(str(x) for x in [q.make, q.model, q.fuel] if x) or (q.notes or "")
                if q.budget_max:
                    interest += f", up to ₹{q.budget_max:,}"
        last = max([t for t in (customer.last_inbound_at if customer else None, r.updated_at, r.created_at) if t],
                   default=None)
        due = to_ist(r.follow_up_at).date() if r.follow_up_at else None
        shown = r.phone if self._visible(user, r) else mask_phone(r.phone)
        preview = " ".join((recent[0].text or "").split())[:90] if recent else ""
        if staff_names is None:
            staff_names = {u.username: u.name for u in self.repo.list_staff(self.cid, active_only=False)}
        assigned_name = staff_names.get(r.assigned_to, r.assigned_to or "") if r.assigned_to else ""
        forwarded_by_name = staff_names.get(r.forwarded_by, r.forwarded_by or "") if r.forwarded_by else ""
        accepted_by_name = staff_names.get(r.accepted_by, r.accepted_by or "") if r.accepted_by else ""
        now = self.clock.now()
        sla_breach = self._sla_breach(r, now)
        stage_ts = r.updated_at or r.created_at
        days_in_stage = max(0, (now - stage_ts).days)
        stale = days_in_stage >= 3 and r.stage not in CLOSED_STAGES
        retry_due = bool(r.next_retry_at and r.next_retry_at <= now and r.stage not in CLOSED_STAGES and r.stage != "nurture")
        retry_overdue = bool(r.next_retry_at and r.next_retry_at < now and r.stage not in CLOSED_STAGES and r.stage != "nurture")
        return Card(self.key(r.phone), name, shown, r.temp, r.reason, r.stage, interest.strip(", "), r.showroom,
                    r.last_call_at, last, r.follow_up_at,
                    overdue=bool(due and due < today and r.stage not in CLOSED_STAGES), preview=preview,
                    paused=bool(customer and customer.bot_paused), paused_at=customer.paused_at if customer else None,
                    assigned_to=r.assigned_to, assigned_name=assigned_name,
                    forwarded_at=r.forwarded_at, forwarded_by=r.forwarded_by,
                    forwarded_by_name=forwarded_by_name, forward_note=r.forward_note,
                    forward_type=r.forward_type, accepted_by=r.accepted_by,
                    accepted_by_name=accepted_by_name, accepted_at=r.accepted_at,
                    sla_breach=sla_breach, days_in_stage=days_in_stage, stale=stale,
                    call_attempts=r.call_attempts, next_retry_at=r.next_retry_at,
                    retry_due=retry_due, retry_overdue=retry_overdue,
                    retry_max_attempts=self.config.leads.retry_max_attempts)

    def _cards_bulk(self, user: StaffUser, ratings: list[Rating], today) -> list[Card]:
        if not ratings:
            return []
        phones = [r.phone for r in ratings]
        customers = self.repo.list_customers_by_phones(self.cid, phones)
        enquiries_by_phone: dict[str, list] = {}
        for enq in self.repo.list_enquiries(self.cid, limit=500):
            enquiries_by_phone.setdefault(enq.phone, []).append(enq)
        open_leads = self.repo.list_open_leads_by_phones(self.cid, phones)
        need_reqs = [
            p for p in phones
            if not (enquiries_by_phone.get(p) and enquiries_by_phone[p][0].interest) and p not in open_leads
        ]
        reqs_by_phone = self.repo.list_active_requirements_by_phones(self.cid, need_reqs) if need_reqs else {}
        latest_msgs = self.repo.list_latest_messages_by_phones(self.cid, phones)
        staff_names = {u.username: u.name for u in self.repo.list_staff(self.cid, active_only=False)}
        return [
            self._card(
                user, r, today,
                customer=customers.get(r.phone),
                enquiries=enquiries_by_phone.get(r.phone, []),
                lead=open_leads.get(r.phone),
                reqs=reqs_by_phone.get(r.phone, []),
                recent=[latest_msgs[r.phone]] if r.phone in latest_msgs else [],
                staff_names=staff_names,
                prefetched=True,
            )
            for r in ratings
        ]

    def _groups(self, user: StaffUser):
        today = to_ist(self.clock.now()).date()
        visible = [r for r in self.repo.list_ratings(self.cid) if self._visible(user, r)]
        open_ = [r for r in visible if r.stage not in CLOSED_STAGES and r.stage != "nurture"]

        def due(r: Rating) -> bool:
            return bool(r.follow_up_at and to_ist(r.follow_up_at).date() <= today)

        manager_usernames = {
            u.username for u in self.repo.list_staff(self.cid, active_only=False)
            if normalize_role(u.role) in ("branch_manager", "admin")
        }
        groups = {
            "hot": [r for r in open_ if r.temp == "hot"],
            "warm": [r for r in open_ if r.temp == "warm"],
            "cold": [r for r in open_ if r.temp == "cold"],
            "forwarded": [
                r for r in open_
                if (r.forwarded_at is not None and (not r.assigned_to or r.assigned_to in manager_usernames))
                or (r.assigned_to in manager_usernames)
            ],
            "followups": sorted([r for r in open_ if due(r)], key=lambda r: r.follow_up_at),
            "closed": [r for r in visible if r.stage in CLOSED_STAGES],
        }
        return groups, visible, today

    @staticmethod
    def _counts(groups: dict[str, list[Rating]], today) -> dict[str, int]:
        counts = {name: len(items) for name, items in groups.items()}
        counts["overdue"] = sum(1 for r in groups["followups"] if to_ist(r.follow_up_at).date() < today)
        return counts

    def _sql_scope(self, user: StaffUser) -> dict:
        today = to_ist(self.clock.now()).date()
        today_start_ist = datetime(today.year, today.month, today.day, 0, 0, 0, tzinfo=IST)
        tomorrow_start_ist = today_start_ist + timedelta(days=1)
        managers = tuple(
            u.username for u in self.repo.list_staff(self.cid, active_only=False)
            if normalize_role(u.role) in ("branch_manager", "admin")
        )
        role = normalize_role(user.role)
        vis_assigned = user.username if role == "sales_executive" else None
        vis_branches = None
        vis_user = None
        if not user.active or role not in CANONICAL_ROLES:
            vis_branches = ()
        elif role == "branch_manager":
            if getattr(user, "requires_branch_assignment", False):
                vis_branches = ()
            else:
                vis_branches = tuple(sorted(set(user.assigned_branches) | ({user.showroom} if user.showroom else set())))
            vis_user = user.username
        return {
            "today": today,
            "today_start_utc_iso": today_start_ist.astimezone(timezone.utc).isoformat(),
            "tomorrow_start_utc_iso": tomorrow_start_ist.astimezone(timezone.utc).isoformat(),
            "manager_usernames": managers,
            "visible_assigned": vis_assigned,
            "visible_branches": vis_branches,
            "visible_user": vis_user,
        }

    def sidebar_counts(self, user: StaffUser) -> dict[str, int]:
        """Lightweight counts for the navigation sidebar using SQL aggregate queries."""
        counts_fn = getattr(self.repo, "rating_board_counts", None)
        if counts_fn is not None:
            sc = self._sql_scope(user)
            return counts_fn(
                self.cid,
                today_start_utc_iso=sc["today_start_utc_iso"],
                tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                manager_usernames=sc["manager_usernames"],
                visible_assigned=sc["visible_assigned"],
                visible_branches=sc["visible_branches"],
                visible_user=sc["visible_user"],
            )
        groups, _, today = self._groups(user)
        return self._counts(groups, today)

    def board(self, user: StaffUser, tab: str, showroom: str = "", assigned_to: str = "",
              forward_type: str = "") -> tuple[list[Card], dict[str, int]]:
        groups, _, today = self._groups(user)
        counts = self._counts(groups, today)
        rows = groups.get(tab, groups["hot"])
        if showroom:
            rows = [r for r in rows if r.showroom == showroom]
        if assigned_to == "me":
            rows = [r for r in rows if r.assigned_to == user.username]
        if forward_type in FORWARD_TYPES:
            rows = [r for r in rows if r.forward_type == forward_type]
        return self._cards_bulk(user, rows[:100], today), counts

    def board_page(
        self, user: StaffUser, tab: str, showroom: str = "", page: int = 1, page_size: int = 12,
        assigned_to: str = "", forward_type: str = "", q: str = "",
    ) -> tuple[list[Card], int, int, int, dict[str, int], list[str]]:
        """Paginate ratings in SQL before fetching customer/enquiry/message details for only the visible page."""
        counts_fn = getattr(self.repo, "rating_board_counts", None)
        page_fn = getattr(self.repo, "list_ratings_page", None)
        if counts_fn is not None and page_fn is not None:
            sc = self._sql_scope(user)
            counts = counts_fn(
                self.cid,
                today_start_utc_iso=sc["today_start_utc_iso"],
                tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                manager_usernames=sc["manager_usernames"],
                visible_assigned=sc["visible_assigned"],
                visible_branches=sc["visible_branches"],
                visible_user=sc["visible_user"],
            )
            eff_tab = tab if tab in TABS else "hot"
            eff_assigned = user.username if assigned_to == "me" else assigned_to
            eff_ftype = forward_type if forward_type in FORWARD_TYPES else ""
            # First query with requested page offset; clamp if page exceeds total
            req_page = max(page, 1)
            page_rows, total, db_rooms = page_fn(
                self.cid,
                tab=eff_tab,
                showroom=showroom,
                assigned_to=eff_assigned,
                forward_type=eff_ftype,
                q=q,
                limit=page_size,
                offset=(req_page - 1) * page_size,
                tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                manager_usernames=sc["manager_usernames"],
                visible_assigned=sc["visible_assigned"],
                visible_branches=sc["visible_branches"],
                visible_user=sc["visible_user"],
                now_iso=self.clock.now().isoformat(),
            )
            pages = max(1, -(-total // page_size))
            clamped_page = min(req_page, pages)
            if clamped_page != req_page:
                page_rows, total, db_rooms = page_fn(
                    self.cid,
                    tab=eff_tab,
                    showroom=showroom,
                    assigned_to=eff_assigned,
                    forward_type=eff_ftype,
                    q=q,
                    limit=page_size,
                    offset=(clamped_page - 1) * page_size,
                    tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                    manager_usernames=sc["manager_usernames"],
                    visible_assigned=sc["visible_assigned"],
                    visible_branches=sc["visible_branches"],
                    visible_user=sc["visible_user"],
                    now_iso=self.clock.now().isoformat(),
                )
            rooms = sorted(set(db_rooms) | set(self.config.organization.branch_names()))
            return self._cards_bulk(user, page_rows, sc["today"]), total, clamped_page, pages, counts, rooms

        groups, visible, today = self._groups(user)
        counts = self._counts(groups, today)
        rows = groups.get(tab, groups["hot"])
        if showroom:
            rows = [r for r in rows if r.showroom == showroom]
        if assigned_to == "me":
            rows = [r for r in rows if r.assigned_to == user.username]
        if forward_type in FORWARD_TYPES:
            rows = [r for r in rows if r.forward_type == forward_type]
        total = min(len(rows), 100)
        pages = max(1, -(-total // page_size))
        page = min(max(page, 1), pages)
        page_rows = rows[:100][(page - 1) * page_size:page * page_size]
        rooms = sorted({r.showroom for r in visible if r.showroom} | set(self.config.organization.branch_names()))
        return self._cards_bulk(user, page_rows, today), total, page, pages, counts, rooms

    def _team_rows(self) -> list[TeamRow]:
        now = self.clock.now()
        ist_now = to_ist(now)
        today_start_ist = ist_now.replace(hour=0, minute=0, second=0, microsecond=0)
        calls: dict[str, list] = {}
        for a in self.repo.list_activity_by_kind(self.cid, "call", today_start_ist):
            if to_ist(a.created_at).date() == ist_now.date():
                calls.setdefault(a.by, []).append(a.created_at)
        rows = []
        for u in self.repo.list_staff(self.cid, active_only=False):
            if u.role == "admin":
                continue
            mine = calls.get(u.username, [])
            rows.append(TeamRow(u, called_today=len(mine), last_at=max(mine, default=None)))
        return rows

    def overview(self, user: StaffUser) -> dict:
        data = self._overview(user)
        data["daily_new"] = self.new_leads_by_day(user)
        return data

    def new_leads_by_day(self, user: StaffUser, days: int = 14) -> list[tuple[date, int]]:
        """New leads per IST day for the last `days` days (today last), only leads this user may see.
        The home page's column chart (user, 2026-12-25)."""
        _, visible, today = self._groups(user)
        first = today - timedelta(days=days - 1)
        per_day = {first + timedelta(days=i): 0 for i in range(days)}
        for r in visible:
            day = to_ist(r.created_at).date()
            if day in per_day:
                per_day[day] += 1
        return list(per_day.items())

    def _overview(self, user: StaffUser) -> dict:
        """Everything the home page shows. Uses SQL aggregate & paged queries when available."""
        counts_fn = getattr(self.repo, "rating_board_counts", None)
        page_fn = getattr(self.repo, "list_ratings_page", None)
        ov_fn = getattr(self.repo, "rating_overview_stats", None)
        if counts_fn is not None and page_fn is not None and ov_fn is not None:
            sc = self._sql_scope(user)
            today = sc["today"]
            now = self.clock.now()
            counts = counts_fn(
                self.cid,
                today_start_utc_iso=sc["today_start_utc_iso"],
                tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                manager_usernames=sc["manager_usernames"],
                visible_assigned=sc["visible_assigned"],
                visible_branches=sc["visible_branches"],
                visible_user=sc["visible_user"],
            )
            month_start_ist = datetime(today.year, today.month, 1, 0, 0, 0, tzinfo=IST)
            ov = ov_fn(
                self.cid,
                today_start_utc_iso=sc["today_start_utc_iso"],
                month_start_utc_iso=month_start_ist.astimezone(timezone.utc).isoformat(),
                hot_15m_iso=(now - timedelta(minutes=15)).astimezone(timezone.utc).isoformat(),
                warm_2h_iso=(now - timedelta(hours=2)).astimezone(timezone.utc).isoformat(),
                cold_24h_iso=(now - timedelta(hours=24)).astimezone(timezone.utc).isoformat(),
                fwd_4h_iso=(now - timedelta(hours=4)).astimezone(timezone.utc).isoformat(),
                visible_assigned=sc["visible_assigned"],
                visible_branches=sc["visible_branches"],
                visible_user=sc["visible_user"],
            )
            counts["new_today"] = ov["new_today"]
            counts["hot_today"] = ov["hot_today"]
            counts["open"] = counts["hot"] + counts["warm"] + counts["cold"]
            counts["called_today"] = ov["called_today"]
            counts["sold_month"] = ov["sold_month"]
            fups, _, _ = page_fn(
                self.cid, tab="followups", limit=6, offset=0,
                tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                manager_usernames=sc["manager_usernames"],
                visible_assigned=sc["visible_assigned"],
                visible_branches=sc["visible_branches"],
                visible_user=sc["visible_user"],
            )
            hots, _, _ = page_fn(
                self.cid, tab="hot", limit=6, offset=0,
                tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                manager_usernames=sc["manager_usernames"],
                visible_assigned=sc["visible_assigned"],
                visible_branches=sc["visible_branches"],
                visible_user=sc["visible_user"],
            )
            urgent: list[Rating] = list(fups)
            seen_u = {r.phone for r in urgent}
            for r in hots:
                if r.phone not in seen_u:
                    urgent.append(r)
                    seen_u.add(r.phone)
            fwds, _, _ = page_fn(
                self.cid, tab="forwarded", limit=25, offset=0,
                tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                manager_usernames=sc["manager_usernames"],
                visible_assigned=sc["visible_assigned"],
                visible_branches=sc["visible_branches"],
                visible_user=sc["visible_user"],
            )
            can_assign = user.is_admin or user.has_capability("assign")
            data: dict = {
                "counts": counts,
                "attention": self._cards_bulk(user, urgent[:6], today),
                "forwarded": self._cards_bulk(user, fwds, today),
                "sla_alerts": self._cards_bulk(user, ov["sla_ratings"], today),
                "sla_count": ov["sla_count"],
                "can_assign": can_assign,
                "assignees": self.assignable_staff() if can_assign else [],
            }
            if user.is_admin:
                data["team"] = self._team_rows()
                data["stages"] = [(STAGE_LABELS[s], ov["stages"].get(s, 0), s) for s in SALES_STAGES]
                data["showrooms"] = ov["showrooms"]
            return data

        groups, visible, today = self._groups(user)
        counts = self._counts(groups, today)
        open_ = [r for r in visible if r.stage not in CLOSED_STAGES and r.stage != "nurture"]
        month = to_ist(self.clock.now()).strftime("%Y-%m")
        counts["new_today"] = sum(1 for r in visible if to_ist(r.created_at).date() == today)
        counts["hot_today"] = sum(1 for r in visible if r.temp == "hot" and to_ist(r.created_at).date() == today)
        counts["open"] = len(open_)
        counts["called_today"] = sum(1 for r in visible if r.last_call_at and to_ist(r.last_call_at).date() == today)
        counts["sold_month"] = sum(1 for r in visible if r.stage == "sold" and to_ist(r.updated_at).strftime("%Y-%m") == month)
        urgent: list[Rating] = []
        for r in groups["followups"] + groups["hot"]:
            if r not in urgent:
                urgent.append(r)
        can_assign = user.is_admin or user.has_capability("assign")
        now = self.clock.now()
        sla_ratings = [r for r in open_ if self._sla_breach(r, now)]
        data: dict = {
            "counts": counts,
            "attention": self._cards_bulk(user, urgent[:6], today),
            "forwarded": self._cards_bulk(user, groups["forwarded"][:25], today),
            "sla_alerts": self._cards_bulk(user, sla_ratings[:10], today),
            "sla_count": len(sla_ratings),
            "can_assign": can_assign,
            "assignees": self.assignable_staff(user) if can_assign else [],
        }
        if user.is_admin:
            data["team"] = self._team_rows()
            data["stages"] = [(STAGE_LABELS[s], sum(1 for r in visible if r.stage == s), s) for s in SALES_STAGES]
            by_room: dict[str, int] = {}
            for r in open_:
                room = r.showroom or "No showroom"
                by_room[room] = by_room.get(room, 0) + 1
            data["showrooms"] = sorted(by_room.items(), key=lambda kv: -kv[1])
        return data

    def available_sections(self) -> list[tuple[str, str]]:
        configured = [(s.key, s.label) for s in self.config.organization.sections]
        return configured or list(DEFAULT_SECTIONS)

    def available_capabilities(self) -> list[tuple[str, str]]:
        return list(DEFAULT_CAPABILITIES)

    def available_roles(self) -> list[tuple[str, str, str]]:
        """Role options loaded from client config and existing staff records."""
        configured = [(r.key, r.label, r.department) for r in self.config.organization.roles]
        seen = {k for k, _, _ in configured}
        for u in self.repo.list_staff(self.cid, active_only=False):
            if u.role and u.role not in seen and u.role != "admin" and u.role not in REMOVED_ROLES:
                seen.add(u.role)
                configured.append((u.role, u.display_role, u.department))
        return configured or [("salesman", "Sales Executive", "sales")]

    def filters(self, user: StaffUser) -> list[str]:
        """Branch choices loaded dynamically from config, ratings, and staff records."""
        configured = set(self.config.organization.branch_names())
        rooms_fn = getattr(self.repo, "list_rating_showrooms", None)
        if rooms_fn is not None:
            rating_rooms = set(rooms_fn(self.cid))
        else:
            rating_rooms = {r.showroom for r in self.repo.list_ratings(self.cid) if r.showroom}
        staff_rooms = {u.showroom for u in self.repo.list_staff(self.cid, active_only=False) if u.showroom}
        return sorted(configured | rating_rooms | staff_rooms)

    # ------------------------------------------------------------------ team & section logins

    @staticmethod
    def _admin(user: StaffUser) -> None:
        if not user.is_admin:
            raise DashboardError("Only authorized managers can manage section logins.")

    def org_summary(self):
        return self.config.organization

    def team(self, user: StaffUser) -> list[TeamRow]:
        self._admin(user)
        return self._team_rows()

    def add_salesman(
        self,
        user: StaffUser,
        username: str,
        name: str,
        pin: str,
        showroom: str,
        *,
        role: str = "salesman",
        role_label: str = "",
        department: str = "",
        reports_to: str = "",
        phone: str = "",
        assigned_branches: tuple[str, ...] | list[str] = (),
        allowed_sections: tuple[str, ...] | list[str] = (),
        capabilities: tuple[str, ...] | list[str] = (),
    ) -> None:
        self._admin(user)
        username, name, showroom = username.strip().lower(), name.strip(), showroom.strip()
        clean_role = (role or "").strip().lower()
        if clean_role == "sales_manager":
            raise DashboardError("Sales Manager role has been consolidated into Branch Manager.")
        norm = normalize_role(clean_role)
        if norm not in ("marketing_manager", "branch_manager", "sales_executive"):
            raise DashboardError("Role must be marketing_manager, branch_manager, or sales_executive.")
        role = norm
        if username == ADMIN_USERNAME or not re.fullmatch(r"[a-z0-9_.-]{2,30}", username):
            raise DashboardError("Username: 2-30 letters or digits, and not 'admin'.")
        if not name or not showroom:
            raise DashboardError("Please fill the name and branch.")
        if len(pin) < 4:
            raise DashboardError("The PIN must be at least 4 characters.")
        normalized_phone = try_normalize_phone(phone) if phone.strip() else None
        if phone.strip() and not normalized_phone:
            raise DashboardError("Please enter a valid 10-digit phone number.")
        existing = self.repo.get_staff(self.cid, username)
        if existing and existing.role == "admin":
            raise DashboardError("That username is taken.")
        role_cfg = self.config.organization.role_config(role)
        branches = tuple(b.strip() for b in assigned_branches if b and b.strip()) or (showroom,)
        raw_sections = allowed_sections or (role_cfg.sections if role_cfg else ())
        raw_caps = capabilities or (role_cfg.capabilities if role_cfg else ())
        sections = tuple(dict.fromkeys(s.strip() for s in raw_sections if s and s.strip()))
        caps = tuple(dict.fromkeys(c.strip() for c in raw_caps if c and c.strip()))
        resolved_dept = department.strip() or (role_cfg.department if role_cfg else "")
        resolved_reports_to = reports_to.strip() or (role_cfg.reports_to if role_cfg else None)
        resolved_label = role_label.strip() or (role_cfg.label if role_cfg else "")
        self.repo.save_staff(StaffUser(
            self.cid, username, name,
            existing.created_at if existing else self.clock.now(),
            role, hash_pin(pin), showroom, True,
            phone=normalized_phone,
            department=resolved_dept,
            reports_to=resolved_reports_to or None,
            assigned_branches=branches,
            role_label=resolved_label,
            allowed_sections=sections,
            capabilities=caps,
        ))

    def update_access(
        self,
        user: StaffUser,
        username: str,
        *,
        role_label: str = "",
        department: str = "",
        reports_to: str = "",
        showroom: str = "",
        phone: str = "",
        assigned_branches: tuple[str, ...] | list[str] = (),
        allowed_sections: tuple[str, ...] | list[str] = (),
        capabilities: tuple[str, ...] | list[str] = (),
    ) -> None:
        self._admin(user)
        target = self._salesman(username)
        if showroom.strip():
            target.showroom = showroom.strip()
        if phone.strip():
            normalized = try_normalize_phone(phone)
            if not normalized:
                raise DashboardError("Please enter a valid 10-digit phone number.")
            target.phone = normalized
        elif phone == "":
            target.phone = target.phone
        target.role_label = role_label.strip()
        target.department = department.strip()
        target.reports_to = reports_to.strip() or None
        if assigned_branches:
            target.assigned_branches = tuple(b.strip() for b in assigned_branches if b and b.strip())
        target.allowed_sections = tuple(dict.fromkeys(s.strip() for s in allowed_sections if s and s.strip()))
        target.capabilities = tuple(dict.fromkeys(c.strip() for c in capabilities if c and c.strip()))
        self.repo.save_staff(target)

    def update_role(self, user: StaffUser, username: str, role: str, showroom: str = "") -> None:
        self._admin(user)
        target = self._salesman(username)
        clean_role = (role or "").strip().lower()
        if clean_role == "sales_manager":
            raise DashboardError("Sales Manager role has been consolidated into Branch Manager.")
        norm_role = normalize_role(clean_role)
        if norm_role not in ("marketing_manager", "branch_manager", "sales_executive"):
            raise DashboardError("Please pick a valid role.")
        clean_role = norm_role
        role_cfg = self.config.organization.role_config(clean_role)
        target.role = clean_role
        if role_cfg:
            target.role_label = role_cfg.label
            target.department = role_cfg.department
            target.reports_to = role_cfg.reports_to or None
            target.allowed_sections = tuple(role_cfg.sections)
            target.capabilities = tuple(role_cfg.capabilities)
        if showroom.strip():
            target.showroom = showroom.strip()
            target.assigned_branches = (showroom.strip(),)
        self.repo.save_staff(target)
        if hasattr(self.repo, "bump_auth_version"):
            self.repo.bump_auth_version(self.cid, username)

    def _salesman(self, username: str) -> StaffUser:
        target = self.repo.get_staff(self.cid, username)
        if not target or target.role == "admin":
            raise DashboardError("Team member not found.")
        return target

    def set_active(self, user: StaffUser, username: str, active: bool) -> None:
        self._admin(user)
        target = self._salesman(username)
        target.active = active
        self.repo.save_staff(target)
        if hasattr(self.repo, "bump_auth_version"):
            self.repo.bump_auth_version(self.cid, username)

    def reset_pin(self, user: StaffUser, username: str, pin: str) -> None:
        self._admin(user)
        target = self._salesman(username)
        if len(pin) < 4:
            raise DashboardError("The PIN must be at least 4 characters.")
        target.pin_hash = hash_pin(pin)
        self.repo.save_staff(target)
        if hasattr(self.repo, "bump_auth_version"):
            self.repo.bump_auth_version(self.cid, username)

    # ------------------------------------------------------------------ one lead

    def detail(self, user: StaffUser, key: str) -> Detail | None:
        r = self._rating_for(key)
        if not r or not self._visible(user, r):
            return None
        today = to_ist(self.clock.now()).date()
        activity = self.repo.list_activity(self.cid, r.phone, 30)
        caller = next((a for a in activity if a.kind == "call"), None)
        return Detail(self._card(user, r, today), self.repo.list_messages(self.cid, r.phone, CONVERSATION_MESSAGES),
                      activity, can_call=r.stage not in CLOSED_STAGES, phone=r.phone,
                      last_call_by=self._name(caller.by) if caller else "")

    def set_ai_paused(self, user: StaffUser, key: str, paused: bool) -> None:
        """Pause or resume the AI for one customer. A paused chat is stored but the bot stays quiet; it resumes by
        itself after bot.auto_resume_hours, so a forgotten pause never leaves a customer unanswered for good."""
        if not user.has_capability("edit"):
            raise DashboardError("You do not have permission to change AI status.")
        r = self._owned(user, key)
        customer = self.repo.get_customer(self.cid, r.phone)
        if customer is None:
            raise DashboardError("This customer has not chatted with the bot yet.")
        if customer.bot_paused == paused:
            return
        self.repo.set_bot_paused(self.cid, r.phone, paused, at=self.clock.now(), reason="dashboard" if paused else "dashboard_resume")
        self._log(r, user, "ai", f"AI {'paused' if paused else 'resumed'} by {user.name}")

    def _name(self, username: str) -> str:
        if username == ADMIN_USERNAME:
            return "Manager"
        staff = self.repo.get_staff(self.cid, username)
        return staff.name if staff else username

    def unlock_account(self, user: StaffUser, username: str) -> None:
        self._admin(user)
        target = self._salesman(username)
        clear_fn = getattr(self.repo, "clear_login_attempts", None)
        if clear_fn is not None:
            clear_fn(target.username)

    def _owned(self, user: StaffUser, key: str) -> Rating:
        if not (user.has_section("leads") or user.has_section("calls")):
            raise DashboardError("You do not have permission to access leads.")
        r = self._rating_for(key)
        if not r or not self._visible(user, r):
            raise DashboardError("Lead not found.")
        if (
            hasattr(self.repo, "has_v2_schema")
            and self.repo.has_v2_schema()
            and normalize_role(user.role) == "sales_executive"
        ):
            emp_id = getattr(user, "employee_id", "") or ""
            exec_ids = self.repo.list_opportunity_exec_ids_for_phone(self.cid, r.phone)
            if exec_ids and not any(emp_id and eid == emp_id for eid in exec_ids):
                raise DashboardError("Lead not found.")
        return r

    def _log(self, r: Rating, user: StaffUser, kind: str, text: str) -> None:
        self.repo.add_activity(LeadActivity(self.cid, r.phone, kind, user.username, self.clock.now(), text))

    def start_call(self, user: StaffUser, key: str) -> str:
        """Log the call and return the number for the phone's dialer."""
        if not user.has_section("calls") or not user.has_capability("call"):
            raise DashboardError("You do not have permission to make calls.")
        r = self._owned(user, key)
        if r.stage in CLOSED_STAGES:
            raise DashboardError("This lead is closed.")
        now = self.clock.now()
        r.last_call_at, r.updated_at = now, now
        if r.stage == "new":
            r.stage = "contacted"
        self._save_rating(r)
        meta_parts = [p for p in (user.display_role, user.department) if p]
        suffix = f" ({' · '.join(meta_parts)})" if meta_parts and user.role != "salesman" else ""
        self._log(r, user, "call", f"Called by {user.name}{suffix}")
        return r.phone

    def update(self, user: StaffUser, key: str, *, temp: str | None, stage: str | None, comment: str,
               follow_up: str | None, call_outcome: str | None = None) -> Rating:
        if not user.has_capability("edit"):
            raise DashboardError("You do not have permission to edit leads.")
        r = self._owned(user, key)
        now, notes = self.clock.now(), []
        clean_outcome = (call_outcome or "").strip().lower()
        no_answer_labels = {
            "no_answer": "No answer",
            "busy": "Busy",
            "switched_off": "Switched off",
        }
        if clean_outcome in no_answer_labels:
            max_attempts = self.config.leads.retry_max_attempts
            r.call_attempts += 1
            r.last_call_at = now
            label = no_answer_labels[clean_outcome]
            if r.call_attempts >= max_attempts:
                r.stage = "nurture"
                r.next_retry_at = None
                r.follow_up_at = None
                notes.append((
                    "call",
                    f"Call outcome: {label} (Attempt {r.call_attempts} of {max_attempts}) — moved to Nurture (removed from call queue)",
                ))
            else:
                ch = self.config.leads.call_hours
                retry_at = next_call_window(
                    now + timedelta(hours=self.config.leads.retry_delay_hours),
                    ch.start, ch.end, ch.timezone, ch.weekday_nums(), ch.holidays,
                )
                r.next_retry_at = retry_at
                manual_fu = self._follow_up(follow_up) if follow_up else None
                earlier_manual = (
                    manual_fu if (manual_fu is not None and manual_fu < retry_at)
                    else (r.follow_up_at if (r.follow_up_at is not None and r.follow_up_at < retry_at) else None)
                )
                r.follow_up_at = earlier_manual if earlier_manual is not None else retry_at
                notes.append((
                    "call",
                    f"Call outcome: {label} (Attempt {r.call_attempts} of {max_attempts}) — retry scheduled at {to_ist(retry_at).strftime('%d %b %H:%M')}",
                ))
        elif clean_outcome:
            r.call_attempts = 0
            r.next_retry_at = None
            r.last_call_at = now
            notes.append(("call", f"Call outcome: {clean_outcome.replace('_', ' ').title()} — attempt counter reset"))
        if temp and temp != r.temp:
            if user.role == "sales_executive":
                raise DashboardError("Sales Executives cannot change lead temperature.")
            if temp not in TEMPERATURES:
                raise DashboardError("Unknown rating.")
            notes.append(("rating", f"{r.temp.title()} → {temp.title()}"))
            r.temp, r.source, r.updated_by = temp, "salesman", user.username
        if stage and stage != r.stage and clean_outcome not in no_answer_labels:
            if stage not in SALES_STAGES:
                raise DashboardError("Unknown stage.")
            notes.append(("stage", f"{STAGE_LABELS[r.stage]} → {STAGE_LABELS[stage]}"))
            r.stage = stage
        if r.stage in CLOSED_STAGES or r.stage == "nurture":
            r.follow_up_at = None
            if r.stage == "nurture":
                r.next_retry_at = None
        elif follow_up is not None and clean_outcome not in no_answer_labels:
            when = self._follow_up(follow_up)
            if when != r.follow_up_at:
                notes.append(("follow_up", "Follow-up " + (to_ist(when).strftime("%d %b") if when else "cleared")))
                r.follow_up_at = when
        comment = comment.strip()[:1000]
        if comment:
            notes.append(("note", comment))
        if not notes:
            return r
        r.updated_at = now
        self._save_rating(r)
        for kind, text in notes:
            self._log(r, user, kind, text)
        return r

    def auto_assign_enabled(self) -> bool:
        return self.repo.get_setting(self.cid, "auto_assign_leads") == "1"

    def set_auto_assign(self, user: StaffUser, enabled: bool) -> bool:
        self._admin(user)
        self.repo.set_setting(self.cid, "auto_assign_leads", "1" if enabled else "0", self.clock.now())
        return enabled

    def assignable_staff(self, user: StaffUser | None = None) -> list[StaffUser]:
        staff = [
            u for u in self.repo.list_staff(self.cid, active_only=True)
            if u.has_section("leads") and (u.department == "sales" or u.role in ("salesman", "sales_executive", "branch_manager"))
        ]
        if user is not None and user.role == "branch_manager":
            branches = set(user.assigned_branches) | ({user.showroom} if user.showroom else set())
            staff = [
                u for u in staff
                if u.showroom in branches or any(b in branches for b in u.assigned_branches)
            ]
        staff.sort(key=lambda u: (0 if u.role in ("sales_executive", "salesman") else 1, u.name))
        return staff

    def accept_ownership(self, user: StaffUser, key: str) -> None:
        if not user.is_admin and not user.has_capability("assign"):
            raise DashboardError("Only Sales Manager or Branch Manager can accept ownership.")
        r = self._owned(user, key)
        now = self.clock.now()
        r.accepted_by = user.username
        r.accepted_at = now
        if r.stage in ("new", "contacted", "visit_booked"):
            old_stage = r.stage
            r.stage = "converted"
            self._log(r, user, "stage", f"{STAGE_LABELS.get(old_stage, old_stage)} → {STAGE_LABELS['converted']}")
        r.updated_at = now
        self._save_rating(r)
        self._log(r, user, "assign", f"Ownership accepted by {user.name}")

    def assign_lead(self, user: StaffUser, key: str, target_username: str | None) -> StaffUser | None:
        if not user.is_admin and not user.has_capability("assign"):
            raise DashboardError("Only Sales Manager or Admin can assign leads to executives.")
        r = self._owned(user, key)
        now = self.clock.now()
        clean = (target_username or "").strip()
        if not clean:
            r.assigned_to = None
            r.updated_at = now
            self._save_rating(r)
            self._log(r, user, "assign", f"Unassigned by {user.name}")
            return None
        target = self.repo.get_staff(self.cid, clean)
        if not target or not target.active:
            raise DashboardError("Selected staff member was not found or is inactive.")
        if user.role == "branch_manager":
            branches = set(user.assigned_branches) | ({user.showroom} if user.showroom else set())
            target_branches = set(target.assigned_branches) | ({target.showroom} if target.showroom else set())
            if not (branches & target_branches):
                raise DashboardError("Branch Managers can only assign leads within their own branch.")
        r.assigned_to = target.username
        if not r.accepted_by:
            r.accepted_by = user.username
            r.accepted_at = now
        if target.role in ("sales_executive", "salesman") and r.stage in ("new", "contacted", "converted", "visit_booked"):
            old_stage = r.stage
            r.stage = "assigned"
            self._log(r, user, "stage", f"{STAGE_LABELS.get(old_stage, old_stage)} → {STAGE_LABELS['assigned']}")
        r.updated_at = now
        self._save_rating(r)
        self._log(r, user, "assign", f"Assigned to {target.name} by {user.name}")
        return target

    def pipeline_board(self, user: StaffUser, showroom: str = "") -> tuple[dict[str, list[Card]], list[str]]:
        """Group visible sales-pipeline leads into the 7 Kanban columns, reusing _visible()."""
        today = to_ist(self.clock.now()).date()
        visible = [
            r for r in self.repo.list_ratings(self.cid)
            if self._visible(user, r) and _in_sales_pipeline(r)
        ]
        rooms = sorted({r.showroom for r in visible if r.showroom} | set(self.config.organization.branch_names()))
        if showroom:
            visible = [r for r in visible if r.showroom == showroom]
        cards = self._cards_bulk(user, visible[:200], today)
        cols: dict[str, list[Card]] = {col: [] for col, _ in PIPELINE_COLUMNS}
        for c in cards:
            col = PIPELINE_STAGE_MAP.get(c.stage, "assigned")
            cols[col].append(c)
        return cols, rooms

    def move_stage(self, user: StaffUser, key: str, stage: str, *, reason: str = "") -> Rating:
        """Move a lead to a pipeline stage with _owned() enforcement and mandatory Lost reason."""
        if not user.has_capability("edit"):
            raise DashboardError("You do not have permission to move leads.")
        r = self._owned(user, key)
        clean_stage = (stage or "").strip().lower()
        if clean_stage not in SALES_STAGES:
            raise DashboardError("Unknown stage.")
        if clean_stage == "sold":
            raise DashboardError("Sold is only allowed through the sale flow.")
        if clean_stage in _MARKETING_ONLY_STAGES:
            raise DashboardError("Cannot move a sales lead back into a marketing stage.")
        if r.stage == "waiting_for_stock":
            raise DashboardError("Lead is waiting for stock; update via lead detail so auto-match requirements stay intact.")
        clean_reason = (reason or "").strip()[:500]
        if clean_stage == "lost" and not clean_reason:
            raise DashboardError("Please provide a reason before marking a lead as Lost.")
        old_stage = r.stage
        now = self.clock.now()
        if clean_stage != old_stage or clean_reason:
            r.stage = clean_stage
            if clean_stage in CLOSED_STAGES:
                r.follow_up_at = None
            r.updated_at = now
            self._save_rating(r)
            note_part = f" — {clean_reason}" if clean_reason else ""
            self._log(
                r, user, "stage",
                f"{STAGE_LABELS.get(old_stage, old_stage)} → {STAGE_LABELS.get(clean_stage, clean_stage)}{note_part}",
            )
        return r

    def car_found_continue(self, user: StaffUser, key: str, target_stage: str = "test_drive") -> Rating:
        """Close active auto-match requirements for a waiting_for_stock lead and move it to test_drive/negotiation."""
        if not user.has_capability("edit"):
            raise DashboardError("You do not have permission to edit leads.")
        r = self._owned(user, key)
        is_manager = user.role in ("admin", "boss", "sales_manager", "branch_manager")
        is_owner = user.role in ("sales_executive", "salesman") and r.assigned_to == user.username
        if not (is_manager or is_owner):
            raise DashboardError("Only the lead owner or a manager can continue from Waiting for Stock.")
        if r.stage != "waiting_for_stock":
            raise DashboardError("Lead is not waiting for stock.")
        clean_stage = (target_stage or "test_drive").strip().lower()
        if clean_stage not in ("test_drive", "negotiation"):
            raise DashboardError("Target stage must be Test Drive or Negotiation.")
        now = self.clock.now()
        for req in self.repo.list_requirements(self.cid, "active", r.phone):
            req.status = "fulfilled"
            req.updated_at = now
            self.repo.save_requirement(req)
        self.repo.set_leads_status(
            self.cid, r.phone, ("pending_consent", "active", "notified"), "expired", now
        )
        old_stage = r.stage
        r.stage = clean_stage
        r.updated_at = now
        self._save_rating(r)
        self._log(
            r,
            user,
            "stage",
            f"Car found — {STAGE_LABELS.get(old_stage, old_stage)} → {STAGE_LABELS.get(clean_stage, clean_stage)} (requirement closed)",
        )
        return r

    @staticmethod
    def is_marketing_or_boss(user: StaffUser) -> bool:
        return user.role in ("admin", "boss", "marketing_manager")

    def waiting_stock_page(
        self,
        user: StaffUser,
        *,
        model: str = "",
        budget_max: int | None = None,
        showroom: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[dict[str, Any]], int, list[str]]:
        if not self.is_marketing_or_boss(user):
            raise DashboardError("Only Marketing Manager and Boss can access Waiting Stock.")
        now = self.clock.now()
        offset = (max(page, 1) - 1) * page_size
        raw_rows, total = self.repo.list_requirements_page(
            self.cid,
            status="active",
            model=model,
            budget_max=budget_max,
            showroom=showroom,
            limit=page_size,
            offset=offset,
        )
        rows = []
        for item in raw_rows:
            req = item["req"]
            days_waiting = max(0, (now.date() - req.created_at.date()).days)
            rows.append({
                "id": req.id,
                "customer_name": item["customer_name"],
                "phone_shown": mask_phone(req.phone),
                "lead_key": item["lead_key"] or self.key(req.phone),
                "make": req.make or "",
                "model": req.model or "Any",
                "min_year": req.min_year,
                "year_range": f"{req.min_year}+" if req.min_year else "Any",
                "budget_max": req.budget_max,
                "fuel": req.fuel or "Any",
                "showroom": item["showroom"],
                "days_waiting": days_waiting,
                "expires_at": req.expires_at,
                "notes": req.notes or "",
            })
        rooms = sorted(set(self.config.organization.branch_names()) | {r["showroom"] for r in rows if r["showroom"]})
        return rows, total, rooms

    def edit_requirement_profile(
        self,
        user: StaffUser,
        req_id: str,
        *,
        model: str = "",
        min_year: int | None = None,
        budget_max: int | None = None,
        fuel: str = "",
        notes: str = "",
    ) -> Requirement:
        if not self.is_marketing_or_boss(user):
            raise DashboardError("Only Marketing Manager and Boss can edit Waiting Stock profiles.")
        req = self.repo.get_requirement(self.cid, req_id)
        if not req or req.status != "active":
            raise DashboardError("Requirement profile not found.")
        req.model = model.strip() or None
        req.min_year = min_year
        req.budget_max = budget_max
        req.fuel = fuel.strip().lower() or None
        req.notes = notes.strip() or None
        req.updated_at = self.clock.now()
        self.repo.save_requirement(req)
        self.repo.add_activity(LeadActivity(
            self.cid, req.phone, "note", user.username, req.updated_at,
            f"Updated waiting-stock requirement ({req.model or 'Any'}, budget {req.budget_max or 'Any'})",
        ))
        return req

    def close_requirement_profile(self, user: StaffUser, req_id: str) -> Requirement:
        if not self.is_marketing_or_boss(user):
            raise DashboardError("Only Marketing Manager and Boss can close Waiting Stock profiles.")
        req = self.repo.get_requirement(self.cid, req_id)
        if not req or req.status != "active":
            raise DashboardError("Requirement profile not found.")
        now = self.clock.now()
        req.status = "fulfilled"
        req.updated_at = now
        self.repo.save_requirement(req)
        self.repo.add_activity(LeadActivity(
            self.cid, req.phone, "note", user.username, now,
            f"Closed waiting-stock requirement ({req.model or 'Any'})",
        ))
        return req

    def auto_match_log_page(
        self,
        user: StaffUser,
        *,
        date_str: str = "",
        status: str = "",
        showroom: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[dict[str, Any]], int, list[str]]:
        if not self.is_marketing_or_boss(user):
            raise DashboardError("Only Marketing Manager and Boss can access Auto-Match Log.")
        offset = (max(page, 1) - 1) * page_size
        raw_rows, total = self.repo.list_alerts_page(
            self.cid,
            date_str=date_str,
            status=status,
            showroom=showroom,
            limit=page_size,
            offset=offset,
        )
        rows = []
        for item in raw_rows:
            alert = item["alert"]
            rows.append({
                "customer_name": item["customer_name"],
                "phone_shown": mask_phone(alert.phone),
                "lead_key": item["lead_key"] or self.key(alert.phone),
                "car_id": alert.car_id,
                "kind": alert.kind,
                "status": alert.status,
                "sent_at": alert.created_at,
                "delivered": item["delivered"],
                "read": item["read"],
                "replied": item["replied"],
                "reopened_hot": item["reopened_hot"],
                "opted_out": item["opted_out"],
                "car_sold": item.get("car_sold", False),
                "showroom": item["showroom"],
            })
        rooms = sorted(set(self.config.organization.branch_names()) | {r["showroom"] for r in rows if r["showroom"]})
        return rows, total, rooms

    def forward_to_sales(
        self,
        user: StaffUser,
        key: str,
        note: str = "",
        *,
        showroom: str = "",
        follow_up: str | None = None,
        temp: str | None = None,
        forward_type: str = "",
    ) -> StaffUser | None:
        raise DashboardError(
            "Forwarding to Sales Manager is retired. Marketing Managers assign hot leads directly to Sales Executives."
        )

    @staticmethod
    def can_manage_stock(user: StaffUser, *, v2_active: bool = False) -> bool:
        """Yard cars are added by staff from the dashboard (user, 2026-12-25): admin, branch managers and sales
        executives. Marketing managers only read stock. `v2_active` is kept for old callers; it no longer matters."""
        return normalize_role(user.role) in ("admin", "branch_manager", "sales_executive")

    @staticmethod
    def _own_branch_only(user: StaffUser) -> str:
        """Branch managers and sales executives work on their own showroom's yard; '' = any showroom."""
        return (user.showroom or "") if normalize_role(user.role) in ("branch_manager", "sales_executive") else ""

    def count_matching_requirements(self, make: str, model: str, year: int, fuel: str, price: int) -> int:
        from app.inventory.base import Car

        car = Car(
            id="yard:preview",
            make=make.strip() or "Car",
            model=model.strip() or "Model",
            year=year,
            price=price,
            km=0,
            fuel="electric" if fuel.strip().lower() == "ev" else (fuel.strip().lower() or "petrol"),
            status="available",
        )
        aliases = ModelAliases(self.config.business_rules.model_aliases)
        near_cfg = self.config.business_rules.alerts.near_match
        phones: set[str] = set()
        for req in self.repo.list_requirements(self.cid, "active"):
            want = wish_from_requirement(req)
            if not want.is_empty() and match_car(car, want, aliases, near_cfg) is not None:
                cust = self.repo.get_customer(self.cid, req.phone)
                if cust and not cust.opted_out and cust.consent:
                    phones.add(req.phone)
        for lead in self.repo.list_leads(self.cid, status="active", limit=10_000):
            if not lead.requirement.is_empty() and match_car(car, lead.requirement, aliases, near_cfg) is not None:
                cust = self.repo.get_customer(self.cid, lead.phone)
                if cust is None or not cust.opted_out:
                    phones.add(lead.phone)
        return len(phones)

    def list_yard_cars_for_user(self, user: StaffUser) -> list[YardCar]:
        exp_fn = getattr(self.repo, "expire_reserved_yard_cars", None)
        if exp_fn is not None:
            exp_fn(self.cid, self.clock.now())
        fn = getattr(self.repo, "list_yard_cars", None)
        if not fn:
            return []
        branch = None
        if user.role in ("sales_executive", "branch_manager") and user.showroom:
            branch = user.showroom
        return fn(self.cid, branch=branch)

    def selectable_yard_cars_for_lead(self, user: StaffUser, lead_branch: str | None) -> list[YardCar]:
        """Available or reserved yard cars for sale/reserve dropdown (own branch first)."""
        exp_fn = getattr(self.repo, "expire_reserved_yard_cars", None)
        if exp_fn is not None:
            exp_fn(self.cid, self.clock.now())
        all_cars = self.repo.list_yard_cars(self.cid)
        candidates = [yc for yc in all_cars if yc.status in ("available", "reserved")]
        if normalize_role(user.role) not in ("admin", "branch_manager"):
            branches = set(user.assigned_branches) | ({user.showroom} if user.showroom else set())
            if branches:
                candidates = [yc for yc in candidates if yc.branch in branches]
        pref = lead_branch or user.showroom or ""
        return sorted(candidates, key=lambda yc: (0 if pref and yc.branch == pref else 1, yc.branch, yc.make, yc.model))

    def sell_lead(
        self,
        user: StaffUser,
        key: str,
        *,
        car_id: str,
        sold_price: int | None,
        sale_date: str = "",
        other_make: str = "",
        other_model: str = "",
        other_year: int | None = None,
        other_reg: str = "",
    ) -> Rating:
        if not user.has_capability("edit"):
            raise DashboardError("You do not have permission to edit leads.")
        if hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            raise DashboardError(
                "Legacy direct sale completion is disabled when canonical CRM is active; submit and verify sales through canonical conversions."
            )
        r = self._owned(user, key)
        if sold_price is None or sold_price <= 0:
            raise DashboardError("Please enter a valid final sale price.")
        now = self.clock.now()
        exp_fn = getattr(self.repo, "expire_reserved_yard_cars", None)
        if exp_fn is not None:
            exp_fn(self.cid, now)
        if sale_date.strip():
            try:
                d = datetime.strptime(sale_date.strip(), "%Y-%m-%d").date()
                sold_at = datetime(d.year, d.month, d.day, 12, 0, tzinfo=IST).astimezone(timezone.utc)
            except ValueError as exc:
                raise DashboardError("Invalid sale date (expected YYYY-MM-DD).") from exc
        else:
            sold_at = now
        clean_car_id = (car_id or "").strip()
        allow_override = normalize_role(user.role) in ("admin", "branch_manager")
        sold_reg = ""
        if clean_car_id == "__other__":
            norm_reg = "".join((other_reg or "").upper().split())
            if not norm_reg:
                raise DashboardError("Registration number is required for 'Other car (not in yard)'.")
            desc = " ".join(
                str(x) for x in (other_year, other_make.strip(), other_model.strip(), norm_reg) if x
            ).strip()
            target_car_id = ""
            sold_reg = norm_reg
            act_text = f"Sold (Other car: {desc}) for ₹{sold_price:,} on {to_ist(sold_at).strftime('%Y-%m-%d')}"
        else:
            if not clean_car_id:
                raise DashboardError("Please select the car sold from yard stock or choose Other car.")
            yc = self.repo.get_yard_car(self.cid, clean_car_id)
            if not yc:
                raise DashboardError("Selected yard car not found.")
            if yc.status not in ("available", "reserved"):
                raise DashboardError("This car was already sold or is no longer available.")
            if normalize_role(user.role) not in ("admin", "branch_manager"):
                branches = set(user.assigned_branches) | ({user.showroom} if user.showroom else set())
                if branches and yc.branch not in branches:
                    raise DashboardError("You can only sell yard cars from your own branch.")
            target_car_id = yc.car_id
            act_text = f"Sold {yc.year} {yc.make} {yc.model} ({yc.car_id}) for ₹{sold_price:,} on {to_ist(sold_at).strftime('%Y-%m-%d')}"
        try:
            self.repo.sell_lead_and_yard_car(
                self.cid,
                r.phone,
                r.lead_key or self.key(r.phone),
                car_id=target_car_id,
                sold_reg=sold_reg,
                allow_override=allow_override,
                sold_price=sold_price,
                sold_at=sold_at,
                sold_by=user.username,
                now=now,
                activity_text=act_text,
            )
        except ValueError as exc:
            raise DashboardError(str(exc)) from exc
        return self.repo.get_rating(self.cid, r.phone) or r

    def undo_sale(self, user: StaffUser, key: str, *, reason: str) -> Rating:
        if normalize_role(user.role) not in ("admin", "branch_manager"):
            raise DashboardError("Only Admin or Branch Manager can undo a sale.")
        if hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            raise DashboardError(
                "Legacy undo_sale is disabled when canonical CRM is active; manage verified conversions through canonical audit workflows."
            )
        clean_reason = (reason or "").strip()[:500]
        if not clean_reason:
            raise DashboardError("Please provide a reason to undo the sale.")
        r = self._rating_for(key)
        if not r:
            raise DashboardError("Lead not found.")
        if r.stage != "sold":
            raise DashboardError("This lead is not marked as Sold.")
        now = self.clock.now()
        car_id = r.sold_car_id
        if not car_id:
            lead_key = r.lead_key or self.key(r.phone)
            for yc in self.repo.list_yard_cars(self.cid):
                if yc.status == "sold" and yc.sold_to_lead_key == lead_key:
                    car_id = yc.car_id
                    break
        self.repo.undo_sale(
            self.cid,
            r.phone,
            car_id=car_id,
            sold_reg=r.sold_reg,
            sale_id=r.sale_id,
            actor=user.username,
            now=now,
            activity_text=f"Sale undone by {user.name}: {clean_reason}",
        )
        return self.repo.get_rating(self.cid, r.phone) or r

    def reserve_car(self, user: StaffUser, key: str, *, car_id: str) -> YardCar:
        if not user.has_capability("edit"):
            raise DashboardError("You do not have permission to reserve cars.")
        r = self._owned(user, key)
        now = self.clock.now()
        exp_fn = getattr(self.repo, "expire_reserved_yard_cars", None)
        if exp_fn is not None:
            exp_fn(self.cid, now)
        yc = self.repo.get_yard_car(self.cid, (car_id or "").strip())
        if not yc:
            raise DashboardError("Selected yard car not found.")
        if normalize_role(user.role) not in ("admin", "branch_manager"):
            branches = set(user.assigned_branches) | ({user.showroom} if user.showroom else set())
            if branches and yc.branch not in branches:
                raise DashboardError("You can only reserve yard cars from your own branch.")
        until = now + timedelta(days=3)
        lead_key = r.lead_key or self.key(r.phone)
        allow_override = normalize_role(user.role) in ("admin", "branch_manager")
        try:
            self.repo.reserve_yard_car(
                self.cid,
                r.phone,
                lead_key,
                car_id=yc.car_id,
                reserved_by=user.username,
                reserved_at=now,
                reserved_until=until,
                allow_override=allow_override,
                activity_text=f"Reserved {yc.year} {yc.make} {yc.model} ({yc.car_id}) until {to_ist(until).strftime('%Y-%m-%d')}",
            )
        except ValueError as exc:
            raise DashboardError(str(exc)) from exc
        return self.repo.get_yard_car(self.cid, yc.car_id) or yc

    def add_yard_car(
        self,
        user: StaffUser,
        *,
        branch: str,
        make: str,
        model: str,
        variant: str = "",
        year: int,
        fuel: str,
        transmission: str = "",
        km_driven: int = 0,
        color: str = "",
        owners: int = 1,
        price: int,
        body_type: str = "",
        reg_no: str = "",
        listed_plates: set[str] | None = None,
    ) -> tuple[YardCar, int]:
        if not self.can_manage_stock(user):
            raise DashboardError("You do not have permission to add yard cars.")
        save_fn = getattr(self.repo, "save_yard_car", None)
        if not save_fn:
            raise DashboardError("Yard stock storage is not configured.")
        own = self._own_branch_only(user)
        clean_branch = own or branch.strip() or (user.showroom or "")
        clean_make, clean_model = make.strip(), model.strip()
        if not clean_branch or not clean_make or not clean_model or price <= 0 or year < 1990:
            raise DashboardError("Please fill branch, make, model, valid year, and price.")
        plate = clean_plate(reg_no)  # compared in this form; stored the app's way (format_plate)
        if not plate:
            raise DashboardError("Please enter the car's number plate, e.g. KL 14 A 3211.")
        if plate in (listed_plates or set()):
            raise DashboardError("This number plate is already in the app's stock list, so it needs no yard entry.")
        for other in self.repo.list_yard_cars(self.cid):
            if clean_plate(other.reg_no) == plate and (other.status or "").lower() != "sold":
                raise DashboardError(f"This number plate is already in the yard list ({other.year} {other.make} {other.model}).")
        now = self.clock.now()
        car = YardCar(
            client_id=self.cid,
            car_id=f"YD-{new_id()[:6].upper()}",
            branch=clean_branch,
            make=clean_make,
            model=clean_model,
            variant=variant.strip(),
            year=year,
            fuel=fuel.strip() or "petrol",
            transmission=transmission.strip(),
            km_driven=max(0, km_driven),
            color=color.strip(),
            owners=max(1, owners),
            price=price,
            body_type=body_type.strip(),
            status="available",
            added_by=user.username,
            added_at=now,
            updated_at=now,
            reg_no=format_plate(reg_no),  # e.g. "KL 14 A 3211", as the dealer app writes it
        )
        save_fn(car)
        matched = self.count_matching_requirements(car.make, car.model, car.year, car.fuel, car.price)
        return car, matched

    def delete_yard_car(self, user: StaffUser, car_id: str) -> YardCar:
        """Remove a yard car from OUR list (a typo, or it left the yard). Never touches the dealer's app."""
        if not self.can_manage_stock(user):
            raise DashboardError("You do not have permission to remove yard cars.")
        car = self.repo.get_yard_car(self.cid, car_id)
        if not car:
            raise DashboardError("Car not found.")
        own = self._own_branch_only(user)
        if own and car.branch != own:
            raise DashboardError("You can only remove cars from your own showroom's yard.")
        if (car.status or "").lower() == "sold":
            raise DashboardError("A sold car stays in the list for the sale record.")
        claim_fn = getattr(self.repo, "list_claimed_sold_vehicle_ids", None)
        if claim_fn is not None and car.car_id in claim_fn(self.cid):
            raise DashboardError("This car has a sale in progress and cannot be removed.")
        self.repo.delete_yard_car(self.cid, car_id)
        return car

    def update_yard_car(self, user: StaffUser, car_id: str, *, price: int | None = None,
                        status: str = "") -> tuple[YardCar, int, bool]:
        if not self.can_manage_stock(user):
            raise DashboardError("You do not have permission to update yard cars.")
        get_fn = getattr(self.repo, "get_yard_car", None)
        save_fn = getattr(self.repo, "save_yard_car", None)
        if not get_fn or not save_fn:
            raise DashboardError("Yard stock storage is not configured.")
        car = get_fn(self.cid, car_id)
        if not car:
            raise DashboardError("Car not found.")
        own = self._own_branch_only(user)
        if own and car.branch != own:
            raise DashboardError("You can only change cars in your own showroom's yard.")
        claim_fn = getattr(self.repo, "list_claimed_sold_vehicle_ids", None)
        if claim_fn is not None and car.car_id in claim_fn(self.cid):
            raise DashboardError("This vehicle is protected by an active canonical sale claim and cannot be modified.")
        old_status = (car.status or "").strip().lower()
        price_dropped = False
        if price is not None and price > 0 and price != car.price:
            price_dropped = price < car.price
            car.price = price
        clean_status = status.strip().lower()
        if clean_status in ("available", "reserved", "sold"):
            car.status = clean_status
        became_available = old_status != "available" and car.status == "available"
        car.updated_at = self.clock.now()
        save_fn(car)
        if hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema() and hasattr(self.repo, "_record_audit"):
            self.repo._record_audit(
                self.cid,
                actor_username=user.username,
                actor_employee_id=getattr(user, "employee_id", "") or "",
                action="admin_inventory_correction",
                entity_type="yard_car",
                entity_id=car.car_id,
                before_data={"status": old_status},
                after_data={"status": car.status, "price": car.price},
                created_at=car.updated_at.isoformat(),
            )
        should_trigger = car.status == "available" and (price_dropped or became_available)
        matched = 0
        if should_trigger:
            matched = self.count_matching_requirements(car.make, car.model, car.year, car.fuel, car.price)
        return car, matched, should_trigger

    @staticmethod
    def can_view_reports(user: StaffUser) -> bool:
        return normalize_role(user.role) in ("admin", "marketing_manager")

    def record_export_audit(
        self, user: StaffUser, *, what: str, fmt: str, filters: str, row_count: int
    ) -> None:
        log_fn = getattr(self.repo, "log_export", None)
        if log_fn is not None:
            log_fn(
                self.cid,
                username=user.username,
                role=user.role,
                what=what,
                fmt=fmt,
                filters=filters,
                row_count=row_count,
                at=self.clock.now(),
            )

    def iter_leads_export(
        self,
        user: StaffUser,
        *,
        tab: str = "hot",
        showroom: str = "",
        assigned_to: str = "",
        forward_type: str = "",
        q: str = "",
    ):
        from app.dashboard.exports import export_phone

        sc = self._sql_scope(user)
        eff_tab = tab if tab in TABS else "hot"
        eff_assigned = user.username if assigned_to == "me" else assigned_to
        eff_ftype = forward_type if forward_type in FORWARD_TYPES else ""
        page_fn = getattr(self.repo, "list_ratings_page", None)
        staff_names = {u.username: u.name for u in self.repo.list_staff(self.cid, active_only=False)}
        if page_fn is not None:
            offset, batch = 0, 200
            while True:
                rows, total, _ = page_fn(
                    self.cid,
                    tab=eff_tab,
                    showroom=showroom,
                    assigned_to=eff_assigned,
                    forward_type=eff_ftype,
                    q=q,
                    limit=batch,
                    offset=offset,
                    tomorrow_start_utc_iso=sc["tomorrow_start_utc_iso"],
                    manager_usernames=sc["manager_usernames"],
                    visible_assigned=sc["visible_assigned"],
                    visible_branches=sc["visible_branches"],
                    visible_user=sc["visible_user"],
                    now_iso=self.clock.now().isoformat(),
                )
                if not rows:
                    break
                customers = self.repo.list_customers_by_phones(self.cid, [r.phone for r in rows])
                for r in rows:
                    cust = customers.get(r.phone)
                    yield [
                        cust.name if cust and cust.name else "Customer",
                        export_phone(r.phone, user),
                        r.temp,
                        STAGE_LABELS.get(r.stage, r.stage),
                        r.reason,
                        r.showroom or "",
                        staff_names.get(r.assigned_to, r.assigned_to or ""),
                        r.call_attempts,
                        to_ist(r.follow_up_at).strftime("%Y-%m-%d %H:%M") if r.follow_up_at else "",
                        to_ist(r.created_at).strftime("%Y-%m-%d %H:%M"),
                    ]
                offset += len(rows)
                if offset >= total:
                    break
        else:
            groups, _, _ = self._groups(user)
            for r in groups.get(eff_tab, groups["hot"]):
                if showroom and r.showroom != showroom:
                    continue
                cust = self.repo.get_customer(self.cid, r.phone)
                yield [
                    cust.name if cust and cust.name else "Customer",
                    export_phone(r.phone, user),
                    r.temp,
                    STAGE_LABELS.get(r.stage, r.stage),
                    r.reason,
                    r.showroom or "",
                    staff_names.get(r.assigned_to, r.assigned_to or ""),
                    r.call_attempts,
                    to_ist(r.follow_up_at).strftime("%Y-%m-%d %H:%M") if r.follow_up_at else "",
                    to_ist(r.created_at).strftime("%Y-%m-%d %H:%M"),
                ]

    def iter_pipeline_export(self, user: StaffUser, *, showroom: str = ""):
        from app.dashboard.exports import export_phone

        now = self.clock.now()
        staff_names = {u.username: u.name for u in self.repo.list_staff(self.cid, active_only=False)}
        visible = [
            r for r in self.repo.list_ratings(self.cid)
            if self._visible(user, r) and _in_sales_pipeline(r) and (not showroom or r.showroom == showroom)
        ]
        customers = self.repo.list_customers_by_phones(self.cid, [r.phone for r in visible])
        for r in visible:
            cust = customers.get(r.phone)
            days = max(0, (now - (r.updated_at or r.created_at)).days)
            yield [
                cust.name if cust and cust.name else "Customer",
                export_phone(r.phone, user),
                PIPELINE_STAGE_MAP.get(r.stage, "assigned"),
                STAGE_LABELS.get(r.stage, r.stage),
                r.temp,
                r.reason,
                r.showroom or "",
                staff_names.get(r.assigned_to, r.assigned_to or ""),
                days,
            ]

    def iter_waiting_stock_export(
        self, user: StaffUser, *, model: str = "", budget_max: int | None = None, showroom: str = ""
    ):
        from app.dashboard.exports import export_phone

        if not self.is_marketing_or_boss(user):
            raise DashboardError("Only Marketing Manager and Boss can export Waiting Stock.")
        now = self.clock.now()
        offset, batch = 0, 200
        while True:
            rows, total = self.repo.list_requirements_page(
                self.cid, status="active", model=model, budget_max=budget_max, showroom=showroom,
                limit=batch, offset=offset,
            )
            if not rows:
                break
            for item in rows:
                req = item["req"]
                yield [
                    item["customer_name"],
                    export_phone(req.phone, user),
                    req.model or "Any",
                    req.min_year or "Any",
                    req.budget_max or "Any",
                    req.fuel or "Any",
                    item["showroom"] or "",
                    max(0, (now.date() - req.created_at.date()).days),
                    req.expires_at.strftime("%Y-%m-%d"),
                ]
            offset += len(rows)
            if offset >= total:
                break

    def iter_auto_match_log_export(
        self, user: StaffUser, *, date_str: str = "", status: str = "", showroom: str = ""
    ):
        from app.dashboard.exports import export_phone

        if not self.is_marketing_or_boss(user):
            raise DashboardError("Only Marketing Manager and Boss can export Auto-Match Log.")
        offset, batch = 0, 200
        while True:
            rows, total = self.repo.list_alerts_page(
                self.cid, date_str=date_str, status=status, showroom=showroom,
                limit=batch, offset=offset,
            )
            if not rows:
                break
            for item in rows:
                al = item["alert"]
                yield [
                    item["customer_name"],
                    export_phone(al.phone, user),
                    al.car_id,
                    item["showroom"] or "",
                    to_ist(al.created_at).strftime("%Y-%m-%d %H:%M"),
                    al.status,
                    item["delivered"],
                    item["read"],
                    item["replied"],
                    item["reopened_hot"],
                    item["opted_out"],
                    item.get("car_sold", False),
                ]
            offset += len(rows)
            if offset >= total:
                break

    def reports_data(self, user: StaffUser, *, date_from: str = "", date_to: str = "") -> dict[str, Any]:
        if not self.can_view_reports(user):
            raise DashboardError("You do not have permission to view reports.")
        now = self.clock.now()
        today_ist = to_ist(now).date()
        try:
            d_to = datetime.strptime(date_to.strip(), "%Y-%m-%d").date() if date_to.strip() else today_ist
        except ValueError:
            d_to = today_ist
        try:
            d_from = datetime.strptime(date_from.strip(), "%Y-%m-%d").date() if date_from.strip() else (d_to - timedelta(days=30))
        except ValueError:
            d_from = d_to - timedelta(days=30)
        start_utc = datetime(d_from.year, d_from.month, d_from.day, 0, 0, tzinfo=IST).astimezone(timezone.utc)
        end_utc = datetime(d_to.year, d_to.month, d_to.day, 23, 59, 59, tzinfo=IST).astimezone(timezone.utc)

        all_ratings = [r for r in self.repo.list_ratings(self.cid) if start_utc <= r.created_at <= end_utc]
        staff_names = {u.username: u.name for u in self.repo.list_staff(self.cid, active_only=False)}

        # 1. Leads by source and score
        src_score: dict[tuple[str, str], int] = {}
        for r in all_ratings:
            key = (r.source or "auto", r.temp or "cold")
            src_score[key] = src_score.get(key, 0) + 1
        leads_source_score = [
            [src, score, cnt]
            for (src, score), cnt in sorted(src_score.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

        # 2. Marketing calls (made, connect rate, avg time to first call in minutes)
        calls_made = 0
        connected = 0
        first_call_mins: list[float] = []
        for r in all_ratings:
            acts = self.repo.list_activity(self.cid, r.phone, limit=50)
            call_acts = [a for a in acts if a.kind == "call" and start_utc <= a.created_at <= end_utc]
            calls_made += len(call_acts)
            for a in call_acts:
                txt = (a.text or "").lower()
                if "connected" in txt or ("no answer" not in txt and "busy" not in txt and "switched off" not in txt):
                    connected += 1
            if r.last_call_at and r.last_call_at >= r.created_at:
                first_call_mins.append(round((r.last_call_at - r.created_at).total_seconds() / 60.0, 1))
        connect_rate = round((connected / calls_made) * 100.0, 1) if calls_made else 0.0
        avg_first_call = round(sum(first_call_mins) / len(first_call_mins), 1) if first_call_mins else 0.0
        marketing_calls = [[calls_made, connected, connect_rate, avg_first_call]]

        # 3. Conversion funnel
        called_cnt = sum(1 for r in all_ratings if r.last_call_at is not None or r.call_attempts > 0)
        converted_cnt = sum(1 for r in all_ratings if _in_sales_pipeline(r))
        sold_cnt = sum(1 for r in all_ratings if r.stage == "sold")
        conversion_funnel = [
            ["Enquiry", len(all_ratings)],
            ["Called", called_cnt],
            ["Converted to Sales", converted_cnt],
            ["Sold", sold_cnt],
        ]

        # 4. Sales by branch / executive / model
        sold_ratings = [r for r in all_ratings if r.stage == "sold"]
        yard_by_id = {yc.car_id: yc for yc in self.repo.list_yard_cars(self.cid)}
        sales_agg: dict[tuple[str, str, str], list[int]] = {}
        for r in sold_ratings:
            yc = yard_by_id.get(r.sold_car_id) if r.sold_car_id else None
            branch = (yc.branch if yc else r.showroom) or "Unassigned"
            exec_name = staff_names.get(r.assigned_to, r.assigned_to or "Unassigned")
            model = f"{yc.make} {yc.model}".strip() if yc else (r.reason or "Other")
            price = yc.sold_price or yc.price if yc else 0
            k = (branch, exec_name, model)
            if k not in sales_agg:
                sales_agg[k] = [0, 0]
            sales_agg[k][0] += 1
            sales_agg[k][1] += int(price or 0)
        sales_breakdown = [
            [b, ex, mod, vals[0], vals[1]]
            for (b, ex, mod), vals in sorted(sales_agg.items(), key=lambda kv: (-kv[1][0], kv[0]))
        ]

        # 5. Lost reasons
        lost_counts: dict[str, int] = {}
        for r in all_ratings:
            if r.stage == "lost":
                acts = self.repo.list_activity(self.cid, r.phone, limit=20)
                reason_txt = next((a.text.split("—", 1)[1].strip() for a in acts if "—" in a.text and "Lost" in a.text), "")
                label = reason_txt or r.reason or "Unspecified"
                lost_counts[label] = lost_counts.get(label, 0) + 1
        lost_reasons = [[k, v] for k, v in sorted(lost_counts.items(), key=lambda kv: -kv[1])]

        # 6. Stock aging
        stock_aging = []
        for yc in self.repo.list_yard_cars(self.cid):
            if yc.status in ("available", "reserved"):
                days_stock = max(0, (now - yc.added_at).days)
                stock_aging.append([yc.car_id, yc.branch, f"{yc.year} {yc.make} {yc.model}", yc.status, yc.price, days_stock])
        stock_aging.sort(key=lambda row: -row[5])

        # 7. Auto-match sent -> replied -> sold
        alerts = [a for a in self.repo.list_alerts(self.cid, limit=1000) if start_utc <= a.created_at <= end_utc and a.status == "sent"]
        custs = self.repo.list_customers_by_phones(self.cid, list({a.phone for a in alerts}))
        rat_by_phone = {r.phone: r for r in self.repo.list_ratings(self.cid)}
        am_replied = sum(1 for a in alerts if (custs.get(a.phone) and custs[a.phone].last_inbound_at and custs[a.phone].last_inbound_at >= a.created_at))
        am_sold = sum(1 for a in alerts if (rat_by_phone.get(a.phone) and rat_by_phone[a.phone].stage == "sold"))
        auto_match_funnel = [
            ["Sent", len(alerts)],
            ["Replied", am_replied],
            ["Sold", am_sold],
        ]

        audit_logs = []
        if user.role in ("admin", "boss"):
            list_fn = getattr(self.repo, "list_export_audit_logs", None)
            if list_fn is not None:
                audit_logs = list_fn(self.cid, limit=50)

        return {
            "date_from": d_from.isoformat(),
            "date_to": d_to.isoformat(),
            "leads_source_score": leads_source_score,
            "marketing_calls": marketing_calls,
            "conversion_funnel": conversion_funnel,
            "sales_breakdown": sales_breakdown,
            "lost_reasons": lost_reasons,
            "stock_aging": stock_aging,
            "auto_match_funnel": auto_match_funnel,
            "audit_logs": audit_logs,
        }

    @staticmethod
    def _follow_up(value: str) -> datetime | None:
        value = value.strip()
        if not value:
            return None
        try:
            day = datetime.strptime(value, "%Y-%m-%d")
        except ValueError as exc:
            raise DashboardError("Follow-up date is not valid.") from exc
        return day.replace(hour=9, tzinfo=IST)  # 9 am IST on that day


def quick_follow_up(clock: Clock, days: int) -> str:
    return (to_ist(clock.now()) + timedelta(days=days)).strftime("%Y-%m-%d")
