"""Centralized, deny-by-default Role-Based Access Control (RBAC) for Phase 3.

Exactly four business roles exist:
  - admin (legacy 'boss' normalizes here)
  - marketing_manager
  - branch_manager (legacy 'sales_manager' normalizes here)
  - sales_executive (legacy 'salesman' normalizes here)

Every authorization decision validates:
  1. Active account status (disabled / unmigrated accounts are denied)
  2. Tenant isolation (client_id match)
  3. Role, branch membership, WhatsApp number assignment, and ownership
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.storage.models import Rating, StaffUser

CANONICAL_ROLES: frozenset[str] = frozenset({
    "admin",
    "marketing_manager",
    "branch_manager",
    "sales_executive",
})

_ROLE_ALIASES: dict[str, str] = {
    "admin": "admin",
    "boss": "admin",
    "marketing_manager": "marketing_manager",
    "branch_manager": "branch_manager",
    "sales_manager": "branch_manager",
    "sales_executive": "sales_executive",
    "salesman": "sales_executive",
}

UNRESOLVED_NUMBER_ID = "__unresolved__"


def normalize_role(role: str | None) -> str:
    """Map legacy role names to the 4 canonical roles, or '' if unknown/removed."""
    if not role:
        return ""
    return _ROLE_ALIASES.get(role.strip().lower(), "")


def _field(obj: Any, name: str, default: Any = "") -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass(frozen=True)
class AuthContext:
    """Resolved current-request authorization context from live DB state."""

    client_id: str
    username: str
    employee_id: str
    role: str
    active: bool
    branch_id: str = ""
    branch_name: str = ""
    requires_branch_assignment: bool = False
    assigned_number_ids: frozenset[str] = frozenset()
    auth_version: int = 1

    @property
    def is_valid(self) -> bool:
        return bool(self.client_id and self.username and self.active and self.role in CANONICAL_ROLES)

    @property
    def is_admin(self) -> bool:
        return self.is_valid and self.role == "admin"

    @property
    def has_valid_branch(self) -> bool:
        return bool(self.branch_id or self.branch_name) and not self.requires_branch_assignment


class AuthPolicy:
    """Deny-by-default authorization policy across dashboard, JSON API, inbox, and repo."""

    @staticmethod
    def context_from_user(
        user: StaffUser | None,
        *,
        assigned_number_ids: Iterable[str] = (),
        branch_id: str = "",
    ) -> AuthContext:
        if user is None:
            return AuthContext(
                client_id="",
                username="",
                employee_id="",
                role="",
                active=False,
            )
        norm_role = normalize_role(user.role)
        eff_branch_id = branch_id or getattr(user, "branch_id", "") or ""
        eff_branch_name = (user.showroom or "").strip()
        req_branch = bool(getattr(user, "requires_branch_assignment", False))
        # A branch_manager without a valid branch must never gain cross-branch access.
        if norm_role == "branch_manager" and not (eff_branch_id or eff_branch_name):
            req_branch = True
        emp_id = getattr(user, "employee_id", "") or ""
        return AuthContext(
            client_id=user.client_id,
            username=user.username,
            employee_id=emp_id,
            role=norm_role,
            active=bool(user.active) and not (norm_role == "branch_manager" and req_branch),
            branch_id=eff_branch_id,
            branch_name=eff_branch_name,
            requires_branch_assignment=req_branch,
            assigned_number_ids=frozenset(n for n in assigned_number_ids if n),
            auth_version=int(getattr(user, "auth_version", 1) or 1),
        )

    @staticmethod
    def can_access_tenant(ctx: AuthContext, client_id: str | None) -> bool:
        return bool(ctx.is_valid and client_id and ctx.client_id == client_id)

    @staticmethod
    def _matches_branch(ctx: AuthContext, branch_id: str = "", branch_name: str = "") -> bool:
        if not ctx.has_valid_branch:
            return False
        if ctx.branch_id and branch_id:
            return ctx.branch_id == branch_id
        if ctx.branch_name and branch_name:
            return ctx.branch_name.lower() == branch_name.strip().lower()
        return False

    @classmethod
    def can_access_branch(
        cls,
        ctx: AuthContext,
        client_id: str | None,
        *,
        branch_id: str = "",
        branch_name: str = "",
    ) -> bool:
        if not cls.can_access_tenant(ctx, client_id):
            return False
        if ctx.role == "admin":
            return True
        if ctx.role == "marketing_manager":
            # Marketing Managers view inventory across branches for lead qualification/assignment.
            return True
        if ctx.role in ("branch_manager", "sales_executive"):
            return cls._matches_branch(ctx, branch_id=branch_id, branch_name=branch_name)
        return False

    @classmethod
    def can_view_lead(cls, ctx: AuthContext, lead: Any) -> bool:
        if lead is None:
            return False
        lead_cid = _field(lead, "client_id", "")
        if not cls.can_access_tenant(ctx, lead_cid):
            return False
        if ctx.role == "admin":
            return True

        # Canonical sales_opportunities vs legacy Rating
        is_rating = isinstance(lead, Rating)
        if ctx.role == "marketing_manager":
            if is_rating:
                return _field(lead, "forwarded_by", "") == ctx.username or (
                    not _field(lead, "forwarded_by", "") and not _field(lead, "assigned_to", "")
                )
            orig_emp = _field(lead, "original_mm_employee_id", "")
            fwd_emp = _field(lead, "forwarding_mm_employee_id", "")
            if ctx.employee_id and (orig_emp == ctx.employee_id or fwd_emp == ctx.employee_id):
                return True
            return False

        if ctx.role == "branch_manager":
            b_id = _field(lead, "branch_id", "")
            b_name = _field(lead, "showroom", "") or _field(lead, "branch_name", "")
            return cls._matches_branch(ctx, branch_id=b_id, branch_name=b_name)

        if ctx.role == "sales_executive":
            if is_rating:
                return bool(_field(lead, "assigned_to", "") == ctx.username)
            cur_emp = _field(lead, "current_exec_employee_id", "")
            if ctx.employee_id and cur_emp:
                return cur_emp == ctx.employee_id
            return False

        return False

    @classmethod
    def can_modify_lead(cls, ctx: AuthContext, lead: Any) -> bool:
        if not cls.can_view_lead(ctx, lead):
            return False
        if ctx.role in ("admin", "branch_manager", "sales_executive"):
            return True
        # Marketing Manager can reassign/update their own active forwarded leads, not verified/sold conversions.
        if ctx.role == "marketing_manager":
            status = _field(lead, "status", "") or _field(lead, "stage", "")
            return status not in ("sold", "converted_sold")
        return False

    @classmethod
    def can_assign_lead(
        cls,
        ctx: AuthContext,
        *,
        client_id: str,
        vehicle_branch_id: str = "",
        vehicle_branch_name: str = "",
        target_exec_active: bool = True,
        target_exec_branch_id: str = "",
        target_exec_branch_name: str = "",
    ) -> bool:
        if not cls.can_access_tenant(ctx, client_id):
            return False
        if not target_exec_active:
            return False
        # Target executive must belong to the vehicle's physical branch when both are known.
        if vehicle_branch_id and target_exec_branch_id and vehicle_branch_id != target_exec_branch_id:
            return False
        if (
            vehicle_branch_name
            and target_exec_branch_name
            and vehicle_branch_name.strip().lower() != target_exec_branch_name.strip().lower()
        ):
            return False

        if ctx.role in ("admin", "marketing_manager"):
            return True
        if ctx.role == "branch_manager":
            return cls._matches_branch(
                ctx,
                branch_id=vehicle_branch_id or target_exec_branch_id,
                branch_name=vehicle_branch_name or target_exec_branch_name,
            )
        return False

    @classmethod
    def can_reassign_lead(
        cls,
        ctx: AuthContext,
        lead: Any,
        *,
        target_exec_active: bool = True,
        target_exec_branch_id: str = "",
        target_exec_branch_name: str = "",
    ) -> bool:
        if not cls.can_modify_lead(ctx, lead):
            return False
        if ctx.role == "sales_executive":
            return False
        status = _field(lead, "status", "") or _field(lead, "stage", "")
        if status in ("sold", "converted_sold"):
            return False
        lead_cid = _field(lead, "client_id", "")
        b_id = _field(lead, "branch_id", "")
        b_name = _field(lead, "showroom", "") or _field(lead, "branch_name", "")
        return cls.can_assign_lead(
            ctx,
            client_id=lead_cid,
            vehicle_branch_id=b_id,
            vehicle_branch_name=b_name,
            target_exec_active=target_exec_active,
            target_exec_branch_id=target_exec_branch_id,
            target_exec_branch_name=target_exec_branch_name,
        )

    @classmethod
    def can_access_whatsapp_inbox(cls, ctx: AuthContext, client_id: str | None, number_id: str | None) -> bool:
        if not cls.can_access_tenant(ctx, client_id):
            return False
        if ctx.role == "admin":
            return True
        if ctx.role == "marketing_manager":
            if not number_id or number_id == UNRESOLVED_NUMBER_ID:
                return False
            return number_id in ctx.assigned_number_ids
        # Branch Managers and Sales Executives cannot access private Marketing Manager WhatsApp inboxes.
        return False

    @classmethod
    def can_access_conversation(cls, ctx: AuthContext, client_id: str | None, number_id: str | None) -> bool:
        return cls.can_access_whatsapp_inbox(ctx, client_id, number_id)

    @classmethod
    def can_send_whatsapp(cls, ctx: AuthContext, client_id: str | None, number_id: str | None) -> bool:
        if not cls.can_access_whatsapp_inbox(ctx, client_id, number_id):
            return False
        if not number_id or number_id == UNRESOLVED_NUMBER_ID:
            return False
        return ctx.role in ("admin", "marketing_manager")

    @classmethod
    def can_access_message(
        cls,
        ctx: AuthContext,
        client_id: str | None,
        msg_row: Any,
        *,
        assignment_periods: Sequence[Mapping[str, Any]] = (),
        handovers: Sequence[Mapping[str, Any]] = (),
    ) -> bool:
        if msg_row is None or not cls.can_access_tenant(ctx, client_id):
            return False
        msg_cid = _field(msg_row, "client_id", client_id)
        if msg_cid != ctx.client_id:
            return False
        if ctx.role == "admin":
            return True
        if ctx.role != "marketing_manager":
            return False

        attr_status = _field(msg_row, "number_attribution_status", "resolved")
        if attr_status in ("unresolved", "conflicting"):
            return False

        number_id = _field(msg_row, "number_id", "")
        if not number_id:
            meta = _field(msg_row, "meta", {}) or {}
            if isinstance(meta, Mapping):
                number_id = str(meta.get("number_id") or "")
        if not cls.can_access_whatsapp_inbox(ctx, client_id, number_id):
            return False

        msg_ts = str(_field(msg_row, "ts", "") or "")
        msg_phone = str(_field(msg_row, "phone", "") or "")
        msg_conv_id = str(_field(msg_row, "conversation_id", "") or "")

        # Check explicit active historical handover grants for this MM
        for ho in handovers:
            if ho.get("status") != "active" or ho.get("number_id") != number_id:
                continue
            if not ctx.employee_id or ho.get("to_employee_id") != ctx.employee_id:
                continue
            d_from = ho.get("date_from")
            d_to = ho.get("date_to")
            if d_from and msg_ts < str(d_from):
                continue
            if d_to and msg_ts > str(d_to):
                continue
            scope = ho.get("scope_type") or "period"
            if scope == "conversation":
                ho_phone = str(ho.get("phone") or "")
                ho_conv = str(ho.get("conversation_id") or "")
                if (ho_phone and msg_phone == ho_phone) or (ho_conv and msg_conv_id == ho_conv):
                    return True
            elif scope in ("period", "date_range"):
                return True

        # Enforce assignment-period boundaries if periods are tracked for this number.
        if assignment_periods:
            for period in assignment_periods:
                if period.get("number_id") != number_id:
                    continue
                same_emp = (
                    (ctx.employee_id and period.get("employee_id") == ctx.employee_id)
                    or period.get("username") == ctx.username
                )
                if not same_emp:
                    continue
                if period.get("allow_historical_handover"):
                    return True
                started_at = str(period.get("started_at") or "")
                ended_at = period.get("ended_at")
                if started_at and msg_ts < started_at:
                    continue
                if ended_at and msg_ts > str(ended_at):
                    continue
                return True
            return False
        return True

    @classmethod
    def can_access_sales_support(cls, ctx: AuthContext, support_req: Any) -> bool:
        if support_req is None:
            return False
        cid = _field(support_req, "client_id", "")
        if not cls.can_access_tenant(ctx, cid):
            return False
        if ctx.role == "admin":
            return True
        if ctx.role == "branch_manager":
            return cls._matches_branch(
                ctx,
                branch_id=_field(support_req, "branch_id", ""),
                branch_name=_field(support_req, "branch_name", ""),
            )
        if ctx.role == "sales_executive":
            return bool(ctx.employee_id and _field(support_req, "executive_employee_id", "") == ctx.employee_id)
        return False

    @classmethod
    def can_respond_sales_support(cls, ctx: AuthContext, support_req: Any) -> bool:
        if not cls.can_access_sales_support(ctx, support_req):
            return False
        return ctx.role in ("admin", "branch_manager")

    @classmethod
    def can_verify_sale(cls, ctx: AuthContext, sale_record: Any) -> bool:
        """Decision #16: Only the responsible Branch Manager may verify/reject a submitted sale (Admin excluded)."""
        if sale_record is None:
            return False
        cid = _field(sale_record, "client_id", "")
        if not cls.can_access_tenant(ctx, cid):
            return False
        if ctx.role == "branch_manager":
            return cls._matches_branch(
                ctx,
                branch_id=_field(sale_record, "branch_id", ""),
                branch_name=_field(sale_record, "branch_name", ""),
            )
        return False

    @classmethod
    def can_view_incentive(cls, ctx: AuthContext, incentive_record: Any) -> bool:
        if incentive_record is None:
            return False
        cid = _field(incentive_record, "client_id", "")
        if not cls.can_access_tenant(ctx, cid):
            return False
        if ctx.role == "admin":
            return True
        if ctx.role in ("marketing_manager", "sales_executive"):
            return bool(
                ctx.employee_id and _field(incentive_record, "beneficiary_employee_id", "") == ctx.employee_id
            )
        # Branch Managers have incentive amounts disabled by default unless explicitly configured later.
        return False

    @classmethod
    def can_manage_incentives(cls, ctx: AuthContext, client_id: str | None) -> bool:
        return cls.can_access_tenant(ctx, client_id) and ctx.role == "admin"

    @classmethod
    def can_approve_incentives(cls, ctx: AuthContext, client_id: str | None) -> bool:
        return cls.can_access_tenant(ctx, client_id) and ctx.role == "admin"

    @classmethod
    def can_view_notification(cls, ctx: AuthContext, notification_record: Any) -> bool:
        if notification_record is None:
            return False
        cid = _field(notification_record, "client_id", "")
        if not cls.can_access_tenant(ctx, cid):
            return False
        if ctx.role == "admin":
            return True
        rec_emp = _field(notification_record, "recipient_employee_id", "")
        return bool(ctx.employee_id and rec_emp == ctx.employee_id)

    @classmethod
    def can_export(cls, ctx: AuthContext, client_id: str | None) -> bool:
        return cls.can_access_tenant(ctx, client_id)

    @classmethod
    def can_export_full_phone(cls, ctx: AuthContext, client_id: str | None) -> bool:
        return cls.can_access_tenant(ctx, client_id) and ctx.role in ("admin", "marketing_manager")

    @classmethod
    def can_view_audit_logs(cls, ctx: AuthContext, client_id: str | None) -> bool:
        return cls.can_access_tenant(ctx, client_id) and ctx.role == "admin"
