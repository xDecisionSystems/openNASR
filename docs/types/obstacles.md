# Obstacles (Digital Obstacle File)

The FAA Digital Obstacle File (DOF) lists man-made obstacles: communication
and broadcast towers, stacks, buildings, wind turbines, rigs, and radar
structures. It is **not part of a NASR cycle**. The FAA publishes it separately
as `DAILY_DOF_CSV.ZIP` at `https://aeronav.faa.gov/Obst_Data/`, refreshed daily
from the 56-day edition, so openNASR reads it with its own loader instead of
`NASR`. The file holds more than 660,000 obstacles and takes a few seconds to
parse.

## Loading

```python
from openNASR.obstacles import DigitalObstacleFile, fetch_dof

path = fetch_dof("~/.cache/openNASR")           # downloads or reuses a copy under <dir>/dof
dof = DigitalObstacleFile.from_zip(path)         # or .from_csv("DOF.CSV")
```

`fetch_dof` re-downloads a copy older than 24 hours. If the refresh fails it
keeps the older copy and raises `DofError` only when there is none. A download
that is not a ZIP never replaces the cache.

## Querying

```python
from shapely.geometry import box

found, total = dof.within(box(-77, 38.5, -76, 39.5), min_agl_ft=200, limit=100)
tallest = found[0]          # Obstacle(oas='24-000547', type='TOWER', agl_ft=1280, ...)
dof.get("01-001307")        # by OAS number, or None
dof.edition                 # newest change date in the file
```

`within` takes any shapely geometry (obstacles on its boundary count), returns
obstacles tallest first, and reports how many matched before `limit` was
applied. Rows without a usable latitude and longitude are dropped on load.

## Fields

| Field | DOF column | Meaning |
| --- | --- | --- |
| `oas` | `OAS` | Obstacle number: FAA area code and sequence, `01-001307`. |
| `status` | `VERIFIED STATUS` | `O` verified, `U` unverified. |
| `country`, `state`, `city` | `COUNTRY`, `STATE`, `CITY` | Location text. |
| `lat`, `lon` | `LATDEC`, `LONDEC` | Decimal degrees, WGS 84. |
| `type` | `TYPE` | `TOWER`, `STACK`, `BLDG`, `RIG`, `WINDMILL` and others. |
| `quantity` | `QUANTITY` | Obstacles at this position (a wind farm may be one row). |
| `agl_ft`, `amsl_ft` | `AGL`, `AMSL` | Height above ground and above mean sea level, feet. |
| `lighting` | `LIGHTING` | FAA lighting code (`R` red, `D` dual, `S` strobe, `N` none, and others). |
| `accuracy` | `ACCURACY` | Horizontal and vertical accuracy code, `5D`. |
| `marking` | `MARKING` | Marking code (`M` marked, `N` not marked, and others). |
| `faa_study` | `FAA STUDY` | Aeronautical study number. |
| `action`, `julian_date` | `ACTION`, `JDATE` | Last change, with its date as `YYYYDDD`. |

Codes are the FAA's own; see the FAA's DOF documentation for the full lists.

## In the API

```
GET /v1/obstacles?west=-77&south=38.5&east=-76&north=39.5&min_agl_ft=200&limit=100
GET /v1/obstacles/24-000547
```

The list returns obstacles inside the box, tallest first, with every FAA field
(`oas`, `status`, `country`, `state`, `city`, `lat`, `lon`, `type`, `quantity`,
`agl_ft`, `amsl_ft`, `lighting`, `accuracy`, `marking`, `faa_study`, `action`,
`julian_date`). `limit` defaults to 1,000 and is at most 5,000; `total` counts
every match and `truncated` is true when `limit` cut the list. The box must not
cross the antimeridian. `edition` is the file's newest change date. There is no
`cycle`, because the file is not part of NASR. The single-obstacle form returns
404 for an unknown OAS number, and both forms return 503 when the file has never
been downloaded. To query a polygon or an ARTCC, use the `obstacles` map layer of
`POST`/`GET /v1/airspace/layer` (see the
[API README](https://github.com/xDecisionSystems/openNASR/blob/main/api/README.md)).
The explorer draws that layer over an ARTCC view.

## Generated API

```{eval-rst}
.. autoclass:: openNASR.obstacles.Obstacle
.. autoclass:: openNASR.obstacles.DigitalObstacleFile
   :members:
.. autofunction:: openNASR.obstacles.fetch_dof
.. autoclass:: openNASR.obstacles.DofError
```
