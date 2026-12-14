#!/usr/bin/env python3
"""
calendar-reformat - iCal proxy that reformats long multi-day events for iOS Calendar.

MODE=banner (default) - mimics Google Calendar:
  Any timed event lasting >= 24h becomes ONE all-day event covering every
  local date it touches (e.g. Mon 9am -> next Mon 9am = all-day Mon..Mon),
  with the start time appended to the title ("..., 9am"). Alarms with
  start-relative triggers are converted to absolute times so they still
  fire at the real start. TRANSP is set to TRANSPARENT.

MODE=split:
  Each timed event spanning local midnight is split into up to three events:
  start day timed, middle days all-day, end day timed.

In both modes, events that are already all-day, shorter than the threshold
(banner) / within one local day (split), or recurring (RRULE/RDATE/
RECURRENCE-ID) pass through unchanged.

Environment:
  SOURCE_URL     Upstream iCal/webcal URL (required, treated as a secret)
  API_KEY        Required ?key= value on requests (strongly recommended)
  MODE           banner | split (default banner)
  SHOW_TIME      1/0 - append start time to banner titles (default 1)
  LOCAL_TZ       IANA zone for day boundaries (default America/Los_Angeles)
  PORT           Listen port (default 8080)
  CACHE_SECONDS  Upstream cache TTL (default 300)
  CAL_NAME       Optional override for X-WR-CALNAME
"""

import copy
import hmac
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from datetime import time as dtime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from icalendar import Calendar, Event

LOG = logging.getLogger("calendar-reformat")

SKIP_PROPS = {"DTSTART", "DTEND", "DURATION", "UID"}
RECURRENCE_PROPS = ("RRULE", "RDATE", "RECURRENCE-ID")
BANNER_MIN = timedelta(hours=24)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _to_local(value, tz):
    """Return a tz-aware local datetime, or None for DATE-only values."""
    if isinstance(value, datetime):
        if value.tzinfo is None:  # floating time: interpret in local zone
            value = value.replace(tzinfo=tz)
        return value.astimezone(tz)
    return None


def _local_midnight(d, tz):
    return datetime.combine(d, dtime(0, 0), tzinfo=tz)


def _event_end(ev, start):
    if ev.get("DTEND") is not None:
        return ev["DTEND"].dt
    if ev.get("DURATION") is not None:
        return start + ev["DURATION"].dt
    return None


def _local_range(ev, tz):
    """Return (start, end) as local datetimes, or None if not a usable timed event."""
    if any(ev.get(p) is not None for p in RECURRENCE_PROPS):
        return None
    if ev.get("DTSTART") is None:
        return None
    raw_start = ev["DTSTART"].dt
    raw_end = _event_end(ev, raw_start)
    start = _to_local(raw_start, tz)
    end = _to_local(raw_end, tz) if raw_end is not None else None
    if start is None or end is None or end <= start:
        return None
    return start, end


def _clone(ev, uid_suffix=None, include_alarms=True):
    new = Event()
    for key, value in ev.items():
        if key.upper() not in SKIP_PROPS:
            new[key] = value
    uid = str(ev.get("UID", "no-uid"))
    new["UID"] = f"{uid}-{uid_suffix}" if uid_suffix else uid
    if include_alarms:
        for sub in ev.subcomponents:
            new.add_component(copy.deepcopy(sub))
    return new


def _set(comp, key, value):
    if key in comp:
        del comp[key]
    comp.add(key, value)


def _fmt_time(dt):
    hour = dt.hour % 12 or 12
    suffix = "am" if dt.hour < 12 else "pm"
    return f"{hour}{suffix}" if dt.minute == 0 else f"{hour}:{dt.minute:02d}{suffix}"


def _absolutize_alarms(comp, start_utc, end_utc):
    """Convert relative VALARM triggers to absolute UTC times."""
    for alarm in comp.subcomponents:
        if alarm.name != "VALARM" or alarm.get("TRIGGER") is None:
            continue
        trig = alarm["TRIGGER"]
        if not isinstance(trig.dt, timedelta):
            continue  # already absolute
        related = str(trig.params.get("RELATED", "START")).upper()
        anchor = end_utc if related == "END" else start_utc
        del alarm["TRIGGER"]
        alarm.add("TRIGGER", anchor + trig.dt,  # absolute DATE-TIME (UTC)
                  parameters={"VALUE": "DATE-TIME"})


# --------------------------------------------------------------------------- #
# Modes
# --------------------------------------------------------------------------- #
def banner_event(ev, tz, show_time=True):
    rng = _local_range(ev, tz)
    if rng is None:
        return [ev]
    start, end = rng
    if end - start < BANNER_MIN:
        return [ev]

    first_day = start.date()
    # Exclusive end date: include the end date unless the shift ends at midnight.
    last_exclusive = end.date() if end == _local_midnight(end.date(), tz) \
        else end.date() + timedelta(days=1)

    p = _clone(ev)
    p.add("DTSTART", first_day)
    p.add("DTEND", last_exclusive)
    _set(p, "TRANSP", "TRANSPARENT")
    if show_time and start != _local_midnight(start.date(), tz):
        _set(p, "SUMMARY", f"{ev.get('SUMMARY', '')}, {_fmt_time(start)}")
    _absolutize_alarms(p, start.astimezone(timezone.utc), end.astimezone(timezone.utc))
    return [p]


def split_event(ev, tz):
    rng = _local_range(ev, tz)
    if rng is None:
        return [ev]
    start, end = rng

    first_midnight = _local_midnight(start.date() + timedelta(days=1), tz)
    if end <= first_midnight:  # fits within a single local day
        return [ev]

    last_midnight = _local_midnight(end.date(), tz)
    start_is_midnight = start == _local_midnight(start.date(), tz)
    end_is_midnight = end == last_midnight

    mid_start = start.date() if start_is_midnight else start.date() + timedelta(days=1)
    mid_end = end.date()  # DTEND;VALUE=DATE is exclusive

    pieces = []

    if not start_is_midnight:
        p = _clone(ev, "start", include_alarms=not pieces)
        p.add("DTSTART", start.astimezone(timezone.utc))
        p.add("DTEND", first_midnight.astimezone(timezone.utc))
        pieces.append(p)

    if mid_start < mid_end:
        p = _clone(ev, "mid", include_alarms=not pieces)
        p.add("DTSTART", mid_start)
        p.add("DTEND", mid_end)
        _set(p, "TRANSP", "TRANSPARENT")
        pieces.append(p)

    if not end_is_midnight:
        p = _clone(ev, "end", include_alarms=not pieces)
        p.add("DTSTART", last_midnight.astimezone(timezone.utc))
        p.add("DTEND", end.astimezone(timezone.utc))
        pieces.append(p)

    return pieces or [ev]


def transform(ics_bytes, tz, cal_name=None, mode="banner", show_time=True):
    src = Calendar.from_ical(ics_bytes)
    out = Calendar()
    for key, value in src.items():
        out[key] = value
    if cal_name:
        _set(out, "X-WR-CALNAME", cal_name)

    for comp in src.subcomponents:
        if comp.name == "VEVENT":
            pieces = split_event(comp, tz) if mode == "split" \
                else banner_event(comp, tz, show_time)
            for piece in pieces:
                out.add_component(piece)
        else:
            out.add_component(comp)  # VTIMEZONE etc.
    return out.to_ical()


# --------------------------------------------------------------------------- #
# Upstream fetch with cache
# --------------------------------------------------------------------------- #
class FeedCache:
    def __init__(self, url, ttl, transform_fn):
        if url.lower().startswith("webcal://"):
            url = "https://" + url[len("webcal://"):]
        self.url = url
        self.ttl = ttl
        self.transform_fn = transform_fn
        self._lock = threading.Lock()
        self._body = None
        self._fetched = 0.0

    def get(self):
        with self._lock:
            if self._body is not None and time.time() - self._fetched < self.ttl:
                return self._body
            try:
                req = Request(self.url, headers={"User-Agent": "calendar-reformat/1.2"})
                with urlopen(req, timeout=20) as resp:
                    raw = resp.read()
                self._body = self.transform_fn(raw)
                self._fetched = time.time()
                LOG.info("Refreshed upstream feed (%d bytes out)", len(self._body))
            except Exception as exc:  # serve stale on failure
                # Never log the URL: it may contain a feed token.
                LOG.error("Upstream refresh failed: %s", type(exc).__name__)
                if self._body is None:
                    raise
            return self._body


# --------------------------------------------------------------------------- #
# HTTP server
# --------------------------------------------------------------------------- #
def make_handler(cache, api_key):
    class Handler(BaseHTTPRequestHandler):
        server_version = "calendar-reformat"
        sys_version = ""

        def log_message(self, fmt, *args):  # strip query strings (API key)
            LOG.info("%s %s %s", self.address_string(),
                     self.command, urlparse(self.path).path)

        def _send(self, code, body, ctype="text/plain; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/healthz":
                return self._send(200, b"ok\n")
            # Any single-segment *.ics path is accepted (e.g. /calendar.ics, /oncall.ics).
            name = parsed.path[1:]
            if not name.endswith(".ics") or "/" in name or len(name) <= 4:
                return self._send(404, b"not found\n")
            if api_key:
                supplied = parse_qs(parsed.query).get("key", [""])[0]
                if not hmac.compare_digest(supplied.encode(), api_key.encode()):
                    return self._send(403, b"forbidden\n")
            try:
                body = cache.get()
            except Exception:
                return self._send(502, b"upstream unavailable\n")
            self._send(200, body, "text/calendar; charset=utf-8")

        do_HEAD = do_GET

    return Handler


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(message)s")
    source = os.environ.get("SOURCE_URL", "").strip()
    if not source:
        LOG.error("SOURCE_URL is required")
        sys.exit(1)
    api_key = os.environ.get("API_KEY", "").strip()
    if not api_key:
        LOG.warning("API_KEY not set: feed is unauthenticated")
    mode = os.environ.get("MODE", "banner").strip().lower()
    if mode not in ("banner", "split"):
        LOG.error("MODE must be 'banner' or 'split'")
        sys.exit(1)
    show_time = os.environ.get("SHOW_TIME", "1").strip() not in ("0", "false", "no")
    tz = ZoneInfo(os.environ.get("LOCAL_TZ", "America/Los_Angeles"))
    port = int(os.environ.get("PORT", "8080"))
    ttl = int(os.environ.get("CACHE_SECONDS", "300"))
    cal_name = os.environ.get("CAL_NAME", "").strip() or None

    def transform_fn(raw):
        return transform(raw, tz, cal_name, mode, show_time)

    cache = FeedCache(source, ttl, transform_fn)
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(cache, api_key))
    LOG.info("Listening on :%d (mode=%s, tz=%s, cache=%ds)", port, mode, tz.key, ttl)
    server.serve_forever()


if __name__ == "__main__":
    main()
