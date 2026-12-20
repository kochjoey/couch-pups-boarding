import csv
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pyotp
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from PIL import Image

from .models import (
    Business,
    Care,
    Dashboard,
    Dog,
    Entry,
    Factor,
    Holiday,
    Invite,
    LateRule,
    Meet,
    Owner,
    Stay,
)
from .phones import format_phone


class Pricing(TestCase):
    def setUp(self):
        self.biz = Business(
            rate=100,
            daycare=30,
            holiday=120,
            deposit=20,
            minimum=5,
            discount=15,
            extra=10,
        )
        self.start = date(2030, 1, 10)

    def quote(self, n=5, count=1, pickup=time(12)):
        stay = Stay(
            start=self.start,
            end=self.start + timedelta(days=n),
            departure=pickup,
            service="Boarding" if n else "Daycare",
        )
        stay.price(self.biz, count)
        return stay

    def test_threshold_and_holiday(self):
        self.assertEqual(self.quote(4).total, 400)
        self.assertEqual(self.quote(5).total, 425)
        Holiday.objects.create(
            name="Peak",
            start=self.start + timedelta(days=3),
            end=self.start + timedelta(days=5),
        )
        s = self.quote(5)
        self.assertEqual((s.rates["days"], s.total), (2, 459))
        self.biz.rate = 200
        s.fee = 10
        s.price(self.biz, 1, False)
        self.assertEqual((s.total, s.due), (469, Decimal("93.80")))

    def test_discounts(self):
        self.assertEqual(self.quote(1, 3).total, 280)
        self.assertEqual(self.quote(5, 2).total, 850)
        self.biz.extra = 20
        self.assertEqual(self.quote(5, 2).total, 825)
        self.biz.combination = "sequential"
        self.assertEqual(self.quote(5, 2).total, 765)
        self.biz.combination = "add"
        self.assertEqual(self.quote(5, 2).total, 750)
        self.biz.extra = 100
        self.assertEqual(self.quote(5, 2).total, 425)

    def test_optional_rules(self):
        self.assertEqual(self.quote(1, 1, time(23)).late, 0)
        LateRule.objects.create(cutoff=time(11), amount=12, per_dog=False)
        self.assertEqual(self.quote(1, 2, time(11)).late, 0)
        self.assertEqual(self.quote(1, 2, time(11, 1)).late, 12)
        LateRule.objects.create(cutoff=time(16), amount=19)
        self.assertEqual(self.quote(1, 2, time(16)).late, 12)
        s = self.quote(1, 2, time(16, 1))
        self.assertEqual(s.late, 38)
        LateRule.objects.all().delete()
        s.actual = time(14)
        s.price(self.biz, 2, False)
        self.assertEqual(s.late, 12)
        self.assertEqual(s.due, Decimal("45.60"))
        self.assertEqual(self.quote(0, 2, time(20)).total, 60)


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class Workflows(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            "operator", password="a-fictional-test-password"
        )
        self.client.force_login(self.user)
        self.biz = Business.objects.create(
            rate=60,
            daycare=30,
            holiday=100,
            deposit=20,
            business_opens=time(7),
            pickup_closes=time(17),
            opens=time(8),
            closes=time(16),
        )
        self.o = Owner.objects.create(first_name="Example", phone="000")
        self.d = Dog.objects.create(owner=self.o, first_name="Pip")
        self.today = timezone.localdate()
        self.params = dict(
            dogs=[self.d.pk],
            service="Daycare",
            start=self.today,
            arrival="08:00",
            departure="14:00",
            fee=0,
        )

    def book(self):
        res = self.client.post("/stay/new/", self.params)
        self.assertEqual(res.status_code, 302, res.content[:300])
        return Stay.objects.get()

    def test_personal_appearance(self):
        path = "/settings/appearance/"
        admin = self.client
        system = 'media="screen and (prefers-color-scheme: dark)"'
        self.assertContains(admin.get("/"), system)
        self.assertContains(
            admin.get("/settings/"), 'value="system" aria-pressed="true"'
        )
        admin.post("/dashboard/customize/", {"rounds": "on"})
        self.assertEqual(Dashboard.objects.get(user=self.user).theme, "system")
        self.assertContains(admin.get("/"), system)
        self.assertNotContains(admin.get("/"), 'id="appearance"')
        self.assertRedirects(
            admin.post(path, {"theme": "dark"}), "/settings/#appearance"
        )
        admin.post("/dashboard/customize/", {"schedule": "on"})
        self.assertContains(admin.get("/"), 'media="screen"')
        self.assertContains(admin.get("/calendar/"), 'media="screen"')
        self.assertNotContains(Client().get("/login/"), 'id="dark-theme"')
        self.assertRedirects(Client().post(path, {"theme": "dark"}), "/login/")
        for staff in (False, True):
            user = User.objects.create_user(f"staff{staff}", is_staff=staff)
            client = Client()
            client.force_login(user)
            self.assertContains(client.get("/"), 'href="/settings/appearance/"')
            self.assertContains(client.get(path), system)
            self.assertContains(client.get(path), 'value="system" aria-pressed="true"')
            self.assertNotContains(client.get(path), "Business &amp; rates")
            self.assertNotContains(client.get(path), 'name="rate"')
            self.assertEqual(client.post(path, {"theme": "invalid"}).status_code, 400)
            response = client.post(
                path,
                {"theme": "system", "user": self.user.pk, "rate": "500"},
                headers={"Accept": "application/json"},
            )
            self.assertEqual(response.json(), {"theme": "system"})
            self.assertContains(
                client.get("/"), 'media="screen and (prefers-color-scheme: dark)"'
            )
            self.assertEqual(client.get("/settings/").status_code, 403)
            self.assertEqual(Dashboard.objects.get(user=user).theme, "system")
        self.biz.refresh_from_db()
        self.assertEqual(self.biz.rate, 60)
        self.assertEqual(Dashboard.objects.get(user=self.user).theme, "dark")
        self.assertNotContains(
            admin.get(f"/stay/{self.book().pk}/invoice/"), 'id="dark-theme"'
        )
        admin.post(path, {"theme": "light"})
        admin.post("/dashboard/customize/", {"rounds": "on"})
        self.assertContains(admin.get("/"), 'media="not all"')
        self.assertContains(
            admin.get("/settings/"), 'value="light" aria-pressed="true"'
        )

    def test_dashboard_choices_and_calendar(self):
        stay = self.book()
        calendar = self.client.get("/calendar/")
        self.assertContains(calendar, 'class="add-event"', count=1)
        self.assertContains(calendar, 'href="/meet/new/"')
        self.assertContains(calendar, 'href="/stay/new/"')
        self.assertNotContains(self.client.get("/"), 'id="dashboard-calendar"')
        path = "/dashboard/customize/"
        self.assertRedirects(
            self.client.post(
                path,
                {
                    "calendar": "on",
                    "meetings": "on",
                    "departures": "on",
                    "payments": "on",
                },
            ),
            "/",
        )
        home = self.client.get("/")
        self.assertContains(home, "Upcoming check-outs")
        self.assertContains(home, "Upcoming meet &amp; greets")
        self.assertContains(home, "Financial summary")
        self.assertContains(home, "No transactions recorded this month.")
        self.assertNotContains(home, 'id="currently-here"')
        self.assertNotContains(home, 'data-upcoming="arrivals"')
        self.assertContains(home, f'href="/stay/{stay.pk}/"')
        self.assertNotContains(home, "New booking on")
        embedded = self.client.get("/?month=2026-12&show=meets")
        self.assertContains(embedded, "December 2026")
        self.assertContains(
            embedded, "?month=2027-01&amp;show=meets#dashboard-calendar"
        )
        self.assertNotContains(embedded, f'href="/stay/{stay.pk}/"')
        other = Client()
        other.force_login(User.objects.create_user("another"))
        self.assertContains(other.get("/"), "Currently here")
        self.assertNotContains(other.get(path), "Financial summary")
        other.post(path, {"user": self.user.pk, "payments": "on", "calendar": "on"})
        self.assertNotContains(other.get("/"), "Financial summary")
        self.assertContains(self.client.get("/"), "Financial summary")
        self.assertContains(self.client.get("/"), "Upcoming check-outs")

    def test_carryover_reminders_are_personal_and_resolve_with_booking(self):
        booking = self.book()
        booking.start = booking.end = self.today - timedelta(days=1)
        booking.save()
        endpoint = "/notifications/"
        home = self.client.get("/")
        self.assertContains(home, 'id="notice-bell"', count=1)
        self.assertNotContains(home, 'class="attention"')
        self.assertContains(home, "Today’s schedule <em>1</em>")
        self.assertContains(home, "Awaiting confirmation · Earlier dates")
        self.assertContains(home, 'class="schedule-row carryover"', count=1)
        item = home.context["inbox"]["confirmations"][0]
        self.assertEqual(item.kind, "arrival")
        self.assertEqual(home.context["inbox"]["unread"], 1)
        second = Client()
        second.force_login(self.user)
        staff = Client()
        employee = User.objects.create_user("operator2")
        staff.force_login(employee)

        def act(action):
            return self.client.post(
                endpoint, {"action": action, "key": item.key, "user": employee.pk}
            ).json()

        self.assertEqual(act("read")["unread"], 0)
        self.assertEqual(second.get(endpoint).json()["count"], 1)
        self.assertEqual(second.get(endpoint).json()["unread"], 0)
        self.assertEqual(act("clear")["count"], 0)
        self.assertContains(second.get("/"), "Today’s schedule <em>0</em>")
        self.assertNotContains(second.get("/"), "Awaiting confirmation · Earlier dates")
        self.assertEqual(act("read")["count"], 0)
        self.assertFalse(second.get(endpoint).json()["panel"].strip())
        self.assertNotContains(second.get("/"), item.key)
        self.assertEqual(
            self.client.post(
                endpoint, {"action": "restore", "key": item.key}
            ).status_code,
            400,
        )
        self.assertEqual(staff.get(endpoint).json()["unread"], 1)
        self.assertEqual(staff.get(endpoint).json()["count"], 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, "Booked")
        booking.status = "Checked in"
        booking.save()
        for session in [second, staff]:
            result = session.get(endpoint).json()
            self.assertEqual(result["unread"], 1)
            self.assertIn("Confirm departure", result["panel"])
            self.assertNotIn("Confirm arrival", result["panel"])
        self.assertEqual(
            self.client.post(
                endpoint, {"action": "clear", "key": item.key}
            ).status_code,
            400,
        )
        self.client.post("/dashboard/customize/", {"rounds": "on"})
        hidden = self.client.get("/")
        self.assertNotContains(hidden, 'class="agenda"')
        self.assertContains(hidden, "Confirm departure")
        booking.status = "Cancelled"
        booking.save()
        self.assertFalse(second.get(endpoint).json()["panel"].strip())
        self.assertEqual(staff.get(endpoint).json()["count"], 0)

    def test_notification_batch_read_and_delete_are_limited_to_user_and_keys(self):
        def add(day):
            date = self.today - timedelta(days=day)
            stay = Stay.objects.create(start=date, end=date, departure="13:00")
            stay.dogs.add(self.d)

        for day in range(1, 4):
            add(day)
        url = "/notifications/"
        home = self.client.get("/")
        self.assertContains(home, "Delete all")
        self.assertNotContains(home, "notice-filters")
        self.assertNotContains(home, 'data-action="restore"')
        self.assertContains(home, 'class="notice-item"', count=3)
        self.assertNotContains(home, "Mark all read")
        self.assertNotContains(home, "Clearing a reminder")
        self.assertNotContains(home, 'data-action="read"')
        keys = [item.key for item in home.context["inbox"]["items"]]
        self.assertEqual(len(keys), 3)
        self.assertEqual(self.client.get(url).json()["unread"], 3)
        seen = self.client.post(url, {"action": "read", "key": keys[:2]}).json()
        self.assertEqual(seen["read"], keys[:2])
        self.assertEqual(seen["unread"], 1)
        self.assertEqual(self.client.get(url).json()["count"], 3)
        # A notification arriving after the dropdown opened must survive Delete all.
        add(4)
        deleted = self.client.post(url, {"action": "delete-all", "key": keys}).json()
        self.assertEqual((deleted["count"], deleted["unread"]), (1, 1))
        self.assertEqual(deleted["panel"].count('class="notice-item"'), 1)
        for key in keys:
            self.assertNotIn(key, deleted["panel"])
        self.assertEqual(
            self.client.post(url, {"action": "read", "key": keys}).json()["read"], []
        )
        self.assertEqual(self.client.get(url).json()["count"], 1)
        self.assertEqual(
            self.client.post(url, {"action": "delete-all"}).status_code, 400
        )
        self.assertEqual(Stay.objects.filter(status="Booked").count(), 4)
        other = Client()
        other.force_login(User.objects.create_user("new-care-worker"))
        self.assertEqual(other.get(url).json()["unread"], 4)
        self.assertEqual(other.get(url).json()["count"], 4)

    def test_notification_pages_snapshot_and_full_inbox_delete(self):
        def add(i):
            day = self.today - timedelta(days=i)
            Stay.objects.create(start=day, end=day, departure="14:00").dogs.add(self.d)

        for i in range(1, 54):
            add(i)
        endpoint = "/notifications/"
        home = self.client.get("/")
        self.assertContains(home, 'class="notice-item"', count=25)
        self.assertEqual(home.context["inbox"]["unread"], 53)
        initial = self.client.get(endpoint).json()
        url = endpoint + "?snapshot=" + initial["snapshot"]
        self.assertEqual(initial["total"], 53)
        self.assertEqual(initial["panel"].count('class="notice-item"'), 25)
        self.assertNotIn("confirmations", initial)
        key = home.context["inbox"]["items"][0].key
        self.client.post(endpoint, {"action": "read", "key": key})
        second = self.client.get(url + "&offset=25").json()
        self.assertEqual(second["offset"], 25)
        self.assertEqual(second["unread"], 52)
        self.assertEqual(second["panel"].count('class="notice-item"'), 25)
        self.assertNotIn(key, second["panel"])
        self.assertEqual(
            self.client.get(url + "&offset=50")
            .json()["panel"]
            .count('class="notice-item"'),
            3,
        )
        self.assertEqual(self.client.get(url + "&offset=-1").status_code, 400)
        add(54)
        self.assertEqual(self.client.get(url + "&offset=50").json()["offset"], 0)
        refresh = self.client.post(url, {"action": "delete-all"}).json()
        self.assertTrue(refresh["conflict"])
        self.assertEqual(refresh["total"], 54)
        deleted = self.client.post(
            endpoint + "?snapshot=" + refresh["snapshot"], {"action": "delete-all"}
        ).json()
        self.assertEqual(
            (deleted["total"], deleted["unread"], deleted["count"]), (0, 0, 0)
        )
        self.assertEqual(Stay.objects.count(), 54)
        self.client.force_login(User.objects.create_user("different-viewer"))
        self.assertEqual(self.client.get(endpoint).json()["unread"], 54)

    def test_notification_visibility_and_payment_resolution(self):
        endpoint = "/notifications/"
        self.assertRedirects(Client().get(endpoint), "/login/")
        self.assertNotContains(Client().get("/login/"), 'id="notice-bell"')
        self.assertEqual(
            self.client.post(endpoint, {"action": "invalid"}).status_code, 400
        )
        self.assertEqual(self.client.put(endpoint).status_code, 405)
        stay = self.book()
        stay.status = "Completed"
        stay.save()
        payment = self.client.get("/").context["inbox"]["items"][0]
        admin = self.client.get(endpoint).json()
        self.assertIn("Payment overdue", admin["panel"])
        self.assertIn("$30.00", admin["panel"])
        self.assertEqual(admin["count"], 0)
        for role in (True, False):
            staff = Client()
            staff.force_login(User.objects.create_user(f"team-{role}", is_staff=role))
            result = staff.get(endpoint).json()
            self.assertNotIn("Payment overdue", result["panel"])
            self.assertEqual(result["unread"], 0)
            self.assertEqual(
                staff.post(
                    endpoint, {"action": "read", "key": payment.key}
                ).status_code,
                400,
            )
        self.assertEqual(self.client.get(endpoint).json()["unread"], 1)
        self.client.post(endpoint, {"action": "clear", "key": payment.key})
        self.assertEqual(self.client.get("/").context["unpaid_total"], 30)
        Entry.objects.create(stay=stay, kind="Payment", amount=30)
        self.assertNotIn("Payment overdue", self.client.get(endpoint).json()["panel"])

    def test_capacity_notification_is_personal_and_uses_current_day(self):
        stay = self.book()
        stay.dogs.add(Dog.objects.create(first_name="Other", owner=self.o))
        self.biz.capacity = 1
        self.biz.save()
        self.client.force_login(User.objects.create_user("capacity-care"))
        path = "/notifications/"
        self.assertIn("Over capacity today", self.client.get(path).json()["panel"])
        self.assertEqual(
            self.client.post(
                path,
                {
                    "action": "read",
                    "key": self.client.get("/").context["inbox"]["items"][0].key,
                },
            ).json()["unread"],
            0,
        )
        self.biz.capacity = 2
        self.biz.save()
        self.assertNotIn("Over capacity today", self.client.get(path).json()["panel"])

    def test_dashboard_order_style_and_permissions(self):
        path = "/dashboard/customize/"
        keys = list(self.client.get("/").context["form"].fields)
        self.assertEqual(keys[:2], ["rounds", "schedule"])
        order = keys[::-1]
        data = dict.fromkeys(keys, "on")
        data.update(order=order, care_style="compact")
        self.assertRedirects(self.client.post(path, data), "/")
        page = self.client.get("/")
        self.assertEqual([key for key, _ in page.context["layout"]], order)
        self.assertContains(page, 'class="rounds compact"')
        self.assertContains(page, 'id="dashboard-dialog"')
        self.assertContains(page, 'aria-label="Customize dashboard"')
        self.client.post(path, dict(data, order=["payments", "payments"]))
        self.assertEqual(list(self.client.get("/").context["form"].fields), order)
        for staff in (False, True):
            other = Client()
            other.force_login(
                User.objects.create_user(f"other-{staff}", is_staff=staff)
            )
            other.post(path, data)
            home = other.get("/")
            self.assertEqual(home.context["layout"][0][0], "rounds")
            for key in ("payments", "collections"):
                self.assertNotIn(key, home.context["form"].fields)
            self.assertNotContains(home, "Overdue payments")
            self.assertNotContains(home, "Financial summary")
            self.assertEqual(other.get("/payments/?show=completed").status_code, 403)
        self.client.post(path, {})
        self.assertContains(self.client.get("/"), "Choose dashboard sections")

    def test_dashboard_ranges_saved_independently(self):
        self.client.post(
            "/dashboard/customize/",
            {"arrivals": "on", "departures": "on", "meetings": "on"},
        )
        day = self.today + timedelta(days=30)
        visit = Stay.objects.create(start=day, end=day, departure=time(14))
        visit.dogs.add(self.d)
        Meet.objects.create(day=day, time=time(11), dog=self.d)
        for key, days in (("arrivals", 30), ("meetings", 60), ("departures", 7)):
            fragment = self.client.post(
                "/", {"range": key, "days": days}, headers={"X-Dashboard-Section": key}
            )
            self.assertEqual(fragment["X-Dashboard-Section"], key)
            self.assertNotContains(fragment, "<html")
        for key, days in (("meetings", -1), ("payments", 14), ("arrivals", 9999999)):
            self.assertEqual(
                self.client.post("/", {"range": key, "days": days}).status_code, 400
            )
        sections = self.client.get("/").context["sections"]
        self.assertEqual(
            [(s["days"], len(s["upcoming"])) for s in sections],
            [(30, 1), (7, 0), (60, 1)],
        )
        other = Client()
        other.force_login(User.objects.create_user("other-range"))
        self.assertEqual(other.get("/").context["sections"][0]["days"], 14)

    def test_unpaid_after_checkout(self):
        from .models import OwnerCredit

        stay = self.book()
        link = f'href="/stay/{stay.pk}/payment/"'
        self.assertContains(self.client.get("/"), 'id="unpaid"')
        self.assertNotContains(self.client.get("/"), link)
        stay.status = "Completed"
        stay.save()
        Entry.objects.create(stay=stay, kind="Payment", amount=10, tip=5)
        OwnerCredit.objects.create(owner=self.o, stay=stay, amount=-3)
        page = self.client.get("/")
        self.assertContains(page, link)
        self.assertEqual(page.context["unpaid_total"], 17)
        self.assertEqual(
            self.client.get("/payments/?show=completed").context["rows"], [stay]
        )
        Entry.objects.create(stay=stay, kind="Payment", amount=17)
        self.assertNotContains(self.client.get("/"), link)
        Entry.objects.create(stay=stay, kind="Refund", amount=2)
        self.assertEqual(self.client.get("/").context["unpaid_total"], 2)
        stay.status = "Cancelled"
        stay.save()
        self.assertNotContains(self.client.get("/"), link)
        self.client.post("/dashboard/customize/", {"payments": "on"})
        page = self.client.get("/")
        self.assertNotContains(page, 'id="unpaid"')
        self.assertContains(page, "Financial summary")
        self.assertNotContains(page, "Deposits due")
        self.assertNotContains(page, "Of which deposits")

    def test_booking_vaccines_are_scoped_to_dogs_and_dates(self):
        url = "/stay/vaccines/"
        other = Dog.objects.create(first_name="Other", owner=self.o)
        expires = self.today + timedelta(days=8)
        self.d.vaccines.create(name="Sample", expires=expires)
        data = {"dogs": [self.d.pk]}
        self.assertNotContains(self.client.get("/"), "expired or due")
        self.assertContains(self.client.post(url, data), "Sample")
        self.assertEqual(
            self.client.post(url, dict(data, through=expires)).json()["warnings"], []
        )
        after = expires + timedelta(days=1)
        self.assertContains(self.client.post(url, dict(data, through=after)), "Sample")
        self.assertNotContains(
            self.client.post(url, dict(data, through=after)), "Other"
        )
        self.assertContains(
            self.client.post(url, {"dogs": [other.pk]}),
            "No vaccination records for Other",
        )
        self.assertEqual(
            self.client.post(url, dict(data, through="bad")).status_code, 400
        )
        preview = self.client.post(
            "/stay/new/", dict(self.params, preview=1, extra_dates=str(after))
        )
        self.assertContains(preview, "Sample valid through")
        self.assertFalse(Stay.objects.exists())
        self.client.force_login(User.objects.create_user("care-only"))
        self.assertEqual(self.client.post(url, data).status_code, 403)

    def test_chart_type_follows_user_across_sessions_and_reports(self):
        url = "/finance/chart-type/"
        Entry.objects.create(kind="Other income", amount=10)
        other = User.objects.create_superuser("other-admin", password="test-only")
        second = Client()
        second.force_login(self.user)
        self.assertFalse(Dashboard.objects.filter(user=self.user).exists())
        self.assertContains(
            second.get("/finance/"), 'data-chart-type="bar" aria-pressed="true"'
        )
        result = self.client.post(url, {"chart_type": "line", "user": other.pk})
        self.assertEqual(result.json(), {"chart_type": "line"})
        self.assertFalse(Dashboard.objects.filter(user=other).exists())
        second.post("/dashboard/customize/", {"payments": "on", "rounds": "on"})
        second.post("/settings/appearance/", {"theme": "dark"})
        for page in ("/", "/?cash=year", "/finance/?view=cash"):
            self.assertContains(
                second.get(page), 'data-chart-type="line" aria-pressed="true"'
            )
        self.client.force_login(other)
        self.assertContains(
            self.client.get("/finance/"), 'data-chart-type="bar" aria-pressed="true"'
        )
        self.assertEqual(second.post(url, {"chart_type": "pie"}).status_code, 400)
        self.assertEqual(Dashboard.objects.get(user=self.user).chart_type, "line")
        self.assertEqual(
            second.post(url, {"chart_type": "bar"}).json(), {"chart_type": "bar"}
        )
        self.client.force_login(self.user)
        home = self.client.get("/")
        self.assertContains(home, 'data-chart-type="bar" aria-pressed="true"')
        self.assertContains(home, 'media="screen"')
        self.assertTrue(home.context["widgets"].rounds)

    def test_chart_type_requires_finance_access_and_post(self):
        url = "/finance/chart-type/"
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertRedirects(Client().post(url, {"chart_type": "line"}), "/login/")
        for staff in (False, True):
            user = User.objects.create_user(f"team{staff}", is_staff=staff)
            self.client.force_login(user)
            self.assertEqual(
                self.client.post(url, {"chart_type": "line"}).status_code, 403
            )
            self.assertFalse(Dashboard.objects.filter(user=user).exists())

    def test_financial_summary_matches_cash_report(self):
        self.client.post("/dashboard/customize/", {"payments": "on", "calendar": "on"})
        s = self.book()
        Entry.objects.create(stay=s, kind="Payment", amount=20, tip=5)
        Entry.objects.create(stay=s, kind="Refund", amount=2, tip=1)
        Entry.objects.create(kind="Expense", amount=5)
        other_month = self.today.replace(month=2 if self.today.month == 1 else 1, day=1)
        Entry.objects.create(kind="Other income", amount=10, day=other_month)
        for period, net in [("month", 17), ("year", 27)]:
            page = self.client.get("/?month=2040-03&cash=" + period)
            summary = page.context["financial"]
            report = self.client.get("/finance/?view=cash&range=" + period)
            for metric in ("received", "net", "paid_out", "chart"):
                self.assertEqual(summary[metric], report.context[metric])
            self.assertEqual(summary["net"], net)
            self.assertContains(page, 'data-chart-type="line"')
            self.assertContains(page, 'id="dashboard-calendar"')
            self.assertContains(page, 'id="financial-summary"')
        self.client.post("/dashboard/customize/", {"calendar": "on"})
        self.assertNotContains(self.client.get("/?cash=year"), 'id="financial-summary"')

    def test_dashboard_service_charts_follow_finance_without_cash(self):
        self.client.post("/dashboard/customize/", {"payments": "on"})
        stay = Stay.objects.create(
            start=date(2027, 1, 30),
            end=date(2027, 2, 3),
            departure=time(11),
            status="Checked in",
            total=300,
        )
        stay.dogs.add(self.d)
        Entry.objects.create(
            kind="Payment", stay=stay, day=date(2027, 1, 4), amount=300
        )
        with patch("desk.views.timezone.localdate", return_value=date(2027, 2, 2)):
            for unit, expected, first_period in (
                ("month", [0, 75, 75, 150], [75, 75, 150]),
                ("year", [300, 225, 75, 300], [150, 0, 150]),
            ):
                url = f"/?month=2035-03&cash_date=2027-02&cash={unit}"
                for method, first_amount in zip(
                    ("earned", "projected", "total"), first_period, strict=True
                ):
                    with self.subTest(unit=unit, method=method):
                        page = self.client.get(url + "&summary=" + method)
                        summary = page.context["financial"]
                        report = self.client.get(
                            f"/finance/?month=2027-02&range={unit}&view={method}"
                        )
                        self.assertEqual(summary["metrics"], report.context["metrics"])
                        self.assertEqual(
                            [m["amount"] for m in summary["metrics"]], expected
                        )
                        self.assertTrue(summary["has_data"])
                        self.assertEqual(summary["selected"]["key"], method)
                        bars = summary["chart"]["bars"]
                        self.assertEqual(len(bars), 12 if unit == "year" else 4)
                        self.assertEqual(
                            sum(b["amount"] for b in bars),
                            summary["selected"]["amount"],
                        )
                        self.assertEqual(bars[0]["amount"], first_amount)
                        self.assertEqual(bars[-1]["amount"], 0)
                        self.assertContains(page, 'class="bar-pair"', count=len(bars))
                        self.assertContains(page, "<polyline ", count=1)
                        self.assertContains(page, f"/finance/?view={method}&amp;month=")
                        self.assertContains(
                            page, f"cash={unit}&amp;summary={method}#financial-summary"
                        )
            empty = self.client.get("/?cash_date=2027-01&summary=projected")
            self.assertContains(empty, "No remaining services this month.")
            self.assertNotContains(empty, 'class="bar-pair"')
            fallback = self.client.get("/?cash_date=2027-02&summary=bogus")
            self.assertEqual(fallback.context["financial"]["selected"]["key"], "cash")
            self.assertContains(fallback, "No transactions recorded this month.")
            self.assertContains(fallback, "summary=total#financial-summary")
        self.client.force_login(User.objects.create_user("team"))
        self.assertNotContains(
            self.client.get("/?summary=total"), 'class="summary-metrics"'
        )

    def test_detail_popups_by_role(self):
        stay = self.book()
        stay.notes = "Sample visit"
        stay.status = "Checked in"
        stay.save()
        self.d.allergies = "Sample allergy"
        self.d.save()
        meeting = Meet.objects.create(
            dog=self.d,
            day=self.today,
            time=time(14),
            notes="Meet notes",
            start=self.today,
            end=self.today + timedelta(days=3),
        )

        def popup(path):
            return self.client.get(path, headers={"X-Record-Dialog": "1"})

        care = User.objects.create_user("care-preview")
        coordinator = User.objects.create_user("booking-preview", is_staff=True)
        for user in (self.user, coordinator, care):
            self.client.force_login(user)
            home = self.client.get("/")
            self.assertContains(home, 'data-event="dog"')
            self.assertContains(home, 'data-event="out"')
            self.assertContains(home, 'data-event="meet"')
            self.assertNotContains(home, f'href="/meet/{meeting.pk}/edit/"')
            for path in ("/", "/calendar/"):
                self.assertContains(
                    self.client.get(path), 'id="schedule-dialog"', count=1
                )
            details = popup(f"/stay/{stay.pk}/")
            self.assertNotContains(details, "<html")
            self.assertContains(details, "data-record-view")
            self.assertContains(details, "Sample visit")
            self.assertContains(details, "Scheduled pickup")
            self.assertContains(details, "Check out")
            self.assertEqual(b"Balance" in details.content, user.is_staff)
            self.assertEqual(b"Edit booking" in details.content, user.is_staff)
            self.assertEqual(b"Transactions" in details.content, user.is_superuser)
            self.assertEqual(b"Invoice" in details.content, user.is_superuser)
            self.assertEqual(b"Record payment" in details.content, user.is_superuser)
            dog = popup(f"/dog/{self.d.pk}/")
            self.assertContains(dog, "Sample allergy")
            self.assertContains(dog, "Vaccinations")
            self.assertContains(dog, "Medication schedule")
            self.assertContains(dog, "Booking history")
            self.assertEqual(b"Edit profile" in dog.content, user.is_staff)
            meet = popup(f"/meet/{meeting.pk}/")
            self.assertContains(meet, "Meet notes")
            self.assertContains(meet, "Requested stay")
            self.assertEqual(b"/edit/" in meet.content, user.is_staff)
            for path in (
                f"/meet/{meeting.pk}/edit/",
                f"/stay/{stay.pk}/edit/",
                f"/dog/{self.d.pk}/edit/",
            ):
                self.assertEqual(popup(path).status_code, 200 if user.is_staff else 403)
        self.assertRedirects(
            self.client.post(
                f"/meet/{meeting.pk}/completion/",
                {
                    "completion": 1,
                    "source": "calendar",
                    "month": "2027-04",
                    "show": "meets",
                },
            ),
            "/calendar/?month=2027-04&show=meets",
        )

    @patch("django.utils.timezone.now")
    def test_doses_only_in_daily_care(self, now):
        now.return_value = datetime.combine(self.today, time(14), tzinfo=UTC)
        stay = self.book()
        stay.status = "Checked in"
        stay.save()
        self.d.schedule.create(name="Test dose", begins=self.today, scheduled=time(9))
        page = self.client.get("/")
        self.assertContains(page, 'id="care-doses"')
        self.assertContains(page, "1 due")
        self.assertNotContains(page, "dose-reminder")
        self.assertContains(page, 'aria-label="Doses handled today" value="0" max="1"')
        self.d.schedule.create(name="Later", begins=self.today, scheduled=time(18))
        med = self.d.schedule.get(name="Test dose")
        for action, handled in [("Given", 1), ("Corrected", 0), ("Skipped", 1)]:
            med.log.create(
                day=self.today,
                scheduled=med.scheduled,
                user=self.user,
                action=action,
                note="Example",
            )
            summary = self.client.get("/")
            self.assertContains(
                summary, f'aria-label="Doses handled today" value="{handled}" max="2"'
            )
            self.assertEqual(summary.context["pending"], 1 - handled)
        med.log.create(
            day=self.today,
            scheduled=med.scheduled,
            user=self.user,
            action="Corrected",
            note="Example",
        )
        self.client.post("/dashboard/customize/", {"gallery": "on"})
        page = self.client.get("/")
        self.assertNotContains(page, 'id="care-doses"')
        self.assertNotContains(page, "dose-reminder")
        self.assertNotContains(page, "1 due")
        self.assertContains(self.client.get("/care/"), "Mark given")

    def test_edit_records_without_leaving_dialog(self):
        headers = {"X-Record-Dialog": "1"}
        stay = self.book()
        path = f"/stay/{stay.pk}/edit/"
        data = dict(self.params, notes="New booking notes")
        invalid = self.client.post(path, dict(data, arrival=""), headers=headers)
        self.assertContains(invalid, "errorlist")
        self.assertContains(invalid, "data-record-view")
        self.assertContains(invalid, "New booking notes")
        review = self.client.post(path, dict(data, preview=1), headers=headers)
        self.assertContains(review, "Quote")
        stay.refresh_from_db()
        self.assertEqual(stay.notes, "")
        saved = self.client.post(path, data, headers=headers, follow=True)
        self.assertContains(saved, "New booking notes")
        self.assertContains(saved, "Booking total")
        self.assertContains(saved, "data-record-view")
        self.assertNotContains(saved, "<html")
        meet = Meet.objects.create(dog=self.d, day=self.today, time=time(10))
        edits = {
            "dog": self.d.pk,
            "day": self.today,
            "time": "11:30",
            "notes": "Meeting notes",
        }
        result = self.client.post(
            f"/meet/{meet.pk}/edit/", edits, headers=headers, follow=True
        )
        self.assertContains(result, "Meeting notes")
        self.assertContains(result, "11:30 AM")
        self.assertContains(result, "data-record-view")
        result = self.client.post(
            f"/meet/{meet.pk}/completion/",
            {"completion": "1"},
            headers=headers,
            follow=True,
        )
        self.assertContains(result, "Reopen")
        self.assertContains(result, "data-record-view")

    def test_calendar_picker_with_and_without_financial_summary(self):
        self.client.post("/dashboard/customize/", {"calendar": "on"})
        for path in ("/", "/calendar/"):
            page = self.client.get(path + "?month=2028-02&show=bookings")
            self.assertContains(page, 'aria-controls="period-picker"', count=1)
            self.assertContains(page, 'id="period-picker"', count=1)
            self.assertContains(page, "/period-picker.js?", count=1)
            self.assertContains(page, 'data-period="2028-02" data-unit="month"')
            self.assertNotContains(page, 'data-param="cash_date"')
            self.assertNotContains(
                self.client.get(path + "?month=1900-01"), 'aria-label="Previous month"'
            )
            self.assertNotContains(
                self.client.get(path + "?month=2200-12"), 'aria-label="Next month"'
            )

    def test_dashboard_cash_navigation_is_independent(self):
        self.client.post("/dashboard/customize/", {"payments": "on", "calendar": "on"})
        Entry.objects.create(day=date(2031, 12, 31), kind="Other income", amount=83)
        Entry.objects.create(day=date(2031, 1, 1), kind="Expense", amount=5)
        Entry.objects.create(day=date(2032, 1, 1), kind="Expense", amount=90)
        url = "/?month=2035-02&cash_date=2031-12"
        page = self.client.get(url)
        self.assertEqual(page.context["first"], date(2035, 2, 1))
        self.assertEqual(page.context["financial"]["net"], 83)
        self.assertContains(
            page,
            'data-param="cash_date" data-anchor="#financial-summary" data-period="2031-12" data-unit="month"',
        )
        self.assertContains(page, 'aria-controls="period-picker"', count=2)
        self.assertContains(page, 'id="period-picker"', count=1)
        self.assertContains(
            page,
            'data-param="month" data-anchor="#dashboard-calendar" data-period="2035-02"',
        )
        past = self.client.get("/?cash_date=2024-06")
        self.assertContains(
            past,
            'data-param="cash_date" data-anchor="#financial-summary" data-period="2024-06"',
        )
        self.assertContains(past, "No transactions recorded this month.")
        self.assertContains(
            page, "month=2035-03&amp;cash_date=2031-12&amp;show=all#dashboard-calendar"
        )
        self.assertContains(
            page, "month=2035-02&amp;cash_date=2032-01#financial-summary"
        )
        self.assertContains(
            page, "/finance/?view=cash&amp;month=2031-12&amp;range=month"
        )
        year = self.client.get(url + "&cash=year")
        self.assertEqual(year.context["financial"]["net"], 78)
        self.assertContains(
            year, "/finance/?view=cash&amp;month=2031-01&amp;range=year"
        )
        self.assertEqual(year.context["financial"]["prev"], date(2030, 1, 1))
        self.assertEqual(year.context["financial"]["following"], date(2032, 1, 1))
        self.assertEqual(
            self.client.get("/?cash_date=invalid").context["financial"]["first"],
            self.today.replace(day=1),
        )

    def test_care_task_dialogs(self):
        headers = {"X-Record-Dialog": "1", "X-Care-Task": "am"}
        empty = self.client.get("/care/", headers=headers)
        self.assertContains(empty, "Check in a dog")
        self.assertContains(empty, "data-record-view")
        stay = self.book()
        self.client.force_login(User.objects.create_user("care"))
        stay.status = "Checked in"
        stay.save()
        arrival = self.client.get("/care/", headers=headers)
        self.assertContains(arrival, "Breakfast starts the morning after drop-off")
        self.assertNotContains(arrival, "Mark fed")
        stay.start -= timedelta(days=1)
        stay.service = "Boarding"
        stay.save()
        other = Dog.objects.create(first_name="Ziggy", owner=self.o)
        stay.dogs.add(other)
        for task in ("am", "pm", "update"):
            headers["X-Care-Task"] = task
            view = self.client.get("/care/", headers=headers)
            self.assertContains(view, 'class="panel list care"', count=1)
            self.assertNotContains(view, 'id="medications"')
            self.assertContains(view, f'id="{task}"')
            path = f"/care/{self.d.pk}/{task}/"
            for value in ("1", "0"):
                saved = self.client.post(
                    path,
                    {"done": value, "day": self.today},
                    headers=headers,
                    follow=True,
                )
                self.assertContains(saved, "data-record-view")
                done = value == "1"
                self.assertEqual("Undo" in saved.content.decode(), done)
                self.assertEqual(b"care-done" in saved.content, done)
                self.assertContains(
                    saved, '<h3 class="care-divider">Completed</h3>', count=int(done)
                )
                rows = saved.context["groups"][0]["rows"]
                self.assertEqual(
                    [d for d, _ in rows], [other, self.d] if done else [self.d, other]
                )
                if done:
                    self.assertContains(
                        saved, "Sent at" if task == "update" else "Fed at"
                    )
        headers["X-Care-Task"] = "medications"
        meds = self.client.get("/care/", headers=headers)
        self.assertContains(meds, "No scheduled doses today")
        self.assertNotContains(meds, 'id="pm"')
        self.assertContains(self.client.get("/care/"), 'id="pm"')

    @patch("django.utils.timezone.now")
    def test_care_dialog_sorts_doses_by_pending_status(self, now):
        now.return_value = datetime.combine(self.today, time(14), tzinfo=UTC)
        stay = self.book()
        stay.status = "Checked in"
        stay.save()
        morning, noon, later = [
            self.d.schedule.create(
                name="Sample", scheduled=time(hour), begins=self.today
            )
            for hour in (8, 12, 18)
        ]
        headers = {"X-Record-Dialog": "1", "X-Care-Task": "medications"}
        for action in ("Given", "Corrected", "Skipped", "Corrected"):
            morning.log.create(
                day=self.today,
                scheduled=morning.scheduled,
                user=self.user,
                action=action,
                note="Example",
            )
            view = self.client.get("/care/", headers=headers)
            done = action != "Corrected"
            self.assertEqual(
                view.context["medications"],
                [noon, later, morning] if done else [morning, noon, later],
            )
            self.assertEqual(view.context["upcoming_doses"], 1)
            self.assertContains(view, 'class="row wrap care-upcoming"', count=1)
            self.assertContains(view, "Due at 6:00 PM")
            self.assertNotContains(view, f'action="/dose/{later.pk}/"')
            self.assertNotContains(view, "Medications later today")
            self.assertEqual(b"care-done" in view.content, done)
            self.assertContains(
                view, '<h3 class="care-divider">Recorded</h3>', count=int(done)
            )
            self.assertEqual(
                b"care-status skipped" in view.content, action == "Skipped"
            )
            self.assertNotContains(view, "Skip and correction require a reason")
            self.assertContains(view, f"{action} at")
            self.assertEqual(view.context["pending"], 1 if done else 2)
            self.assertNotContains(self.client.get("/care/"), "care-done")

    def test_daily_update_modes_and_existing_records(self):
        stay = self.book()
        stay.status = "Checked in"
        stay.save()
        staff = Client()
        staff.force_login(User.objects.create_user("care"))
        headers = {"X-Record-Dialog": "1", "X-Care-Task": "update"}
        path = f"/care/{self.d.pk}/update/"

        def choose(mode):
            self.assertRedirects(
                self.client.post("/settings/", {"daily_updates": mode}),
                "/settings/#daily-updates",
            )
            self.biz.refresh_from_db()
            self.assertEqual(self.biz.daily_updates, mode)
            self.assertEqual(self.biz.rate, 60)

        self.assertEqual(self.biz.daily_updates, "reminders")
        self.assertContains(staff.get("/"), 'data-care-task="update"')
        choose("manual")
        self.assertNotContains(staff.get("/"), 'data-care-task="update"')
        self.assertContains(staff.get("/care/"), "Mark sent")
        staff.post(path, {"done": "1", "day": self.today})
        mark = Care.objects.get(task="update")
        choose("off")
        for user in (staff, self.client):
            home = user.get("/")
            self.assertNotContains(home, 'data-care-task="update"')
            for key in ("am", "pm", "medications"):
                self.assertContains(home, f'data-care-task="{key}"')
            self.assertNotContains(user.get("/care/"), "Daily update")
            self.assertEqual(user.get("/care/", headers=headers).status_code, 404)
            for done in ("0", "1"):
                self.assertEqual(
                    user.post(path, {"day": self.today, "done": done}).status_code, 404
                )
        self.assertContains(
            staff.get("/care/", headers={**headers, "X-Care-Task": "medications"}),
            "No scheduled doses today",
        )
        choose("reminders")
        self.assertContains(staff.get("/"), 'data-care-task="update"')
        self.assertContains(staff.get("/care/", headers=headers), "Sent at")
        self.assertEqual(Care.objects.get(task="update").at, mark.at)

    def test_daily_updates_setup_review_and_admin_access(self):
        for path in ("/welcome/2/", "/settings/"):
            self.assertContains(self.client.get(path), "Daily updates for owners")
            for role in (False, True):
                staff = Client()
                staff.force_login(
                    User.objects.create_user(f"user-{path}-{role}", is_staff=role)
                )
                self.assertEqual(
                    staff.post(path, {"daily_updates": "off"}).status_code, 403
                )
        setup = {
            "action": "next",
            "fees-TOTAL_FORMS": 0,
            "fees-INITIAL_FORMS": 0,
            "daily_updates": "off",
        }
        self.assertRedirects(self.client.post("/welcome/2/", setup), "/welcome/3/")
        self.assertContains(
            self.client.get("/welcome/6/"), "We don’t offer daily updates"
        )
        self.assertNotContains(self.client.get("/"), 'data-care-task="update"')
        self.assertContains(
            self.client.post("/settings/", {"daily_updates": "unexpected"}),
            "Select a valid choice",
        )
        self.client.post("/settings/", {"reporting_method": "earned"})
        self.biz.refresh_from_db()
        self.assertEqual(self.biz.reporting_method, "earned")
        self.assertEqual(self.biz.daily_updates, "off")

    def test_dashboard_care_flags_and_links(self):
        stay = self.book()
        stay.status = "Checked in"
        stay.save()
        self.d.allergies = "Sample allergy"
        self.d.save()
        flag = 'role="img" aria-label="Medications"'
        page = self.client.get("/")
        self.assertContains(page, 'role="img" aria-label="Allergies"')
        self.assertNotContains(page, flag)
        self.assertContains(self.client.get("/care/"), 'id="medications"')
        for anchor in ("am", "pm", "medications", "update"):
            self.assertContains(page, f'href="/care/#{anchor}"')
        self.d.meds = "Sample notes"
        self.d.save()
        self.assertContains(self.client.get("/"), flag)
        self.d.meds = ""
        self.d.save()
        med = self.d.schedule.create(
            name="Sample", scheduled=time(23, 59), begins=self.today
        )
        self.assertContains(self.client.get("/"), flag)
        self.assertContains(self.client.get("/care/"), 'id="medications"')
        med.active = False
        med.save()
        self.assertNotContains(self.client.get("/"), flag)

    def test_employee_invitation_expires(self):
        from urllib.parse import urlsplit

        response = self.client.post(
            "/team/", {"username": "example", "role": "coordinator"}, follow=True
        )
        self.assertTrue(User.objects.get(username="example").is_staff)
        link = urlsplit(response.context["link"]).path
        guest = Client()
        self.assertContains(guest.get(link), "Join the team")
        with self.settings(PASSWORD_RESET_TIMEOUT=-1):
            self.assertContains(
                guest.get(link), "Invitation unavailable", status_code=400
            )

    def test_team_invitation_and_revocation(self):
        from urllib.parse import urlsplit

        def link(response):
            return urlsplit(response.context["link"]).path

        first = link(
            self.client.post(
                "/team/",
                {"username": "helper", "role": "care", "is_superuser": "on"},
                follow=True,
            )
        )
        helper = User.objects.get(username="helper")
        self.assertFalse(
            helper.is_superuser or helper.is_staff or helper.has_usable_password()
        )
        change = f"/team/{helper.pk}/"
        self.assertEqual(
            self.client.post(
                f"/team/{self.user.pk}/", {"action": "disable"}
            ).status_code,
            404,
        )
        self.assertContains(
            self.client.post("/team/", {"username": "HELPER", "role": "care"}),
            "already taken",
        )
        guest = Client()
        self.assertContains(guest.get(first), "Join the team")
        second = link(self.client.post(change, {"action": "invite"}, follow=True))
        password = "test-only-password-for-a-helper"
        data = {"new_password1": password, "new_password2": password}
        self.assertEqual(guest.post(first, data).status_code, 400)
        self.assertRedirects(guest.post(second, data), "/login/")
        self.assertEqual(guest.post(second, data).status_code, 400)
        self.assertRedirects(
            guest.post("/login/", {"username": "helper", "password": password}), "/"
        )
        self.assertEqual(guest.get("/stay/new/").status_code, 403)
        self.client.post(change, {"action": "role", "role": "coordinator"})
        self.assertEqual(guest.get("/stay/new/").status_code, 200)
        self.client.post(change, {"action": "disable"})
        self.assertRedirects(guest.get("/"), "/login/")
        self.assertFalse(guest.login(username="helper", password=password))
        third = link(self.client.post(change, {"action": "invite"}, follow=True))
        self.assertFalse(guest.login(username="helper", password=password))
        self.client.post(change, {"action": "disable"})
        self.assertEqual(guest.post(third, data).status_code, 400)

    def test_restricted_employee_routes(self):
        s = self.book()
        for staff in (True, False):
            employee = User.objects.create_user(f"employee{staff}", is_staff=staff)
            client = Client()
            client.force_login(employee)
            for path in (
                "/team/",
                f"/team/{self.user.pk}/",
                "/settings/",
                "/welcome/1/",
                "/maintenance/",
                "/payments/",
                "/finance/?export=csv",
                "/entry/new/",
                "/entry/1/edit/",
                "/entry/1/remove/",
                "/late/new/",
                "/holiday/new/",
                f"/stay/{s.pk}/payment/",
                f"/stay/{s.pk}/invoice/",
            ):
                self.assertEqual(client.get(path).status_code, 403, path)
                self.assertEqual(client.post(path).status_code, 403, path)
            for path in (
                "/invites/",
                "/stay/new/",
                f"/dog/{self.d.pk}/edit/",
                "/owner/new/",
                "/meet/new/",
                f"/dog/{self.d.pk}/medication/new/",
                f"/dog/{self.d.pk}/vaccine/new/",
            ):
                self.assertEqual(
                    client.get(path).status_code, 200 if staff else 403, path
                )
                if not staff:
                    self.assertEqual(client.post(path).status_code, 403, path)
            booking = client.get(f"/stay/{s.pk}/")
            self.assertNotContains(booking, "Record payment")
            self.assertNotContains(booking, "Invoice")
            self.assertEqual(b"Booking total" in booking.content, staff)
            self.assertEqual(b"add-event" in client.get("/calendar/").content, staff)
            for path in (
                "/",
                "/care/",
                "/security/",
                "/bookings/",
                "/meets/",
                "/dogs/",
                "/owners/",
                "/vaccinations/",
                f"/owner/{self.o.pk}/",
                f"/dog/{self.d.pk}/",
            ):
                response = client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertNotContains(response, 'href="/team/"')
                if not staff:
                    self.assertNotContains(response, "$")
                    self.assertNotContains(response, "/new/")

    def test_care_operations(self):
        s = self.book()
        meeting = Meet.objects.create(dog=self.d, day=self.today, time=time(10))
        self.client.force_login(User.objects.create_user("care"))
        self.assertContains(self.client.get("/"), f'href="/meet/{meeting.pk}/"')
        self.assertContains(self.client.get(f"/meet/{meeting.pk}/"), "Mark complete")
        self.client.post(f"/meet/{meeting.pk}/completion/", {"completion": "1"})
        meeting.refresh_from_db()
        self.assertTrue(meeting.completed)
        url = f"/stay/{s.pk}/state/"
        self.assertEqual(self.client.post(url + "Cancelled/").status_code, 403)
        self.assertRedirects(self.client.post(url + "Checked-in/"), f"/stay/{s.pk}/")
        self.client.post(f"/care/{self.d.pk}/pm/", {"done": "1", "day": self.today})
        self.assertTrue(Care.objects.filter(dog=self.d, task="pm").exists())
        self.assertRedirects(
            self.client.post(url + "Completed/", {"pickup": "15:30"}), f"/stay/{s.pk}/"
        )
        s.refresh_from_db()
        self.assertEqual(s.status, "Completed")
        self.assertEqual(self.client.post(url + "Checked-in/").status_code, 403)

    def test_daycare(self):
        self.assertContains(
            self.client.post("/stay/new/", dict(self.params, preview=1)), "$30.00"
        )
        self.assertFalse(Stay.objects.exists())
        s = self.book()
        self.assertEqual((s.due, s.total, s.end), (0, 30, self.today))
        self.assertContains(self.client.get("/"), "Pip · Daycare", count=2)
        self.assertContains(self.client.get("/calendar/"), "Day · Pip")
        self.assertContains(self.client.post("/stay/new/", self.params), "Overlaps")
        self.client.post(
            "/stay/new/", dict(self.params, arrival="14:00", departure="16:00")
        )
        self.assertEqual(Stay.objects.count(), 2)

    def test_daycare_window_preview_and_checkout(self):
        self.biz.daycare_opens = time(7, 30)
        self.biz.daycare_closes = time(18)
        self.biz.pickup_closes = time(12)
        self.biz.save()
        self.assertContains(self.client.get("/settings/"), "Daycare pickup by")
        self.assertContains(self.client.get("/welcome/2/"), "Daycare opens")
        self.assertContains(self.client.get("/welcome/6/"), "7:30 AM – 6:00 PM")
        new = self.client.get("/stay/new/?service=Daycare").context["form"]
        self.assertEqual(new["arrival"].value(), time(7, 30))
        self.assertEqual(new["departure"].value(), time(18))
        data = dict(self.params, arrival="07:30", departure="18:00")
        preview = self.client.post("/stay/new/", dict(data, preview=1))
        self.assertNotContains(
            preview, "Outside usual pickup hours (7:30 AM – 6:00 PM).</p>"
        )
        self.assertFalse(any("Outside usual" in x for x in preview.context["warnings"]))
        self.assertEqual(preview.context["quote"].late, 0)
        outside = self.client.post(
            "/stay/new/", dict(data, preview=1, arrival="07:29", departure="18:01")
        )
        self.assertEqual(
            sum("Outside usual" in x for x in outside.context["warnings"]), 2
        )
        boarding = self.client.post(
            "/stay/new/",
            dict(
                data, preview=1, service="Boarding", end=self.today + timedelta(days=1)
            ),
        )
        self.assertIn(
            "Outside usual pickup hours (7:00 AM – 12:00 PM).",
            boarding.context["warnings"],
        )
        self.client.post("/stay/new/", data)
        stay = Stay.objects.get()
        url = f"/stay/{stay.pk}/state/"
        self.client.post(url + "Checked-in/")
        response = self.client.get(f"/stay/{stay.pk}/")
        self.assertContains(response, 'data-latest="18:00"')
        checkout = self.client.post(
            url + "Completed/", {"pickup": "18:00"}, follow=True
        )
        self.assertNotContains(checkout, "Outside usual pickup hours")
        stay.refresh_from_db()
        self.assertEqual((stay.total, stay.actual, stay.late), (30, time(18), 0))

    def test_daycare_batch_is_atomic_and_visits_are_independent(self):
        tomorrow = self.today + timedelta(days=1)
        later = self.today + timedelta(days=35)
        sibling = Dog.objects.create(first_name="Kip", owner=self.o)
        data = dict(
            self.params,
            dogs=[self.d.pk, sibling.pk],
            fee="2.50",
            notes="Same schedule",
            extra_dates=f"{later},{tomorrow},{later},{self.today}",
        )
        preview = self.client.post("/stay/new/", dict(data, preview=1))
        self.assertContains(preview, "3 daycare bookings")
        self.assertContains(preview, "$187.50")
        self.assertFalse(Stay.objects.exists())
        response = self.client.post("/stay/new/", data)
        self.assertRedirects(response, f"/calendar/?month={self.today:%Y-%m}")
        visits = list(Stay.objects.order_by("start"))
        self.assertEqual([v.start for v in visits], [self.today, tomorrow, later])
        for visit in visits:
            self.assertEqual(
                (visit.end, visit.total, visit.due, visit.notes),
                (visit.start, Decimal("62.50"), 0, "Same schedule"),
            )
            self.assertEqual(visit.dogs.count(), 2)
        self.assertNotContains(
            self.client.get(f"/stay/{visits[0].pk}/edit/"), 'id="daycare-dates"'
        )
        self.client.post(f"/stay/{visits[0].pk}/state/Cancelled/")
        self.assertEqual(Stay.objects.filter(status="Booked").count(), 2)
        conflict = self.client.post(
            "/stay/new/", dict(data, start=later + timedelta(days=2))
        )
        self.assertContains(conflict, "Overlaps a booking")
        self.assertEqual(Stay.objects.count(), 3)

    def test_daycare_batch_checks_each_day(self):
        self.biz.capacity = 1
        self.biz.save()
        later = self.today + timedelta(days=5)
        other = Dog.objects.create(first_name="Scout", owner=self.o)
        self.client.post("/stay/new/", dict(self.params, dogs=[other.pk], start=later))
        data = dict(self.params, extra_dates=str(later))
        preview = self.client.post("/stay/new/", dict(data, preview=1))
        self.assertContains(preview, f"Over capacity on {later:%b %d, %Y}")
        self.assertContains(
            self.client.post("/stay/new/", dict(data, extra_dates="invalid")),
            "Choose valid daycare dates",
        )
        self.assertContains(
            self.client.post("/stay/new/", dict(data, service="Boarding", end=later)),
            "Additional dates are only available",
        )
        self.assertEqual(Stay.objects.count(), 1)

    def test_price_preview_night_count(self):
        for nights, label in [(1, "1 night"), (7, "7 nights")]:
            data = dict(
                self.params,
                service="Boarding",
                end=self.today + timedelta(days=nights),
                preview="1",
            )
            preview = self.client.post("/stay/new/", data)
            self.assertContains(preview, f"Boarding charges × {label}<b>")
        daycare = self.client.post("/stay/new/", dict(self.params, preview="1"))
        self.assertContains(daycare, "Daycare charges<b>")
        self.assertNotContains(daycare, "Daycare charges ×")
        self.assertFalse(Stay.objects.exists())

    def test_upcoming_checkins_window_and_pages(self):
        def arrival(offset, status="Booked"):
            day = self.today + timedelta(days=offset)
            visit = Stay.objects.create(
                start=day, end=day, service="Daycare", departure=time(16), status=status
            )
            visit.dogs.add(self.d)
            return visit

        arrival(0)
        arrival(15)
        arrival(4, "Cancelled")
        visits = [arrival(i) for i in range(1, 15)]
        first = self.client.get("/?month=2027-07")
        self.assertContains(first, "1–6 of 14 bookings")
        self.assertContains(first, "month=2027-07&amp;arrivals=2#upcoming")
        self.assertEqual(list(first.context["upcoming"]), visits[:6])
        second = self.client.get(
            "/?arrivals=2", headers={"X-Dashboard-Section": "arrivals"}
        )
        self.assertNotContains(second, "<html")
        self.assertEqual(list(second.context["upcoming"]), visits[6:12])
        last = self.client.get("/?arrivals=999")
        self.assertEqual(list(last.context["upcoming"]), visits[12:])
        self.assertContains(last, 'aria-label="Next check-ins" aria-disabled="true"')
        Stay.objects.filter(
            start__gt=self.today, start__lt=self.today + timedelta(days=14)
        ).delete()
        self.assertNotContains(self.client.get("/"), 'aria-label="Check-in pages"')
        visits[-1].delete()
        self.assertContains(self.client.get("/"), "No check-ins in the next 14 days.")

    def test_departures_and_meetings_page_independently(self):
        self.client.post(
            "/dashboard/customize/",
            {"arrivals": "on", "departures": "on", "meetings": "on"},
        )

        def departure(offset, status="Booked"):
            stay = Stay.objects.create(
                start=self.today,
                end=self.today + timedelta(days=offset),
                departure=time(12),
                status=status,
            )
            stay.dogs.add(self.d)
            return stay

        def meeting(offset, done=False):
            return Meet.objects.create(
                dog=self.d,
                day=self.today + timedelta(days=offset),
                time=time(10),
                completed=done,
            )

        departure(1, "Cancelled")
        departure(2, "Completed")
        meeting(1, True)
        for day in (0, 15):
            departure(day)
            meeting(day)
        visits = [
            departure(i, "Checked in" if i == 1 else "Booked") for i in range(1, 15)
        ]
        meets = [meeting(i) for i in range(1, 15)]
        url = "/?month=2027-04&arrivals=1&departures=2&meetings=3"
        page = self.client.get(url)
        sections = {s["key"]: list(s["upcoming"]) for s in page.context["sections"]}
        self.assertEqual(sections["departures"], visits[6:12])
        self.assertEqual(sections["meetings"], meets[12:])
        self.assertContains(page, "13–14 of 14 meetings")
        self.assertContains(page, "departures=2&amp;meetings=2#meetings")
        self.assertContains(page, "departures=3&amp;meetings=3#departures")
        for key, rows in (("departures", visits), ("meetings", meets)):
            result = self.client.get(
                "/?" + key + "=bad", headers={"X-Dashboard-Section": key}
            )
            self.assertEqual(result["X-Dashboard-Section"], key)
            self.assertEqual(list(result.context["upcoming"]), rows[:6])
            self.assertNotContains(result, "<html")
        self.client.post("/dashboard/customize/", {"arrivals": "on"})
        self.assertEqual(
            self.client.get(
                "/", headers={"X-Dashboard-Section": "meetings"}
            ).status_code,
            404,
        )

    def test_service_dates_cash_dates_and_preferred_report(self):
        self.biz.rate = 75
        stay = Stay(
            start=date(2027, 1, 30),
            end=date(2027, 2, 3),
            departure=time(11),
            status="Checked in",
        )
        stay.price(self.biz, 1)
        stay.save()
        stay.dogs.add(self.d)
        Entry.objects.create(
            day=date(2027, 1, 4),
            amount=75,
            stay=stay,
            category="Deposit",
            kind="Payment",
        )
        self.assertEqual(self.client.get("/finance/").context["method"], "cash")
        self.assertRedirects(
            self.client.post("/settings/", {"reporting_method": "earned"}),
            "/settings/#reporting",
            fetch_redirect_response=False,
        )
        self.biz.refresh_from_db()
        self.assertEqual(self.biz.reporting_method, "earned")
        self.assertEqual(self.biz.daycare, 30)
        self.assertContains(
            self.client.post("/settings/", {"reporting_method": "unknown"}),
            "Select a valid choice",
        )
        with patch("desk.views.timezone.localdate", return_value=date(2027, 2, 2)):
            jan = self.client.get("/finance/?month=2027-01")
            self.assertEqual(jan.context["method"], "earned")
            self.assertEqual(
                (
                    jan.context["received"],
                    jan.context["earned"],
                    jan.context["projected"],
                ),
                (75, 150, 0),
            )
            self.assertIn(date(2027, 2, 1), jan.context["periods"])
            feb = self.client.get("/finance/?month=2027-02&view=projected")
            self.assertContains(feb, "Remaining projected revenue by week")
            self.assertEqual(
                (
                    feb.context["received"],
                    feb.context["earned"],
                    feb.context["projected"],
                ),
                (0, 75, 75),
            )
            self.assertEqual(feb.context["revenue_groups"][0]["visits"][0]["total"], 75)
            annual = self.client.get("/finance/?month=2027-01&range=year")
            self.assertEqual(
                [g["total"] for g in annual.context["revenue_groups"]], [150, 75]
            )
            self.assertEqual(annual.context["projected"], 75)
        Entry.objects.create(day=stay.end, amount=225, stay=stay, kind="Payment", tip=5)
        stay.status = "Completed"
        stay.save()
        with patch("desk.views.timezone.localdate", return_value=stay.end):
            feb = self.client.get("/finance/?month=2027-02&view=invalid")
            self.assertEqual(feb.context["method"], "earned")
            self.assertEqual(
                (
                    feb.context["received"],
                    feb.context["earned"],
                    feb.context["projected"],
                ),
                (230, 150, 0),
            )

    def test_total_projected_includes_each_service_once_independent_of_cash(self):
        stay = Stay(
            start=date(2027, 1, 30),
            end=date(2027, 2, 4),
            departure=time(11),
            status="Checked in",
        )
        stay.price(self.biz, 1)
        stay.save()
        stay.dogs.add(self.d)
        Entry.objects.create(
            day=stay.start, stay=stay, amount=stay.total, tip=10, kind="Payment"
        )
        self.assertRedirects(
            self.client.post("/settings/", {"reporting_method": "total"}),
            "/settings/#reporting",
            fetch_redirect_response=False,
        )
        with patch("desk.views.timezone.localdate", return_value=date(2027, 2, 2)):
            feb = self.client.get("/finance/?month=2027-02")
            self.assertEqual(feb.context["method"], "total")
            self.assertContains(feb, "Total projected revenue by week")
            self.assertContains(feb, "$60.00 earned · $120.00 remaining")
            self.assertEqual(
                [(m["label"], m["amount"]) for m in feb.context["metrics"]],
                [
                    ("Cash received", 0),
                    ("Earned revenue", 60),
                    ("Remaining projected revenue", 120),
                    ("Total projected revenue", 180),
                ],
            )
            (group,) = feb.context["revenue_groups"]
            self.assertEqual(group["total"], 180)
            (visit,) = group["visits"]
            self.assertEqual(visit["total"], 180)
            annual = self.client.get("/finance/?month=2027-02&range=year&view=total")
            self.assertContains(annual, "Total projected revenue by month")
            self.assertEqual(annual.context["received"], 310)
            self.assertEqual(annual.context["total_projected"], 300)
            self.assertEqual(
                [
                    (g["earned"], g["projected"], g["total"])
                    for g in annual.context["revenue_groups"]
                ],
                [(120, 0, 120), (60, 120, 180)],
            )
            cash = self.client.get("/finance/?month=2027-02&view=cash")
            self.assertEqual(cash.context["method"], "cash")
            self.assertEqual(cash.context["revenue_groups"], [])
        for day, earned, remaining in [(1, 0, 180), (3, 120, 60), (4, 180, 0)]:
            with patch(
                "desk.views.timezone.localdate", return_value=date(2027, 2, day)
            ):
                report = self.client.get("/finance/?month=2027-02&view=projected")
                self.assertEqual(report.context["earned"], earned)
                self.assertEqual(report.context["projected"], remaining)
                self.assertEqual(report.context["total_projected"], 180)
                self.assertEqual(
                    sum(g["total"] for g in report.context["revenue_groups"]), remaining
                )

    def test_revenue_holiday_discount_and_fee_across_years(self):
        from .reports import service_charges

        new_year = date(2027, 1, 1)
        holiday = Holiday.objects.create(name="New Year", start=new_year, end=new_year)
        self.biz.minimum = 2
        self.biz.discount = 10
        self.biz.extra = 20
        stay = Stay(
            start=date(2026, 12, 30),
            end=date(2027, 1, 2),
            status="Completed",
            departure=time(17),
            fee=Decimal("1.25"),
        )
        LateRule.objects.create(cutoff=time(16), amount=10, per_dog=False)
        stay.price(self.biz, 2)
        stay.save()
        stay.dogs.add(self.d)
        holiday.delete()
        # Each night gets the 10% discount on dog one and 20% on dog two.
        self.assertEqual(
            [a for d, a in service_charges(stay)], [102, 102, 170, Decimal("11.25")]
        )
        for month, expected in [("2026-12", 204), ("2027-01", Decimal("181.25"))]:
            report = self.client.get(f"/finance/?month={month}&range=year&view=earned")
            self.assertEqual(report.context["earned"], expected)
            self.assertEqual(report.context["total_projected"], expected)
        self.biz.discount = Decimal("13.17")
        self.biz.rate = Decimal("49.99")
        stay.price(self.biz, 2)
        self.assertEqual(sum(a for d, a in service_charges(stay)), stay.total)
        stay.rates.pop("holiday_dates")
        stay.rates["days"] = 1
        self.assertEqual(sum(a for d, a in service_charges(stay)), stay.total)

    def test_prepaid_daycare_and_cancelled_booking(self):
        stay = self.book()
        Entry.objects.create(stay=stay, kind="Payment", amount=30)
        for status, earned, projected in [
            ("Booked", 0, 30),
            ("Checked in", 0, 30),
            ("Completed", 30, 0),
            ("Cancelled", 0, 0),
        ]:
            stay.status = status
            stay.save()
            report = self.client.get("/finance/")
            self.assertEqual(
                (
                    report.context["received"],
                    report.context["earned"],
                    report.context["projected"],
                ),
                (30, earned, projected),
            )
            self.assertEqual(report.context["total_projected"], earned + projected)
        stay.status = "Booked"
        stay.save()
        with patch(
            "desk.views.timezone.localdate", return_value=self.today + timedelta(days=1)
        ):
            report = self.client.get(f"/finance/?month={self.today:%Y-%m}&view=total")
            self.assertEqual(report.context["total_projected"], 0)
            self.assertContains(report, "No earned or remaining booked services")

    def test_upcoming_collections_by_pickup_month(self):
        today = date(2025, 12, 28)

        def booking(end, total, status="Booked"):
            s = Stay.objects.create(
                start=today - timedelta(days=2),
                end=end,
                total=total,
                status=status,
                departure=time(12),
            )
            s.dogs.add(self.d)
            return s

        current = booking(today, 100, "Checked in")
        next_month = booking(date(2026, 1, 2), 220)
        prepaid = booking(date(2026, 1, 4), 30)
        later = booking(date(2026, 5, 1), 10)
        later.rates = later.snapshot(self.biz, 1)
        later.save(update_fields=["rates"])
        booking(today - timedelta(days=1), 111)
        booking(today, 111, "Completed")
        booking(today, 111, "Cancelled")
        for stay, amount, kind in [
            (current, 25, "Payment"),
            (next_month, 90, "Payment"),
            (next_month, 10, "Refund"),
            (prepaid, 40, "Payment"),
        ]:
            Entry.objects.create(day=today, stay=stay, kind=kind, amount=amount, tip=4)
        with patch("desk.views.timezone.localdate", return_value=today):
            report = self.client.get("/finance/?month=2025-12")
            forecast = report.context["forecast"]
            self.assertEqual(forecast["count"], 4)
            self.assertEqual(forecast["booked"], 360)
            self.assertEqual(forecast["remaining"], 225)
            self.assertEqual(
                [
                    (m["day"], m["booked"], m["paid"], m["remaining"])
                    for m in forecast["months"]
                ],
                [
                    (date(2025, 12, 1), 100, 25, 75),
                    (date(2026, 1, 1), 250, 110, 140),
                    (date(2026, 2, 1), 0, 0, 0),
                    (date(2026, 5, 1), 10, 0, 10),
                ],
            )
            self.assertContains(report, f'href="/stay/{later.pk}/"')
            self.assertEqual(report.context["net"], 153)
            self.assertNotContains(
                self.client.get("/finance/?month=2025-12&csv=1"), "2026-05"
            )
            self.client.post(f"/stay/{later.pk}/state/Cancelled/")
            self.assertEqual(
                self.client.get("/finance/").context["forecast"]["remaining"], 215
            )

    def test_dashboard_hides_finished_activity(self):
        stay = self.book()

        def check(*expected):
            response = self.client.get("/")
            self.assertEqual(
                [event[1] for event in response.context["events"]], list(expected)
            )
            self.assertContains(response, 'class="agenda"', count=1)
            agenda = (
                response.content.decode()
                .split('<section class="agenda">')[1]
                .split("</section>")[0]
            )
            header, card = agenda.split('<div class="panel list">')
            self.assertIn(f"Today’s schedule <em>{len(expected)}</em>", header)
            self.assertIn('href="/calendar/"', header)
            self.assertEqual("Nothing left on today’s schedule" in card, not expected)
            return response

        check("in", "out")
        url = f"/stay/{stay.pk}/state/"
        self.client.post(url + "Checked-in/")
        self.assertIn(self.d, check("out").context["dogs"])
        self.client.post(url + "Completed/", {"pickup": "14:30"})
        self.assertNotIn(self.d, check().context["dogs"])
        self.client.post(url + "Checked-in/")
        check("out")
        self.client.post(url + "Booked/")
        check("in", "out")
        self.client.post(url + "Cancelled/")
        check()
        self.client.post("/dashboard/customize/", {"rounds": "on"})
        hidden = self.client.get("/")
        self.assertNotContains(hidden, 'class="agenda"')
        self.assertNotContains(hidden, "Nothing left on today’s schedule")

    def test_overnight_arrival_leaves_meetings_and_care_visible(self):
        self.params.update(service="Boarding", end=self.today + timedelta(days=2))
        stay = self.book()
        self.client.post(f"/stay/{stay.pk}/state/Checked-in/")
        response = self.client.get("/")
        self.assertContains(response, "Nothing left on today’s schedule")
        self.assertIn(self.d, response.context["dogs"])
        self.assertContains(response, "/care/#pm")
        meeting = Meet.objects.create(day=self.today, time=time(11), dog=self.d)
        response = self.client.get("/")
        self.assertEqual([event[1] for event in response.context["events"]], ["meet"])
        self.assertContains(response, f'href="/meet/{meeting.pk}/"')

    def test_meet_completion_and_reopen(self):
        meeting = Meet.objects.create(
            day=self.today,
            time=time(11),
            dog=self.d,
            start=self.today + timedelta(days=5),
            end=self.today + timedelta(days=8),
            notes="Bring leash",
        )
        action = f"/meet/{meeting.pk}/completion/"
        edit = f"/meet/{meeting.pk}/edit/"
        owner = f"/owner/{self.o.pk}/"
        home = self.client.get("/")
        self.assertNotContains(home, action)
        self.assertContains(home, '<b class="tag meet">Meet &amp; greet</b>')
        popup = self.client.get(
            f"/meet/{meeting.pk}/", headers={"X-Record-Dialog": "1"}
        )
        self.assertContains(popup, action)
        self.assertContains(popup, "Mark complete")
        self.assertContains(self.client.get(owner), edit)
        self.assertEqual(self.client.get(action).status_code, 405)
        self.assertEqual(Client().post(action, {"completion": "1"}).status_code, 302)
        meeting.refresh_from_db()
        self.assertFalse(meeting.completed)
        for _ in range(2):
            self.assertRedirects(
                self.client.post(action, {"completion": "1", "source": "home"}), "/"
            )
        self.assertContains(self.client.get("/"), "Nothing left on today’s schedule")
        self.assertNotContains(self.client.get("/meets/"), edit)
        self.assertNotContains(self.client.get(owner), edit)
        calendar_page = self.client.get("/calendar/")
        self.assertContains(calendar_page, f'href="/meet/{meeting.pk}/"')
        self.assertContains(calendar_page, "meet finished")
        completed = self.client.get("/meets/?show=completed")
        self.assertContains(completed, "Reopen")
        self.assertContains(completed, f"start={meeting.start}")
        self.assertContains(self.client.get("/meets/?show=all"), edit)
        self.client.post(action, {"completion": "0"})
        self.assertContains(self.client.get("/"), f'href="/meet/{meeting.pk}/"')
        meeting.refresh_from_db()
        self.assertFalse(meeting.completed)
        self.assertEqual(meeting.notes, "Bring leash")

    def test_save_meeting_and_complete(self):
        m = Meet.objects.create(day=self.today, time=time(12), dog=self.d)
        edit = f"/meet/{m.pk}/edit/"
        data = dict(
            day=self.today, time="12:00", dog=self.d.pk, notes="Ready", completion="1"
        )
        self.client.post(edit, data)
        m.refresh_from_db()
        self.assertTrue(m.completed)
        self.assertEqual(m.notes, "Ready")
        self.client.post(edit, dict(data, completion="0"))
        m.refresh_from_db()
        self.assertFalse(m.completed)

    def test_calendar_marks_checkout_and_undo(self):
        stay = self.book()
        self.client.post("/dashboard/customize/", {"calendar": "on"})
        state = f"/stay/{stay.pk}/state/"
        self.client.post(state + "Checked-in/")
        self.assertContains(self.client.get("/calendar/"), "daycare checked-in")
        self.assertNotContains(self.client.get("/calendar/"), "daycare checked-out")
        self.client.post(state + "Completed/", {"pickup": "14:00"})
        for path in ("/calendar/", "/calendar/?show=bookings", "/"):
            page = self.client.get(path)
            self.assertContains(page, 'aria-current="date"', count=1)
            self.assertContains(page, "daycare checked-out", count=1)
            self.assertContains(page, 'aria-label="Checked out · Daycare · Pip"')
            self.assertContains(page, f'href="/stay/{stay.pk}/"')
        self.client.post(state + "Checked-in/")
        self.assertContains(self.client.get("/calendar/"), "daycare checked-in")
        self.assertNotContains(self.client.get("/calendar/"), "daycare checked-out")

    def test_calendar_counts_dogs_and_hidden_events_in_each_week(self):
        first = date(2026, 12, 12)
        last = first + timedelta(days=2)
        dogs = [self.d] + [
            Dog.objects.create(owner=self.o, first_name=f"Guest{i}") for i in range(7)
        ]
        stay = Stay.objects.create(start=first, end=last, departure="14:00")
        stay.dogs.add(*dogs)
        visit = Stay.objects.create(
            start=last, end=last, departure="15:00", service="Daycare"
        )
        visit.dogs.add(*dogs[:2])
        Meet.objects.create(dog=self.d, day=first, time=time(10))
        self.client.post("/dashboard/customize/", {"calendar": "on"})
        for path in ("/calendar/", "/"):
            page = self.client.get(path + "?month=2026-12")
            self.assertContains(page, 'class="plain expand-month"')
            self.assertContains(page, 'class="cal-bar boarding booked', count=16)
            self.assertContains(page, 'class="cal-bar daycare booked', count=2)
            self.assertContains(page, 'aria-label="Booked · Daycare · Guest0"')
            weeks = page.context["weeks"]
            self.assertEqual(weeks[1]["more"], [(7, first, 3)])
            self.assertEqual(
                weeks[2]["more"], [(1, first + timedelta(days=1), 2), (2, last, 4)]
            )
            self.assertEqual(
                [b["dog"].pk for b in weeks[2]["bars"] if b.get("stay") == stay],
                [d.pk for d in stay.dogs.all()],
            )
        bookings = self.client.get("/calendar/?month=2026-12&show=bookings")
        self.assertEqual(bookings.context["weeks"][1]["more"], [(7, first, 2)])
        meetings = self.client.get("/calendar/?month=2026-12&show=meets")
        self.assertNotContains(meetings, "expand-month")
        self.assertFalse(meetings.context["crowded"])

    def test_calendar_wraps_and_clips(self):
        def stay(start, end, status="Booked"):
            s = Stay.objects.create(
                start=start, end=end, arrival=time(8), departure=time(12), status=status
            )
            s.dogs.add(self.d)
            return s

        overnight = stay(date(2026, 12, 18), date(2027, 1, 3))
        long = stay(date(2026, 11, 1), date(2027, 2, 10))
        cancelled = stay(date(2026, 12, 5), date(2026, 12, 7), "Cancelled")
        meet = Meet.objects.create(day=date(2026, 12, 19), time=time(10), dog=self.d)
        url = "/calendar/?month=2026-12"
        result = self.client.get(url)

        def segments(page, s):
            return [
                (b["column"], b["span"], b["continued"], b["continues"])
                for week in page.context["weeks"]
                for b in week["bars"]
                if b.get("stay") == s
            ]

        self.assertEqual(
            segments(result, overnight),
            [(6, 2, False, True), (1, 7, True, True), (1, 7, True, True)],
        )
        self.assertEqual(segments(result, long), [(1, 7, True, True)] * 5)
        self.assertContains(result, f'href="/stay/{overnight.pk}/"', count=3)
        self.assertNotContains(result, f'href="/stay/{cancelled.pk}/"')
        self.assertContains(result, f"/meet/{meet.pk}/")
        self.assertNotContains(
            self.client.get(url + "&show=bookings"), f"/meet/{meet.pk}/"
        )
        self.assertNotContains(
            self.client.get(url + "&show=meets"), f"/stay/{overnight.pk}/"
        )
        self.assertNotContains(result, "boarding checked-out")
        self.assertContains(result, "boarding booked", count=8)
        overnight.status = "Checked in"
        overnight.save()
        self.client.post("/dashboard/customize/", {"calendar": "on"})
        for path in (url, url + "&show=bookings", "/?month=2026-12"):
            page = self.client.get(path)
            self.assertContains(page, "boarding checked-in", count=3)
            self.assertContains(page, 'aria-label="Checked in · Pip, check-in', count=3)
            self.assertContains(page, "boarding booked", count=5)
        overnight.status = "Completed"
        overnight.save()
        self.assertContains(self.client.get(url), "boarding checked-out", count=3)
        jan = self.client.get("/calendar/?month=2027-01")
        self.assertContains(jan, "boarding checked-out", count=2)
        self.assertEqual(
            segments(jan, overnight), [(1, 7, True, True), (1, 1, True, False)]
        )

    def test_dog_owner_preselection(self):
        self.o.last_name = "de Lane"
        self.o.save()
        url = f"/dog/new/?owner={self.o.pk}"
        response = self.client.get(url)
        self.assertContains(response, 'id="owner-dialog"')
        self.assertContains(response, 'id="owner-query"')
        self.assertEqual(response.context["form"]["last_name"].value(), "de Lane")
        data = dict(owner=self.o.pk, first_name="", last_name="Different")
        invalid = self.client.post(url, data)
        self.assertEqual(invalid.context["form"]["last_name"].value(), "Different")
        self.assertEqual(invalid.context["form"].selected_owner, self.o)
        self.client.post(url, dict(data, first_name="Spot", last_name=""))
        self.assertEqual(Dog.objects.get(first_name="Spot").last_name, "")
        edit = self.client.get(f"/dog/{self.d.pk}/edit/?owner={self.o.pk}")
        self.assertEqual(edit.context["form"]["last_name"].value(), "")
        self.assertNotContains(edit, 'id="owner-dialog"')

    def test_co_owner_links_without_duplicate_billing(self):
        other = Owner.objects.create(
            first_name="Sample",
            last_name="Secondary",
            phone="002",
            address="12 Sample Street",
        )
        edit = f"/dog/{self.d.pk}/edit/"
        data = dict(owner=self.o.pk, first_name=self.d.first_name)
        self.assertContains(
            self.client.post(edit, dict(data, co_owner=self.o.pk)),
            "Choose a different person",
        )
        self.assertRedirects(
            self.client.post(edit, dict(data, co_owner=other.pk)), f"/dog/{self.d.pk}/"
        )
        self.book()
        self.assertContains(self.client.get(f"/dog/{self.d.pk}/"), "Sample Secondary")
        self.assertContains(self.client.get(edit), 'id="chosen-co_owner"')
        secondary = self.client.get(f"/owner/{other.pk}/")
        self.assertContains(secondary, "12 Sample Street")
        self.assertContains(secondary, "Pip")
        self.assertContains(secondary, "Billing owner")
        self.assertEqual(secondary.context["outstanding"], 0)
        self.assertEqual(
            self.client.get(f"/owner/{self.o.pk}/").context["outstanding"], 30
        )
        self.assertContains(self.client.get("/owners/?q=Secondary"), "Pip")
        self.assertContains(self.client.get("/dogs/?q=Secondary"), "Pip")
        self.assertEqual(
            self.client.post("/stay/dogs/", {"q": "Secondary"}).json()["matches"][0][
                "id"
            ],
            self.d.pk,
        )
        self.assertRedirects(
            self.client.post(edit, dict(data, co_owner="")), f"/dog/{self.d.pk}/"
        )
        self.d.refresh_from_db()
        self.assertIsNone(self.d.co_owner)

    def test_owner_lookup_and_popup(self):
        search, create = "/dog/owners/", "/dog/owners/new/"
        info = {
            "new-first_name": "Sam",
            "new-last_name": "de Lane",
            "new-phone": "2025550112",
            "new-email": "example@example.org",
            "new-emergency": "Contact",
        }
        for path in (search, create):
            self.assertEqual(Client().post(path, info).status_code, 302)
            self.assertEqual(self.client.get(path).status_code, 405)
        employee = Client()
        employee.force_login(User.objects.create_user("helper"))
        for path in (search, create):
            self.assertEqual(employee.post(path, info).status_code, 403)
        employee.force_login(User.objects.create_user("coordinator", is_staff=True))
        invalid = employee.post(create, dict(info, **{"new-email": "invalid"}))
        self.assertEqual(invalid.status_code, 422)
        self.assertIn("email", invalid.json()["errors"])
        self.assertEqual(Owner.objects.count(), 1)
        owner = employee.post(create, info).json()
        self.assertEqual(owner["phone"], "(202) 555-0112")
        self.assertEqual(owner["surname"], "de Lane")
        self.assertNotIn("email", owner)
        self.assertNotIn("emergency", owner)
        self.assertEqual(Owner.objects.get(pk=owner["id"]).emergency, "Contact")
        for query in ("Sam de", "Lane", "202555", "example@"):
            self.assertEqual(
                employee.post(search, {"q": query}).json()["matches"], [owner]
            )
        self.assertEqual(employee.post(search, {"q": ""}).json()["matches"], [])
        self.assertNotContains(employee.get("/dog/new/"), "Sam de Lane")

    def test_payment_dropdowns(self):
        stay = self.book()
        url = f"/stay/{stay.pk}/payment/"
        response = self.client.get(url)
        self.assertContains(response, '<select name="method"')
        self.assertContains(response, '<select name="category"')
        self.assertContains(response, 'value="Daycare" selected')
        self.assertContains(response, 'value="Venmo"')
        data = dict(
            amount="10",
            kind="Payment",
            day=self.today,
            method="__custom__",
            method_custom="  Bank app ",
            category="__custom__",
            category_custom=" Short stay ",
        )
        self.assertContains(
            self.client.post(url, dict(data, category_custom="")),
            "Enter a custom category",
        )
        self.assertEqual(self.client.post(url, data).status_code, 302)
        entry = Entry.objects.get()
        self.assertEqual((entry.category, entry.method), ("Short stay", "Bank app"))
        edit = self.client.get(f"/entry/{entry.pk}/edit/")
        self.assertContains(edit, 'value="Bank app" selected')
        self.assertContains(edit, 'value="Short stay" selected')
        self.client.post(f"/stay/{stay.pk}/state/Checked-in/")
        checkout = f"/stay/{stay.pk}/state/Completed/"
        review = self.client.post(checkout, {"pickup": "15:00", "checkout": "review"})
        self.assertContains(review, 'value="Bank app"')
        self.assertContains(review, 'value="Daycare" selected')
        self.client.post(
            checkout,
            dict(
                data,
                method="Zelle",
                category="Remaining balance",
                pickup="15:00",
                checkout="confirm",
                record=1,
                balance="20.00",
                amount="20",
            ),
        )
        last = stay.entries.first()
        self.assertEqual((last.method, last.category), ("Zelle", "Remaining balance"))
        self.assertEqual(stay.balance, 0)

    def test_dog_lookup(self):
        url = "/stay/dogs/"
        other = Owner.objects.create(
            first_name="Another", last_name="Family", phone="123"
        )
        Dog.objects.create(first_name="Pip", owner=other)
        sibling = Dog.objects.create(first_name="Pippin", owner=self.o)
        self.assertRedirects(
            Client().post(url, {"q": "pip"}), "/login/", fetch_redirect_response=False
        )
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {"q": " "}).json()["matches"], [])
        data = self.client.post(url, {"q": "PiP", "dogs": [self.d.pk]}).json()[
            "matches"
        ]
        self.assertEqual([row["id"] for row in data], [sibling.pk])
        self.assertNotIn("phone", data[0])
        self.assertEqual(
            len(self.client.post(url, {"q": "another family"}).json()["matches"]), 1
        )
        self.assertNotContains(self.client.get("/stay/new/"), "Pippin")
        self.assertContains(self.client.get(f"/stay/new/?dog={sibling.pk}"), "Pippin")
        self.assertEqual(self.client.get("/stay/new/?dog=invalid").status_code, 200)
        preview = self.client.post(
            "/stay/new/", dict(self.params, dogs=[self.d.pk, sibling.pk], preview=1)
        )
        self.assertContains(preview, 'type="hidden" name="dogs"', count=2)
        self.assertContains(
            self.client.post(
                "/stay/new/", dict(self.params, arrival="", dogs=[sibling.pk])
            ),
            "Pippin",
        )

    def test_window(self):
        url = "/stay/new/"
        for arrival, pickup, drop_warning, pickup_warning in [
            ("06:00", "06:59", True, True),
            ("07:59", "09:59", True, False),
            ("08:00", "10:00", False, False),
            ("16:00", "17:00", False, False),
            ("16:01", "17:01", True, True),
            ("08:00", "19:00", False, True),
        ]:
            page = self.client.post(
                url, dict(self.params, preview=1, arrival=arrival, departure=pickup)
            )
            self.assertContains(page, "Quote")
            self.assertEqual(
                "Outside usual drop-off hours" in " ".join(page.context["warnings"]),
                drop_warning,
            )
            self.assertEqual(
                "Outside usual pickup hours" in " ".join(page.context["warnings"]),
                pickup_warning,
            )
        result = self.client.post(
            url, dict(self.params, arrival="07:59", departure="18:00")
        )
        self.assertEqual(result.status_code, 302)
        stay = Stay.objects.get()
        self.assertEqual(stay.late, 0)
        self.assertContains(self.client.get(result.url), "Outside usual pickup hours")
        self.client.post(f"/stay/{stay.pk}/state/Checked-in/")
        checkout = self.client.post(
            f"/stay/{stay.pk}/state/Completed/", {"pickup": "18:30"}, follow=True
        )
        self.assertContains(checkout, "Outside usual pickup hours")
        stay.refresh_from_db()
        self.assertEqual(stay.status, "Completed")

    def test_one_sided_and_empty_hours(self):
        biz = Business()
        self.assertFalse(biz.outside_hours(time(3)))
        biz.pickup_closes = time(15)
        self.assertTrue(biz.outside_hours(time(16), pickup=True))
        self.assertFalse(biz.outside_hours(time(15), pickup=True))
        self.assertFalse(biz.outside_hours(time(16)))
        self.assertFalse(biz.outside_hours(time(9), pickup=True))

    def test_households(self):
        other = Dog.objects.create(
            first_name="Poppy",
            owner=Owner.objects.create(first_name="Another", phone="001"),
        )
        self.assertContains(
            self.client.post(
                "/stay/new/", dict(self.params, dogs=[self.d.pk, other.pk])
            ),
            "each household",
        )

    def test_breakfast_starts_after_arrival_day(self):
        self.biz.breakfast_cutoff = time(9)
        self.biz.save()
        self.params.update(
            service="Boarding", end=self.today + timedelta(days=2), arrival="14:00"
        )
        stay = self.book()
        self.client.post(f"/stay/{stay.pk}/state/Checked-in/")

        def check(expected):
            for path in ("/", "/care/"):
                groups = self.client.get(path).context["groups"]
                self.assertEqual(
                    {g["code"]: len(g["rows"]) for g in groups},
                    {"am": expected, "pm": 1, "update": 1},
                )

        check(0)
        self.assertContains(self.client.get("/care/"), "Breakfast · 0/0")
        self.client.post(f"/care/{self.d.pk}/am/", dict(done="1", day=self.today))
        self.assertFalse(Care.objects.exists())
        stay.refresh_from_db()
        stay.arrival = time(6)
        stay.save()
        check(0)
        stay.start -= timedelta(days=1)
        stay.save()
        check(1)
        self.client.post(f"/care/{self.d.pk}/am/", {"done": "1", "day": self.today})
        self.assertContains(self.client.get("/care/"), "Breakfast · 1/1")
        self.assertEqual(self.client.get("/").context["groups"][0]["count"], 1)
        stay.start = self.today
        stay.service = "Daycare"
        stay.end = self.today
        for arrival in (time(8, 59), time(9), time(9, 1)):
            stay.arrival = arrival
            stay.save()
            check(0)
        self.biz.breakfast_cutoff = None
        self.biz.save()
        check(0)
        self.assertNotContains(self.client.get("/settings/"), "breakfast_cutoff")

    def test_ten_dogs_and_checkout(self):
        self.params["dogs"] += [
            Dog.objects.create(first_name=f"Dog {i}", owner=self.o).pk for i in range(9)
        ]
        self.params.update(service="Boarding", end=self.today + timedelta(days=1))
        LateRule.objects.create(cutoff=time(15), amount=10)
        s = self.book()
        self.client.post(f"/stay/{s.pk}/state/Checked-in/")
        self.assertEqual(len(self.client.get("/care/").context["dogs"]), 10)
        for dog in self.params["dogs"]:
            for _ in range(2):
                self.client.post(f"/care/{dog}/pm/", dict(done="1", day=self.today))
        self.assertEqual(Care.objects.count(), 10)
        self.client.post(f"/care/{self.d.pk}/pm/", dict(done="0", day=self.today))
        self.assertEqual(Care.objects.count(), 9)
        self.client.post(f"/stay/{s.pk}/state/Completed/", {"pickup": "15:01"})
        s.refresh_from_db()
        self.assertEqual((s.total, s.due, s.status), (700, 120, "Completed"))
        self.assertFalse(self.client.get("/care/").context["dogs"])

    def test_dashboard_creation_menu(self):
        for path in ("/dog/new/", "/owner/new/"):
            self.assertContains(self.client.get("/"), f'href="{path}"')
            self.assertNotContains(self.client.get("/calendar/"), f'href="{path}"')
        self.client.force_login(User.objects.create_user("care"))
        self.assertNotContains(self.client.get("/"), 'class="add-event"')

    def test_payment_at_checkout(self):
        LateRule.objects.create(service="Daycare", cutoff=time(15), amount=10)
        s = self.book()
        Entry.objects.create(stay=s, kind="Payment", amount=10)
        self.client.post(f"/stay/{s.pk}/state/Checked-in/")
        url = f"/stay/{s.pk}/state/Completed/"
        preview = self.client.post(url, dict(checkout="review", pickup="15:05"))
        self.assertContains(preview, "Late pickup")
        self.assertEqual(preview.context["form"]["amount"].value(), 30)
        s.refresh_from_db()
        self.assertEqual((s.status, s.balance), ("Checked in", 20))
        pay = dict(
            checkout="confirm",
            pickup="15:05",
            record=1,
            amount="$30.00",
            tip=" $ 5.25 ",
            method="  Test ",
            balance="30.00",
        )
        self.assertContains(
            self.client.post(url, dict(pay, method="  ")), "This field is required"
        )
        self.assertContains(
            self.client.post(url, dict(pay, amount="$35.25")), "Enter up to the balance"
        )
        self.assertContains(
            self.client.post(url, dict(pay, balance="20.00")), "balance changed"
        )
        self.assertEqual(Entry.objects.count(), 1)
        self.assertRedirects(self.client.post(url, pay), f"/stay/{s.pk}/")
        self.client.post(url, pay)
        s.refresh_from_db()
        self.assertEqual(s.entries.count(), 2)
        self.assertEqual(
            (s.status, s.late, s.balance, s.paid, s.tips),
            ("Completed", 10, 0, 40, Decimal("5.25")),
        )
        self.assertEqual(s.entries.first().method, "Test")
        for path in (
            f"/stay/{s.pk}/",
            f"/owner/{self.o.pk}/",
            f"/stay/{s.pk}/invoice/",
        ):
            self.assertContains(self.client.get(path), "$5.25")
        self.assertContains(self.client.get(f"/stay/{s.pk}/invoice/"), "$45.25")
        report = self.client.get("/finance/")
        self.assertEqual(
            (report.context["net"], report.context["gross"], report.context["tips"]),
            (Decimal("45.25"), 40, Decimal("5.25")),
        )
        self.assertContains(self.client.get("/finance/?csv=1"), "35.25,5.25")
        self.assertContains(self.client.get("/payments/"), "All caught up")

    def test_record_payment_service_and_owner(self):
        daycare = self.book()
        other = Dog.objects.create(
            owner=Owner.objects.create(first_name="Other", phone="100"),
            first_name="Scout",
        )

        def boarding(dog, status="Booked"):
            stay = Stay.objects.create(
                start=self.today,
                end=self.today + timedelta(days=1),
                departure=time(12),
                total=60,
                status=status,
            )
            stay.dogs.add(dog)
            return stay

        first = boarding(self.d)
        second = boarding(other)
        paid = boarding(self.d)
        Entry.objects.create(kind="Payment", stay=paid, amount=60)
        cancelled = boarding(self.d, "Cancelled")
        page = self.client.get("/payments/")
        self.assertContains(page, 'class="add-event record-payment"')
        for service in ("boarding", "daycare"):
            self.assertContains(page, f'href="/payments/{service}/"')
            self.assertContains(
                self.client.get(f"/owner/{self.o.pk}/"),
                f'href="/owner/{self.o.pk}/{service}-payment/"',
            )
        page = self.client.get("/payments/boarding/")
        for stay in (daycare, paid, cancelled):
            self.assertNotContains(page, f"/stay/{stay.pk}/payment/")
        for stay in (first, second):
            self.assertContains(page, f"/stay/{stay.pk}/payment/")
        path = f"/owner/{self.o.pk}/boarding-payment/"
        self.assertEqual(self.client.get(path).context["rows"], [first])
        self.client.force_login(User.objects.create_user("staff", is_staff=True))
        for route in (path, "/payments/boarding/"):
            self.assertEqual(self.client.get(route).status_code, 403)

    def test_expense_method_dropdown(self):
        path = "/entry/new/"
        data = dict(kind="Expense", day=self.today, category="Insurance", amount="30")
        previous = Entry.objects.create(**data, method="Business debit")
        form = self.client.get(path)
        self.assertContains(form, '<select name="method"')
        self.assertContains(form, 'value="Card"')
        self.assertContains(form, 'value="Business debit"')
        edit = f"/entry/{previous.pk}/edit/"
        self.assertContains(self.client.get(edit), 'value="Business debit" selected')
        custom = dict(data, method="__custom__", method_custom="  Business credit  ")
        self.assertContains(
            self.client.post(edit, dict(custom, method_custom=" ")),
            "Enter a custom method",
        )
        self.assertRedirects(self.client.post(edit, custom), "/finance/")
        previous.refresh_from_db()
        self.assertEqual(previous.method, "Business credit")
        self.assertContains(self.client.get(path), 'value="Business credit"')
        self.assertNotContains(
            self.client.get(f"/stay/{self.book().pk}/payment/"), "Business credit"
        )
        self.assertRedirects(
            self.client.post(path, dict(data, method="Cash", method_custom="Ignored")),
            "/finance/",
        )
        self.assertEqual(Entry.objects.exclude(pk=previous.pk).get().method, "Cash")
        self.assertRedirects(self.client.post(edit, dict(data, method="")), "/finance/")
        previous.refresh_from_db()
        self.assertEqual(previous.method, "")

    def test_expense_categories_and_receipts(self):
        path = "/entry/new/"
        page = self.client.get(path)
        self.assertContains(page, '<select name="category"')
        self.assertContains(page, "Cleaning &amp; laundry")
        data = dict(
            kind="Expense",
            day=self.today,
            category="__custom__",
            category_custom="  Dog transport  ",
            amount="$23.45",
        )
        image = BytesIO()
        Image.new("RGBA", (30, 60)).save(image, "PNG")
        response = self.client.post(
            path, dict(data, receipt=SimpleUploadedFile("image.png", image.getvalue()))
        )
        self.assertRedirects(response, "/finance/")
        expense = Entry.objects.get()
        self.assertEqual(expense.category, "Dog transport")
        self.assertContains(self.client.get(path), '<option value="Dog transport">')
        self.assertNotContains(
            self.client.get(path + "?type=income"), '<option value="Dog transport">'
        )
        receipt = expense.receipts.get()
        url = f"/receipts/{receipt.pk}/"
        response = self.client.get(url)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(Image.open(BytesIO(response.content)).size, (30, 60))
        self.assertIn("no-store", response["Cache-Control"])
        edit = f"/entry/{expense.pk}/edit/"
        pdf = b"%PDF-1.7\n%%EOF\n"
        self.assertRedirects(
            self.client.post(
                edit, dict(data, receipt=SimpleUploadedFile("file.pdf", pdf))
            ),
            "/finance/",
        )
        doc = expense.receipts.get(is_pdf=True)
        pdf_url = f"/receipts/{doc.pk}/"
        response = self.client.get(pdf_url)
        self.assertEqual(response.content, pdf)
        self.assertIn("attachment", response["Content-Disposition"])
        for page in (edit, "/finance/"):
            for link in (url, pdf_url):
                self.assertContains(self.client.get(page), link)
        self.assertNotContains(self.client.get("/finance/?csv=1"), "/receipts/")
        self.assertContains(
            self.client.post(edit, dict(data, kind="Other income")),
            "Remove attached receipts",
        )
        self.assertRedirects(
            self.client.post(edit, dict(data, remove_receipts=[receipt.pk])),
            "/finance/",
        )
        self.assertEqual(self.client.get(url).status_code, 404)
        expense.refresh_from_db()
        self.assertEqual(
            (expense.amount, expense.receipts.count()), (Decimal("23.45"), 1)
        )
        self.client.force_login(User.objects.create_user("staff", is_staff=True))
        self.assertEqual(self.client.get(pdf_url).status_code, 403)
        self.client.logout()
        self.assertRedirects(
            self.client.get(pdf_url), "/login/", fetch_redirect_response=False
        )

    def test_invalid_expense_uploads(self):
        for kind, content in (
            ("Expense", b"not an image"),
            ("Expense", b"%PDF-incomplete"),
            ("Other income", b"%PDF-1.4\n%%EOF"),
            ("Expense", b"x" * (8 * 1024**2 + 1)),
        ):
            data = dict(
                kind=kind,
                day=self.today,
                amount="12",
                category="Supplies",
                receipt=SimpleUploadedFile("test.pdf", content),
            )
            response = self.client.post("/entry/new/", data)
            self.assertIn("receipt", response.context["form"].errors)
        self.assertFalse(Entry.objects.exists())

    def test_multiple_daycare_payment(self):
        self.client.post(
            "/stay/new/",
            dict(
                self.params,
                extra_dates=f"{self.today + timedelta(days=7)},{self.today + timedelta(days=14)}",
            ),
        )
        first, second, third = list(Stay.objects.order_by("start"))
        Entry.objects.create(kind="Payment", amount=10, stay=first)
        path = f"/owner/{self.o.pk}/daycare-payment/"
        self.assertContains(self.client.get("/payments/daycare/"), path)
        form = self.client.get(path).context["form"]
        data = dict(
            request_id=form["request_id"].value(),
            method="Card",
            day=self.today,
            amount="$60",
            tip="5.25",
            visits=[f"{third.pk}:30.00", f"{second.pk}:30.00", f"{first.pk}:20.00"],
        )
        receipt = self.client.post(path, data, follow=True)
        self.assertContains(receipt, "$65.25 received")
        invoice_url = receipt.redirect_chain[-1][0] + "invoice/"
        self.assertContains(receipt, invoice_url)
        self.assertContains(self.client.get(f"/owner/{self.o.pk}/"), invoice_url)
        invoice = self.client.get(invoice_url)
        self.assertContains(invoice, "3 daycare visits")
        self.assertContains(invoice, "Other payments, net<b>−$10.00")
        self.assertContains(invoice, "Balance due<b>$20.00")
        self.assertContains(invoice, "Tip<b>$5.25")
        self.assertContains(invoice, "Received<b>$65.25")
        self.assertNotContains(invoice, "Undo payment")
        self.assertEqual(self.client.post(invoice_url).status_code, 405)
        self.assertEqual((first.balance, second.balance, third.balance), (0, 0, 20))
        self.assertEqual((first.tips, second.tips, third.tips), (Decimal("5.25"), 0, 0))
        url = receipt.redirect_chain[-1][0]
        self.assertRedirects(self.client.post(path, data), url)
        self.assertEqual(Entry.objects.count(), 4)
        report = self.client.get("/finance/")
        self.assertEqual(len(report.context["rows"]), 2)
        self.assertContains(report, "3 daycare visits")
        self.assertEqual(report.context["net"], Decimal("75.25"))
        self.assertEqual(report.context["forecast"]["remaining"], 20)
        exported = list(
            csv.DictReader(
                self.client.get("/finance/?csv=1").content.decode().splitlines()
            )
        )
        self.assertEqual(len(exported), 4)
        self.assertEqual(
            sum(Decimal(row["Amount USD"]) for row in exported), Decimal("75.25")
        )
        self.assertEqual(
            len(
                {
                    row["Daycare payment ID"]
                    for row in exported
                    if row["Daycare payment ID"]
                }
            ),
            1,
        )
        self.assertRedirects(
            self.client.post(f"/entry/{third.entries.get().pk}/remove/"), url
        )
        self.assertEqual(third.balance, 20)
        refund = Entry.objects.create(stay=second, kind="Refund", amount=1)
        self.assertContains(self.client.get(invoice_url), "Balance due<b>$21.00")
        self.assertContains(
            self.client.post(url, {"undo": 1}), "Adjust the related refunds"
        )
        refund.delete()
        self.assertRedirects(self.client.post(url, {"undo": 1}), f"/owner/{self.o.pk}/")
        self.assertEqual(Entry.objects.count(), 1)
        self.assertEqual((first.balance, second.balance, third.balance), (20, 30, 30))
        self.assertEqual(self.client.get(invoice_url).status_code, 404)
        self.assertNotContains(self.client.get(f"/owner/{self.o.pk}/"), invoice_url)

    def test_combined_daycare_invoice_is_private_and_reusable(self):
        from .models import DaycarePayment

        batch = DaycarePayment.objects.create(owner=self.o, recorded_by=self.user)
        for i in reversed(range(17)):
            day = self.today - timedelta(days=i)
            visit = Stay.objects.create(
                start=day,
                end=day,
                service="Daycare",
                departure=time(17),
                status="Completed",
                total=40,
                notes="Private care notes",
            )
            visit.dogs.add(self.d)
            Entry.objects.create(
                stay=visit,
                batch=batch,
                kind="Payment",
                amount=40,
                method="Card",
                notes="Private payment notes",
            )
        url = f"/payments/daycare/{batch.pk}/invoice/"
        result = self.client.get(url)
        self.assertContains(result, "17 daycare visits")
        self.assertContains(result, "Paid in full<b>$0.00")
        self.assertContains(result, "Received<b>$680.00")
        self.assertContains(result, "Print or save PDF")
        self.assertNotContains(result, "Private")
        self.assertEqual(
            result.context["lines"][0].stay.start, self.today - timedelta(days=16)
        )
        self.assertEqual(Entry.objects.count(), 17)
        self.assertRedirects(Client().get(url), "/login/")
        for staff in (True, False):
            self.client.force_login(
                User.objects.create_user(f"staff{staff}", is_staff=staff)
            )
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertNotContains(self.client.get(f"/owner/{self.o.pk}/"), url)

    def test_multi_visit_rejects_stale_or_invalid_selection(self):
        visit = self.book()
        other = Owner.objects.create(first_name="Other", phone="443")
        dog = Dog.objects.create(first_name="Bo", owner=other)
        foreign = Stay.objects.create(
            service="Daycare",
            start=self.today,
            end=self.today,
            departure=time(11),
            total=30,
        )
        foreign.dogs.add(dog)
        path = f"/owner/{self.o.pk}/daycare-payment/"
        key = self.client.get(path).context["form"]["request_id"].value()
        data = dict(
            request_id=key,
            amount=30,
            day=self.today,
            method="Check",
            visits=[f"{visit.pk}:30.00"],
        )
        for invalid in [
            dict(visits=[]),
            dict(amount=0),
            dict(amount="30.01"),
            dict(method=""),
            dict(day=self.today + timedelta(days=1)),
            dict(visits=[*data["visits"], f"{foreign.pk}:30.00"]),
        ]:
            self.assertEqual(
                self.client.post(path, dict(data, **invalid)).status_code, 200
            )
            self.assertFalse(Entry.objects.exists())
        Entry.objects.create(kind="Payment", amount=1, stay=visit)
        self.assertContains(
            self.client.post(path, dict(data, amount=15)), "balance changed"
        )
        self.assertEqual(Entry.objects.count(), 1)
        self.client.force_login(User.objects.create_user("team-member", is_staff=True))
        self.assertEqual(self.client.get("/payments/daycare/").status_code, 403)
        self.assertEqual(self.client.post(path, data).status_code, 403)
        self.assertNotContains(
            self.client.get(f"/owner/{self.o.pk}/"), "Daycare payment"
        )

    def issue_credit(self, amount):
        url = f"/owner/{self.o.pk}/"
        token = self.client.get(url).context["credit_form"]["request_id"].value()
        data = dict(request_id=token, amount=amount, action="issue", note="Courtesy")
        self.assertRedirects(self.client.post(url + "credit/", data), url)
        return data

    def test_issue_credit_once_adjust_and_permissions(self):
        url = f"/owner/{self.o.pk}/"
        data = self.issue_credit("$1,200.25")
        self.client.post(url + "credit/", data)
        self.assertEqual(self.o.available_credit, Decimal("1200.25"))
        self.assertEqual(self.o.credits.get().recorded_by, self.user)
        self.assertContains(self.client.get("/payments/"), "$1,200.25")
        self.assertNotContains(self.client.get("/payments/"), "Includes deposits")
        data.update(
            request_id=self.client.get(url)
            .context["credit_form"]["request_id"]
            .value(),
            action="reduce",
        )
        self.assertContains(
            self.client.post(url + "credit/", dict(data, amount=1300)),
            "only reduce the available credit",
        )
        self.assertContains(
            self.client.post(url + "credit/", dict(data, note="")), "Enter a reason"
        )
        self.client.post(url + "credit/", dict(data, amount=1190, note="Correction"))
        self.assertEqual(self.o.available_credit, Decimal("10.25"))
        self.assertEqual(self.o.credits.count(), 2)
        self.assertEqual(self.client.get("/finance/").context["net"], 0)
        self.client.force_login(User.objects.create_user("helper", is_staff=True))
        self.assertEqual(self.client.post(url + "credit/", data).status_code, 403)
        self.assertNotContains(self.client.get(url), "Owner credit")

    def test_partial_credit_and_payment_then_undo(self):
        stay = self.book()
        self.issue_credit(20)
        url = f"/stay/{stay.pk}/state/"
        self.client.post(url + "Checked-in/")
        self.assertContains(
            self.client.post(
                url + "Completed/", dict(checkout="review", pickup="15:00")
            ),
            "$20.00 available",
        )
        payload = dict(
            checkout="confirm",
            pickup="15:00",
            balance="30.00",
            use_credit=1,
            credit_owner=self.o.pk,
            credit_amount="$12.50",
            record=1,
            method="Cash",
            amount="17.50",
            tip="2.50",
        )
        for invalid in [
            dict(method=""),
            dict(balance="31.00"),
            dict(amount=18),
            dict(credit_amount=-1),
            dict(credit_amount=21),
            dict(credit_owner=self.o.pk + 1),
        ]:
            self.assertEqual(
                self.client.post(
                    url + "Completed/", dict(payload, **invalid)
                ).status_code,
                200,
            )
            self.assertFalse(Entry.objects.exists())
            self.assertEqual(self.o.available_credit, 20)
            stay.refresh_from_db()
            self.assertEqual(stay.status, "Checked in")
        self.client.post(url + "Completed/", payload)
        self.client.post(url + "Completed/", payload)
        self.assertEqual(Entry.objects.count(), 1)
        self.assertEqual(
            (stay.credit_applied, stay.paid, stay.balance, self.o.available_credit),
            (Decimal("12.50"), Decimal("17.50"), 0, Decimal("7.50")),
        )
        self.assertEqual(self.client.get("/finance/").context["net"], 20)
        self.assertEqual(self.client.get("/payments/").context["outstanding"], 0)
        self.assertContains(
            self.client.get(f"/stay/{stay.pk}/invoice/"), "Owner credit applied"
        )
        self.assertContains(
            self.client.get(f"/owner/{self.o.pk}/"), "Applied at checkout"
        )
        helper = Client()
        helper.force_login(User.objects.create_user("assistant", is_staff=True))
        self.assertEqual(helper.post(url + "Checked-in/").status_code, 403)
        self.client.post(url + "Checked-in/")
        self.assertEqual(
            (stay.credit_applied, stay.balance, self.o.available_credit),
            (0, Decimal("12.50"), 20),
        )
        self.assertEqual(Entry.objects.count(), 1)
        self.assertEqual(self.o.credits.count(), 3)
        self.assertEqual(
            self.client.get("/finance/").context["forecast"]["remaining"],
            Decimal("12.50"),
        )

    def test_full_credit_checkout_respects_owner_and_remaining_balance(self):
        stay = self.book()
        other = Owner.objects.create(first_name="Other", phone="100")
        other.credits.create(amount=100, recorded_by=self.user)
        url = f"/stay/{stay.pk}/state/"
        self.client.post(url + "Checked-in/")
        self.assertNotContains(
            self.client.post(
                url + "Completed/", dict(checkout="review", pickup="15:00")
            ),
            "Apply owner credit",
        )
        data = dict(
            checkout="confirm",
            pickup="15:00",
            balance="30.00",
            use_credit=1,
            credit_owner=other.pk,
            credit_amount=30,
        )
        self.client.post(url + "Completed/", data)
        self.assertEqual(other.available_credit, 100)
        self.issue_credit(50)
        data["credit_owner"] = self.o.pk
        self.client.post(url + "Completed/", dict(data, credit_amount=31))
        self.assertEqual(self.o.available_credit, 50)
        self.client.post(url + "Completed/", data)
        stay.refresh_from_db()
        self.assertEqual(
            (stay.status, stay.paid, stay.balance, stay.credit_applied),
            ("Completed", 0, 0, 30),
        )
        self.assertEqual(self.o.available_credit, 20)
        self.assertEqual(self.client.get("/finance/").context["received"], 0)
        self.assertFalse(Entry.objects.exists())
        self.assertContains(
            self.client.post(
                f"/stay/{stay.pk}/payment/",
                dict(kind="Refund", amount=10, day=self.today, method="Cash"),
            ),
            "Refund exceeds payments",
        )
        self.biz.daycare = 15
        self.biz.save()
        self.assertContains(
            self.client.post(
                f"/stay/{stay.pk}/edit/", dict(self.params, refresh="yes")
            ),
            "Undo checkout",
        )
        self.assertFalse(Entry.objects.exists())

    def test_optional_checkout_and_permissions(self):
        s = self.book()
        self.client.post(f"/stay/{s.pk}/state/Checked-in/")
        url = f"/stay/{s.pk}/state/Completed/"
        post = dict(
            checkout="confirm",
            pickup="11:00",
            balance="30.00",
            method="Test",
            amount=30,
            tip=5,
        )
        for staff in (False, True):
            employee = Client()
            employee.force_login(
                User.objects.create_user(f"user{staff}", is_staff=staff)
            )
            self.assertEqual(employee.post(url, dict(post, record=1)).status_code, 403)
        self.assertRedirects(self.client.post(url, post), f"/stay/{s.pk}/")
        s.refresh_from_db()
        self.assertEqual((s.status, s.balance), ("Completed", 30))
        self.assertFalse(Entry.objects.exists())
        self.assertContains(self.client.get(f"/stay/{s.pk}/"), "No tip recorded")

    def test_checkout_tip_only(self):
        s = self.book()
        Entry.objects.create(stay=s, kind="Payment", amount=30)
        self.client.post(f"/stay/{s.pk}/state/Checked-in/")
        url = f"/stay/{s.pk}/state/Completed/"
        self.client.post(
            url,
            dict(
                checkout="confirm",
                pickup="14:00",
                balance="0.00",
                record=1,
                amount="0",
                tip="$3.50",
                method="Cash",
            ),
        )
        s.refresh_from_db()
        self.assertEqual(
            (s.status, s.balance, s.tips), ("Completed", 0, Decimal("3.50"))
        )

    def test_payment_edits_refunds_and_currency(self):
        s = self.book()
        url = f"/stay/{s.pk}/payment/"
        data = dict(
            kind="Payment",
            day=self.today,
            method="  Test  ",
            amount=" $1,234.50 ",
            tip="$.50",
            notes="  Extra   spaces  ",
        )
        for bad in ("$12,34", "$1.555", "-5", "5e3", "abc5", "$", "1,2.75"):
            self.assertContains(
                self.client.post(url, dict(data, amount=bad)), "Enter a dollar amount"
            )
        self.assertEqual(self.client.post(url, data).status_code, 302)
        e = Entry.objects.get()
        self.assertEqual(
            (e.cash_flow, e.notes, e.method), (1235, "Extra   spaces", "Test")
        )
        edit = f"/entry/{e.pk}/edit/"
        self.assertEqual(
            self.client.get(edit).context["form"]["amount"].value(), Decimal("1234.50")
        )
        self.assertRedirects(
            self.client.post(edit, dict(data, amount="$20.00", tip="$4")),
            f"/stay/{s.pk}/",
        )
        self.assertEqual(s.balance, 10)
        refund = dict(data, kind="Refund", amount="0", tip="$3")
        self.assertContains(
            self.client.post(url, dict(refund, tip="$5")), "Refund exceeds tips"
        )
        self.assertEqual(self.client.post(url, refund).status_code, 302)
        self.assertContains(
            self.client.post(edit, dict(data, tip="$1")), "Refund exceeds tips"
        )
        self.client.post(f"/entry/{e.pk}/remove/")
        self.assertEqual((s.tips, s.balance, s.received), (1, 10, 21))
        self.assertEqual(self.client.get("/finance/").context["net"], 21)

    @patch("django.utils.timezone.now")
    def test_business_time_medication_reminders(self, now):
        self.biz.zone = "America/Los_Angeles"
        self.biz.save()
        now.return_value = datetime(2026, 1, 5, 17, 59, 59, tzinfo=UTC)
        self.params["start"] = date(2026, 1, 5)
        s = self.book()
        self.client.post(f"/stay/{s.pk}/state/Checked-in/")
        for hour in (10, 12):
            self.d.schedule.create(
                name="Sample",
                instructions="Example",
                begins=s.start,
                scheduled=time(hour),
            )
        self.assertNotContains(self.client.get("/"), "Medication checklist")

        def check(due, upcoming):
            home = self.client.get("/")
            self.assertEqual(home.context["pending"], due)
            self.assertContains(
                home, 'aria-label="Doses handled today" value="0" max="2"'
            )
            for headers in ({}, {"X-Record-Dialog": "1", "X-Care-Task": "medications"}):
                care = self.client.get("/care/", headers=headers)
                self.assertContains(care, "Mark given", count=due)
                self.assertContains(care, 'value="Skipped"', count=due)
                self.assertContains(care, 'class="dose-upcoming"', count=upcoming)
                self.assertContains(care, "Due at 10:00 AM")
                self.assertContains(care, "Due at 12:00 PM")
                self.assertNotContains(care, "Medications later today")
                self.assertNotContains(care, "Recorded</h3>")
                self.assertEqual(bool(care.context["refresh_doses"]), bool(upcoming))

        check(0, 2)
        now.return_value += timedelta(seconds=1)
        check(1, 1)
        now.return_value += timedelta(hours=2)
        check(2, 0)

    def test_finance(self):
        s = self.book()
        url = f"/stay/{s.pk}/payment/"
        data = dict(method="Test", day=self.today, kind="Payment", amount=20)
        self.client.post(url, data)
        self.client.post(url, dict(data, kind="Refund", amount=3))
        self.client.post(url, dict(data, kind="Refund", amount=22))
        self.client.post(
            "/entry/new/",
            dict(data, kind="Expense", category="Supplies", amount=4, notes="=formula"),
        )
        self.assertEqual(s.balance, 13)
        self.assertEqual(self.client.get("/finance/").context["net"], 13)
        self.assertContains(self.client.get("/finance/?csv=1"), "'=formula")
        self.assertContains(self.client.get("/payments/"), "$13.00")
        self.assertEqual(self.client.get(f"/stay/{s.pk}/").status_code, 200)
        self.assertEqual(Entry.objects.count(), 3)

    def test_cash_chart_reconciles_with_ledger_and_export(self):
        stay = self.book()
        day = date(2024, 2, 1)
        Entry.objects.create(
            day=day, kind="Payment", amount=30, tip=6, stay=stay, method="Card"
        )
        Entry.objects.create(
            day=day, kind="Other income", amount=4, category="Delivery"
        )
        Entry.objects.create(
            day=day.replace(day=8), kind="Expense", amount=8, category="Food"
        )
        Entry.objects.create(
            day=day.replace(day=16), kind="Expense", amount=2, category="Food"
        )
        Entry.objects.create(
            day=day.replace(day=29),
            kind="Refund",
            amount=3,
            tip=1,
            stay=stay,
            method="Card",
        )
        # The booking date does not determine the report period.
        Entry.objects.create(
            day=date(2024, 3, 1),
            kind="Refund",
            amount=12,
            tip=2,
            stay=stay,
            method="Card",
        )
        Entry.objects.create(
            day=date(2023, 12, 31), kind="Expense", amount=500, category="Insurance"
        )
        url = "/finance/?month=2024-02"
        response = self.client.get(url)
        self.assertContains(response, 'data-chart-type="line"')
        self.assertContains(response, 'data-chart-type="bar"')
        self.assertContains(response, '<circle class="out-color"', count=5)
        data = response.context
        self.assertEqual(
            (data["received"], data["spent"], data["returned"], data["paid_out"]),
            (40, 10, 4, 14),
        )
        self.assertEqual((data["tips"], data["income"], data["net"]), (5, 36, 26))
        self.assertEqual([x["amount"] for x in data["sources"]], [0, 30, 6, 4])
        self.assertEqual(
            [(x["name"], x["amount"]) for x in data["methods"]],
            [("Card", 32), ("Unspecified", 4)],
        )
        self.assertEqual(data["expenses"][0]["amount"], 10)
        self.assertEqual([row.chart_index for row in data["rows"]], [4, 2, 1, 0, 0])
        bars = data["chart"]["bars"]
        self.assertEqual([bar["net"] for bar in bars], [40, -8, -2, 0, -4])
        self.assertEqual(bars[-1]["label"], "29")
        march = self.client.get("/finance/?month=2024-03")
        self.assertContains(march, "−$14.00")
        self.assertEqual(march.context["received"], 0)
        self.assertEqual(march.context["tips"], -2)
        annual = self.client.get(url + "&range=year").context
        self.assertEqual(len(annual["chart"]["bars"]), 12)
        self.assertEqual(sum(b["net"] for b in annual["chart"]["bars"]), 12)
        self.assertEqual(annual["net"], 12)
        self.assertEqual(annual["prev"], date(2023, 2, 1))
        for suffix, expected in [("", 26), ("&range=year", 12)]:
            response = self.client.get(url + suffix + "&csv=1")
            rows = csv.DictReader(response.content.decode().splitlines())
            self.assertEqual(sum(Decimal(row["Amount USD"]) for row in rows), expected)

    def test_empty_period_and_small_expenses(self):
        url = "/finance/?month=2024-01"
        self.assertContains(self.client.get(url), "No transactions in January 2024")
        Entry.objects.create(
            day=date(2024, 1, 31), kind="Expense", amount="0.01", category="Cleaning"
        )
        report = self.client.get(url)
        self.assertEqual(report.context["chart"]["ticks"][-2], Decimal("0.01"))
        self.assertContains(report, "−$0.01")
        self.assertContains(
            self.client.get("/finance/?month=2024-02"),
            "View latest activity in January 2024",
        )
        expense = self.client.get("/entry/new/")
        self.assertContains(expense, '<option value="Cleaning">Cleaning</option>')
        self.assertEqual(expense.context["form"]["kind"].value(), "Expense")
        income = self.client.get("/entry/new/?type=income")
        self.assertEqual(income.context["form"]["kind"].value(), "Other income")

    def test_recorded_deposit_accepts_custom_amount_without_changing_quote(self):
        self.params.update(service="Boarding", end=self.today + timedelta(days=2))
        stay = self.book()
        url = f"/stay/{stay.pk}/payment/"
        self.assertEqual((stay.total, stay.due), (120, 24))
        self.assertEqual(self.client.get("/payments/").context["deposit_count"], 1)
        response = self.client.post(
            url,
            dict(
                kind="Payment",
                amount="22.50",
                tip="1",
                method="Cash",
                category="Deposit",
                day=self.today,
            ),
        )
        self.assertRedirects(response, f"/stay/{stay.pk}/")
        stay.refresh_from_db()
        self.assertEqual(
            (stay.total, stay.due, stay.deposit_left, stay.balance),
            (120, 24, 0, Decimal("97.50")),
        )
        form = self.client.get(url).context["form"]
        self.assertEqual(form["amount"].value(), Decimal("97.50"))
        self.assertEqual(form["category"].value(), "Boarding")
        self.assertContains(
            self.client.get(f"/stay/{stay.pk}/"), "Deposit received · $22.50"
        )
        self.assertNotContains(
            self.client.get(f"/stay/{stay.pk}/invoice/"), "remaining deposit"
        )
        pending = self.client.get("/payments/?show=deposits").context
        self.assertEqual(
            (pending["rows"], pending["deposit_count"], pending["deposits"]), ([], 0, 0)
        )
        self.assertEqual(pending["outstanding"], Decimal("97.50"))
        self.assertEqual(
            self.client.get("/finance/").context["forecast"]["remaining"],
            Decimal("97.50"),
        )
        self.client.post(
            url,
            dict(
                kind="Refund",
                amount="22.50",
                method="Cash",
                category="Refund",
                day=self.today,
            ),
        )
        self.assertEqual(
            (stay.deposit_received, stay.deposit_left, stay.balance), (0, 24, 120)
        )

    def test_tip_only_and_reclassified_deposits(self):
        self.params.update(service="Boarding", end=self.today + timedelta(days=1))
        stay = self.book()
        Entry.objects.create(
            stay=stay, amount=0, tip=7, category="Deposit", kind="Payment"
        )
        self.assertEqual(stay.deposit_left, 12)
        payment = Entry.objects.create(
            stay=stay, amount=5, category="  DEPOSIT ", kind="Payment"
        )
        self.assertEqual(stay.deposit_left, 0)
        payment.category = "Additional fees"
        payment.save()
        self.assertEqual(stay.deposit_left, 7)
        payment.category = "Deposit"
        payment.save()
        Entry.objects.create(stay=stay, amount=3, category="Boarding", kind="Payment")
        Entry.objects.create(stay=stay, amount=5, category="Deposit", kind="Refund")
        self.assertEqual(stay.deposit_left, 9)

    def test_payment_filters_and_deposit_included_in_balance(self):
        booked = self.book()
        booked.due = 10
        booked.save()
        Entry.objects.create(stay=booked, kind="Payment", amount=4, tip=2)
        for status in ("Cancelled", "Completed"):
            another = Stay.objects.create(
                start=self.today,
                end=self.today + timedelta(days=1),
                departure=time(10),
                total=60,
                due=12,
                status=status,
            )
            another.dogs.add(self.d)
            Entry.objects.create(stay=another, kind="Payment", amount=60, tip=3)
        credit = Stay.objects.get(status="Cancelled")
        for mode, expected in [
            ("open", 2),
            ("all", 3),
            ("credits", 1),
            ("deposits", 1),
        ]:
            data = self.client.get("/payments/", {"show": mode}).context
            self.assertEqual(len(data["rows"]), expected)
            self.assertEqual(
                (data["outstanding"], data["deposits"], data["credits"]), (26, 6, 60)
            )
            if mode == "deposits":
                self.assertEqual(data["rows"][0], booked)
            if mode == "credits":
                self.assertEqual(data["rows"][0], credit)
        refund = self.client.get(f"/stay/{credit.pk}/payment/")
        self.assertContains(refund, "Refund due $60.00")
        self.assertEqual(refund.context["form"]["kind"].value(), "Refund")
        self.assertEqual(refund.context["form"]["amount"].value(), 60)
        self.assertEqual(Entry.objects.count(), 3)

    def test_private_pages(self):
        other = Client(enforce_csrf_checks=True)
        for path in [
            "/",
            "/settings/",
            "/finance/?csv=1",
            f"/dog/{self.d.pk}/photo/",
            f"/owner/{self.o.pk}/",
            "/invites/",
        ]:
            self.assertRedirects(
                other.get(path), "/login/", fetch_redirect_response=False
            )
        other.force_login(self.user)
        self.assertEqual(other.post("/invites/").status_code, 403)
        self.assertEqual(other.get("/", HTTP_HOST="invalid.example").status_code, 400)

    def test_contact_forms(self):
        data = dict(
            first_name="Alex",
            last_name="de Lane",
            phone="+1 (202) 555-0110",
            emergency="Sam",
            emergency_phone="202.555.0123",
        )
        result = self.client.post("/owner/new/", data)
        owner = Owner.objects.get(first_name="Alex")
        url = f"/owner/{owner.pk}/"
        self.assertRedirects(result, url)
        self.assertEqual(owner.name, "Alex de Lane")
        self.assertEqual(owner.phone, "(202) 555-0110")
        self.assertEqual(owner.emergency_phone, "(202) 555-0123")
        for query in ("Alex de Lane", "2025550110", "+1-202-555-0110"):
            self.assertContains(
                self.client.get("/owners/", {"q": query}), f'href="{url}"'
            )
        result = self.client.post(url + "edit/", dict(data, last_name="Lane"))
        self.assertRedirects(result, url)
        self.assertContains(self.client.get(url), "Alex Lane")
        self.assertEqual(format_phone("+44 20 7946 0000"), "+44 20 7946 0000")
        self.assertEqual(format_phone("2025550110x23"), "(202) 555-0110 ext. 23")

    def test_owner_account(self):
        sibling = Dog.objects.create(first_name="Pat", last_name="Lane", owner=self.o)
        self.params["dogs"].append(sibling.pk)
        stay = self.book()
        Entry.objects.create(stay=stay, kind="Payment", amount=20)
        Entry.objects.create(stay=stay, kind="Refund", amount=5)
        other = Owner.objects.create(first_name="Elsewhere", phone="001")
        other_dog = Dog.objects.create(first_name="Other dog", owner=other)
        cancelled = Stay.objects.create(
            start=self.today,
            end=self.today,
            departure=time(14),
            status="Cancelled",
            total=100,
        )
        cancelled.dogs.add(self.d)
        Entry.objects.create(stay=cancelled, kind="Payment", amount=12)
        url = f"/owner/{self.o.pk}/"
        page = self.client.get(url)
        self.assertEqual(page.context["upcoming"], [stay])
        self.assertEqual(page.context["history"], [cancelled])
        self.assertEqual(page.context["outstanding"], 45)
        self.assertEqual(page.context["credits"], 12)
        self.assertContains(page, "Pat Lane")
        self.assertNotContains(page, other_dog.name)
        self.assertContains(
            self.client.get("/bookings/", {"q": "Pat Lane"}), f"/stay/{stay.pk}/"
        )
        self.assertEqual(
            self.client.get(f"/owner/{other.pk}/").context["outstanding"], 0
        )

    def test_invite(self):
        self.client.post("/invites/")
        inv = Invite.objects.get()
        url = f"/intake/{inv.nonce}/"
        other = Client()
        self.assertNotContains(other.get(url), "Pip")
        self.assertNotContains(other.get(url), "co_owner")
        self.assertNotContains(other.get(url), "owner-address")
        buf = BytesIO()
        Image.new("RGB", (16, 16)).save(buf, format="PNG")
        data = {
            "owner-first_name": "Sample",
            "owner-last_name": "Family",
            "owner-phone": "2025550199",
            "dog-last_name": "Family",
            "dog-vet_phone": "1-202-555-0105",
            "dog-first_name": "Chip",
            "dog-co_owner": self.o.pk,
            "dog-picture": SimpleUploadedFile("pic.png", buf.getvalue()),
        }
        self.assertContains(other.post(url, data), "Thank you")
        self.assertEqual(other.get(url).status_code, 404)
        dog = Dog.objects.get(first_name="Chip")
        self.assertTrue(dog.has_photo)
        inv.refresh_from_db()
        self.assertEqual(inv.owner, dog.owner)
        self.assertIsNone(dog.co_owner_id)
        self.assertEqual(dog.owner.name, "Sample Family")
        self.assertEqual(dog.name, "Chip Family")
        self.assertEqual(dog.owner.phone, "(202) 555-0199")
        self.assertEqual(dog.vet_phone, "(202) 555-0105")
        self.assertEqual(
            self.client.get(f"/dog/{dog.pk}/photo/")["Content-Type"], "image/jpeg"
        )

    def test_heic_uploads(self):
        from pillow_heif import libheif_info

        if not libheif_info()["HEIF"]:
            self.skipTest("Test fixture creation needs an HEVC encoder")
        buf = BytesIO()
        exif = Image.Exif()
        exif[270] = "Remove this metadata"
        Image.new("RGB", (1280, 640), "teal").save(
            buf, format="HEIF", exif=exif.tobytes()
        )
        body = buf.getvalue()
        self.assertIn(b"Remove this metadata", body)
        edit = f"/dog/{self.d.pk}/edit/"
        self.assertContains(self.client.get(edit), "image/heic")
        data = dict(owner=self.o.pk, first_name=self.d.first_name)
        self.assertRedirects(
            self.client.post(
                edit,
                dict(
                    data, picture=SimpleUploadedFile("camera.HEIC", body, "image/heic")
                ),
            ),
            f"/dog/{self.d.pk}/",
        )
        self.client.post("/invites/")
        url = f"/intake/{Invite.objects.get().nonce}/"
        res = Client().post(
            url,
            {
                "owner-first_name": "Sample",
                "owner-phone": "001",
                "dog-first_name": "Chip",
                "dog-co_owner": self.o.pk,
                "dog-picture": SimpleUploadedFile(
                    "photo.heif", body, "application/octet-stream"
                ),
            },
        )
        self.assertContains(res, "Thank you")
        self.d.refresh_from_db()
        for dog in (self.d, Dog.objects.get(first_name="Chip")):
            with Image.open(BytesIO(dog.photo)) as photo:
                self.assertEqual(photo.format, "JPEG")
                self.assertEqual(photo.size, (1024, 512))
                self.assertFalse(photo.getexif())
        invalid = self.client.post(
            edit,
            dict(
                data, picture=SimpleUploadedFile("fake.heic", b"invalid", "image/heic")
            ),
        )
        self.assertContains(invalid, "Choose a valid JPG")
        self.assertTrue(Dog.objects.get(pk=self.d.pk).has_photo)

    def test_totp(self):
        secret = pyotp.random_base32()
        Factor.objects.create(user=self.user, secret=secret)
        c = Client()
        data = dict(username="operator", password="a-fictional-test-password")
        self.assertEqual(c.post("/login/", data).status_code, 200)
        data["code"] = pyotp.TOTP(secret).now()
        self.assertEqual(c.post("/login/", data).status_code, 302)
        self.assertEqual(Client().post("/login/", data).status_code, 200)

    def test_setup(self):
        User.objects.all().delete()
        with TemporaryDirectory() as folder, self.settings(DATA=Path(folder)):
            key = Path(folder) / "setup-code"
            key.write_text("one-use")
            p = "long-test-credential-8675309"
            data = dict(username="example", password1=p, password2=p, zone="UTC")
            c = Client()
            self.assertNotContains(c.get("/setup/"), "150 characters or fewer")
            invalid = c.post(
                "/setup/", dict(data, token="one-use", username="invalid name")
            )
            self.assertContains(invalid, "Enter a valid username")
            self.assertFalse(User.objects.exists())
            self.assertContains(c.post("/setup/", data), "Enter the setup code")
            with self.captureOnCommitCallbacks(execute=True):
                self.assertRedirects(
                    c.post("/setup/", dict(data, token="one-use")), "/welcome/1/"
                )
            self.assertTrue(User.objects.get().is_superuser)
            self.assertFalse(key.exists())
            self.assertEqual(c.get("/setup/").status_code, 302)

    def test_admin_rules(self):
        self.client.post(
            "/late/new/",
            dict(service="Daycare", cutoff="13:00", amount="15.00", per_dog="on"),
        )
        self.assertEqual(self.book().late, 15)
        self.assertContains(self.client.get("/settings/"), "Daycare · after")
        rule = LateRule.objects.get()
        self.client.post(f"/late/{rule.pk}/remove/")
        self.assertFalse(LateRule.objects.exists())

    def test_rate_limit(self):
        client = Client()
        for _ in range(10):
            client.post("/login/", {"username": "bad"})
        self.assertContains(
            client.post("/login/", {"username": "bad"}), "Too many attempts"
        )

    def test_expired_link(self):
        inv = Invite.objects.create(nonce="expired")
        Invite.objects.filter(pk=inv.pk).update(
            created=timezone.now() - timedelta(days=8)
        )
        self.assertEqual(Client().get("/intake/expired/").status_code, 404)

    def test_enrollment(self):
        self.client.get("/security/")
        secret = self.client.session["enroll"]
        res = self.client.post(
            "/security/",
            dict(
                action="enable",
                password="a-fictional-test-password",
                code=pyotp.TOTP(secret).now(),
            ),
        )
        self.assertEqual(res.status_code, 302)
        self.assertTrue(Factor.objects.filter(user=self.user).exists())

    def test_vaccination_warnings(self):
        url = f"/dog/{self.d.pk}/vaccine/new/"
        self.assertEqual(
            self.client.post(
                url, dict(name="Example", expires=self.today - timedelta(days=1))
            ).status_code,
            302,
        )
        self.assertContains(self.client.get("/vaccinations/"), "Expired")
        self.assertNotContains(self.client.get("/"), "expired or due")
        s = self.book()
        self.assertContains(self.client.get(f"/stay/{s.pk}/"), "valid through")
        record = self.d.vaccines.get()
        self.client.post(
            f"/dog/{self.d.pk}/vaccine/{record.pk}/",
            dict(name="Example", expires=self.today + timedelta(days=40)),
        )
        self.assertNotContains(self.client.get(f"/stay/{s.pk}/"), "valid through")

    def test_capacity(self):
        from .operations import peaks

        self.biz.capacity = 1
        self.biz.save()
        first = self.book()
        dog = Dog.objects.create(first_name="Example", owner=self.o)
        data = dict(
            self.params, dogs=[dog.pk], preview=1, arrival="14:00", departure="16:00"
        )
        self.assertNotContains(self.client.post("/stay/new/", data), "Over capacity")
        data["arrival"] = "13:59"
        self.assertContains(self.client.post("/stay/new/", data), "Over capacity")
        del data["preview"]
        self.client.post("/stay/new/", data)
        self.assertContains(self.client.get("/"), "Over capacity")
        self.assertContains(self.client.get("/calendar/"), "2/1 over")
        first.status = "Cancelled"
        first.save()
        self.assertEqual(peaks(self.today, self.today)[self.today], 1)

    @patch("django.utils.timezone.now")
    def test_dose_log(self, now):
        now.return_value = datetime.combine(self.today, time(11), tzinfo=UTC)
        url = f"/dog/{self.d.pk}/medication/new/"
        rec = dict(
            name="Example",
            instructions="Owner directions",
            begins=self.today,
            scheduled="10:30",
            active="on",
        )
        self.assertEqual(self.client.post(url, rec).status_code, 302)
        self.assertContains(self.client.post(url, rec), "overlapping schedule")
        med = self.d.schedule.get()
        self.assertEqual(self.client.get("/care/").context["medications"], [])
        stay = self.book()
        self.client.post(f"/stay/{stay.pk}/state/Checked-in/")
        self.assertContains(
            self.client.get("/care/"), "Example · Owner directions · 10:30:00"
        )
        payload = dict(
            action="Given",
            day=self.today,
            version=0,
            description="Example · Owner directions · 10:30:00",
        )
        path = f"/dose/{med.pk}/"
        result = self.client.post(
            path,
            payload,
            headers={"X-Record-Dialog": "1", "X-Care-Task": "medications"},
            follow=True,
        )
        self.assertContains(result, "Correct record")
        self.assertContains(result, "data-record-view")
        self.assertNotContains(result, "Mark fed")
        self.client.post(path, payload)
        self.assertEqual(med.log.count(), 1)
        self.assertEqual(self.client.get("/care/").context["pending"], 0)
        self.client.post(
            path,
            dict(
                payload,
                action="Corrected",
                version=med.log.first().pk,
                note="Entry error",
            ),
        )
        self.assertEqual(self.client.get("/care/").context["pending"], 1)
        self.client.post(
            path,
            dict(
                payload,
                action="Skipped",
                version=med.log.first().pk,
                note="Already given at home",
            ),
        )
        self.assertEqual(med.log.count(), 3)
        self.assertContains(
            self.client.get(f"/dog/{self.d.pk}/"), "Already given at home"
        )

    def test_invoice_private(self):
        stay = self.book()
        stay.notes = "private internal note"
        stay.save()
        Entry.objects.create(stay=stay, kind="Payment", amount=12, notes="private memo")
        url = f"/stay/{stay.pk}/invoice/"
        res = self.client.get(url)
        self.assertContains(res, "$18.00")
        self.assertNotContains(res, "private memo")
        self.assertNotContains(res, "private internal note")
        self.assertEqual(Client().get(url).status_code, 302)

    def test_platform_specific_setup(self):
        User.objects.all().delete()
        for host, expected in [
            ("", "server terminal"),
            ("docker", "docker exec"),
            ("proxmox", "Proxmox"),
        ]:
            with patch.dict("os.environ", {"BOARD_PLATFORM": host}):
                response = Client().get("/setup/")
                self.assertContains(response, expected)
                self.assertNotContains(response, "Enter the same password")
                self.assertNotContains(response, "autofocus")
                if host != "proxmox":
                    self.assertNotContains(response, "Proxmox")

    def test_maintenance(self):
        with (
            TemporaryDirectory() as directory,
            self.settings(DATA=Path(directory)),
            patch.dict("os.environ", {"BOARD_MANAGED": "1"}),
        ):
            self.assertContains(self.client.get("/maintenance/"), "Back up now")
            self.client.post("/maintenance/", {"action": "backup"})
            self.assertTrue((Path(directory) / "maintenance-request").exists())
            self.assertContains(
                self.client.get("/maintenance/"), "Maintenance in progress"
            )

    def test_subnet(self):
        from ipaddress import ip_network

        with self.settings(LAN=ip_network("10.42.0.0/24")):
            self.assertEqual(
                self.client.get("/", REMOTE_ADDR="10.42.0.3").status_code, 200
            )
            self.assertEqual(
                self.client.get(
                    "/", REMOTE_ADDR="10.42.1.3", HTTP_X_REAL_IP="10.42.0.3"
                ).status_code,
                403,
            )

    def test_guide_saves_progress_and_blank_rates(self):
        for step, data in [
            (1, dict(name="New business", zone="UTC")),
            (2, {"capacity": 6, "fees-TOTAL_FORMS": 0, "fees-INITIAL_FORMS": 0}),
            (3, dict(rate="52.50")),
            (4, dict()),
            (5, dict()),
            (6, dict()),
        ]:
            response = self.client.post(f"/welcome/{step}/", dict(data, action="next"))
            self.assertEqual(response.status_code, 302)
            self.biz.refresh_from_db()
            self.assertEqual(self.biz.setup_step, (step + 1) if step < 6 else 0)
        self.assertEqual(self.biz.name, "New business")
        self.assertEqual(self.biz.rate, Decimal("52.50"))
        self.assertEqual(self.biz.capacity, 6)
        self.assertEqual(self.biz.daycare, 0)
        self.assertIsNone(self.biz.minimum)
        self.assertIsNone(self.biz.opens)
        self.assertNotContains(self.client.get("/"), "Continue setup")

    def test_guide_validation(self):
        self.assertContains(
            self.client.post(
                "/welcome/2/",
                {
                    "action": "next",
                    "opens": "13:00",
                    "closes": "12:00",
                    "fees-TOTAL_FORMS": 0,
                    "fees-INITIAL_FORMS": 0,
                },
            ),
            "Choose a later time.",
        )
        self.assertContains(
            self.client.post("/welcome/4/", dict(action="next", discount=5, extra=5)),
            "Choose how the two discounts",
        )
        self.assertContains(
            self.client.post("/welcome/4/", dict(action="next", discount=5)),
            "Enter a minimum stay",
        )

    def test_step_two_hours_capacity_and_fees(self):
        first = self.client.get("/welcome/1/")
        self.assertNotContains(first, "id_capacity")
        second = self.client.get("/welcome/2/")
        for field in [
            "id_capacity",
            "id_opens",
            "id_closes",
            "id_business_opens",
            "id_pickup_closes",
            "Add late fee",
        ]:
            self.assertContains(second, field)
        self.assertNotContains(second, "Enforce drop-off")
        self.assertNotContains(self.client.get("/welcome/5/"), "Add late fee")
        data = {
            "action": "next",
            "capacity": "9",
            "opens": "09:00",
            "closes": "13:00",
            "business_opens": "08:00",
            "pickup_closes": "07:00",
            "fees-TOTAL_FORMS": "2",
            "fees-INITIAL_FORMS": "0",
            "fees-0-service": "Boarding",
            "fees-0-amount": "10",
            "fees-0-cutoff": "14:00",
            "fees-0-per_dog": "on",
            "fees-1-service": "Boarding",
            "fees-1-amount": "22",
            "fees-1-cutoff": "19:00",
        }
        self.assertContains(
            self.client.post("/welcome/2/", data), "Choose a later time."
        )
        self.assertFalse(LateRule.objects.exists())
        data["pickup_closes"] = "18:00"
        self.assertRedirects(self.client.post("/welcome/2/", data), "/welcome/3/")
        self.biz.refresh_from_db()
        self.assertEqual((self.biz.capacity, self.biz.pickup_closes), (9, time(18)))
        self.assertEqual(
            list(LateRule.objects.values_list("amount", "per_dog")),
            [(10, True), (22, False)],
        )
        self.assertContains(self.client.get("/welcome/6/"), "Dog limit 9")
        data.update(
            {
                "fees-INITIAL_FORMS": "2",
                "fees-0-id": LateRule.objects.first().pk,
                "fees-1-id": LateRule.objects.last().pk,
                "fees-1-DELETE": "on",
            }
        )
        self.assertRedirects(self.client.post("/welcome/2/", data), "/welcome/3/")
        self.assertEqual(LateRule.objects.count(), 1)

    def test_pickup_deadline_prefills_new_bookings_only(self):
        self.biz.business_opens = time(7, 30)
        self.biz.pickup_closes = time(12)
        self.biz.opens = None
        self.biz.save()
        for path in ("/welcome/2/", "/settings/"):
            page = self.client.get(path)
            self.assertNotContains(page, "Suggested pickup")
            self.assertNotContains(page, "Earliest pickup")
            self.assertContains(page, "Business opens")
            self.assertContains(page, "Pickup by")
        for path in ("/stay/new/", "/stay/new/?service=Daycare"):
            form = self.client.get(path).context["form"]
            self.assertEqual(form["departure"].value(), time(12))
            self.assertEqual(form["arrival"].value(), time(7, 30))
        self.assertTrue(self.biz.outside_hours(time(7, 29), pickup=True))
        for t in [time(7, 30), time(10), time(12)]:
            self.assertFalse(self.biz.outside_hours(t, pickup=True))
        self.assertTrue(self.biz.outside_hours(time(12, 1), pickup=True))
        self.params["departure"] = "10:30"
        stay = self.book()
        self.biz.pickup_closes = None
        self.biz.save()
        self.assertIsNone(
            self.client.get("/stay/new/").context["form"]["departure"].value()
        )
        form = self.client.get(f"/stay/{stay.pk}/edit/").context["form"]
        self.assertEqual(form["departure"].value(), time(10, 30))
