"""Resolve a visitor's address to a coarse location and network — and then
forget the address.

**The privacy contract.** The raw IP is a function argument and nothing
else. It is never returned, never logged and never written to a column; the
caller stores only what comes back here — a city, a region, a country and
the owning network. `public_activity` keeps its salted one-way hash for
counting unique visitors and gains no way to reverse it. That is the whole
reason this is a lookup at ingest rather than a stored address resolved
later.

**Why a local database.** DB-IP's City Lite and ASN Lite are plain `.mmdb`
files, so a lookup is a memory-mapped read in microseconds with no outbound
request — nothing about a visitor is sent to a third party, which an API
like ipinfo.io could not promise, and the tracking endpoint stays
fire-and-forget fast. They are CC-BY licensed and need no account. They are
**not** in git (131 MB of third-party binaries); `data/geoip/` is ignored
and the files are refreshed from `download.db-ip.com/free/`.

**Accuracy, honestly.** City-level IP geolocation is a good guess, not a
fact. It is usually right about the metro area and routinely wrong about
the suburb; a mobile visitor can resolve to the carrier's gateway a county
away, and a VPN resolves to wherever the exit node is. Callers should
present it as approximate. The country is close to reliable; the city is
not.

**What the ASN half is actually for.** Spotting traffic that is not a
person. A Facebook forward proxy fetched the homepage on 2026-10-09
presenting an ordinary Chrome user-agent, passed the user-agent bot filter
and showed up as a visitor. Its network says `Facebook, Inc.`, which is the
only signal that gives it away.
"""

import os
import re
import threading

CITY_DB = os.environ.get("GIGSFILL_GEOIP_CITY", "/opt/gigsfill/data/geoip/city.mmdb")
ASN_DB = os.environ.get("GIGSFILL_GEOIP_ASN", "/opt/gigsfill/data/geoip/asn.mmdb")

EMPTY = {"city": None, "region": None, "country": None,
         "country_code": None, "org": None, "is_datacenter": False}

# DB-IP City Lite names subdivisions in full ("California") with no ISO
# code. The rest of the site shows "Santa Monica, CA", so these are folded
# to the same shape rather than introducing a second convention.
_STATE_ABBR = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI",
    "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME",
    "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
    "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
    "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH",
    "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX",
    "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY", "puerto rico": "PR",
}

# Networks that serve machines, not households. A hit from one of these is a
# crawler, a preview fetcher or someone on a VPN — never a venue owner
# browsing from the bar. Matched on the ASN organisation name, which is the
# only hosting signal the Lite database carries.
_DATACENTER_RE = re.compile(
    r"\b(amazon|aws|google llc|google cloud|microsoft|azure|facebook|meta platforms|"
    r"cloudflare|digitalocean|linode|akamai|fastly|hetzner|ovh|vultr|scaleway|"
    r"oracle cloud|alibaba|tencent|leaseweb|choopa|contabo|rackspace|"
    r"censys|shodan|palo alto networks|datacamp|m247|packethub|"
    # Seen in real traffic on 2026-10-19/20 and not matched by the list
    # above. All hosting, none of them an ISP a person browses from.
    r"logicweb|carinet|colocrossing|quadranet|psychz|zenlayer|hostwinds|"
    r"ionos|digital ocean)\b",
    re.I,
)

_lock = threading.Lock()
_readers = {}
_unavailable = set()


def _reader(path):
    """The open database, or None if it isn't there.

    A missing or unreadable file degrades to "no location" rather than
    raising: tracking is fire-and-forget and must never cost a page view.
    The failure is remembered so a missing file is not re-opened on every
    single event.
    """
    if path in _unavailable:
        return None
    reader = _readers.get(path)
    if reader is not None:
        return reader
    with _lock:
        if path in _unavailable:
            return None
        if path in _readers:
            return _readers[path]
        try:
            import maxminddb
            _readers[path] = maxminddb.open_database(path)
        except Exception:
            _unavailable.add(path)
            return None
        return _readers[path]


def available():
    """True when at least the city database is loadable."""
    return _reader(CITY_DB) is not None


def _name(node):
    if isinstance(node, dict):
        names = node.get("names")
        if isinstance(names, dict):
            return names.get("en") or None
    return None


def _region(record):
    subs = record.get("subdivisions")
    if not isinstance(subs, list) or not subs:
        return None
    # The first subdivision is the broadest (state before county).
    full = _name(subs[0])
    if not full:
        return None
    return _STATE_ABBR.get(full.strip().lower(), full)


def is_datacenter(org):
    return bool(org and _DATACENTER_RE.search(org))


def lookup(ip, city_reader=None, asn_reader=None):
    """Coarse location + network for an address. Never returns the address.

    Private, loopback and unroutable addresses simply miss in the database
    and come back empty, so there is no special-casing for them here.
    """
    if not ip or not str(ip).strip():
        return dict(EMPTY)

    out = dict(EMPTY)
    city_db = city_reader if city_reader is not None else _reader(CITY_DB)
    asn_db = asn_reader if asn_reader is not None else _reader(ASN_DB)

    if city_db is not None:
        try:
            record = city_db.get(str(ip).strip())
        except (ValueError, TypeError):
            record = None     # not a parseable address
        except Exception:
            record = None
        if isinstance(record, dict):
            out["city"] = _name(record.get("city"))
            out["region"] = _region(record)
            country = record.get("country")
            out["country"] = _name(country)
            if isinstance(country, dict):
                out["country_code"] = country.get("iso_code") or None
            # record["location"] holds a lat/long. It is deliberately not
            # read: a coordinate is a sharper claim about a person than
            # anything else this file touches, and nothing needs it.

    if asn_db is not None:
        try:
            record = asn_db.get(str(ip).strip())
        except (ValueError, TypeError):
            record = None
        except Exception:
            record = None
        if isinstance(record, dict):
            out["org"] = record.get("autonomous_system_organization") or None

    out["is_datacenter"] = is_datacenter(out["org"])
    return out


def place(result):
    """'Santa Monica, CA' / 'London, GB' / None — one readable line."""
    if not result:
        return None
    city = (result.get("city") or "").strip()
    region = (result.get("region") or "").strip()
    code = (result.get("country_code") or "").strip()
    if city and region:
        base = f"{city}, {region}"
    elif city:
        base = city
    elif region:
        base = region
    else:
        return (result.get("country") or None)
    # A US reader reads "Santa Monica, CA" without being told the country;
    # anywhere else, the country is the part that matters.
    if code and code != "US":
        base += f", {code}"
    return base
