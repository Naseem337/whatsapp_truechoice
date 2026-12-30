"""On-demand photo gallery of one car (customer asks for more photos)."""

from __future__ import annotations

from datetime import date

import httpx
import respx

from app.inventory import CarletInventoryAdapter, CompositeInventoryAdapter, InventoryAdapter, MockInventoryAdapter
from app.inventory.base import Car

BASE = "https://stock.test"  # the real address lives only in Railway variables
LIST_URL = BASE + "/api/car/list"
SID = "6ad7273fbd787869d5a72f0b"
OTHER = "6acf6a165b5fbeac911e6434"
MAIN = "https://photos.test/main.webp"


def img(name: str) -> dict:
    return {"original": f"https://photos.test/{name}.webp", "thumbnail": f"https://photos.test/t/{name}.webp"}


def row(_id: str, **kw) -> dict:
    base = {"_id": _id, "showroom": "Makkaraparamba", "model": "  ciaz   zeta ", "brand": "maruti suzuki",
            "rate": 595000, "makeYear": 2018, "bodyType": "sedan", "owners": "1", "kmsDriven": 38000,
            "color": "white", "status": "showroom", "fuel": "Petrol", "transmission": "manual",
            "image": {"original": MAIN, "thumbnail": "https://photos.test/t/main.webp"}}
    return {**base, **kw}


LIST_ROWS = [row(SID), row(OTHER, model="swift vdi"), row("6acf6a165b5fbeac911e0002", status="sold")]

GALLERY_ROW = row(SID, regNumber="KL10AB1234",
                  exteriorImages=[img("ext1"), {"original": MAIN}, img("ext2")],
                  interiorImages=[img("int1"), {"original": ""}, {"original": "ftp://x/y.webp"}, "junk"],
                  engineImages=[img("eng1"), img("ext1")],
                  tyreImages=[],
                  damageImages=None,
                  engineVideo={"original": "https://photos.test/video.mp4"})


def gallery_route():
    return respx.route(method="GET", url__regex=r"^https://stock\.test/api/car(\?.*)?$")


def adapter(clock: list[float]) -> CarletInventoryAdapter:
    respx.get(LIST_URL).mock(return_value=httpx.Response(200, json={"success": True, "data": LIST_ROWS}))
    return CarletInventoryAdapter(BASE, monotonic=lambda: clock[0])


def gallery_ok(rows=None) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "message": None,
                                     "cars": rows if rows is not None else [row(OTHER), GALLERY_ROW],
                                     "pagination": {"page": 1}})


@respx.mock
def test_order_dedupe_main_first_and_search_on_raw_model() -> None:
    clock = [0.0]
    stock = adapter(clock)
    route = gallery_route().mock(return_value=gallery_ok())
    photos = stock.get_car_photos("TC-A72F0B")
    assert photos == [MAIN, "https://photos.test/ext1.webp", "https://photos.test/ext2.webp",
                      "https://photos.test/int1.webp", "https://photos.test/eng1.webp"]
    assert not any("mp4" in p for p in photos)
    req = route.calls.last.request
    assert req.url.params["search"] == "ciaz zeta" and req.url.params["limit"] == "50"
    assert stock.get_car_photos(SID) == photos  # the full id works too


@respx.mock
def test_cache_hit_makes_no_second_request_until_ttl() -> None:
    clock = [0.0]
    stock = adapter(clock)
    route = gallery_route().mock(return_value=gallery_ok())
    first = stock.get_car_photos("TC-A72F0B")
    clock[0] = 200.0  # inside the stock list cache and the 6 h gallery cache
    assert stock.get_car_photos("tc-a72f0b") == first
    assert route.call_count == 1
    clock[0] = 6 * 3600 + 1.0
    stock.get_car_photos("TC-A72F0B")
    assert route.call_count == 2


@respx.mock
def test_failures_return_main_photo_and_are_not_cached() -> None:
    clock = [0.0]
    stock = adapter(clock)
    route = gallery_route().mock(side_effect=[
        httpx.ConnectTimeout("slow"), httpx.Response(500, text="down"), httpx.Response(200, text="not json"),
        gallery_ok(rows=[row(OTHER)]), gallery_ok()])
    for _ in range(4):
        assert stock.get_car_photos("TC-A72F0B") == [MAIN]
    assert route.call_count == 4  # nothing was cached
    assert len(stock.get_car_photos("TC-A72F0B")) == 5


@respx.mock
def test_unknown_or_unavailable_car_gets_nothing_and_no_request() -> None:
    clock = [0.0]
    stock = adapter(clock)
    route = gallery_route().mock(return_value=gallery_ok())
    assert stock.get_car_photos("TC-1E0002") == []  # sold
    assert stock.get_car_photos("TC-NOPE00") == []
    assert route.call_count == 0


class _Repo:
    def list_yard_cars(self, client_id):
        return []


@respx.mock
def test_composite_delegates_to_the_owning_adapter() -> None:
    clock = [0.0]
    stock = adapter(clock)
    gallery_route().mock(return_value=gallery_ok())
    composite = CompositeInventoryAdapter(stock, _Repo(), "truechoice")
    assert composite.get_car_photos("TC-A72F0B")[0] == MAIN
    assert len(composite.get_car_photos("TC-A72F0B")) == 5
    assert composite.get_car_photos("yard:abc") == []


def car(car_id: str, **kw) -> Car:
    base = dict(id=car_id, make="Maruti", model="Swift", year=2019, price=500000, km=30000, fuel="petrol",
                owners=1, color="White", body_type="hatchback", location="Makkaraparamba showroom",
                status="available", listed_on=date(2026, 1, 1))
    return Car(**{**base, **kw})


def test_mock_adapter_photos() -> None:
    cars = [car("C1", image_url="https://p.test/1.jpg"), car("C2"), car("C3", status="sold",
                                                                         image_url="https://p.test/3.jpg")]
    plain = MockInventoryAdapter(cars)  # old constructor still works
    assert plain.get_car_photos("C1") == ["https://p.test/1.jpg"]
    assert plain.get_car_photos("C2") == [] and plain.get_car_photos("C3") == [] and plain.get_car_photos("X") == []
    rich = MockInventoryAdapter(cars, photos={"C1": ["https://p.test/1.jpg", "https://p.test/1b.jpg"],
                                              "C2": ["https://p.test/2b.jpg"]})
    assert rich.get_car_photos("C1") == ["https://p.test/1.jpg", "https://p.test/1b.jpg"]
    assert rich.get_car_photos("C2") == ["https://p.test/2b.jpg"]
    assert CompositeInventoryAdapter(rich, _Repo(), "x").get_car_photos("C1")[1] == "https://p.test/1b.jpg"


def test_base_default_is_empty() -> None:
    class Plain(InventoryAdapter):
        def search_cars(self, query):
            return []

        def list_all_cars(self):
            return []

    assert Plain().get_car_photos("anything") == []
