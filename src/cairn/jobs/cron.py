"""A small parser for standard 5-field cron expressions, and the next run time of a schedule. Times are UTC.

Fields: minute (0-59), hour (0-23), day of month (1-31), month (1-12 or jan-dec), day of week (0-7 or sun-sat;
0 and 7 are Sunday). Each field is `*`, a number, a range `a-b`, a list `a,b,c`, or one of these with a step
(`*/15`, `1-30/5`, `5/10`). As in the usual cron, when both day fields are restricted, a day matches if either
one matches; when one of them is `*`, both must match.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_MONTHS = {
    name: i + 1
    for i, name in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])
}
_DAYS = {name: i for i, name in enumerate(["sun", "mon", "tue", "wed", "thu", "fri", "sat"])}
_SEARCH_YEARS = 5  # an expression that matches no time in this window (e.g. 30 February) is refused


class CronError(ValueError):
    """The expression is not a valid 5-field cron expression."""


def _number(text: str, low: int, high: int, names: dict[str, int], what: str) -> int:
    value = names.get(text.lower()) if names else None
    if value is None:
        if not text.isdigit():
            raise CronError(f"{what}: {text!r} is not a number")
        value = int(text)
    if not low <= value <= high:
        raise CronError(f"{what}: {value} is not between {low} and {high}")
    return value


def _field(text: str, low: int, high: int, names: dict[str, int], what: str) -> frozenset[int]:
    values: set[int] = set()
    for part in text.split(","):
        if not part:
            raise CronError(f"{what}: empty item in {text!r}")
        base, slash, step_text = part.partition("/")
        step = 1
        if slash:
            if not step_text.isdigit() or int(step_text) < 1:
                raise CronError(f"{what}: the step in {part!r} must be a whole number of at least 1")
            step = int(step_text)
        if base == "*":
            start, end = low, high
        elif "-" in base:
            first, _, last = base.partition("-")
            start, end = _number(first, low, high, names, what), _number(last, low, high, names, what)
            if start > end:
                raise CronError(f"{what}: the range {base!r} goes backwards")
        else:
            start = _number(base, low, high, names, what)
            end = high if slash else start  # `5/10` means 5, 15, 25, ...
        values.update(range(start, end + 1, step))
    return frozenset(values)


@dataclass(frozen=True)
class Cron:
    """A parsed cron expression."""

    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 is Sunday
    any_day: bool  # the day-of-month field starts with `*`
    any_weekday: bool  # the day-of-week field starts with `*`

    @classmethod
    def parse(cls, text: str) -> Cron:
        fields = text.split()
        if len(fields) != 5:
            raise CronError("a cron expression has 5 fields: minute hour day-of-month month day-of-week")
        minute, hour, day, month, weekday = fields
        weekdays = _field(weekday, 0, 7, _DAYS, "day of week")
        return cls(
            minutes=_field(minute, 0, 59, {}, "minute"),
            hours=_field(hour, 0, 23, {}, "hour"),
            days=_field(day, 1, 31, {}, "day of month"),
            months=_field(month, 1, 12, _MONTHS, "month"),
            weekdays=frozenset(d % 7 for d in weekdays),
            any_day=day.startswith("*"),
            any_weekday=weekday.startswith("*"),
        )

    def _day_matches(self, t: datetime) -> bool:
        by_date = t.day in self.days
        by_weekday = t.isoweekday() % 7 in self.weekdays
        if self.any_day or self.any_weekday:
            return by_date and by_weekday
        return by_date or by_weekday

    def matches(self, t: datetime) -> bool:
        """True if the expression fires in the minute of `t`."""
        return t.minute in self.minutes and t.hour in self.hours and t.month in self.months and self._day_matches(t)

    def next_after(self, after: datetime) -> datetime:
        """The first minute strictly after `after` that matches, in UTC."""
        t = after.astimezone(UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = t.year + _SEARCH_YEARS
        while t.year <= limit:
            if t.month not in self.months:
                t = (t.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
            elif not self._day_matches(t):
                t = t.replace(hour=0, minute=0) + timedelta(days=1)
            elif t.hour not in self.hours:
                t = t.replace(minute=0) + timedelta(hours=1)
            elif t.minute not in self.minutes:
                t += timedelta(minutes=1)
            else:
                return t
        raise CronError(f"the expression matches no time in the next {_SEARCH_YEARS} years")


def next_run(cron: str | None, interval_seconds: int | None, now: datetime, slot: datetime | None) -> datetime:
    """The next slot of a schedule, strictly after `now`.

    A cron schedule takes the next matching minute. An interval schedule keeps its rhythm from its last `slot`
    (missed slots are skipped, not run one by one); without a slot it starts one interval from now.
    """
    if cron is not None:
        return Cron.parse(cron).next_after(now)
    if interval_seconds is None or interval_seconds < 1:
        raise CronError("a schedule needs a cron expression or an interval")
    step = timedelta(seconds=interval_seconds)
    if slot is None or slot > now:
        return now + step
    return slot + step * ((now - slot) // step + 1)
