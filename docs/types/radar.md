# Radar

A `Radar` wraps one standalone `RDR` row. Exact lookup uses the complete
published facility and radar identity.

Radar records are owned by an airport or a TRACON, not an ARTCC. Most are
terminal radars (`ASR`, `PAR`, `BCN`). A few long-range en-route radars (`ARSR`)
appear, such as the three at the `NCT` TRACON in the 2026-11-26 cycle, but the
file is not a complete list of ARTCC en-route radar sites.

## HTTP API

```
GET /v1/radars                      # every radar record in the cycle
GET /v1/radars?radar_type=ARSR      # filter by RADAR_TYPE
GET /v1/radars?facility_type=TRACON # filter by FACILITY_TYPE (AIRPORT or TRACON)
GET /v1/radars/{identifier}         # radars of one airport or TRACON, e.g. NCT
```

All forms accept `cycle`. The single-facility form accepts `radar_type` and
returns 404 for an unknown facility. Each record has `facility_id`,
`facility_type`, `type`, `number`, `hours` and the complete FAA row in `base`.
RDR has no coordinates, so records carry no position.

## Composite key

(`FACILITY_ID`, `FACILITY_TYPE`, `STATE_CODE`, `COUNTRY_CODE`, `RADAR_TYPE`,
`RADAR_NO`)

```python
radar = nasr.radars.get(radar_key)
record = radar.record
```

Use `find()` to enumerate source-ordered radar records or to handle a search
that may return more than one result.

## Generated API

```{eval-rst}
.. autoclass:: openNASR.atc.Radar
.. autoclass:: openNASR.atc.RadarRecord
.. autoclass:: openNASR.atc.RadarRepository
```
