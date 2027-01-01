"""Composite inventory adapter merging the configured source with branch yard_cars."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.inventory.aliases import ModelAliases
from app.inventory.base import (BodyType, Car, CarQuery, CarStatus, Fuel, InventoryAdapter, Transmission, apply_query,
                                clean_plate)

if TYPE_CHECKING:
    from app.storage.models import YardCar
    from app.storage.repository import Repository

log = logging.getLogger(__name__)

_FUEL_MAP: dict[str, Fuel] = {
    "petrol": "petrol",
    "diesel": "diesel",
    "cng": "cng",
    "ev": "electric",
    "electric": "electric",
    "hybrid": "hybrid",
}

_BODY_MAP: dict[str, BodyType] = {
    "hatch": "hatchback",
    "hatchback": "hatchback",
    "sedan": "sedan",
    "suv": "suv",
    "muv": "muv",
    "pickup": "pickup",
}

_STATUS_MAP: dict[str, CarStatus] = {
    "available": "available",
    "reserved": "booked",
    "sold": "sold",
}


def yard_car_to_car(yc: YardCar) -> Car:
    """Map a SQLite YardCar row into the canonical Car model used by bot & alerts."""
    fuel: Fuel = _FUEL_MAP.get((yc.fuel or "").strip().lower(), "petrol")
    trans_raw = (yc.transmission or "").strip().lower()
    transmission: Transmission | None = trans_raw if trans_raw in ("manual", "automatic") else None
    body_type: BodyType = _BODY_MAP.get((yc.body_type or "").strip().lower(), "other")
    status: CarStatus = _STATUS_MAP.get((yc.status or "").strip().lower(), "available")
    return Car(
        id=f"yard:{yc.car_id}",
        source_id=yc.car_id,
        make=yc.make,
        model=yc.model,
        variant=yc.variant,
        year=yc.year,
        price=yc.price,
        km=yc.km_driven,
        fuel=fuel,
        transmission=transmission,
        owners=yc.owners,
        color=yc.color,
        body_type=body_type,
        location=yc.branch,
        status=status,
        listed_on=yc.added_at.date(),
    )


def _attr_key(car: Car) -> tuple[str, str, int, int, int]:
    return (
        car.make.strip().lower(),
        car.model.strip().lower(),
        car.year,
        car.km,
        car.price,
    )


class CompositeInventoryAdapter(InventoryAdapter):
    """Combines the configured external/mock inventory with available branch yard_cars."""

    def __init__(
        self,
        base: InventoryAdapter,
        repo: Repository,
        client_id: str,
        aliases: ModelAliases | None = None,
    ) -> None:
        self._base = base
        self._repo = repo
        self._client_id = client_id
        self._aliases = aliases

    def listed_plates(self) -> set[str]:
        fn = getattr(self._base, "listed_plates", None)
        return fn() if fn else set()

    def plates_by_source(self) -> dict[str, str]:
        fn = getattr(self._base, "plates_by_source", None)
        return fn() if fn else {}

    def refresh(self) -> None:
        self._base.refresh()  # yard cars are read from our own database every time
        # A yard car whose number plate is now in the dealer's app is the same car: delete our temporary entry,
        # the app's record (full details and photos) takes over. Only our own row is deleted, never the app's.
        # Reserved and sold yard cars stay: they are not offered anyway and they carry lead history.
        delete = getattr(self._repo, "delete_yard_car", None)
        list_yard = getattr(self._repo, "list_yard_cars", None)
        plates = self.listed_plates()
        if delete and list_yard and plates:
            gone = [yc for yc in list_yard(self._client_id)
                    if yc.reg_no and clean_plate(yc.reg_no) in plates
                    and (yc.status or "").strip().lower() == "available"]
            for yc in gone:
                delete(self._client_id, yc.car_id)
            if gone:
                log.info("Removed %d yard car(s) now listed in the app: %s", len(gone),
                         ", ".join(yc.car_id for yc in gone))

    def search_cars(self, query: CarQuery) -> list[Car]:
        return apply_query(self.list_all_cars(), query, self._aliases)

    def list_all_cars(self) -> list[Car]:
        base_cars = self._base.list_all_cars()
        sold_fn = getattr(self._repo, "list_sold_registrations", None)
        sold_regs = {r.strip().upper() for r in sold_fn(self._client_id)} if sold_fn else set()
        claim_fn = getattr(self._repo, "list_claimed_sold_vehicle_ids", None)
        claimed_ids = set(claim_fn(self._client_id)) if claim_fn else set()
        if sold_regs or claimed_ids:
            base_cars = [
                c for c in base_cars
                if c.registration.strip().upper() not in sold_regs
                and c.id not in claimed_ids
                and (getattr(c, "source_id", "") or "") not in claimed_ids
            ]
        list_yard = getattr(self._repo, "list_yard_cars", None)
        if not list_yard:
            return base_cars
        seen_regs = {c.registration.strip().upper() for c in base_cars if c.registration.strip()}
        seen_attrs = {_attr_key(c) for c in base_cars}
        app_plates = self.listed_plates()
        merged = list(base_cars)
        for yc in list_yard(self._client_id):
            if (yc.status or "").strip().lower() != "available":
                continue
            if yc.reg_no and clean_plate(yc.reg_no) in app_plates:
                continue  # already in the app: never show the same car twice (deleted at the next refresh)
            if yc.car_id in claimed_ids or f"yard:{yc.car_id}" in claimed_ids:
                continue
            car = yard_car_to_car(yc)
            reg = car.registration.strip().upper()
            attr = _attr_key(car)
            if (reg and reg in seen_regs) or attr in seen_attrs:
                continue
            if reg:
                seen_regs.add(reg)
            seen_attrs.add(attr)
            merged.append(car)
        return merged

    def find_car_by_plate(self, plate: str) -> Car | None:
        """App car first (its plate from the background refresh), then a yard car staff added with that plate.
        Goes through get_car, so a car sold or claimed here is not found either."""
        key = clean_plate(plate)
        if not key:
            return None
        car = self._base.find_car_by_plate(key)
        if car is not None:
            return self.get_car(car.id)
        list_yard = getattr(self._repo, "list_yard_cars", None)
        for yc in list_yard(self._client_id) if list_yard else []:
            if yc.reg_no and clean_plate(yc.reg_no) == key:
                return self.get_car(yard_car_to_car(yc).id)
        return None

    def find_cars_by_plate_end(self, digits: str) -> list[Car]:
        """App cars and yard cars whose plate ends with these digits, still offered here."""
        digits = "".join(ch for ch in str(digits) if ch.isdigit()).zfill(4)
        found = [c for c in (self.get_car(c.id) for c in self._base.find_cars_by_plate_end(digits)) if c]
        list_yard = getattr(self._repo, "list_yard_cars", None)
        for yc in list_yard(self._client_id) if list_yard else []:
            if yc.reg_no and clean_plate(yc.reg_no).endswith(digits):
                car = self.get_car(yard_car_to_car(yc).id)
                if car is not None and car.is_available:
                    found.append(car)
        return list({c.id: c for c in found}.values())

    def get_car_photos(self, car_id: str, part: str | None = None) -> list[str]:
        """Yard cars have no gallery; app cars ask the base adapter (only if the car is still offered here)."""
        if car_id.startswith("yard:"):
            return []
        car = self.get_car(car_id)
        if car is None or not car.is_available:
            return []
        return self._base.get_car_photos(car_id, part=part) if part else self._base.get_car_photos(car_id)

    def get_car(self, car_id: str) -> Car | None:
        claim_fn = getattr(self._repo, "list_claimed_sold_vehicle_ids", None)
        claimed_ids = set(claim_fn(self._client_id)) if claim_fn else set()
        if car_id.startswith("yard:"):
            get_yard = getattr(self._repo, "get_yard_car", None)
            if not get_yard:
                return None
            vid = car_id.removeprefix("yard:")
            yc = get_yard(self._client_id, vid)
            if yc and (vid in claimed_ids or car_id in claimed_ids):
                yc.status = "sold"
            return yard_car_to_car(yc) if yc else None
        car = self._base.get_car(car_id)
        if car is None:
            return None
        if car.id in claimed_ids or (getattr(car, "source_id", "") or "") in claimed_ids:
            return None
        sold_fn = getattr(self._repo, "list_sold_registrations", None)
        if sold_fn:
            sold_regs = {r.strip().upper() for r in sold_fn(self._client_id)}
            if car.registration.strip().upper() in sold_regs:
                return None
        return car
