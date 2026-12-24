"""The FAA Digital Obstacle File loader and its API layer."""

import io
import zipfile
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import box

from openNASR.obstacles import DigitalObstacleFile, DofError, fetch_dof
from openNASR_api import CycleStore, create_app

HEADER = (
    "OAS,VERIFIED STATUS,COUNTRY,STATE,CITY,LATDEC,LONDEC,DMSLAT,DMSLON,TYPE,"
    "QUANTITY,AGL,AMSL,LIGHTING,ACCURACY,MARKING,FAA STUDY,ACTION,JDATE\n"
)
ROWS = (
    "24-000547,O,US,MD,BALTIMORE  ,39.336217,-76.649412,39 20 10.38N,076 38 57.88W,"
    "TOWER             ,1,01280,01549,S, 5E,N,2012AEA04895OE,C,2012338 \n"
    "24-000101,O,US,MD,BALTIMORE  ,39.100000,-76.700000,39 06 00.00N,076 42 00.00W,"
    "STACK             ,1,00210,00250,N, 5D,M,1999AEA00001OE,C,2004005 \n"
    "24-000102,U,US,MD,BALTIMORE  ,39.200000,-76.600000,39 12 00.00N,076 36 00.00W,"
    "BLDG              ,2,00090,00120,R, 5D,N,,A,2020001 \n"
    "99-000001,O,US,AK,NOWHERE    ,64.000000,-150.000000,,,TOWER             ,1,"
    "00300,00300,R, 5D,M,,C,2019100 \n"
    "99-000002,O,US,AK,NO POSITION,,,,,TOWER             ,1,"
    "00300,00300,R, 5D,M,,C,2019100 \n"
)
CSV = (HEADER + ROWS).encode("latin-1")
BALTIMORE = box(-77, 38.5, -76, 39.5)


def make_zip(path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("DOF.CSV", CSV)
    return path


@pytest.fixture
def dof():
    return DigitalObstacleFile.from_csv(io.BytesIO(CSV))


def test_parses_rows_and_drops_those_with_no_position(dof):
    assert len(dof) == 4
    tower = dof.get("24-000547")
    assert tower is not None
    assert (tower.type, tower.state, tower.city) == ("TOWER", "MD", "BALTIMORE")
    assert (tower.agl_ft, tower.amsl_ft, tower.lighting) == (1280, 1549, "S")
    assert (tower.lat, tower.lon) == (39.336217, -76.649412)
    assert dof.get("99-000002") is None
    assert dof.get("24-000102").quantity == 2


def test_edition_is_the_newest_change_date(dof):
    assert dof.edition == date(2020, 1, 1)


def test_within_returns_tallest_first_with_the_matching_total(dof):
    found, total = dof.within(BALTIMORE)
    assert [o.oas for o in found] == ["24-000547", "24-000101", "24-000102"]
    assert total == 3

    found, total = dof.within(BALTIMORE, min_agl_ft=200)
    assert [o.oas for o in found] == ["24-000547", "24-000101"] and total == 2

    found, total = dof.within(BALTIMORE, limit=1)
    assert [o.oas for o in found] == ["24-000547"] and total == 3


def test_within_counts_the_boundary(dof):
    edge = box(-76.649412, 39.0, -76.0, 39.336217)
    assert [o.oas for o in dof.within(edge)[0]] == ["24-000547", "24-000102"]


@pytest.mark.parametrize("content", [b"", b"A,B\n1,2\n"])
def test_rejects_files_that_are_not_a_dof(content):
    with pytest.raises(DofError):
        DigitalObstacleFile.from_csv(io.BytesIO(content))


def test_from_zip_reads_the_csv_member(tmp_path):
    assert len(DigitalObstacleFile.from_zip(make_zip(tmp_path / "d.zip"))) == 4
    (tmp_path / "bad.zip").write_bytes(b"not a zip")
    with pytest.raises(DofError):
        DigitalObstacleFile.from_zip(tmp_path / "bad.zip")


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_fetch_downloads_once_then_reuses_a_fresh_copy(tmp_path):
    calls = []
    body = io.BytesIO()
    make_zip(body)

    def opener(request, timeout):
        calls.append(request.full_url)
        return Response(body.getvalue())

    first = fetch_dof(tmp_path, url="https://example.test/d.zip", open_url=opener)
    assert zipfile.is_zipfile(first)
    assert fetch_dof(tmp_path, open_url=opener) == first
    assert calls == ["https://example.test/d.zip"]


def test_failed_refresh_keeps_the_old_copy_and_bad_downloads_never_replace_it(tmp_path):
    def broken(request, timeout):
        raise OSError("offline")

    with pytest.raises(DofError):
        fetch_dof(tmp_path, open_url=broken)

    cached = make_zip(tmp_path / "dof" / "DAILY_DOF_CSV.ZIP")
    stale = timedelta(0)
    assert fetch_dof(tmp_path, max_age=stale, open_url=broken) == cached

    def html(request, timeout):
        return Response(b"<html>503</html>")

    assert fetch_dof(tmp_path, max_age=stale, open_url=html) == cached
    assert zipfile.is_zipfile(cached)
    assert [p.name for p in cached.parent.iterdir()] == ["DAILY_DOF_CSV.ZIP"]


# -- API layer ---------------------------------------------------------------

KEY = {"X-API-Key": "k"}


@pytest.fixture
def client(make_nasr_from_fixture, tmp_path):
    _, cache_root = make_nasr_from_fixture("core/pre_2026_09")
    zip_path = make_zip(tmp_path / "served.zip")
    fetches = []

    def fake_fetch(cache_dir):
        fetches.append(cache_dir)
        return zip_path

    store = CycleStore(
        cache_root, today=lambda: date(2026, 8, 20), dof_fetch=fake_fetch
    )
    return TestClient(create_app(store, ["k"], rate_limit_per_minute=0))


def boundary(west=-77.0, south=38.5, east=-76.0, north=39.5):
    return {
        "type": "Polygon",
        "coordinates": [
            [[west, south], [east, south], [east, north], [west, north], [west, south]]
        ],
    }


def test_obstacle_layer_returns_points_tallest_first(client):
    body = {"layer": "obstacles", "boundary": boundary()}
    response = client.post("/v1/airspace/layer", headers=KEY, json=body)

    assert response.status_code == 200, response.text
    data = response.json()
    assert [p["name"] for p in data["points"]] == [
        "24-000547",
        "24-000101",
        "24-000102",
    ]
    tower = data["points"][0]
    assert (tower["type"], tower["agl_ft"], tower["amsl_ft"]) == ("TOWER", 1280, 1549)
    assert (tower["symbol"], data["points"][1]["symbol"]) == (
        "OBSTACLE-LIT",
        "OBSTACLE",
    )
    assert data["lines"] == [] and data["truncated"] is False
    assert data["edition"].startswith("2020-")


def test_obstacle_layer_filters_by_height(client):
    body = {"layer": "obstacles", "boundary": boundary(), "min_agl_ft": 1000}
    points = client.post("/v1/airspace/layer", headers=KEY, json=body).json()["points"]
    assert [p["name"] for p in points] == ["24-000547"]


def test_obstacle_layer_is_unavailable_when_the_file_cannot_be_fetched(
    make_nasr_from_fixture,
):
    _, cache_root = make_nasr_from_fixture("core/pre_2026_09")

    def offline(cache_dir):
        raise DofError("offline")

    store = CycleStore(cache_root, today=lambda: date(2026, 8, 20), dof_fetch=offline)
    api = TestClient(create_app(store, ["k"], rate_limit_per_minute=0))
    body = {"layer": "obstacles", "boundary": boundary()}
    assert api.post("/v1/airspace/layer", headers=KEY, json=body).status_code == 503


def test_obstacles_endpoint_lists_a_bounding_box_tallest_first(client):
    response = client.get(
        "/v1/obstacles",
        headers=KEY,
        params={"west": -77, "south": 38.5, "east": -76, "north": 39.5},
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert [o["oas"] for o in data["obstacles"]] == [
        "24-000547",
        "24-000101",
        "24-000102",
    ]
    assert data["total"] == 3 and data["truncated"] is False
    assert data["edition"].startswith("2020-")
    tower = data["obstacles"][0]
    assert (tower["type"], tower["agl_ft"], tower["marking"]) == ("TOWER", 1280, "N")
    assert tower["faa_study"] == "2012AEA04895OE"


def test_obstacles_endpoint_applies_height_and_limit(client):
    box_ = {"west": -77, "south": 38.5, "east": -76, "north": 39.5}

    tall = client.get("/v1/obstacles", headers=KEY, params={**box_, "min_agl_ft": 1000})
    assert [o["oas"] for o in tall.json()["obstacles"]] == ["24-000547"]

    capped = client.get(
        "/v1/obstacles", headers=KEY, params={**box_, "limit": 2}
    ).json()
    assert len(capped["obstacles"]) == 2
    assert capped["total"] == 3 and capped["truncated"] is True


@pytest.mark.parametrize(
    "params",
    [
        {"west": -76, "south": 38.5, "east": -77, "north": 39.5},
        {"west": -77, "south": 39.5, "east": -76, "north": 38.5},
        {"west": -77, "south": 38.5, "east": -76},
        {"west": -77, "south": 38.5, "east": -76, "north": 39.5, "limit": 0},
    ],
)
def test_obstacles_endpoint_rejects_bad_boxes(client, params):
    assert client.get("/v1/obstacles", headers=KEY, params=params).status_code == 422


def test_one_obstacle_is_found_by_oas_number(client):
    found = client.get("/v1/obstacles/24-000547", headers=KEY)
    assert found.status_code == 200
    assert found.json()["obstacle"]["city"] == "BALTIMORE"
    assert found.json()["obstacle"]["oas"] == "24-000547"
    assert client.get("/v1/obstacles/00-000000", headers=KEY).status_code == 404


def test_obstacle_endpoints_need_a_key(client):
    assert client.get("/v1/obstacles/24-000547").status_code == 401
    assert client.get("/v1/obstacles").status_code == 401


def test_obstacle_endpoints_are_unavailable_without_the_file(make_nasr_from_fixture):
    _, cache_root = make_nasr_from_fixture("core/pre_2026_09")

    def offline(cache_dir):
        raise DofError("offline")

    store = CycleStore(cache_root, today=lambda: date(2026, 8, 20), dof_fetch=offline)
    api = TestClient(create_app(store, ["k"], rate_limit_per_minute=0))
    params = {"west": -77, "south": 38.5, "east": -76, "north": 39.5}
    assert api.get("/v1/obstacles", headers=KEY, params=params).status_code == 503
    assert api.get("/v1/obstacles/24-000547", headers=KEY).status_code == 503
