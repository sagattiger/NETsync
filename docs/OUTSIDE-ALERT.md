# Outside alert

NETsync can't warn you about its own power cut. With the outside alert it calls an address on the internet every
minute; when the calls stop, the service behind that address warns you.

The call is only made while NETsync works: the database and the queue answer, and at least one device was polled in the
last three poll intervals (15 minutes by default). So the alert also comes when the server runs but the poller is stuck.
It does not check the web page itself.

## Set it up

1. Create a check on a service **outside your network**, e.g. [Healthchecks.io](https://healthchecks.io), or an Uptime
   Kuma "Push" monitor on a server somewhere else.
2. Set its period to **1 minute** and its grace time to **5 minutes**, so an update or restart of NETsync gives no alert.
3. Choose there how it warns you (app, email, Telegram...). Don't pick something that runs on the watched network.
4. Copy the check's ping URL into **Settings → General → Alerting → Outside alert**, save, and press **Send a signal
   now**.

The URL is stored as a secret: it is masked in the settings, only administrators can change it, and it is never logged.
To switch the alert off, pause the check at the service, then empty the field.
