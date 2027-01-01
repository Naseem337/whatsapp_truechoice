"""Inventory from a dealer's Carlet app backend, read-only. Its address comes from the environment
(TRUECHOICE_CARLET_URL in Railway variables / .env), never from the code.

True Choice's mobile app runs on Carlet. Its public car list is the same stock customers see
in the app, so the bot reads it instead of a spreadsheet. We never write to it, and our own
data (chats, leads, alerts) stays in our own database.

Checked live on 2026-10-20 (GET /api/car/list, no auth, 174 cars, ~160 KB, all at once):
  {"success": true, "message": null, "data": [ {
     "_id": "6ad7…", "showroom": "Makkaraparamba", "brand": "maruti suzuki", "model": "ciaz zeta",
     "rate": 595000, "maximumLoan": 525000, "makeYear": 2018, "regDate": "2018-07-12T18:30:00.000Z",
     "bodyType": "sedan" | "hatchback" | "suv" | "compact suv" | "mpv",
     "owners": "1".."4+", "insuranceValidity": "2027-01-22T…", "kmsDriven": 38000, "color": "white",
     "fuel": "Petrol" | "Diesel" | "CNG + Petrol" | "Electric", "transmission": "manual" | "automatic",
     "status": "showroom", "image": {"original": "https://…s3…/x.webp", "thumbnail": "…"} } ] }
  - There is no plain single-car endpoint, so get_car() uses the cached list. Each car's details (DETAILS_PATH)
    carry its number plate; it is read once per car for yard-car matching only and never shown to customers.
  - `?showroom=` needs the exact name ("Makkaraparamba"); we filter locally instead.
  - Photos are WebP; WhatsApp image messages need JPEG/PNG (convert before sending).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import httpx
from pydantic import ValidationError

from app.inventory.aliases import ModelAliases
from app.inventory.base import Car, CarQuery, InventoryAdapter, InventoryError, apply_query, clean_plate
from app.inventory.cached import RETRY_AFTER_S, CachedDownload

log = logging.getLogger(__name__)

LIST_PATH = "/api/car/list"
DETAILS_PATH = "/api/car/{id}/details"  # one car, with its number plate (regNumber); the list has no plate
GALLERY_PATH = "/api/car"  # ?limit=50&search=<model>: rows carry every photo of the car (searched on the model name)
GALLERY_CACHE_S = 6 * 3600  # one car's photo list, kept in memory after a customer asked for more photos
_GALLERY_KEYS = ("exteriorImages", "interiorImages", "engineImages", "tyreImages", "damageImages")
PLATE_LOOKUP_GAP_S = 0.3  # between plate lookups, to stay gentle on the dealer's server

_STATUS = {"showroom": "available", "available": "available", "in stock": "available", "in showroom": "available",
           "booked": "booked", "reserved": "booked", "on hold": "booked", "sold": "sold", "delivered": "sold",
           "inspection": "coming_soon", "under inspection": "coming_soon", "workshop": "coming_soon",
           "in workshop": "coming_soon", "coming soon": "coming_soon"}
_BODY = {"hatchback": "hatchback", "sedan": "sedan", "suv": "suv", "compact suv": "suv", "muv": "muv",
         "mpv": "muv", "pickup": "pickup"}


# Variant / trim codes written in capitals ("Swift VDI", "Creta SX", "City ZX CVT").
_UPPER = {"lxi", "vxi", "zxi", "ldi", "vdi", "zdi", "sx", "ex", "vx", "gx", "zx", "lx", "ax", "mx", "amt",
          "cvt", "dct", "at", "mt", "crdi", "tdi", "tsi", "dci", "vtec", "abs", "cng", "ev", "suv", "mpv",
          "rxe", "rxl", "rxt", "rxz", "xe", "xm", "xt", "xz", "hte", "htk", "htx", "gtx", "o", "(o)", "dx", "sx(o)",
          "4x4", "4x2", "awd"}


def pretty(name: str) -> str:
    """'maruti suzuki' → 'Maruti Suzuki', 'swift vdi' → 'Swift VDI', 'xuv700' → 'XUV700', 'i20' stays."""
    words = []
    for word in name.split():
        if word.lower().rstrip("+") in _UPPER:
            words.append(word.upper())
        elif word[:1] == "i" and word[1:].isdigit():
            words.append(word)
        elif any(ch.isdigit() for ch in word) and any(ch.isalpha() for ch in word):
            words.append(word.upper())
        else:
            words.append(word[:1].upper() + word[1:])
    return " ".join(words)


def _fuel(value: str) -> str:
    low = value.lower()
    if "cng" in low:
        return "cng"
    if "electric" in low or low == "ev":
        return "electric"
    if "hybrid" in low:
        return "hybrid"
    return low.strip()


def _date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def short_id(raw_id: str, prefix: str) -> str:
    return f"{prefix}{raw_id[-6:].upper()}"


def parse_cars(rows: list[dict[str, Any]], *, id_prefix: str = "TC-",
               showrooms: list[str] | None = None) -> tuple[list[Car], list[str]]:
    """Carlet rows → Cars (+ one warning per skipped row). Unknown status = not offered."""
    wanted = {s.strip().lower() for s in (showrooms or []) if s.strip()}
    ids = [str(r.get("_id", "")) for r in rows]
    use_short = len({i[-6:] for i in ids}) == len(ids)  # fall back to full ids on a clash
    cars: list[Car] = []
    warnings: list[str] = []
    for row in rows:
        raw_id = str(row.get("_id") or "")
        showroom = str(row.get("showroom") or "").strip()
        if wanted and showroom.lower() not in wanted:
            continue
        status = _STATUS.get(" ".join(str(row.get("status") or "").lower().split()))
        if status is None:
            warnings.append(f"car {raw_id}: unknown status {row.get('status')!r}, not offered")
            continue
        insurance = _date(row.get("insuranceValidity"))
        image = row.get("image") if isinstance(row.get("image"), dict) else {}
        try:
            car = Car(
                id=short_id(raw_id, id_prefix) if use_short else raw_id,
                make=pretty(str(row.get("brand") or "")),
                model=pretty(str(row.get("model") or "")),
                year=int(row.get("makeYear")),
                price=int(row.get("rate")),
                km=int(row.get("kmsDriven") or 0),
                fuel=_fuel(str(row.get("fuel") or "")),
                transmission=str(row.get("transmission") or "").lower() or None,
                owners=int(str(row.get("owners") or "1").rstrip("+")),
                color=str(row.get("color") or "").capitalize(),
                body_type=_BODY.get(str(row.get("bodyType") or "").lower(), "other"),
                location=f"{showroom} showroom" if showroom else "",
                status=status,
                max_loan=int(row["maximumLoan"]) if row.get("maximumLoan") else None,
                insurance_valid_till=insurance,
                image_url=image.get("original") or None,
                source_id=raw_id,
            )
        except (ValueError, TypeError, ValidationError) as exc:
            reason = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
            warnings.append(f"car {raw_id}: {reason}")
            continue
        cars.append(car)
    return cars, warnings


PHOTO_PARTS = {"exterior": "exteriorImages", "interior": "interiorImages", "engine": "engineImages",
               "tyres": "tyreImages"}  # what a customer may ask for ("engine photo"); damage photos go with "all"


def part_urls(row: dict[str, Any], part: str) -> list[str]:
    """Only the photos of one part of the car (engine room, interior, …), as the dealer's app groups them."""
    value = row.get(PHOTO_PARTS.get(part, ""))
    urls = [img.get("original") for img in value if isinstance(img, dict)] if isinstance(value, list) else []
    return list(dict.fromkeys(u.strip() for u in urls
                              if isinstance(u, str) and u.strip().lower().startswith(("http://", "https://"))))


def gallery_urls(row: dict[str, Any]) -> list[str]:
    """A Carlet gallery row → photo URLs: main image, then exterior, interior, engine, tyre and damage photos.
    Only each image's "original" http(s) URL; videos and every other field (the plate too) are never read."""
    images: list[Any] = [row.get("image")]
    for key in _GALLERY_KEYS:
        value = row.get(key)
        if isinstance(value, list):
            images.extend(value)
    urls = []
    for image in images:
        url = image.get("original") if isinstance(image, dict) else None
        if isinstance(url, str) and url.strip().lower().startswith(("http://", "https://")):
            urls.append(url.strip())
    return list(dict.fromkeys(urls))


class CarletInventoryAdapter(CachedDownload, InventoryAdapter):
    """The whole list is fetched (one call, ~160 KB) and cached (see CachedDownload); filtering is
    local, with the same rules as every other adapter."""

    _source = "Carlet API"

    def __init__(self, base_url: str, aliases: ModelAliases | None = None, *,
                 id_prefix: str = "TC-", showrooms: list[str] | None = None, cache_seconds: float = 300,
                 stale_seconds: float = 3600, retry_after_s: float = RETRY_AFTER_S,
                 http: httpx.Client | None = None, monotonic: Callable[[], float] = time.monotonic,
                 plate_gap_s: float = PLATE_LOOKUP_GAP_S, sleep: Callable[[float], None] = time.sleep) -> None:
        self._base_url = base_url.rstrip("/")
        self.url = self._base_url + LIST_PATH
        # Carlet id → cleaned number plate ("" = the app has none). Looked up once per car in the background
        # refresh, kept in memory only, used only to remove our yard car when the same car is added to the app.
        self._plates: dict[str, str] = {}
        self._plate_gap_s = plate_gap_s
        # Carlet id → the app's own model string (stripped), the search word for that car's photo gallery.
        self._raw_models: dict[str, str] = {}
        # Carlet id → (time fetched, photo URLs). Filled only when a customer asks for more photos of a car.
        self._photos: dict[str, tuple[float, list[str], dict[str, list[str]]]] = {}  # sid → (at, all, by part)
        self._sleep = sleep
        self._aliases = aliases or ModelAliases()
        self._id_prefix = id_prefix
        self._showrooms = list(showrooms or [])
        self._http = http or httpx.Client(timeout=20, follow_redirects=True)
        self._init_cache(cache_seconds=cache_seconds, stale_seconds=stale_seconds, retry_after_s=retry_after_s,
                         monotonic=monotonic)

    def _download(self) -> list[Car]:
        try:
            resp = self._http.get(self.url)
        except httpx.HTTPError as exc:
            raise InventoryError(f"Carlet API request failed: {type(exc).__name__}") from exc  # no URL in logs
        if resp.status_code != 200:
            raise InventoryError(f"Carlet API HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            body = resp.json()
        except ValueError as exc:
            raise InventoryError("Carlet API did not return JSON") from exc
        rows = body.get("data") if isinstance(body, dict) else None
        if not isinstance(rows, list) or (isinstance(body, dict) and body.get("success") is False):
            raise InventoryError(f"unexpected Carlet API response: {str(body)[:200]}")
        cars, warnings = parse_cars(rows, id_prefix=self._id_prefix, showrooms=self._showrooms)
        for warning in warnings:
            log.warning("Carlet stock: %s", warning)
        if not cars:
            raise InventoryError("Carlet API returned no usable cars")
        self._raw_models = {str(r.get("_id") or ""): " ".join(str(r.get("model") or "").split())
                            for r in rows if isinstance(r, dict)}
        return cars

    def get_car_photos(self, car_id: str, part: str | None = None) -> list[str]:
        """Every photo of one available car, main photo first; with `part` ("engine", "interior", "exterior",
        "tyres") only that part's photos (user, 2027-01-01: "engine photo" → the engine room photos). Only called when
        a customer asks for more photos: one small request (cached 6 h per car). On any failure: just the main photo
        (none for a part), not cached."""
        car = self.get_car(car_id)
        if car is None or not car.is_available or not car.source_id:
            return []
        sid = car.source_id
        now = self._monotonic()
        hit = self._photos.get(sid)
        if hit is not None and now - hit[0] < GALLERY_CACHE_S:
            return list(hit[2].get(part, [])) if part else list(hit[1])
        fallback = [] if part else ([car.image_url] if car.image_url else [])
        search = self._raw_models.get(sid) or car.model.strip()
        try:
            resp = self._http.get(self._base_url + GALLERY_PATH, params={"limit": 50, "search": search})
        except httpx.HTTPError as exc:
            log.warning("Carlet photos %s failed for %s: %s", GALLERY_PATH, car.id, type(exc).__name__)
            return fallback
        if resp.status_code != 200:
            log.warning("Carlet photos %s HTTP %d for %s", GALLERY_PATH, resp.status_code, car.id)
            return fallback
        try:
            body = resp.json()
        except ValueError:
            log.warning("Carlet photos %s did not return JSON for %s", GALLERY_PATH, car.id)
            return fallback
        rows = body.get("cars") if isinstance(body, dict) else None
        row = next((r for r in rows if isinstance(r, dict) and str(r.get("_id") or "") == sid), None) \
            if isinstance(rows, list) else None
        if row is None:
            log.warning("Carlet photos %s: %s not in the search result", GALLERY_PATH, car.id)
            return fallback
        urls = gallery_urls(row)
        if not urls:
            return fallback  # nothing usable: don't keep an empty list for 6 h
        parts = {name: part_urls(row, name) for name in PHOTO_PARTS}
        self._photos = {**{k: v for k, v in self._photos.items() if now - v[0] < GALLERY_CACHE_S},
                        sid: (now, urls, parts)}
        return list(parts.get(part, [])) if part else list(urls)

    def refresh(self) -> None:
        """Background job only (never inside a customer's reply): new list, then the plates of new cars."""
        super().refresh()
        self._fill_plates()

    def plates_by_source(self) -> dict[str, str]:
        """Carlet id → cleaned plate, for the STAFF dashboard only (never the bot or customers); no download here."""
        return {sid: p for sid, p in self._plates.items() if p}

    def listed_plates(self) -> set[str]:
        """Plates of every car in the app's list (any status), from the last copy; no download here."""
        ids = {c.source_id for c in self._cars.values()}
        return {plate for sid, plate in self._plates.items() if plate and sid in ids}

    def _fill_plates(self) -> None:
        # Customer searches read self._plates from other threads (listed_plates), so the new map is built apart
        # and swapped in once at the end: a dict is never changed while someone loops over it.
        ids = {c.source_id for c in self._cars.values() if c.source_id}
        plates = {sid: p for sid, p in self._plates.items() if sid in ids}  # forget cars that left the list
        missing = [sid for sid in ids if sid not in plates]
        try:
            self._look_up_plates(missing, plates)
        finally:
            self._plates = plates
        if missing:
            log.info("Carlet plates: %d known, %d looked up now", sum(1 for p in plates.values() if p), len(missing))

    def _look_up_plates(self, missing: list[str], plates: dict[str, str]) -> None:
        for n, sid in enumerate(missing):
            if n:
                self._sleep(self._plate_gap_s)
            try:
                resp = self._http.get(self._base_url + DETAILS_PATH.format(id=sid))
            except httpx.HTTPError:
                break  # the rest is tried at the next refresh
            if resp.status_code == 404:
                plates[sid] = ""
                continue
            if resp.status_code != 200:
                break  # busy (429) or down: try again next time
            try:
                data = resp.json().get("data")
            except (ValueError, AttributeError):
                data = None
            plates[sid] = clean_plate(data.get("regNumber")) if isinstance(data, dict) else ""  # "" = no plate

    def find_car_by_plate(self, plate: str) -> Car | None:
        """A customer asked by number plate (user, 2026-12-30): matched against the plates the background refresh
        already read, so a car whose plate isn't looked up yet is simply not found."""
        key = clean_plate(plate)
        sid = next((s for s, p in self._plates.items() if p and p == key), None) if key else None
        if not sid:
            return None
        return next((c for c in self._load().values() if c.source_id == sid), None)

    def find_cars_by_plate_end(self, digits: str) -> list[Car]:
        """'0041 vandi' (user, 2027-01-01): every available car whose plate ends with these digits."""
        digits = "".join(ch for ch in str(digits) if ch.isdigit())
        if not 3 <= len(digits) <= 4:
            return []
        sids = {sid for sid, p in self._plates.items() if p and p.endswith(digits.zfill(4))}
        return [c for c in self._load().values() if c.source_id in sids and c.is_available]

    def search_cars(self, query: CarQuery) -> list[Car]:
        return apply_query(self._load().values(), query, self._aliases)

    def list_all_cars(self) -> list[Car]:
        return [car for car in self._load().values() if car.is_available]

    def get_car(self, car_id: str) -> Car | None:
        cars = self._load()
        key = car_id.strip().upper()
        return cars.get(key) or next((c for c in cars.values() if c.source_id == car_id.strip()), None)
