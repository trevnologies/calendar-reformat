# calendar-reformat

A small iCal proxy that reformats long multi-day events (on-call rotations, shifts, trips) so iOS Calendar shows them the way Google Calendar does: one all-day banner across every day of the event, with the start time in the title.

iOS draws timed events that span several days as full-height blocks on every day they cover. This proxy rewrites them as all-day events so they sit in the all-day row instead.

## Modes

- `banner` (default): timed events lasting 24h or more become a single all-day event covering every local date they touch. Start-relative alarms are converted to absolute times so they still fire at the real start.
- `split`: events are split into a timed start-day piece, an all-day middle, and a timed end-day piece.

Already all-day, short, and recurring events pass through unchanged.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `SOURCE_URL` | required | Upstream iCal/webcal URL (treated as a secret, never logged) |
| `API_KEY` | none | Required `?key=` on requests; use 40+ random letters/digits |
| `MODE` | `banner` | `banner` or `split` |
| `SHOW_TIME` | `1` | Append start time to banner titles |
| `LOCAL_TZ` | `America/Los_Angeles` | IANA zone used for day boundaries |
| `CACHE_SECONDS` | `300` | Upstream cache TTL |
| `CAL_NAME` | none | Override the calendar name |
| `PORT` | `8080` | Listen port |

Subscribe to `https://<host>/<name>.ics?key=<API_KEY>`. Any single-segment `.ics` path works, e.g. `/calendar.ics`.

Run one container per source feed.

## Deploy

```yaml
services:
  my-calendar:
    image: ghcr.io/trevnologies/calendar-reformat:latest
    restart: unless-stopped
    read_only: true
    environment:
      SOURCE_URL: ${SOURCE_URL}
      API_KEY: ${API_KEY}
    ports:
      - "8081:8080"
```

Images are built for `linux/amd64`, `linux/arm64` and `linux/arm/v7`.

## Supply chain

- Python dependencies are pinned with hashes (`requirements.txt`, compiled from `requirements.in`) and installed with `--require-hashes`.
- Dependabot watches pip packages, the base image and GitHub Actions weekly.
- CI scans every build with Trivy and fails on fixable HIGH/CRITICAL findings.
- A weekly scheduled rebuild picks up base-image and Debian security fixes even when nothing in the repo changed.
- GitHub Actions are pinned to commit SHAs.
