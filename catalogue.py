"""Read the fixed catalogue without forwarding vendor-supplied prose."""

import json
import math
from hashlib import sha256
from pathlib import Path
from typing import Literal
from urllib.request import urlopen
from zipfile import ZipFile

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
DIGEST = "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f"
CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.209),
    "Hyderabad": (17.385, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
ALLERGENS = {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}


def read(name):
    p = Path("data/twiggy.zip")
    p.parent.mkdir(exist_ok=True)
    if not p.exists():
        p.write_bytes(urlopen(URL, timeout=45).read())
    if sha256(p.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Unexpected catalogue version")
    with ZipFile(p) as z:
        return json.loads(z.read("twiggy_genie_v1/" + name + ".json"))


restaurants = {
    r["id"]: {k: v for k, v in r.items() if k != "description"}
    for r in read("restaurants")
}
dishes = {d["id"]: d for d in read("dishes")}


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = Field(default_factory=list, max_length=12)
    budget: int = Field(default=500, ge=1, le=100000)
    address: str = Field(default="City centre", min_length=1, max_length=160)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def valid_city(cls, v):
        v = v.strip().title()
        if v == "Bangalore":
            v = "Bengaluru"
        if v not in CENTRES:
            raise ValueError("Unsupported city")
        return v

    @field_validator("allergens")
    @classmethod
    def known(cls, vs):
        aliases = {
            "milk": "dairy",
            "peanuts": "peanut",
            "tree_nuts": "tree_nut",
            "eggs": "egg",
            "soya": "soy",
        }
        ls = [v.strip().lower().replace(" ", "_") for v in vs]
        cleaned = {aliases.get(v, v) for v in ls}
        if cleaned - ALLERGENS:
            raise ValueError(
                "Unsupported allergen. Please check the seven catalogue tags."
            )
        return sorted(cleaned)

    @model_validator(mode="after")
    def coordinate_pair(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Provide both coordinates")
        return self


def check(p, d):
    r = restaurants[d["restaurant_id"]]
    if p.city != r["city"]:
        return "Outside your delivery city"
    if not r["is_open"]:
        return "Restaurant is closed"
    if set(d["allergens"]) & set(p.allergens):
        return "Allergen conflict"
    if p.diet == "jain" and not d["jain_friendly"]:
        return "Not Jain friendly"
    if p.diet in ("jain", "veg") and d["veg_type"] != "veg":
        return "Vegetarian restriction"
    if p.diet == "eggetarian" and d["veg_type"] == "nonveg":
        return "Eggetarian restriction"
    return None


def eta(p, d):
    r = restaurants[d["restaurant_id"]]
    lat, lng = CENTRES[p.city] if p.lat is None else (p.lat, p.lng)
    a, b, c, e = map(math.radians, [lat, lng, r["lat"], r["lng"]])
    h = (
        math.sin((c - a) / 2) ** 2
        + math.cos(a) * math.cos(c) * math.sin((e - b) / 2) ** 2
    )
    km = 12742 * math.asin(math.sqrt(min(h, 1)))
    return d["prep_minutes"] + math.ceil(km * 60 / 24)
