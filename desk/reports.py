"""Cash by transaction date and booking revenue by service date."""

from collections import defaultdict
from copy import copy
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal

from .models import cents


def breakdown(groups):
    peak = max((abs(value) for value in groups.values()), default=0) or 1
    return [
        {"name": label, "amount": value, "width": round(abs(value) * 100 / peak, 3)}
        for label, value in sorted(groups.items(), key=lambda item: -abs(item[1]))
    ]


def slices(groups):
    total = sum(groups.values())
    start = 0
    parts = []
    for name, amount in groups.items():
        size = round(amount * 100 / total, 5) if total else 0
        parts.append(dict(name=name, amount=amount, size=size, offset=-start))
        start += size
    return parts


def chart_frame(first, last, year, peak):
    """Use the same calendar buckets and axis for cash and service charts."""
    step = Decimal("0.01")
    if peak:
        quarter = peak / 4
        unit = Decimal(10) ** max(-2, quarter.adjusted())
        step = (quarter / unit).to_integral_value(rounding=ROUND_CEILING) * unit
    bars = []
    for i in range(12 if year else (last.day + 6) // 7):
        if year:
            label = first.replace(month=i + 1).strftime("%b")
            title = label
        else:
            start, end = i * 7 + 1, min(i * 7 + 7, last.day)
            label = str(start) if start == end else f"{start}–{end}"
            title = f"{first:%b} {label}"
        bars.append({"label": label, "title": title})
    return {"bars": bars, "ticks": [step * i for i in range(4, -1, -1)]}


def cash_chart(first, last, year, buckets):
    chart = chart_frame(first, last, year, max(map(max, buckets)))
    scale = chart["ticks"][0]
    for bar, (received, paid) in zip(chart["bars"], buckets, strict=True):
        bar.update(
            received=received,
            paid=paid,
            net=received - paid,
            in_height=round(received * 100 / scale, 4),
            out_height=round(paid * 100 / scale, 4),
        )
    return chart


def service_chart(first, last, year, groups, method):
    chart = chart_frame(first, last, year, max((g[method] for g in groups), default=0))
    scale = chart["ticks"][0]
    chart["single"] = True
    # Keep empty weeks/months in the plot, even if no service fell in them.
    for bar in chart["bars"]:
        bar.update(amount=0, height=0, earned=0, projected=0)
    for group in groups:
        start = group["start"]
        index = start.month - 1 if year else (start.day - 1) // 7
        chart["bars"][index].update(
            amount=group[method],
            height=round(group[method] * 100 / scale, 4),
            earned=group["earned"],
            projected=group["projected"],
        )
    return chart


def cash_report(rows, first, last, year):
    totals = defaultdict(Decimal)
    expenses = defaultdict(Decimal)
    methods = defaultdict(Decimal)
    sources = dict.fromkeys(("Boarding", "Daycare", "Tips", "Other income"), Decimal(0))
    buckets = [
        [Decimal(0), Decimal(0)] for _ in range(12 if year else (last.day + 6) // 7)
    ]
    for entry in rows:
        index = entry.day.month - 1 if year else (entry.day.day - 1) // 7
        entry.chart_index = index
        flow = entry.cash_flow
        buckets[index][int(flow < 0)] += abs(flow)
        totals[entry.kind] += entry.amount
        totals["tips"] += entry.signed_tip
        if entry.kind == "Expense":
            expenses[entry.category or "Uncategorized"] += entry.amount
        else:
            methods[entry.method or "Unspecified"] += flow
            if entry.kind == "Refund":
                totals["tip_refunds"] += entry.tip
            else:
                service = entry.stay.service if entry.stay else "Other income"
                sources[service] += entry.amount
                sources["Tips"] += entry.tip

    received = sum(sources.values())
    returned = totals["Refund"] + totals["tip_refunds"]
    paid = totals["Expense"] + returned
    return dict(
        received=received,
        paid_out=paid,
        net=received - paid,
        spent=totals["Expense"],
        returned=returned,
        tips=totals["tips"],
        gross=totals["Payment"],
        extra=totals["Other income"],
        income=received - returned,
        refunds=totals["Refund"],
        methods=breakdown(methods),
        expenses=breakdown(expenses),
        sources=slices(sources),
        chart=cash_chart(first, last, year, buckets),
    )


def service_charges(stay):
    """Allocate the saved discounted total, rounding cumulative amounts only."""
    if stay.service == "Daycare":
        yield stay.start, stay.total
        return

    fees = stay.late + stay.fee
    room = stay.total - fees
    rates = stay.rates
    holidays = set(rates.get("holiday_dates", []))
    normal, special = Decimal(rates.get("normal", 0)), Decimal(rates.get("special", 0))
    weight = normal * (stay.nights - len(holidays)) + special * len(holidays)
    # Older quotes may have only a holiday count and no recoverable dates.
    if not weight or len(holidays) != rates.get("days", 0):
        normal = special = Decimal(1)
        weight = stay.nights
    cumulative = allocated = Decimal(0)
    for i in range(stay.nights):
        night = stay.start + timedelta(days=i)
        cumulative += special if night.isoformat() in holidays else normal
        through_night = cents(room * cumulative / weight)
        yield night, through_night - allocated
        allocated = through_night
    if fees:
        yield stay.end, fees


def revenue_report(bookings, first, last, today, year, method, *, include_visits=True):
    """Separate delivered services from remaining booked services by local day."""
    totals = {"earned": Decimal(0), "projected": Decimal(0)}
    groups = {}
    for stay in (
        bookings.filter(start__lte=last, end__gte=first)
        .exclude(status="Cancelled")
        .order_by("start", "pk")
    ):
        for day, amount in service_charges(stay):
            if not first <= day <= last or not amount:
                continue
            if stay.status == "Completed" or (
                stay.status == "Checked in" and day < today
            ):
                key = "earned"
            elif day >= today:
                key = "projected"
            else:
                # An unconfirmed past arrival isn't evidence of a service.
                continue
            totals[key] += amount
            if method != "total" and key != method:
                continue
            start = day.replace(day=1 if year else 1 + 7 * ((day.day - 1) // 7))
            group = groups.setdefault(
                start,
                dict(start=start, earned=Decimal(0), projected=Decimal(0), visits={}),
            )
            group[key] += amount
            group["total"] = group["earned"] + group["projected"]
            if not include_visits:
                continue
            row = group["visits"].setdefault(
                stay.pk, dict(stay=stay, first=day, total=Decimal(0))
            )
            row["last"] = day
            row["total"] += amount
    peak = max((g["total"] for g in groups.values()), default=0) or 1
    details = []
    for start in sorted(groups):
        group = groups[start]
        if not year:
            group["end"] = min(last, start + timedelta(days=6))
        group["width"] = round(group["total"] * 100 / peak, 3)
        group["visits"] = list(group["visits"].values())
        details.append(group)
    return dict(
        **totals,
        total_projected=totals["earned"] + totals["projected"],
        revenue_groups=details,
    )


def reporting_periods(bookings, periods, year):
    """Include service periods even when no money changed hands."""
    options = set(periods)
    for start, end in (
        bookings.exclude(status="Cancelled")
        .values_list("start", "end")
        .order_by()
        .distinct()
    ):
        period = start.replace(day=1, month=1 if year else start.month)
        while period <= end:
            options.add(period)
            if period.year == end.year and (year or period.month == end.month):
                break
            period = (
                period.replace(year=period.year + 1, month=1)
                if year or period.month == 12
                else period.replace(month=period.month + 1)
            )
    return sorted(options, reverse=True)


def booking_forecast(bookings, today):
    """Group upcoming pickups by month, applying each payment to its own quote."""
    by_month = defaultdict(list)
    first = today.replace(day=1)
    for offset in range(3):
        delta, month = divmod(first.month - 1 + offset, 12)
        by_month[first.replace(year=first.year + delta, month=month + 1)] = []

    for stay in bookings.filter(
        status__in=["Booked", "Checked in"], end__gte=today
    ).order_by("end", "departure", "pk"):
        stay.expected = max(Decimal(0), stay.balance)
        by_month[stay.end.replace(day=1)].append(stay)

    months = []
    for day, visits in sorted(by_month.items()):
        booked = sum((s.total for s in visits), Decimal(0))
        remaining = sum((s.expected for s in visits), Decimal(0))
        months.append(
            dict(
                day=day,
                visits=visits,
                booked=booked,
                paid=booked - remaining,
                remaining=remaining,
            )
        )
    peak = max(row["booked"] for row in months) or 1
    for row in months:
        row["paid_width"] = round(100 * row["paid"] / peak, 3)
        row["booked_width"] = round(100 * row["booked"] / peak, 3)
    return dict(
        months=months,
        count=sum(len(row["visits"]) for row in months),
        booked=sum(row["booked"] for row in months),
        remaining=sum(row["remaining"] for row in months),
    )


def ledger_rows(entries):
    """Display a split payment once, keeping individual entries for balances and CSV."""
    rows = []
    batches = {}
    for entry in entries:
        if not entry.batch_id:
            rows.append(entry)
            continue
        if entry.batch_id not in batches:
            group = copy(entry)
            group.visit_count = 0
            group.amount = group.tip = Decimal(0)
            batches[entry.batch_id] = group
            rows.append(group)
        group = batches[entry.batch_id]
        group.visit_count += 1
        group.amount += entry.amount
        group.tip += entry.tip
    return rows
