# Data types

Each page explains one major openNASR domain type, its FAA source tables,
lookup identity, related child data, and generated Python API. Original FAA
fields remain available through each record's mapping interface even when a
typed convenience property is not listed.

```{toctree}
:maxdepth: 1

nasr-cycle
airport
runway
ils
fix
navaid
artcc
airspace-boundary
class-airspace
maa
parachute-jump-area
airways
holding-pattern
arrivals
departures
preferred-route
flightplan
aviation-services
military-data
```

## Data outside NASR

These datasets are published separately from NASR and are loaded with their own
classes rather than `NASR`.

```{toctree}
:maxdepth: 1

obstacles
```
