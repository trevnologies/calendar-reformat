from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from icalendar import Calendar

TZ = ZoneInfo("America/Los_Angeles")


def make_feed(*events):
    body = "\r\n".join(events)
    return (
        f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\n{body}\r\nEND:VCALENDAR\r\n"
    ).encode()


def vevent(uid, start, end=None, summary="Shift", extra=""):
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        "DTSTAMP:20261201T000000Z",
        f"DTSTART{start}",
    ]
    if end:
        lines.append(f"DTEND{end}")
    lines.append(f"SUMMARY:{summary}")
    if extra:
        lines.append(extra)
    lines.append("END:VEVENT")
    return "\r\n".join(lines)


def events(ics_bytes):
    return [c for c in Calendar.from_ical(ics_bytes).walk("VEVENT")]


def run(cr, *evs, **kwargs):
    return events(cr.transform(make_feed(*evs), TZ, **kwargs))


# --------------------------------------------------------------------------- #
# banner mode
# --------------------------------------------------------------------------- #
class TestBanner:
    def test_week_shift_becomes_single_all_day_event(self, cr):
        out = run(cr, vevent("a", ":20261207T170000Z", ":20261214T170000Z"))
        assert len(out) == 1
        ev = out[0]
        assert ev["DTSTART"].dt == date(2026, 12, 7)
        assert ev["DTEND"].dt == date(2026, 12, 15)  # exclusive: covers the 14th
        assert str(ev["SUMMARY"]) == "Shift, 9am"
        assert str(ev["UID"]) == "a"
        assert str(ev["TRANSP"]) == "TRANSPARENT"

    def test_end_at_local_midnight_excludes_that_day(self, cr):
        # 9am Dec 7 -> 00:00 Dec 10 local (08:00Z)
        out = run(cr, vevent("a", ":20261207T170000Z", ":20261210T080000Z"))
        assert out[0]["DTEND"].dt == date(2026, 12, 10)

    def test_start_at_local_midnight_has_no_time_suffix(self, cr):
        out = run(cr, vevent("a", ":20261207T080000Z", ":20261209T080000Z"))
        assert str(out[0]["SUMMARY"]) == "Shift"

    def test_show_time_disabled(self, cr):
        out = run(cr, vevent("a", ":20261207T170000Z", ":20261214T170000Z"), show_time=False)
        assert str(out[0]["SUMMARY"]) == "Shift"

    def test_non_hour_start_time_format(self, cr):
        out = run(cr, vevent("a", ":20261207T173000Z", ":20261209T173000Z"))
        assert str(out[0]["SUMMARY"]) == "Shift, 9:30am"

    def test_pm_start_time_format(self, cr):
        out = run(cr, vevent("a", ":20261208T010000Z", ":20261210T010000Z"))
        assert str(out[0]["SUMMARY"]) == "Shift, 5pm"

    def test_under_24h_passes_through(self, cr):
        src = vevent("a", ":20261207T170000Z", ":20261208T160000Z")
        out = run(cr, src)
        assert out[0]["DTSTART"].dt == datetime(2026, 12, 7, 17, tzinfo=UTC)

    def test_across_dst_change(self, cr):
        # DST starts 2027-03-14; 9am PST Mar 8 -> 9am PDT Mar 15
        out = run(cr, vevent("a", ":20270308T170000Z", ":20270315T160000Z"))
        assert out[0]["DTSTART"].dt == date(2027, 3, 8)
        assert out[0]["DTEND"].dt == date(2027, 3, 16)

    def test_relative_alarm_becomes_absolute(self, cr):
        alarm = "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT15M\r\nDESCRIPTION:x\r\nEND:VALARM"
        out = run(cr, vevent("a", ":20261207T170000Z", ":20261214T170000Z", extra=alarm))
        trig = out[0].walk("VALARM")[0]["TRIGGER"]
        assert trig.dt == datetime(2026, 12, 7, 16, 45, tzinfo=UTC)
        assert "VALUE=DATE-TIME" in out[0].to_ical().decode().replace("\r\n ", "")

    def test_alarm_related_to_end(self, cr):
        alarm = (
            "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER;RELATED=END:-PT1H\r\n"
            "DESCRIPTION:x\r\nEND:VALARM"
        )
        out = run(cr, vevent("a", ":20261207T170000Z", ":20261214T170000Z", extra=alarm))
        trig = out[0].walk("VALARM")[0]["TRIGGER"]
        assert trig.dt == datetime(2026, 12, 14, 16, tzinfo=UTC)

    def test_duration_instead_of_dtend(self, cr):
        out = run(cr, vevent("a", ":20261207T170000Z", extra="DURATION:P7D"))
        assert out[0]["DTSTART"].dt == date(2026, 12, 7)
        assert out[0]["DTEND"].dt == date(2026, 12, 15)
        assert "DURATION" not in out[0]

    def test_floating_time_interpreted_as_local(self, cr):
        out = run(cr, vevent("a", ":20261207T090000", ":20261214T090000"))
        assert str(out[0]["SUMMARY"]) == "Shift, 9am"

    def test_tzid_time(self, cr):
        out = run(
            cr,
            vevent(
                "a",
                ";TZID=America/New_York:20261207T120000",
                ";TZID=America/New_York:20261214T120000",
            ),
        )
        assert str(out[0]["SUMMARY"]) == "Shift, 9am"


# --------------------------------------------------------------------------- #
# split mode
# --------------------------------------------------------------------------- #
class TestSplit:
    def test_week_shift_splits_into_three(self, cr):
        out = run(cr, vevent("a", ":20261207T170000Z", ":20261214T170000Z"), mode="split")
        assert [str(e["UID"]) for e in out] == ["a-start", "a-mid", "a-end"]
        start, mid, end = out
        assert start["DTSTART"].dt == datetime(2026, 12, 7, 17, tzinfo=UTC)
        assert start["DTEND"].dt == datetime(2026, 12, 8, 8, tzinfo=UTC)
        assert mid["DTSTART"].dt == date(2026, 12, 8)
        assert mid["DTEND"].dt == date(2026, 12, 14)
        assert str(mid["TRANSP"]) == "TRANSPARENT"
        assert end["DTSTART"].dt == datetime(2026, 12, 14, 8, tzinfo=UTC)
        assert end["DTEND"].dt == datetime(2026, 12, 14, 17, tzinfo=UTC)

    def test_two_day_shift_has_no_middle(self, cr):
        out = run(cr, vevent("a", ":20261220T170000Z", ":20261221T170000Z"), mode="split")
        assert [str(e["UID"]) for e in out] == ["a-start", "a-end"]

    def test_midnight_to_midnight_is_only_middle(self, cr):
        out = run(cr, vevent("a", ":20261228T080000Z", ":20261230T080000Z"), mode="split")
        assert [str(e["UID"]) for e in out] == ["a-mid"]

    def test_same_day_passes_through(self, cr):
        out = run(cr, vevent("a", ":20261207T170000Z", ":20261208T010000Z"), mode="split")
        assert [str(e["UID"]) for e in out] == ["a"]

    def test_alarm_only_on_first_piece(self, cr):
        alarm = "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT15M\r\nDESCRIPTION:x\r\nEND:VALARM"
        out = run(
            cr,
            vevent("a", ":20261207T170000Z", ":20261214T170000Z", extra=alarm),
            mode="split",
        )
        assert [len(e.walk("VALARM")) for e in out] == [1, 0, 0]


# --------------------------------------------------------------------------- #
# passthrough + calendar-level
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("mode", ["banner", "split"])
class TestPassthrough:
    def test_all_day_event_unchanged(self, cr, mode):
        out = run(
            cr,
            vevent("a", ";VALUE=DATE:20261207", ";VALUE=DATE:20261210"),
            mode=mode,
        )
        assert str(out[0]["UID"]) == "a"
        assert out[0]["DTSTART"].dt == date(2026, 12, 7)

    def test_recurring_event_unchanged(self, cr, mode):
        out = run(
            cr,
            vevent("a", ":20261207T170000Z", ":20261214T170000Z", extra="RRULE:FREQ=WEEKLY"),
            mode=mode,
        )
        assert len(out) == 1
        assert out[0]["DTSTART"].dt == datetime(2026, 12, 7, 17, tzinfo=UTC)

    def test_no_end_unchanged(self, cr, mode):
        out = run(cr, vevent("a", ":20261207T170000Z"), mode=mode)
        assert out[0]["DTSTART"].dt == datetime(2026, 12, 7, 17, tzinfo=UTC)

    def test_end_before_start_unchanged(self, cr, mode):
        out = run(cr, vevent("a", ":20261214T170000Z", ":20261207T170000Z"), mode=mode)
        assert out[0]["DTSTART"].dt == datetime(2026, 12, 14, 17, tzinfo=UTC)


def test_calendar_properties_and_name_override(cr):
    src = make_feed(vevent("a", ":20261207T170000Z", ":20261214T170000Z"))
    out = Calendar.from_ical(cr.transform(src, TZ, cal_name="Renamed"))
    assert str(out["PRODID"]) == "-//test//EN"
    assert str(out["X-WR-CALNAME"]) == "Renamed"


def test_other_properties_preserved(cr):
    out = run(
        cr,
        vevent(
            "a",
            ":20261207T170000Z",
            ":20261214T170000Z",
            extra="DESCRIPTION:Details here\r\nURL:https://example.com/x",
        ),
    )
    assert str(out[0]["DESCRIPTION"]) == "Details here"
    assert str(out[0]["URL"]) == "https://example.com/x"


def test_fixture_feed(cr, fixtures_dir):
    out = events(cr.transform((fixtures_dir / "sample.ics").read_bytes(), TZ))
    by_uid = {str(e["UID"]): e for e in out}
    assert by_uid["week-shift"]["DTSTART"].dt == date(2026, 12, 7)
    assert isinstance(by_uid["short-shift"]["DTSTART"].dt, datetime)


def test_output_is_reparseable_and_stable(cr, fixtures_dir):
    raw = (fixtures_dir / "sample.ics").read_bytes()
    first = cr.transform(raw, TZ)
    assert cr.transform(raw, TZ) == first
    Calendar.from_ical(first)


def test_banner_threshold_is_24h(cr):
    assert cr.BANNER_MIN == timedelta(hours=24)
