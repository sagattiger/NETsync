# Users, groups and customer access

Settings → **Users & groups** (admins only).

## Roles

| Role | Can |
|------|-----|
| admin | everything, sees every device |
| operator | acknowledge, schedule downtimes, add devices, inside their groups |
| viewer | read only, inside their groups |

Viewers and operators only see the devices (and the probes, syslog and problems of those devices) in their **device groups**.

## Customer accounts

Tick **Customer account** on a user to give a customer read-only access to their own equipment:

- always a viewer (the role can't be raised while the box is ticked)
- sees only their groups' devices, probes, syslog and problems, and the dashboards shared with them
- no IP Book, CrowdSec, Plugin store, Terminal, AI assistant, threshold rules, AI tools or plugin settings: the menus are hidden
  and the API refuses them (403)
- "Share with all staff" dashboards are not shown to customers
- the About page shows only the product and version (the same for every non-admin)

Typical setup: create a group for the customer, add their devices and probes to it, create the user with **Customer account**
ticked and that group, then use **New dashboard** on the group (below).

## Dashboards for a user or a group

- In a dashboard's **Settings**, an admin can share it with chosen groups and users ("Also share with"). "Share with all staff"
  still exists and never includes customers.
- **Home page**: on a user (Edit) or on a group (Home page list) an admin picks the dashboard shown as that person's Home.
  The user's own choice wins over the group's; with several groups, the first by name that has one. Assigning a Home also
  shares it. The recipient can't change or reset an assigned Home; admins can edit it like any dashboard.
- **New dashboard** on a group builds a starting dashboard: the problem list plus one device widget per device of the group
  (the first 24 by name), shared with the group, and optionally set as the group's Home.

## IP Book groups

An IP book (or service book) can be limited to device groups in its editor (**Who sees it**). With no group chosen every
staff user sees it; with groups, only admins and staff in those groups. Customers never see the IP Book.

## Live updates

The live update socket sends the full event to admins only; everyone else gets just the event type, which the UI uses to
refresh what it shows (through the normal, group-scoped API).
