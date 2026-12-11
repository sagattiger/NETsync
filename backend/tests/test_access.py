"""Customer accounts, IP book groups, dashboard sharing, assigned Home and live-update trimming."""
import json
from types import SimpleNamespace as NS

import pytest

from netsync import access


def group(id, name, home=None):
    return NS(id=id, name=name, home_dashboard_id=home)


def user(role="viewer", customer=False, groups=(), id=10, home=None):
    return NS(id=id, role=role, customer=customer, groups=list(groups), home_dashboard_id=home)


ADMIN = user("admin", id=1)
STAFF = user("viewer", groups=[group(1, "Ops")])
CUSTOMER = user("viewer", customer=True, groups=[group(2, "Acme")], id=20)


def test_customer_flag_only_counts_for_non_admins():
    assert access.is_customer(CUSTOMER)
    assert not access.is_customer(STAFF)
    assert not access.is_customer(user("admin", customer=True))


def test_a_customer_must_be_a_viewer():
    assert access.customer_role("viewer", True) == "viewer"
    assert access.customer_role("operator", False) == "operator"
    with pytest.raises(ValueError):
        access.customer_role("operator", True)


def test_ip_books_by_group():
    assert access.book_visible({5}, ADMIN)
    assert access.book_visible(set(), STAFF)          # no groups: all staff
    assert access.book_visible({1, 9}, STAFF)         # one of their groups
    assert not access.book_visible({9}, STAFF)
    assert not access.book_visible(set(), CUSTOMER)   # customers never
    assert not access.book_visible({2}, CUSTOMER)


def test_dashboard_visibility():
    shared = NS(owner_id=1, shared=True)
    private = NS(owner_id=1, shared=False)
    assert access.dashboard_visible(shared, set(), set(), STAFF)
    assert not access.dashboard_visible(shared, set(), set(), CUSTOMER)  # "all staff" is never customers
    assert access.dashboard_visible(private, {20}, set(), CUSTOMER)
    assert access.dashboard_visible(private, set(), {2}, CUSTOMER)
    assert not access.dashboard_visible(private, set(), {1}, CUSTOMER)
    assert access.dashboard_visible(NS(owner_id=20, shared=False), set(), set(), CUSTOMER)
    assert access.dashboard_visible(private, set(), set(), ADMIN)


def test_assigned_home_user_first_then_group_by_name():
    assert access.assigned_home_id(user(home=7, groups=[group(1, "a", home=8)])) == 7
    assert access.assigned_home_id(user(groups=[group(1, "zeta", home=9), group(2, "Alpha", home=8)])) == 8
    assert access.assigned_home_id(user(groups=[group(1, "a")])) is None


def test_live_updates_carry_content_only_for_admins():
    raw = json.dumps({"type": "state_change", "hostname": "core-sw1", "output": "down"})
    assert access.ws_payload(raw, ADMIN) == raw
    assert json.loads(access.ws_payload(raw, STAFF)) == {"type": "state_change"}
    assert json.loads(access.ws_payload(b"not json", CUSTOMER)) == {"type": "update"}


async def test_staff_only_guard_refuses_customers():
    from fastapi import HTTPException

    from netsync.api.deps import staff_user

    assert await staff_user(STAFF) is STAFF
    with pytest.raises(HTTPException) as e:
        await staff_user(CUSTOMER)
    assert e.value.status_code == 403


def test_dashboard_shares_are_only_told_to_admins():
    from datetime import UTC, datetime

    from netsync.api.dashboards import out

    d = NS(id=3, name="Acme", description=None, owner="admin", owner_id=1, shared=False, public=False,
           public_name=None, widgets=[], created_at=datetime.now(UTC), updated_at=None, home=False)
    assert out(d, ADMIN, ({20}, {2}))["share_group_ids"] == [2]
    seen = out(d, CUSTOMER, ({20}, {2}), assigned=True)
    assert seen["share_user_ids"] == [] and seen["share_group_ids"] == []
    assert seen["assigned"] and not seen["can_edit"]


def test_customers_get_no_ai_insights_on_their_home():
    from netsync.api.dashboards import home_widgets

    assert any(w["type"] == "insights" for w in home_widgets(STAFF))
    assert not any(w["type"] == "insights" for w in home_widgets(CUSTOMER))


async def test_about_is_short_for_non_admins():
    from netsync.api.about import about

    r = await about(STAFF, session=None)
    assert r["limited"] and set(r) == {"product", "version", "commit", "links", "limited"}
