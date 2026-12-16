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

## Two-factor login

Every user can turn on two-factor login in **Profile → Two-factor login**: scan the QR code with an authenticator
app (Google Authenticator, Microsoft Authenticator, Authy, 1Password…), type a code, and save the eight recovery
codes. From then on signing in asks for the 6-digit code after the password; a recovery code works instead, once.

It is optional. While it is off, NETsync asks after every sign-in whether to set it up ("Not now" or "Set it up").
An admin can turn it off for someone who lost their phone (**Users & groups → Edit → Turn off their two-factor
login**); the 2FA tag in the user list shows who has it on.

## Monthly availability report

**Users & groups → a group → Report**: tick **Email it every month** and NETsync emails the report on the 1st (at
07:00 server time) for the month before. It goes to the group's members who have an email address plus any extra
addresses you add. **Preview** shows any of the last 12 months, **Send now** emails it straight away.

The report has the average availability, uptime % per device (from Ping loss or SNMP; probes from their checks), the
services that were down at some point, and the month's problems with how long each lasted. Scheduled maintenance
counts neither as down time nor as part of the month.

## Maintenance

**Maintenance** in the menu (operators and admins) schedules planned work for a whole group or picked devices: no
alerts during it, and it doesn't count against availability. With **Tell the customers** on, customer accounts in
those devices' groups see a banner in NETsync and get an email with the time, your message and their own devices,
and another if you cancel it.

## Email

Reports and maintenance emails use the SMTP server in `.env`: `NETSYNC_SMTP_HOST`, `NETSYNC_SMTP_PORT` (587 for
STARTTLS, 465 for TLS), `NETSYNC_SMTP_USER`, `NETSYNC_SMTP_PASSWORD` and `NETSYNC_SMTP_FROM`. Restart after changing
them (`docker compose up -d`).

## AI memory

The AI chat keeps short facts between conversations. Open the chat → **Memory** (the note icon) to add, edit, pin or delete them,
or write `remember that …` in the chat. On a device page, `remember that this router …` links the fact to that device.

- Only facts that share words or a device with the question are sent. **Pinned** facts go with every question (110 words in total).
- Operators and admins can change the memory. Everyone with access to the chat can read it, except facts about devices outside
  their groups. Passwords and keys are refused; keep those in the IP Book.
- The **Personality** (Setup → AI assistant → Chat) sets the tone; the first 80 words are used.
- Memory is used in the chat only, not in the AI's comments on events, because customers can read those.

## Ignoring a device

Device → Settings → **Ignore this device**, for something you switched off on purpose. It is no longer polled or pinged, sends no
alerts, and is left out of Problems, the Home counters, the maps, public dashboards and the AI's answers. It stays in the Devices
list marked **IGNORED**, with its history. The ignored time doesn't count in the monthly report; problems from before it do.
**Monitor again** brings it back.
