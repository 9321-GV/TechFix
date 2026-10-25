"""OpenStreetMap geocoding and Overpass search for nearby repair shops."""

import logging
import threading
import time
from urllib.parse import urlencode

import httpx
from pydantic import ValidationError

from app.models.repair_shops import (
    RepairShop,
    RepairShopCoordinates,
    RepairShopSearchResponse,
)

_logger = logging.getLogger("techfix.repair_shops")
_NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
_USER_AGENT = "TechFix/0.1 (OpenStreetMap repair-shop lookup)"
_REQUEST_TIMEOUT_SECONDS = 20.0
_DEFAULT_RADIUS_METERS = 5000
_MAX_RADIUS_METERS = 20_000
_NOMINATIM_LOCK = threading.Lock()
_NOMINATIM_LAST_REQUEST = 0.0


class RepairShopLocationError(Exception):
    """Raised when a PIN code cannot identify a valid search area."""


class RepairShopProviderError(Exception):
    """Raised when a public OpenStreetMap service cannot complete a search."""


def google_maps_search_url(query: str) -> str:
    """Create a Google Maps search link; this does not verify a business listing."""
    return "https://www.google.com/maps/search/?" + urlencode({"api": "1", "query": query})


class RepairShopService:
    """Search OpenStreetMap repair records without paid API credentials."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(
            timeout=_REQUEST_TIMEOUT_SECONDS,
            headers={"User-Agent": _USER_AGENT},
        )
        self._owns_client = client is None

    def search(
        self,
        session_id: str,
        radius_meters: int = _DEFAULT_RADIUS_METERS,
        latitude: float | None = None,
        longitude: float | None = None,
        pin_code: str | None = None,
    ) -> RepairShopSearchResponse:
        if (latitude is None) != (longitude is None):
            raise RepairShopLocationError("Location coordinates are incomplete.")
        if latitude is not None and longitude is not None:
            center = RepairShopCoordinates(latitude=latitude, longitude=longitude)
            search_label = f"{latitude:.5f}, {longitude:.5f}"
        elif pin_code is not None:
            if not _valid_indian_pin(pin_code):
                raise RepairShopLocationError("Enter a valid six-digit Indian PIN code.")
            center = self._geocode_pin(pin_code)
            search_label = pin_code
        else:
            raise RepairShopLocationError("Choose a location before searching.")

        shops = self._search_overpass(center, min(radius_meters, _MAX_RADIUS_METERS))
        return RepairShopSearchResponse(
            session_id=session_id,
            radius_meters=min(radius_meters, _MAX_RADIUS_METERS),
            search_center=center,
            shops=shops,
            fallback_search_url=google_maps_search_url(
                f"computer laptop repair shops near {search_label}"
            ),
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "RepairShopService":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def _geocode_pin(self, pin_code: str) -> RepairShopCoordinates:
        _respect_nominatim_rate_limit()
        try:
            response = self._client.get(
                _NOMINATIM_URL,
                params={
                    "postalcode": pin_code,
                    "country": "India",
                    "format": "jsonv2",
                    "limit": 1,
                },
            )
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, list) or not data:
                raise RepairShopLocationError(
                    "That PIN code could not be found. Check it and try again."
                )
            return RepairShopCoordinates(
                latitude=float(data[0]["lat"]),
                longitude=float(data[0]["lon"]),
            )
        except RepairShopLocationError:
            raise
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as error:
            _logger.warning("OpenStreetMap PIN geocoding failed: %s", type(error).__name__)
            raise RepairShopProviderError from error

    def _search_overpass(
        self,
        center: RepairShopCoordinates,
        radius_meters: int,
    ) -> list[RepairShop]:
        query = f"""
[out:json][timeout:15];
(
  node(around:{radius_meters},{center.latitude},{center.longitude})["craft"="electronics_repair"];
  way(around:{radius_meters},{center.latitude},{center.longitude})["craft"="electronics_repair"];
  relation(around:{radius_meters},{center.latitude},{center.longitude})["craft"="electronics_repair"];
  node(around:{radius_meters},{center.latitude},{center.longitude})["service:computer:repair"="yes"];
  way(around:{radius_meters},{center.latitude},{center.longitude})["service:computer:repair"="yes"];
  relation(around:{radius_meters},{center.latitude},{center.longitude})["service:computer:repair"="yes"];
);
out center tags;
"""
        try:
            response = self._client.post(_OVERPASS_URL, data={"data": query})
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("elements"), list):
                raise RepairShopProviderError
        except (httpx.HTTPError, ValueError) as error:
            _logger.warning("OpenStreetMap Overpass search failed: %s", type(error).__name__)
            raise RepairShopProviderError from error

        shops: list[RepairShop] = []
        seen: set[str] = set()
        for element in data["elements"]:
            if not isinstance(element, dict):
                continue
            tags = element.get("tags")
            if not isinstance(tags, dict):
                continue
            name = tags.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            element_id = f"{element.get('type', 'osm')}/{element.get('id', '')}"
            if element_id in seen:
                continue
            seen.add(element_id)
            address = _address_from_tags(tags)
            phone = tags.get("phone") or tags.get("contact:phone")
            point = element.get("center", element)
            coordinates = None
            if isinstance(point, dict):
                try:
                    coordinates = RepairShopCoordinates(
                        latitude=point["lat"], longitude=point["lon"]
                    )
                except (KeyError, ValidationError):
                    pass
            try:
                shops.append(
                    RepairShop(
                        place_id=element_id,
                        name=name.strip(),
                        address=address,
                        phone_number=phone.strip() if isinstance(phone, str) and phone.strip() else None,
                        coordinates=coordinates,
                    )
                )
            except ValidationError:
                continue
        return shops


def _valid_indian_pin(value: str) -> bool:
    return len(value) == 6 and value.isascii() and value.isdigit() and value[0] != "0"


def _respect_nominatim_rate_limit() -> None:
    """Keep this process within Nominatim's public one-request-per-second limit."""
    global _NOMINATIM_LAST_REQUEST
    with _NOMINATIM_LOCK:
        wait_seconds = 1.0 - (time.monotonic() - _NOMINATIM_LAST_REQUEST)
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        _NOMINATIM_LAST_REQUEST = time.monotonic()


def _address_from_tags(tags: dict[str, object]) -> str | None:
    street = " ".join(
        str(value).strip()
        for key in ("addr:housenumber", "addr:street")
        if isinstance((value := tags.get(key)), str) and value.strip()
    )
    locality = ", ".join(
        str(value).strip()
        for key in ("addr:suburb", "addr:city", "addr:state", "addr:postcode")
        if isinstance((value := tags.get(key)), str) and value.strip()
    )
    address = ", ".join(part for part in (street, locality) if part)
    return address or None
