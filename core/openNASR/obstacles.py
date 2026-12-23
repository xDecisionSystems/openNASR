"""The FAA Digital Obstacle File (DOF): towers, stacks, turbines and other
man-made obstacles.

The DOF is not part of a NASR cycle. The FAA publishes it separately, as one
ZIP refreshed daily from the 56-day edition, at
``https://aeronav.faa.gov/Obst_Data/DAILY_DOF_CSV.ZIP``. This module parses
that CSV and queries it by location; ``fetch_dof`` keeps a local copy fresh.
"""

from __future__ import annotations

import io
import os
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import IO, Any
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd
import shapely
from shapely.geometry.base import BaseGeometry

DOF_URL = "https://aeronav.faa.gov/Obst_Data/DAILY_DOF_CSV.ZIP"
DOF_CACHE_NAME = "DAILY_DOF_CSV.ZIP"
DOF_MAX_AGE = timedelta(hours=24)

_COLUMNS = {
    "OAS": "oas",
    "VERIFIED STATUS": "status",
    "COUNTRY": "country",
    "STATE": "state",
    "CITY": "city",
    "LATDEC": "lat",
    "LONDEC": "lon",
    "TYPE": "type",
    "QUANTITY": "quantity",
    "AGL": "agl_ft",
    "AMSL": "amsl_ft",
    "LIGHTING": "lighting",
    "ACCURACY": "accuracy",
    "MARKING": "marking",
    "FAA STUDY": "faa_study",
    "ACTION": "action",
    "JDATE": "julian_date",
}
_REPEATED = (
    "status",
    "country",
    "state",
    "city",
    "type",
    "lighting",
    "accuracy",
    "marking",
    "action",
    "julian_date",
)
_TEXT = (
    "oas",
    "status",
    "country",
    "state",
    "city",
    "type",
    "lighting",
    "accuracy",
    "marking",
    "faa_study",
    "action",
    "julian_date",
)


class DofError(ValueError):
    """The Digital Obstacle File could not be read or downloaded."""


@dataclass(frozen=True)
class Obstacle:
    """One DOF row. Heights are feet; ``None`` where the FAA left them blank."""

    oas: str
    status: str
    country: str
    state: str
    city: str
    lat: float
    lon: float
    type: str
    quantity: int
    agl_ft: int | None
    amsl_ft: int | None
    lighting: str
    accuracy: str
    marking: str
    faa_study: str
    action: str
    julian_date: str


def _julian(value: str) -> date | None:
    """``YYYYDDD`` (year and day of year) to a date, else ``None``."""

    try:
        return datetime.strptime(value.strip(), "%Y%j").date()
    except ValueError:
        return None


class DigitalObstacleFile:
    """An in-memory DOF with location queries.

    Rows without a usable latitude and longitude are dropped, so ``len`` is
    the number of obstacles that can be placed on a map.
    """

    def __init__(self, frame: pd.DataFrame) -> None:
        self._frame = frame.reset_index(drop=True)
        self._lon = self._frame["lon"].to_numpy(dtype=float)
        self._lat = self._frame["lat"].to_numpy(dtype=float)
        self._agl = self._frame["agl_ft"].to_numpy(dtype=float)
        self._by_oas: dict[str, int] | None = None

    @classmethod
    def from_csv(
        cls, source: str | os.PathLike[str] | IO[bytes]
    ) -> DigitalObstacleFile:
        """Parse an extracted ``DOF.CSV`` (a path or a binary file object)."""

        try:
            raw = pd.read_csv(
                source,
                dtype=str,
                encoding="latin-1",
                keep_default_na=False,
                skipinitialspace=True,
            )
        except (pd.errors.ParserError, pd.errors.EmptyDataError) as error:
            raise DofError(f"not a Digital Obstacle File: {error}") from error
        raw.columns = [str(name).strip().upper() for name in raw.columns]
        missing = {"OAS", "LATDEC", "LONDEC", "TYPE", "AGL"} - set(raw.columns)
        if missing:
            raise DofError(f"DOF is missing columns: {', '.join(sorted(missing))}")
        frame = pd.DataFrame(
            {
                name: raw[column] if column in raw.columns else ""
                for column, name in _COLUMNS.items()
            }
        )
        for name in _TEXT:
            frame[name] = frame[name].astype(str).str.strip()
        for name in ("lat", "lon", "agl_ft", "amsl_ft", "quantity"):
            frame[name] = pd.to_numeric(frame[name], errors="coerce")
        frame = frame[frame["lat"].between(-90, 90) & frame["lon"].between(-180, 180)]
        frame["quantity"] = frame["quantity"].fillna(1).astype(int)
        # Most columns repeat a few short values across 660,000 rows; storing
        # them as categories keeps the loaded file near 100 MB, not 450 MB.
        for name in _REPEATED:
            frame[name] = frame[name].astype("category")
        return cls(frame)

    @classmethod
    def from_zip(cls, path: str | os.PathLike[str]) -> DigitalObstacleFile:
        """Parse the FAA ``DAILY_DOF_CSV.ZIP`` download."""

        try:
            with zipfile.ZipFile(path) as archive:
                names = [n for n in archive.namelist() if n.upper().endswith(".CSV")]
                if not names:
                    raise DofError("the DOF ZIP holds no CSV file")
                with archive.open(names[0]) as member:
                    return cls.from_csv(io.BytesIO(member.read()))
        except zipfile.BadZipFile as error:
            raise DofError(f"not a ZIP file: {error}") from error

    def __len__(self) -> int:
        return len(self._frame)

    @property
    def edition(self) -> date | None:
        """The latest change date in the file (its newest ``JDATE``)."""

        dates = [_julian(v) for v in self._frame["julian_date"].unique()]
        return max((d for d in dates if d), default=None)

    def _obstacle(self, row: int) -> Obstacle:
        record: dict[str, Any] = self._frame.iloc[row].to_dict()
        for name in ("agl_ft", "amsl_ft"):
            record[name] = None if pd.isna(record[name]) else int(record[name])
        record["quantity"] = int(record["quantity"])
        record["lat"] = float(record["lat"])
        record["lon"] = float(record["lon"])
        return Obstacle(**record)

    def get(self, oas: str) -> Obstacle | None:
        """The obstacle with this OAS number (``"01-001307"``), if any."""

        if self._by_oas is None:
            self._by_oas = {
                value: index for index, value in enumerate(self._frame["oas"])
            }
        index = self._by_oas.get(oas.strip())
        return None if index is None else self._obstacle(index)

    def within(
        self,
        extent: BaseGeometry,
        *,
        min_agl_ft: float = 0,
        limit: int | None = None,
    ) -> tuple[list[Obstacle], int]:
        """Obstacles inside or on ``extent``, tallest first.

        Returns the obstacles and how many matched before ``limit`` was
        applied. Obstacles with no published height pass only when
        ``min_agl_ft`` is 0.
        """

        if extent.is_empty:
            return [], 0
        west, south, east, north = extent.bounds
        mask = (
            (self._lon >= west)
            & (self._lon <= east)
            & (self._lat >= south)
            & (self._lat <= north)
        )
        if min_agl_ft > 0:
            mask &= self._agl >= min_agl_ft
        candidates = np.flatnonzero(mask)
        inside = candidates[
            shapely.intersects_xy(extent, self._lon[candidates], self._lat[candidates])
        ]
        total = len(inside)
        heights = np.nan_to_num(self._agl[inside], nan=-1.0)
        inside = inside[np.argsort(-heights, kind="stable")]
        if limit is not None:
            inside = inside[:limit]
        return [self._obstacle(int(i)) for i in inside], total


def fetch_dof(
    cache_dir: str | os.PathLike[str],
    *,
    url: str = DOF_URL,
    max_age: timedelta = DOF_MAX_AGE,
    open_url: Callable[..., Any] = urlopen,
    timeout: float = 120,
) -> Path:
    """Return the cached DOF ZIP under ``cache_dir/dof``, downloading it first
    when it is missing or older than ``max_age``.

    A failed refresh keeps a usable older copy and raises only when there is
    none. The download is validated as a ZIP before it replaces the cache.
    """

    directory = Path(cache_dir) / "dof"
    target = directory / DOF_CACHE_NAME
    if (
        target.is_file()
        and time.time() - target.stat().st_mtime < max_age.total_seconds()
    ):
        return target
    directory.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=directory, suffix=".part")
    try:
        with os.fdopen(handle, "wb") as out:
            request = Request(url, headers={"User-Agent": "openNASR"})
            with open_url(request, timeout=timeout) as response:
                while chunk := response.read(1 << 20):
                    out.write(chunk)
        if not zipfile.is_zipfile(temporary):
            raise DofError("the FAA download was not a ZIP file")
        os.replace(temporary, target)
    except (OSError, DofError) as error:
        if target.is_file():
            return target
        raise DofError(
            f"could not download the Digital Obstacle File: {error}"
        ) from error
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return target
