"""Validated results for an OpenStreetMap repair-shop search."""

from pydantic import BaseModel, Field


class RepairShopCoordinates(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class RepairShop(BaseModel):
    place_id: str
    name: str
    address: str | None = None
    phone_number: str | None = None
    coordinates: RepairShopCoordinates | None = None


class RepairShopSearchResponse(BaseModel):
    session_id: str
    radius_meters: int
    search_center: RepairShopCoordinates | None = None
    shops: list[RepairShop] = Field(default_factory=list)
    fallback_search_url: str
