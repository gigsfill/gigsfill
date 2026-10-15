"""A repeated city name must resolve to the one the searcher means.

2026-10-14: a visitor in Nashville, Tennessee searched "Nashville" and the
first suggestion was Nashville, Arkansas — population 4,600 against 690,000.
Two faults, both covered here.
"""
from backend.us_cities import search_cities

NASHVILLE_TN = (36.1715, -86.7843)
COLUMBUS_OH = (39.9862, -82.9850)


def test_nearest_match_comes_first():
    """The whole point: rank by where the person asking actually is."""
    top = search_cities("nashville", 5, near=NASHVILLE_TN)[0]
    assert (top["city"], top["state"]) == ("Nashville", "TN"), top

    top = search_cities("columbus", 5, near=COLUMBUS_OH)[0]
    assert (top["city"], top["state"]) == ("Columbus", "OH"), top


# Where each of these actually is, so the test asks the question a real
# user asks: "I am HERE, I typed my own city, is it in the dropdown?"
HOME = {
    ("columbus", "OH"):    (39.9862, -82.9850),
    ("springfield", "MO"): (37.2089, -93.2923),
    ("franklin", "TN"):    (35.9251, -86.8689),
    ("madison", "WI"):     (43.0731, -89.4012),
}


def test_a_resident_finds_their_own_city_in_the_first_ten():
    """The limit the endpoint actually uses is 10, and the original returned
    as soon as it had ten startsWith hits — in alphabetical-by-state order.
    Measured on that code, Columbus OH (population 900,000), Springfield MO,
    Franklin TN and Madison WI were all absent from their own searches. This
    list is what the signup form validates a venue's city against, so a venue
    owner in Columbus could not finish signing up.
    """
    for (name, state), coords in HOME.items():
        hits = search_cities(name, 10, near=coords)
        assert any(h["state"] == state and h["city"].lower() == name for h in hits), (
            f"{name.title()}, {state} is not in the first 10 results for a "
            f"searcher who lives there: {[(h['city'], h['state']) for h in hits]}")


def test_exact_name_beats_a_longer_one():
    """"Nashville" must not be outranked by "Nashville-Davidson"."""
    top = search_cities("nashville", 3, near=NASHVILLE_TN)[0]
    assert top["city"] == "Nashville", top


def test_ranking_is_stable_without_a_location():
    """No geo (VPN, datacenter, a miss) must still return results, in a
    deterministic order, rather than raising or returning nothing."""
    a = search_cities("springfield", 5, near=None)
    b = search_cities("springfield", 5, near=None)
    assert a and a == b


def test_distance_does_not_filter_anything_out():
    """A touring artist searching two states away still finds the city."""
    hits = search_cities("portland", 500, near=NASHVILLE_TN)
    assert any(h["state"] == "OR" for h in hits), "Portland OR vanished for a TN caller"
