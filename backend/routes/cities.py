import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from backend.us_cities import US_CITIES, search_cities, calculate_distance

logger = logging.getLogger("gigsfill.cities")
router = APIRouter()

# city+state -> (lat, lon), so a geoip hit can be turned into coordinates
# without scanning 30k rows on every keystroke.
_COORDS = {(c["city"].lower(), (c.get("state") or "").upper()): (c["lat"], c["lon"])
           for c in US_CITIES}


def _caller_coords(request):
    """Where the person typing appears to be, or None.

    Used only to ORDER matches, never to filter them: a touring artist
    searching a city two states away still gets it, just not first.
    """
    try:
        xff = request.headers.get("x-forwarded-for") if request is not None else None
        ip = (xff.split(",")[0].strip() if xff
              else (request.client.host if getattr(request, "client", None) else ""))
        if not ip:
            return None
        from backend.services import geoip
        if not geoip.available():
            return None
        g = geoip.lookup(ip) or {}
        # A datacenter address is where a VPN, proxy or crawler terminates,
        # not where the person is. Ranking by it is worse than not ranking at
        # all: this server resolves to Santa Clara, CA, which put *Nashville,
        # Kansas* at the top of a search for Nashville -- nearest to the wrong
        # place rather than merely unsorted. Fall back to no ordering instead.
        if g.get("is_datacenter"):
            return None
        key = ((g.get("city") or "").lower(), (g.get("region") or "").upper())
        if not key[0] or not key[1]:
            return None
        return _COORDS.get(key)
    except Exception as e:
        logger.debug(f"city search: could not place the caller ({e})")
        return None


@router.get("/api/cities/search")
def search_cities_endpoint(request: Request, q: str = "", limit: int = 10):
    """Search cities by name, nearest to the caller first.

    2026-10-14: a visitor in Nashville, Tennessee typed "Nashville" and the
    first suggestion was Nashville, Arkansas. See search_cities for the two
    faults behind that.
    """
    if not q:
        return []
    return search_cities(q, limit, near=_caller_coords(request))

@router.get("/api/cities/all")
def get_all_cities():
    """Get all cities - cached for 24 hours"""
    return JSONResponse(
        content=US_CITIES,
        headers={"Cache-Control": "public, max-age=86400"}
    )

@router.get("/api/cities/distance")
def calculate_distance_endpoint(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float
):
    """Calculate distance between two coordinates"""
    distance = calculate_distance(lat1, lon1, lat2, lon2)
    return {"distance_miles": round(distance, 2)}
