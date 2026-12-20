# Couch Pups Boarding

Self-hosted overnight boarding and daycare for a small business. Django, SQLite and local static assets. No cloud account, email service or API key required. The app uses USD and pounds. Version 0.2.45.

Dropdowns use the site theme and mark the current choice with a checkmark. Use the arrow keys or type the first letters of an option in the open menu, then press Enter to select or Escape to close. Browsers without popover support keep their built-in selector.

## Fresh installation

Use a dedicated Debian 13 LXC, VM or bare-metal host with systemd. From this source directory as root, run the installer. It creates a restricted service account, installs Python dependencies, initializes private storage and starts a loopback-only service. Inspect the script first. It refuses to replace an existing installation.

```sh
sh deploy/install.sh
cat /var/lib/couch-pups/setup-code
```

Forward the port from your workstation using `ssh -N -L 8787:127.0.0.1:8787 user@server`. Open [local setup](http://127.0.0.1:8787/setup/) and enter the one-time server code. Set a unique password of at least 14 characters. The browser suggests a time zone during initial setup. The six-step guide starts with empty business values. It saves each step when you continue. You can resume from the dashboard or reopen the guide under Settings. Enable two-factor authentication under Settings → Password & two-factor. Keep a protected copy of the authenticator key for recovery.

### Other hosts and development

Use Python 3.13 with venv and system time zone data. Run these as an unprivileged user from the repository.

```sh
umask 077
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export BOARD_DATA="$PWD/../private-data"
python manage.py migrate
python manage.py initialize
cat "$BOARD_DATA/setup-code"
python manage.py test
python serve.py
```

Keep BOARD_DATA consistent for every command. Without it the default is the local ignored .data directory. Store data on a local filesystem. Keep backups, logs and exports outside the repository.

### Docker

```sh
docker build -t couch-pups .
docker run -d --name couch-pups --restart unless-stopped -p 127.0.0.1:8787:8787 -v couch-data:/data couch-pups
docker exec couch-pups cat /data/setup-code
```

Set `-e BOARD_URL=https://boarding.example.com` when creating a proxied container. Keep the same named volume on upgrades. Only the reverse proxy should be reachable publicly.

## Private LAN access

The default listener is loopback. For direct HTTP on a trusted private network, set all three variables before launching serve.py. Replace the example address and subnet with your server's LAN settings.

```sh
export BOARD_BIND=10.0.0.15:8787
export BOARD_URL=http://10.0.0.15:8787
export BOARD_LAN=10.0.0.0/24
python serve.py
```

Under systemd put the assignments without export in /etc/couch-pups.conf and restart the service. This requires an RFC 1918 IPv4 subnet including the server address. The app checks the direct peer address. Restrict the port at the firewall too. HTTP sends credentials and session data without encryption. Never port-forward it. Prefer HTTPS before entering real client records.

Generic installations show terminal instructions for the selected data directory. Set BOARD_PLATFORM=proxmox to show the LXC Console steps. The Docker image sets BOARD_PLATFORM=docker and displays an example Docker command.

## HTTPS and reverse proxies

Finish setup privately before enabling external access. Use a dedicated hostname. On the system installation put `BOARD_URL=https://boarding.example.com` in /etc/couch-pups.conf, replace the example domain and restart with `systemctl restart couch-pups`. Set the environment variable directly for other deployments. This enables HTTPS redirects, secure cookies, a host allowlist and one year of HSTS for that host. Confirm TLS and DNS before enabling HSTS. The app deliberately leaves subdomain HSTS and preload off.

Adapt [the Caddy site block](deploy/Caddyfile) for a same-host proxy. Validate Caddy's configuration before reloading. For another proxy, preserve Host, overwrite X-Forwarded-Proto with the actual scheme and X-Real-IP with the client address, and limit requests to 10 MB. Prevent direct access to Gunicorn. For a proxy on a different host, route through a private tunnel or restrict the private listener to the proxy with firewall rules. Never trust forwarded headers from arbitrary clients. Avoid recording intake paths, query strings, credentials and contact details in logs.

Review [Django’s deployment checklist](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/) and [Caddy’s proxy header behavior](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy). Run `python manage.py check --deploy` under the production environment. Verify HTTPS, rejected foreign hosts, login, two-factor and upload limits on your real endpoint. Review dependencies and apply security updates. This project has not had an independent security audit.

## Team and dashboard

The first account is the administrator. Upgrading a single-user installation keeps that account and its existing credentials. In **Team**, choose a username and role, then share the one-time invitation privately. It expires in 24 hours. **Replace link** cancels any earlier invitation. Employees set their own password and can enable two-factor authentication by selecting their username.

- **Care** can see client contact details and schedules, check dogs in and out, complete or reopen meetings and record daily care. Booking prices are hidden.
- **Coordinator** also manages intake, client profiles, vaccinations, medication schedules, bookings and meetings. Coordinators can view booking prices and balances.
- **Administrator** controls team access, settings, backups, updates, payments, invoices and financial reports.

Use **Save role** to change employee permissions. **Disable access** invalidates sessions, the password and unused invitations. **Reinvite** lets the employee set a new password. Their history, dashboard preferences and any existing two-factor enrollment remain intact. Restoring a backup also restores user access as of the snapshot. Review the team after a restore.

In **Settings → Appearance**, select Light, Dark or System (default). Existing saved preferences stay in place. Changes save immediately for your account on all devices. System follows the device’s color preference. All roles can change their own appearance. Sign-in, public intake and invoices stay light.

In setup step 2 or **Settings → Daily updates for owners**, administrators can choose how the whole team tracks owner updates. By default the dashboard shows progress and Daily care includes a checklist. Choose **Track updates in Daily care only** to hide dashboard reminders, or **We don’t offer daily updates** to hide both. Previous records are kept. Marking an update as sent records it without sending a message.

Use **Dashboard → Add** for a new dog, owner, booking or meet and greet. Select the sliders icon on the dashboard to show, hide or reorder sections with the up and down arrows. Daily care appears first by default. Choose progress bars or a compact Daily care list. Save to apply the layout to your account. In Daily care popups, unfinished tasks come first. Completed meals and updates show the time. Recorded medication doses distinguish given and skipped doses. Due doses appear only in the Daily care bar. Hiding that section hides the dashboard count. Overdue arrivals and departures are grouped together. The optional monthly calendar shows bookings and meetings without creation controls. Open **Calendar → Add** to create a booking or meet and greet.

Select the month heading on either calendar to choose a month. Select the year inside the picker to jump between years. The calendar keeps its filter and has its own date independent of Financial summary. Both calendars show up to six rows per week. Each dog has a separate bar, even in a shared booking. Each meet & greet uses one row. Select **+N more** under a date to expand that week, or **Expand all** beside Today to see the full month. On phones the controls show **+N** and a double chevron. Select any dog’s bar to open the shared booking.

Open the bell in the workspace header to review notifications. Everyone sees unconfirmed arrivals and departures from previous days and today’s capacity warnings. Administrators also see outstanding balances after checkout. The bell loads 25 notifications at a time as you scroll. There is no limit on unresolved items. The badge counts unread notifications across all batches. A blue dot and tinted row mark new items. As you scroll through the list, each notification is marked read and its highlight fades. Select a row to open its booking or calendar. Use **×** for one notification or **Delete all** for the current inbox, including items below the loaded batch. Deletion applies to your account across devices. Deleted notifications disappear from the list. Resolving an issue removes its notification for everyone. Reading or deleting a notification never changes a booking or payment.

Today’s schedule includes unconfirmed arrivals and departures with their original dates. The × beside a reminder removes it from your schedule and inbox. Completing the actual check-in or checkout resolves the reminder for everyone. The Today’s schedule heading, count and Calendar link sit above the activity card. The card stays visible with a zero count when all activities are complete. Select a schedule entry, checked-in dog, upcoming visit or meeting, overdue payment or calendar event to open the full record in a dialog. Edit and save inside the dialog. Close with the × button, Escape or a click outside the dialog. After a save, the original dashboard or calendar refreshes. Invoices open separately for printing. Editing and financial actions depend on your role.

A dog can have a primary owner and an optional co-owner. Both profiles link to the same dog. Bookings, balances and credits stay with the primary owner. Search for either owner when choosing a dog. Only staff with profile editing access can link a co-owner. Owner addresses are optional.

## Operating guide

1. Step 1 covers business name and time zone. In Step 2, choose capacity, opening time, drop-off hours, a pickup deadline, daily update reminders and any late pickup fees. New bookings prefill Pickup by, or leave pickup blank if no deadline is set. Earlier pickups from opening time are within hours. Drop-offs start at opening unless you choose a later start. Leave either end of a time range blank to omit that limit. Appointments outside normal hours show a warning and can still be saved. Being outside normal hours never adds a fee by itself. For a separate daycare schedule, set Daycare opens and Daycare pickup by. These hours apply to both drop-off and pickup. If only the closing time is set, daycare starts at business opening. Leave both blank to share the standard hours. Step 5 covers holiday dates. Zero deposit or discount disables that option. Set holiday ranges with inclusive first and last nights. A zero holiday rate uses the normal rate.
2. Invite a new client with a single-use seven-day link or enter an owner manually. Each link adds one owner and one dog. Select an owner in Owners to view their dogs, bookings and balances or add another dog. On New dog, search for an owner by name, phone number or email. Use **+ New owner** to save and select a new profile without leaving the form. The dog’s last name starts with the owner’s last name and can be changed or cleared. Existing owner and dog names split at the first space during upgrade. Check compound names after upgrading. US and Canadian numbers are formatted automatically. Dog profiles and client intake accept JPG, PNG, WebP, HEIC and HEIF photos up to 8 MB. The pixel limit is 50 megapixels for HEIC/HEIF and 20 megapixels for other formats. The server stores only a resized JPEG of the primary image, with metadata removed, in SQLite. Treat the link as private. Review client instructions before check-in.

   Use the calendar and clock buttons or type a date like April 4, 2025, 4 Apr 2025, 4/4/25, 04042025 or 2025-04-04. Dates display as MM/DD/YYYY. Ambiguous numbers use month first. Two-digit years 00–68 mean 2000–2068 and 69–99 mean 1969–1999. You can also type today, yesterday or tomorrow. Times like 230pm, 2:30 pm and 1430 all display as 2:30 PM. Without AM or PM, the app uses a 24-hour clock. Relative dates and the clock use the business time zone.
3. Open a meet & greet in Today’s schedule and select **Mark complete** to remove it from the schedule. You can also mark it complete in Meet & greets. Use the Completed filter to reopen it or select Create booking to bring over requested dates. Search by dog or owner name, then select one or more dogs from the same household. Calendar bars include the pickup date and wrap at the week boundary. An amber circle marks today. Upcoming boarding stays are teal and daycare visits are blue. Both turn deep teal at check-in and gray at checkout. Checked-in daycare visits keep a blue stripe. For daycare, pick a check-in date and optionally use **Add more daycare dates** to select up to 100 visits across months. Each date gets the same dogs, times, notes and fees. Preview price shows both the daily quote and combined total. Any conflict blocks the whole batch. Once saved, edit, cancel and record payments for each visit separately. Overlaps for the same dog are rejected. Preview price before saving to see the number of boarding nights and the total.
4. Rates are per dog. The long-stay threshold counts all nights, excluding checkout. Discounts apply to room charges including holiday nights. Each additional dog can receive a separate discount. Best chooses the larger discount per eligible dog. Sequential applies the second reduction to the remaining price. Add caps the combined discount at 100%. Rounding uses decimal cents. Fees are outside discounts.
5. Late fees are optional by service. Each rule is a fixed amount per dog or booking. Only the latest cutoff strictly passed applies. Price changes do not change these amounts. Deposits use the scheduled quote including fees. Editing dates, service or dogs refreshes pricing. Other edits keep saved rules unless you select recalculation.
6. Upcoming check-ins, check-outs and meet & greets each show six entries per page starting tomorrow. Each list remembers its own range of 3, 7, 14 (default), 30, 60 or 90 days. Use arrows or page numbers to browse each list independently. Check dogs in to move them from today’s arrivals to Currently here and Daily care. Same-day pickups stay on the schedule until checkout. Breakfast starts the morning after the booked drop-off date, regardless of arrival time. Same-day daycare visits are excluded. Select the Daily care heading to open the page. Select a task to use its checklist in a dialog. Completed items move below outstanding work in the dialog. Use Undo or Correct record to reopen them. Close the dialog to see updated counts. Dog cards flag allergy notes and medication notes or active schedules for today. The dose count uses scheduled medication only. Mark breakfast, dinner and updates individually. Updates are tracked manually. Correct a mark with Undo. On checkout confirm actual pickup time to settle fees. For a changed pickup date edit the booking first.
7. At checkout, administrators can review the balance after pickup fees and record a payment, a tip or both. Leave the checkbox off to keep the balance open. The booking amount starts at the remaining balance. Reduce it for a partial payment or enter 0 for a tip only. Choose a payment method and category from the dropdowns or select Other to enter a custom label. Previously used labels are available on future payments. The transaction uses today's business date. Use the booking's Transactions section for another date or a separate payment method. Undoing checkout leaves recorded payments intact.
8. Enter tips separately from the booking amount. A $90 payment with a $15 tip for a $75 stay uses $75 in Booking amount and $15 in Tip. The same split works for refunds. Tips count toward cash receipts and stay separate from booking balances and deposits. In CSV exports, Amount USD already includes the amount in Tip included USD. Dollar fields accept typed or pasted US amounts such as $1,250.50.
9. Record money actually received and refunds against bookings. A positive payment categorized as Deposit satisfies the deposit request, even below the quoted percentage. The balance always uses actual payments less refunds. Fully refunding a deposit or removing its category restores the usual deposit calculation based on cumulative net payments. Cancellations waive the quote and leave paid amounts as credits until refunded. Payments and financial reports track records only. No money is transferred. Payments shows outstanding balances across all dates, including any deposits still due. Search by dog or owner and use the Refunds tab to find overpayments and credits from paid cancellations. Recording a refund reduces the credit on that booking.
   - In **Finances**, choose a month or year and select one of the four totals. **Settings → Financial reporting** sets the default report for the business. The initial default is **Cash received**.
   - **Cash received** includes payments, deposits, tips and other income on the transaction date. Expenses and refunds are money out. Net cash flow is the difference. Switch between **Bar** and **Line** on the cash flow chart. Your account remembers this choice across browsers and devices for both Finances and the dashboard Financial summary. Bar is the default. Select a period on either chart to filter the transaction list. The CSV always exports all transactions in the selected period, including tips in the amount.
   - **Earned revenue** and **Remaining projected revenue** divide the discounted booking total by service date. Each night counts on its start date, with holiday pricing and discounts from the saved quote. A checked-in night moves from projected to earned at local midnight. Same-day daycare and pickup fees move at checkout. Other fees count on pickup day. Completed stays count on their scheduled service dates, so correct any date changes before checkout. Cancelled bookings and unconfirmed past arrivals earn nothing. Tips, payments, refunds, credits and expenses affect cash or balances separately. Expand a week or month to see the individual bookings.
   - **Total projected revenue** adds earned and remaining projected revenue for the selected month or year. A service moves between those two categories as it is delivered. Cash received stays separate, so a prepayment never adds a second copy of a booking. Expand a week or month to see both amounts and the bookings behind them.
   - Older quotes saved only a holiday count. The upgrade uses the holiday calendar when the number of matching nights agrees with the quote. If the count differs, the report divides the discounted room total evenly across nights. Saved prices stay unchanged.
   - **Upcoming collections** looks forward from today, independently of the selected report period. It groups open bookings by pickup month. Payments and applied credits reduce the amount left to collect. Prepaid visits still contribute to projected service revenue. These are different views of the same bookings, so don't add cash receipts to service revenue.
   - Choose **Add transaction → Expense** to select a category or enter your own under **Other…**. The payment method is optional. Choose a preset or select **Other…** to enter a custom method. Saved categories and methods appear in their dropdowns on future expenses. Attach an optional PDF or photo (JPG, PNG, WebP, HEIC or HEIF) up to 8 MB. Photos are converted to JPEG and resized to at most 2600 pixels on the long side. PDFs download as submitted. Open receipts from the transaction list or edit the expense to add another or remove one. Only administrators can access receipts. Database backups include them, so allow space for attachments and keep backups private.
   - The source chart shows receipts before refunds. Payment methods show receipts after refunds. Expense categories exclude refunds. It is a cash ledger without tax calculation, bank integration or double-entry accounting.

## Recording payments

The administrator dashboard shows **Overdue payments** by default. It lists the five oldest completed bookings with a positive balance and the total for all such bookings. Select **View all** to see every unpaid checkout, or **Record payment** for a specific booking. The optional **Financial summary** shows all four report totals for the selected month or year. Select a total to chart it. Cash received opens the cash flow chart with money in, money out and net cash flow. Total projected revenue shows the earned and remaining amounts for each period. The Finances link opens the selected report for the same dates. Select the displayed month to browse by year, then choose any month. Select the year above the months to jump across years. The arrows beside the displayed period step one month or year at a time, independently of the dashboard calendar. Hover over or select a period on the bar or line chart for its totals. Select it again to clear the selection. Open Finances for the full report.

Open **Record payment** in Payments or on an owner profile. Choose **Boarding** to find an unpaid stay and record a deposit or payment. The owner profile limits both options to that owner's bookings.

Choose **Daycare** for one or more visits. If you started in Payments, choose an owner. Select individual visits, whole weeks or all open daycare visits. The suggested amount covers their unpaid balances. A smaller payment goes to the earliest selected visit first. A single optional tip goes to the first visit. Use the date you received the payment, even for future bookings.

Finances shows one payment. Open it to see the amount applied to each visit. Choose **View invoice** for a combined daycare invoice, then **Print or save PDF**. Administrators can reopen it from **Daycare invoices** on the owner profile. Each invoice lists the visits that received money from that payment. The payment and tip are shown separately from current balances, which reflect later payments, credits, cancellations and refunds. Undoing a grouped payment removes its invoice. Share the saved PDF with the client. The page requires an administrator login. The CSV lists each allocation with a shared Daycare payment ID. Use the booking for an actual refund. If a payment was entered by mistake, use **Undo payment record** on the grouped payment to remove all its allocations together.

## Owner credits

Administrators can open an owner profile and choose **Add credit**. Enter a positive amount and an optional reason. Use **Reduce unused credit** with a reason to correct an issuance. The profile keeps a history of changes, including the administrator and related booking. Payments lists available owner credits separately from refunds due on specific bookings.

At checkout, choose **Apply owner credit** and use any amount up to the smaller of the available credit and booking balance. The payment field updates to the remaining charge. Leave the payment option off for a credit-only checkout. Credit cannot cover tips. Confirming applies the credit and any payment together. The invoice lists credit separately. Undoing checkout restores the credit and preserves any payment. Credit is noncash and excluded from cash reports and CSV exports.

## Health, capacity and invoicing

- Open a dog profile to add vaccine names and valid-through dates. Vaccinations lists missing records and highlights expiration within 30 days. Selecting dogs in a booking flags missing records and, before dates are set, records expired or expiring within 30 days. With dates, the check uses the last day of the stay or the latest selected daycare visit. Records valid through that date are accepted. These notices are informational.
- Each medication schedule is one daily time, an inclusive date range and instructions. Create a separate schedule for another time. Daily care and its dashboard popup show every dose scheduled today for checked-in dogs. Upcoming doses appear in gray with their due times. Mark given and Skip become available when each dose is due. The Daily care bar shows doses handled out of all scheduled today. Given and skipped doses advance the bar. A correction reopens a dose. The due count only includes unresolved doses that have reached their scheduled time in the business time zone. Record a given or skipped dose. Skips and corrections require reasons. The dog profile shows the 40 most recent entries. The app records user instructions and does not determine doses.
- Set an optional capacity across daycare and boarding. Calendar counts the peak simultaneous dogs, with departures freeing a space at that time. Warnings appear on price preview, saved bookings and the dashboard. They do not block saving.
- Open a booking → Invoice → Print or save PDF. This is a current statement with a stable booking number. Save the issued PDF externally if you need an immutable copy. Booking notes, care notes and internal payment memos stay off invoices.

## Backup and maintenance

Run the supplied supervisor via python serve.py for backups and updates. When running, it checks every 15 minutes and takes one verified local snapshot per business day at or after 3 AM. Settings → Backups & updates shows the latest snapshots and provides manual backup. BOARD_DATA/backups retains the latest 14 daily copies plus all manual and pre-update copies. Monitor disk space and copy snapshots to encrypted, separate storage. A local snapshot cannot recover a lost disk.


From the installed app directory with its Python environment and BOARD_DATA set, run `python manage.py backup /path/to/new-private-directory`. The parent must exist. This captures the SQLite database, photos and application key and drops active sessions from the snapshot. Never commit or publish it. Encrypt backups off-host. Protect the live database and volume too, as they contain contact details, authenticator keys and health notes. Schedule regular backups and rehearse recovery.

To restore, stop the service, preserve the current data directory, then copy the matching database and secret into an empty service-owned private directory. Set BOARD_DATA to it. Use the matching source version, run migrate and restart. Verify sign-in and booking balances. On a first-run database without users, run initialize for a new setup code. Use Django's changepassword command for password recovery. Schedule clearsessions periodically.

Before upgrading, back up and keep the previous source and environment. Stop the service, stage reviewed code in a clean directory, install the pinned dependencies, run tests and migrate against the persistent data, then restart. Revert both code and snapshot if a migration must be undone. The in-app updater never installs an update automatically.

## Signed GitHub updates

The Debian and Docker installations check this repository daily. Open **Settings → Backups & updates** as an administrator to check now, pause or resume checks, or install a verified update. A bell notification opens the same page when a newer version is available. Installation always requires an administrator’s password and their authenticator code if enabled.

The app downloads a signed version file from GitHub over HTTPS. It sends no application records, settings, credentials or telemetry. Like any web request, GitHub receives the network address of the connecting host. The app verifies the version and SHA-256 digest using Sigstore and the pinned GitHub Actions signing workflow. It fetches the package only for installation. The supervisor independently checks the package before stopping workers. A change to the supervisor or pinned dependencies requires a host upgrade.

**Offline updates.** Download the [Boarding update](https://github.com/kochjoey/couch-pups-boarding/raw/refs/heads/main/downloads/couch-pups-boarding.cpupdate) on a connected device. Select **Upload an update** and verify the file, then review the version before installing. Only signed Boarding releases newer than the installed version are accepted.

**Recovery.** Finish any edits before updating. The supervisor saves a database backup, migrates the new version, checks startup and restarts the workers. A failed switch recovers the previous code and database. Manual rollback restores the pre-update data and signs everyone out. Changes since the update will be absent from the restored database. A safety backup is taken first.

**Existing installations.** The first migration from the legacy Git tag updater requires a one-time supervisor upgrade. Back up your data and preserve the previous app. Install the reviewed source and the pinned requirements in a new virtual environment, configure `BOARD_REPOSITORY=kochjoey/couch-pups-boarding`, and restart the service once. Keep the existing data directory and secret. The supervisor tracks active and previous code in BOARD_DATA/release-state and stages releases under BOARD_DATA/releases. Do not copy machine-specific pointers to a different server.

### Publishing an update

The repository owner approves each release in GitHub Actions. There is no long-lived release key to create or copy. Enable two-factor authentication for maintainers. Protect the default branch against deletion and force pushes. Limit write access and review workflow changes carefully.

1. Review the code, bump VERSION, update RELEASE.md and run the tests on fictional data. Review new runtime paths for private content before listing them in deploy/runtime-files. Keep local history, client data, business settings, backups, credentials and server configuration out of the repository.
2. From the clean, reviewed commit on Linux with Python 3.13 and Git, run `python3 deploy/build_update.py ../release`. The builder reads the approved files directly from Git. Compare the tested source with the source published on main.
3. Open [Publish Boarding update](https://github.com/kochjoey/couch-pups-boarding/actions/workflows/release.yml), select **Run workflow** on **main** and paste the single line from release.txt. The line identifies the exact version and package digest. Approve only an independently reviewed build.
4. GitHub rebuilds the package, compares the digest and runs the tests. A separate workflow pinned by commit signs only the owner’s approval line using a short-lived GitHub Actions identity. The publishing job verifies the signature and commits just the version file and package under downloads/. The public Sigstore log records signing information. Do not reuse version numbers.
5. Verify the release on a separate test installation before inviting administrators to install it. Each instance verifies the public proof offline, including the repository, workflow revision, branch, trigger, and runner identity. A signing workflow change or trust-root refresh requires a reviewed host upgrade.

The repository owner account can authorize software updates. Protect that account and its recovery methods. Signing verifies provenance and integrity. It does not guarantee that a change is free of bugs.
