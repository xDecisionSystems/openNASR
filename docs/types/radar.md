# Radar

A `Radar` wraps one standalone `RDR` row. Exact lookup uses the complete
published facility and radar identity.

Radar records are owned by an airport or a TRACON, not an ARTCC. Most are
terminal radars (`ASR`, `PAR`, `BCN`). A few long-range en-route radars (`ARSR`)
appear, such as the three at the `NCT` TRACON in the 2026-11-26 cycle, but the
file is not a complete list of ARTCC en-route radar sites.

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
