"""Who may see what, beyond the role ladder: customer accounts, IP books assigned to groups, dashboard sharing and
the Home page an admin assigns. Pure functions; the API applies them (the server is the guard, the menu follows)."""

from __future__ import annotations

import json
from typing import Any

from netsync.models import Role

CUSTOMER_REFUSED = "Not available for customer accounts"


def is_admin(user) -> bool:
    return user.role == Role.ADMIN


def is_customer(user) -> bool:
    """A customer is a viewer kept out of internal modules (IP Book, CrowdSec, store, terminal, AI)."""
    return bool(getattr(user, "customer", False)) and not is_admin(user)


def group_ids(user) -> set[int]:
    return {g.id for g in (getattr(user, "groups", None) or [])}


def customer_role(role: str, customer: bool) -> str:
    """The role a user is saved with: a customer is always a viewer. ValueError when an admin or operator is made a
    customer explicitly (the form sends both), so the admin sees why instead of a silent downgrade."""
    if customer and role != Role.VIEWER:
        raise ValueError("A customer account is always a viewer: set the role to viewer first")
    return role


def book_visible(book_group_ids: set[int], user) -> bool:
    """IP books: admins see all, customers none, staff see books without groups and books of their groups."""
    if is_admin(user):
        return True
    if is_customer(user):
        return False
    return not book_group_ids or bool(book_group_ids & group_ids(user))


def dashboard_visible(d, share_user_ids: set[int], share_group_ids: set[int], user) -> bool:
    """Owner, admins, staff when shared with all staff, and anyone named (or in a group named) in its shares."""
    if is_admin(user) or d.owner_id == user.id:
        return True
    if d.shared and not is_customer(user):
        return True
    return user.id in share_user_ids or bool(share_group_ids & group_ids(user))


def assigned_home_id(user) -> int | None:
    """The Home an admin assigned: the user's own, else the first of their groups (by name) that has one."""
    if getattr(user, "home_dashboard_id", None):
        return user.home_dashboard_id
    for g in sorted(getattr(user, "groups", None) or [], key=lambda g: g.name.lower()):
        if getattr(g, "home_dashboard_id", None):
            return g.home_dashboard_id
    return None


def ws_payload(raw: str | bytes, user) -> str:
    """Live update messages: the whole event for admins; only its type for everyone else (the UI only needs to know
    that something changed, and the event can name devices outside the user's groups)."""
    text = raw.decode() if isinstance(raw, bytes) else raw
    if is_admin(user):
        return text
    try:
        kind: Any = json.loads(text).get("type")
    except (ValueError, AttributeError):
        kind = None
    return json.dumps({"type": kind if isinstance(kind, str) else "update"})
