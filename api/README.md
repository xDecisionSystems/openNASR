# openNASR API

Read-only HTTP API over validated FAA NASR cycles. The headline endpoint resolves a
flight-plan route to an ordered list of latitude/longitude points, each with its source
(`kind`, `via`, `segment`), plus GeoJSON and structured diagnostics. The full contract is
[`docs/openapi.json`](../docs/openapi.json); the live service serves it at `/docs`.
`/llms.txt` is a short, public guide to the API for LLM agents (endpoints,
authentication, cycles, caveats); like `/openapi.json` and `/docs` it needs no
key. The explorer at `/` provides graphical tabs for airports, airspace, routes,
arrivals, and departures. It can also supply an API key for a protected server.
Arrival and departure results plot each published body and transition, with
waypoint labels and controls to show or hide branches. Waypoints without a
resolved position remain in the branch table, and the plot leaves a gap there.

```
POST /v1/route/resolve   {"route": "KABQ.DOOKK3.TXO..KTYR"}        # or {"icao_message": "(FPL-...)"}
GET  /v1/route/resolve?route=...&max_segment_nm=20                    # opt-in great-circle densify
GET  /v1/airports/{id}  /v1/fixes/{id}  /v1/navaids/{id}  /v1/airways/{id}
GET  /v1/obstacles?west=&south=&east=&north=   # DOF obstacles in a box
GET  /v1/obstacles/{oas}                         # one obstacle, e.g. 24-000547
GET  /v1/radars   # all radar sites; ?radar_type= &facility_type=
GET  /v1/radars/{id}?radar_type=ARSR   # airport/TRACON radars (RDR)
GET  /v1/arrivals/{id}  /v1/departures/{id}
GET  /v1/airspace/at?lat=&lon=       # FAA boundaries and available class polygons
GET  /v1/cycles   /health   /ready
```

Every request except `/health` and `/ready` needs `X-API-Key: <key>` (or `Authorization: Bearer`).
Limits are per key (`OPENNASR_API_RATE_PER_MINUTE`, default 120); a limited request gets 429 with
`Retry-After`. Each response carries `X-Request-ID` (send your own to correlate); the access log is one
JSON line per request with a short key label, never the key or the route text.

A route that cannot be fully resolved is still a 200: read `complete` and `diagnostics`. Branches that
depend on runway or airport configuration return only the shared portion and a `procedure_branches`
warning. `/v1/airspace/at` searches ARTCC, FIR, CTA and UTA boundaries. Cycles with
the FAA shapefile derivative also return Class B/C/D/E polygons with their
published lower and upper altitude values, units, and codes. The lookup uses
horizontal coordinates and returns all matching layers. The response's
`not_covered` field describes gaps for the selected cycle.

## Install

User `opennasr`; a venv at `/opt/openNASR/venv` with `pip install openNASR ./contract[s3] ./api`;
`api/deploy/openNASR-api.service` to `/etc/systemd/system/`; settings in `/etc/openNASR/api.env`
(see `deploy/api.env.example`); then `systemctl enable --now openNASR-api`. The service fetches
verified cycles from the bucket at start and hourly, and keeps serving what it has if the bucket is
down. Put a TLS reverse proxy (NPMplus) in front; the service itself speaks plain HTTP. The installer
must choose a working DuckDB version for the CPU (REPLAN.md, "DuckDB version selection").

On proxopotamus use `deploy/proxmox/install.sh --role api`. Set `OPENNASR_API_KEYS` for key auth, or `OPENNASR_API_AUTH=none` to run without keys on a private network (it logs a warning).

To query a map layer by shape, send `POST /v1/airspace/layer` with a GeoJSON
`Polygon` or `MultiPolygon` in `boundary`, a `layer` such as `airports`,
`fixes`, `airways`, or `obstacles`, and an optional `cycle`. Coordinates use longitude
followed by latitude. Close each ring by repeating its first position. Split
boundaries that cross the antimeridian into a MultiPolygon. The response
includes points inside or on the boundary and lines clipped to the shape.

`GET /v1/obstacles` returns the same data for a bounding box (`west`, `south`,
`east`, `north`; `min_agl_ft`; `limit` up to 5,000) with every FAA field, and
`GET /v1/obstacles/{oas}` returns one obstacle. Neither takes a `cycle`.

The `obstacles` layer is the FAA Digital Obstacle File (towers, stacks,
turbines and other man-made obstacles), which the FAA publishes outside NASR.
The service downloads `DAILY_DOF_CSV.ZIP` from `aeronav.faa.gov` on first use,
keeps it under `<cache dir>/dof`, and refreshes it after 24 hours; if a refresh
fails it keeps serving the copy it has, and with none the layer returns 503.
Obstacle points carry `type`, `lighting`, `agl_ft` and `amsl_ft`. Add
`min_agl_ft` (query parameter or request field) to drop shorter obstacles. At
most the 5,000 tallest are returned; `truncated` is true when more matched.
`edition` is the file's newest change date. Because the file has no NASR cycle,
`cycle` here only selects the ARTCC extent. The server needs outbound HTTPS to
`aeronav.faa.gov` for this layer. The loaded file holds about 115 MB; parsing it
peaks near 750 MB for a few seconds, which the unit's 3 GB `MemoryMax` covers.
