# Customer access — design

## Why

Customers of qsync networks should log into NETsync themselves and see only their own devices, read-only, starting
on a dashboard the admin built for them. Nothing internal (other customers, the admin's networks, the admin's own
dashboards, system totals) may reach them. The admin's own staff (operators, viewers) keep what they see today.

## Goals

- A **customer** option on a user: a viewer that is also kept out of internal modules.
- IP Book closed to customers; IP and service books can be assigned to device groups for staff.
- Dashboards shared with chosen users and groups instead of all-or-nothing.
- An admin can set a dashboard as the Home page of a user or a group.
- "New dashboard from group": one click builds a starting dashboard for a group.
- The About page shows totals only to admins.
- Live update messages carry content only for admins.
- Customers see Syslog and Probes read-only, limited to their groups; the admin assigns a probe to a customer by
  putting the probe's device in the customer's group.

## Non-goals

- No new role in the admin / operator / viewer ladder.
- No separate customer portal, no white-labelling per customer, no self-sign-up.
- No 2FA or SSO here (a later piece of work).
- Probes and syslog need no new data model: a probe is a device, and the admin puts its device in the customer's group.

## Anti-goals (a failure even if it "works")

- A customer reaches internal data by typing a URL by hand: every rule is enforced by the server, the menu only
  follows it.
- Existing shared dashboards become visible to customers after the upgrade.
- Staff lose access they have today.

## Approaches considered

1. **Customer = option on a viewer** (`users.customer`). Reuses every existing role check; one extra check where
   customers differ. **Chosen.**
2. A fourth role "customer". Every `require(Role.X)` and `ROLE_RANK` use would need revisiting; easy to miss one.
3. A separate customer portal app. Much more work, duplicates the dashboard and device views.

For dashboard sharing: join tables (`dashboard_shares` with user or group) rather than JSON id lists, so deleting a
user or group removes its shares through foreign keys. **Chosen.**

## Design

### 1. Customer accounts

- `users.customer BOOLEAN NOT NULL DEFAULT FALSE`. A customer is always a viewer: saving a user with `customer` true
  forces `role = viewer`; changing the role of a customer away from viewer is refused with a message (turn the
  option off first).
- A dependency `staff_only` (refuses customers with 403) guards: IP Book (all routes), CrowdSec (already admin-only),
  Plugin store, Terminal (open session / tickets), the AI assistant (chat, explain-problem, explain-syslog, insights)
  and settings pages (already admin-only).
- Customers keep, limited to their device groups as today: Home, Dashboards, Devices, Problems, Syslog, Probes.
  Viewer limits already apply (no ack, no downtime, no probe changes).
- `/auth/me` returns `customer`; the menu and command palette hide what customers can't use; the AI button and the
  terminal button are not shown.
- Users page (admin): a "Customer" switch on each user, and a "customer" badge in the list.

### 2. IP Book

- Customers: refused on every IP Book route (403), menu item hidden.
- `ipbook_book_groups (book_id, group_id)` (both CASCADE). Books without groups: visible to all staff, as today.
  Books with groups: visible to admins and to staff in one of those groups. Applies to overview, book view, search,
  ping (single and bulk), and anything else that returns book content.
- Book editor (admin): a multi-select of device groups, empty = "all staff".

### 3. Dashboards

- `dashboard_shares (id, dashboard_id, user_id NULL, group_id NULL)`, exactly one of user/group set, both CASCADE.
- `dashboards.shared` keeps its meaning narrowed to **all staff**: customers never see a dashboard through `shared`.
  Existing shared dashboards therefore stay hidden from customers without any data change.
- Who sees a dashboard: its owner; admins; staff when `shared`; a user named in its shares; a member of a group named
  in its shares. Lists and single reads both apply this. Editing stays owner + admin.
- Dashboard editor: "Shared with: all staff (switch) + users + groups" (admins pick users and groups; non-admins can
  keep using the all-staff switch only).
- **Assigned Home**: `users.home_dashboard_id` and `device_groups.home_dashboard_id` (SET NULL on delete), admins only.
  `/dashboards/home` resolves: the user's assignment → the first group assignment by group name → the personal Home
  as today. Assigning a Home also shares the dashboard with that user/group. An assigned Home is read-only for the
  person who gets it (the "reset" and edit actions are hidden and refused).
- **New dashboard from group** (admin): creates a dashboard named after the group with a device-status widget for
  each device of the group (cap: the first 24 by name, a note says so) and the group's problem list, shares it with
  the group, and optionally sets it as the group's Home. Built from the widget types that exist today.
- Widgets that point at a device outside the viewer's groups already fail through the device-scoped endpoints; they
  show "No access" instead of an error.

### 4. About page

- Admins: unchanged. Everyone else: version, links, nothing about devices, counts, nodes or plugins.

### 5. Live updates (found while writing this)

- `/api/ws` forwards every event (device names, check output) to every logged-in user, whatever their groups. The UI
  only uses a message as a "refresh now" signal. Admins keep the full message; everyone else gets only
  `{"type": <event type>}`, with no content.

### Notifications

- Unchanged: customers receive notifications only if the admin points a notification rule at them. Rules are
  admin-only already.

## Constraints

- NETsync is a public repo: no customer names, internal IPs or secrets in code, tests, docs or examples.
- Migrations through `db.py ADDED_COLUMNS` plus `create_all` for new tables, as the project does.
- Tests for every server-side rule (customer refused, group-scoped books, dashboard visibility, Home resolution,
  About trimming), since the server is the guard.

## Left to the builder

- Exact widget sizes and order in "New dashboard from group".
- Wording of 403 messages and of the new form fields.
- Where the "Customer" switch sits in the user form.
