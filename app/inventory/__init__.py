"""Inventory adapters. build_inventory_adapter() picks one from a client's config."""

from __future__ import annotations

from app.core.client_config import ClientConfig
from app.inventory.aliases import ModelAliases
from app.inventory.base import Car, CarQuery, InventoryAdapter, InventoryError
from app.inventory.carlet_adapter import CarletInventoryAdapter
from app.inventory.composite_adapter import CompositeInventoryAdapter, yard_car_to_car
from app.inventory.mock_adapter import MockInventoryAdapter
from app.inventory.real_adapter import RealInventoryAdapter
from app.inventory.sheet_adapter import GoogleSheetInventoryAdapter, sheet_csv_url

__all__ = [
    "Car",
    "GoogleSheetInventoryAdapter",
    "CarQuery",
    "CarletInventoryAdapter",
    "CompositeInventoryAdapter",
    "InventoryAdapter",
    "InventoryError",
    "MockInventoryAdapter",
    "ModelAliases",
    "RealInventoryAdapter",
    "build_inventory_adapter",
    "yard_car_to_car",
]


def build_inventory_adapter(config: ClientConfig, repo=None) -> InventoryAdapter:
    options = config.inventory.options
    aliases = ModelAliases(config.business_rules.model_aliases)
    if config.inventory.adapter == "mock":
        path = config.config_dir / options.get("path", "inventory_mock.json")
        base: InventoryAdapter = MockInventoryAdapter.from_file(path, aliases)
    elif config.inventory.adapter == "google_sheet":
        sheet_id = options.get("sheet_id")
        if not sheet_id:
            raise InventoryError("inventory.adapter is google_sheet but no sheet_id is set")
        base = GoogleSheetInventoryAdapter(sheet_csv_url(sheet_id, options.get("gid")), aliases,
                                           cache_seconds=float(options.get("cache_seconds", 300)),
                                           columns=options.get("columns") or {})
    elif config.inventory.adapter == "carlet":
        base_url = options.get("base_url")
        if not base_url:
            raise InventoryError("inventory.adapter is carlet but no base_url is set (TRUECHOICE_CARLET_URL)")
        base = CarletInventoryAdapter(base_url, aliases,
                                      id_prefix=options.get("id_prefix", "TC-"),
                                      showrooms=options.get("showrooms") or [],
                                      cache_seconds=float(options.get("cache_seconds", 300)))
    else:
        base = RealInventoryAdapter(options)
    if repo is not None:
        return CompositeInventoryAdapter(base, repo, config.client_id, aliases)
    return base
