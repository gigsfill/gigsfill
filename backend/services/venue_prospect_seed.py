"""The starting list of venues worth signing up, and the loader that plants it.

Compiled 2026-10-10 from the Conejo Valley Guide's live-music and nightlife
listing, the Ventura County jazz calendar and local event calendars. Every
venue here has already told the world it books live music and which nights —
which is the whole point. A venue that publishes "live music every Saturday"
has pre-qualified itself twice over: it books, and it cares enough to say so.

`nights` is the most useful field on the row. It says which night is already
somebody else's and which is open, before anyone walks in the door.

`tier` is drive time from Thousand Oaks, because the list is worked
nearest-first: a venue you can get to in fifteen minutes is worth more than a
better one an hour away when the job is a first handshake.

`fit='low'` marks the rooms that book through agencies rather than a manager
with a phone. They're kept on the list so nobody re-researches them in three
months and reaches the same dead end.

Seeded once, on an empty table. After that the rows are John's — edits,
statuses and notes survive every restart, and nothing here overwrites them.
"""

TIERS = [
    ("cv", "Conejo Valley", "0–20 min"),
    ("sm", "Simi & Moorpark", "20–35 min"),
    ("vc", "Ventura County", "35–60 min"),
]

# (tier, name, city, address, nights, fit)
SEED = [
    # ── Conejo Valley ────────────────────────────────────────────────────
    ("cv", "Breakers Sports Bar & Grill", "Thousand Oaks", "398 N. Moorpark Rd",
     "Live music Fri 9pm–close; live band + karaoke Sat 8:30–11:30; comedy Thu", ""),
    ("cv", "Crown and Anchor", "Thousand Oaks", "2891 E. Thousand Oaks Blvd",
     "Live music on the patio Fri/Sat nights, Sun afternoons", ""),
    ("cv", "Pedals & Pints Brewing Co.", "Thousand Oaks", "The Oaks mall, east lot",
     "Live music every Saturday night", ""),
    ("cv", "Tarantula Hill Brewing Co.", "Thousand Oaks", "244 Thousand Oaks Blvd",
     "Live music and events", ""),
    ("cv", "The Original Pizza Cookery", "Thousand Oaks", "75 W. Thousand Oaks Blvd",
     "Live music most Fri/Sat nights", ""),
    ("cv", "Sunland Vintage Winery", "Thousand Oaks", "1321 E. Thousand Oaks Blvd #108",
     "Live music Thursday and Friday nights", ""),
    ("cv", "PJ's Sports Pub", "Thousand Oaks", "417 E. Avenida De Los Arboles",
     "Karaoke nights and live music", ""),
    ("cv", "Sunset Terrace Restaurant & Lounge", "Thousand Oaks", "Janss Marketplace",
     "Live music and dancing", ""),
    ("cv", "The Tipsy Goat", "Thousand Oaks", "159 E. Thousand Oaks Blvd",
     "Karaoke; DJ and dancing Saturday nights", ""),
    ("cv", "Sette Sorelle", "Thousand Oaks", "Thousand Oaks",
     "Jazz Wednesday evenings", ""),
    ("cv", "Cajun Crab Shack", "Thousand Oaks", "1074 E. Avenida De Los Arboles",
     "New sports bar — schedule not published yet", ""),
    ("cv", "Azar's Sports Bar", "Newbury Park", "2215 Michael Dr",
     "Live music Saturday nights; karaoke Tue and Fri", ""),
    ("cv", "Mikey's Restaurant", "Newbury Park", "579 N. Ventu Park Rd",
     "Karaoke, live music and comedy on select nights", ""),
    ("cv", "Naughty Pine Brewing Co.", "Westlake Village", "766 Lakefield Dr, Ste A",
     "Live music and trivia most nights", ""),
    ("cv", "Wolfe Canyon Taphouse", "Westlake Village", "31125 Via Colinas, Ste 907",
     "Live music, comedy and bingo nights", ""),
    ("cv", "NABU Wines", "Westlake Village", "2649 Townsgate Rd, Ste 200",
     "Live music select Fri/Sat; trivia Thursdays", ""),
    ("cv", "Figueroa Mountain Brewing Co.", "Westlake Village", "30770 Russell Ranch Rd",
     "Live music on the brew deck", ""),
    ("cv", "The Stonehaus Winery", "Westlake Village", "Westlake Village",
     "Latin jazz and flamenco, several times a week", ""),
    ("cv", "Louie's at the Westlake Village Inn", "Westlake Village", "32001 Agoura Rd",
     "Bar and nightclub, Wed through Sat nights", ""),
    ("cv", "Prosperous Penny", "Westlake Village", "Four Seasons Hotel",
     "Live jazz Tuesday and Thursday, 8–10pm", ""),
    ("cv", "Nonna Italian Restaurant", "Westlake Village", "Westlake Village",
     "Saturday evenings", ""),
    ("cv", "Club Louie's", "Westlake Village", "Westlake Village",
     "Sunday performances", ""),
    ("cv", "Cornell Wine", "Agoura Hills", "Agoura Hills",
     "Live music Friday; comedy Saturday", ""),
    ("cv", "Sagebrush Cantina", "Calabasas", "23527 Calabasas Rd",
     "Karaoke Thu; live music and dancing Fri/Sat; music Sun afternoons", ""),
    ("cv", "The Canyon Club", "Agoura Hills", "Whizin Market Square",
     "Touring rock, tribute and comedy acts", "low"),

    # ── Simi Valley & Moorpark ───────────────────────────────────────────
    ("sm", "Rock & Roll Pizza at Harley's Valley Bowl", "Simi Valley", "5255 Cochran St",
     "Live music Fri/Sat; reggae Sun; karaoke Tue; comedy many Weds", ""),
    ("sm", "Arena Sports Grill", "Simi Valley", "999 Enchanted Way",
     "Live music and dancing", ""),
    ("sm", "Chuy's Mesquite Broiler Simi West", "Simi Valley", "1397 E. Los Angeles Ave",
     "Live music various nights", ""),
    ("sm", "Nectar of the Dogs Winery", "Simi Valley", "Simi Valley",
     "Sunday performances", ""),
    ("sm", "Lucky Fool's Pub", "Moorpark", "75 E. High St",
     "Live music several nights a week; trivia Sundays", ""),
    ("sm", "Lucas Sellers Winery", "Moorpark", "330 Zachary St, The Alley",
     "Live music most Saturdays, 6–9pm", ""),
    ("sm", "Carrara's Pastries & Italian Eatery", "Moorpark", "Moorpark",
     "Fri and Sat evenings from 5:30pm", ""),

    # ── Ventura County ───────────────────────────────────────────────────
    ("vc", "Leashless Brewing", "Ventura", "585 E. Thompson Blvd",
     "Live music most Thursdays through Sundays", ""),
    ("vc", "The Grape House of Jazz & Spirits", "Ventura", "2351 E. Main St",
     "Live jazz Tue–Sun; Tuesday jazz jam", ""),
    ("vc", "Gibson's Neighborhood Bar", "Ventura", "454 E. Main St",
     "Live music, open mic, karaoke and DJs", ""),
    ("vc", "The Garage", "Ventura", "1091 Scandia Ave",
     "Live music Fri/Sat nights", ""),
    ("vc", "Keynote Lounge", "Ventura", "10245 Telephone Rd",
     "Live music Fri/Sat nights", ""),
    ("vc", "O'Leary's Tavern", "Ventura", "6555 Telephone Rd, Ste 7",
     "Karaoke and live music", ""),
    ("vc", "The Saloon", "Ventura", "456 E. Main St", "Live music", ""),
    ("vc", "Prime Steakhouse", "Ventura", "2009 E. Thompson Blvd",
     "Music Tuesday and Thursday evenings", ""),
    ("vc", "Margarita Villa", "Ventura", "1567 Spinnaker Dr, Harbor Village",
     "Live music Friday through Sunday", ""),
    ("vc", "Winchester's Grill & Saloon", "Ventura", "Ventura",
     "Live music Sat and Sun, 2–5pm", ""),
    ("vc", "Four Brix Winery", "Ventura", "2290 Eastman Ave, Ste 109",
     "Live music every Sat and Sun, 1–3:30pm", ""),
    ("vc", "Cafe Fiore", "Ventura", "Ventura", "Wednesday performances", ""),
    ("vc", "Sans Souci", "Ventura", "Ventura", "Saturday afternoons", ""),
    ("vc", "The Cave", "Ventura", "Ventura", "Saturday evenings", ""),
    ("vc", "Vaquero y Mar", "Ventura", "Ventura", "Wednesday jam sessions", ""),
    ("vc", "Bombay Bar & Grill", "Ventura", "143 S. California St",
     "DJ and dancing at weekends", ""),
    ("vc", "Ventura Music Hall", "Ventura", "1888 E. Thompson Blvd",
     "Local and touring acts", "low"),
    ("vc", "The Manhattan of Camarillo", "Camarillo", "5800 Santa Rosa Rd, Ste 140",
     "Live music and dancing Thu–Sun; trivia Thursdays", ""),
    ("vc", "Onyx Bistro", "Camarillo", "2390 Las Posas Rd",
     "Live music Fri/Sat, 5:30–8:30pm", ""),
    ("vc", "Ric's Restaurant", "Camarillo", "2500 Las Posas Rd",
     "Live music Sunday afternoons", ""),
    ("vc", "Harley's Camarillo Bowl", "Camarillo", "Camarillo",
     "Live music most Saturdays", ""),
    ("vc", "American Pie Coffee House", "Camarillo", "Camarillo",
     "Jazz Friday and Saturday", ""),
    ("vc", "The Amendment Speakeasy Bar", "Camarillo", "Camarillo",
     "Sunday performances", ""),
    ("vc", "El Rey Cantina", "Camarillo", "2302 Ventura Blvd",
     "Occasional live music", ""),
    ("vc", "The Lookout Bar & Grill", "Oxnard", "2800 Harbor Blvd, Channel Islands",
     "Live music on designated days; open mic Mondays", ""),
    ("vc", "Copper Blues Rock Pub & Kitchen", "Oxnard", "The Collection at RiverPark",
     "Live music Saturday nights", ""),
    ("vc", "The Shores Restaurant", "Oxnard", "1031 S. Harbor Blvd",
     "Karaoke Thursdays; live music at weekends", ""),
    ("vc", "Portola Italian Kitchen", "Oxnard", "Oxnard",
     "Friday afternoons from 5:15pm", ""),
    ("vc", "Sam's Place", "Ojai", "308 E. Ojai Ave",
     "Live music Wed–Sun, 8–10pm", ""),
    ("vc", "The Ojai Deer Lodge", "Ojai", "2261 Maricopa Hwy",
     "Local entertainers up to five nights a week", ""),
    ("vc", "Ojai Pub", "Ojai", "914 E. Ojai Ave",
     "Open mic Sun; karaoke Tue; trivia Thu; live music", ""),
    ("vc", "Ojai Valley Brewery", "Ojai", "Ojai",
     "Saturday and Sunday performances", ""),
    ("vc", "Enzo's Italian Restaurant", "Santa Paula", "Glen Tavern Inn, 134 N. Mill St",
     "Live entertainment at weekends", ""),
    ("vc", "Santa Paula Cellars", "Santa Paula", "Santa Paula",
     "Friday evenings", ""),
]


# Researched later and added by hand (2026-10-10). Kept here so a rebuild
# from an empty table gets the same list, not the original 66.
SEED += [
    ("cv", "Red O", "Westlake Village", "",
     "Live music, pop-ups and curated events", ""),
    ("cv", "Casa Nostra Ristorante", "Westlake Village", "",
     "Wine bar with live music", ""),
    ("sm", "Enegren Brewing Company", "Moorpark", "444 Zachary St #120",
     "Craft taproom \u2014 check their events calendar", ""),
    ("sm", "Simi Valley Brewing Co.", "Simi Valley", "20 W. Cochran St",
     "New brewpub \u2014 outdoor patio built for live music", ""),
    ("vc", "Camarillo Barrel Works", "Camarillo", "126 N. Wood Rd",
     "Live music events Wed\u2013Sun; reservations recommended", ""),
    ("vc", "Topa Topa Brewing Co.", "Camarillo", "2024 Ventura Blvd",
     "Live music most weekends 2\u20135pm; karaoke Thursday evenings", ""),
    ("vc", "Public Realm Brewing Co.", "Oxnard", "961 N. Rice Ave, Ste 5",
     "New brewery \u2014 worth asking what they do for music", ""),
]

# Closed, and confirmed closed — kept as a note rather than a row so nobody
# researches them again in six months and reaches the same dead end:
#   Brendan's Irish Pub (Agoura Hills)  — closed 2019
#   Twisted Oak Tavern (Agoura Hills)   — closed Jan 2022
#   Ladyface Alehouse (Agoura Hills)    — closed Dec 2024
#   Tavern Tomoko (Agoura Hills)        — closed Dec 2024


def seed_if_empty(cursor):
    """Plant the starting list, once, on an empty table.

    Guarded on the table being empty rather than on each row, so a venue
    deliberately deleted stays deleted instead of reappearing at every
    restart — the rows belong to whoever is working the list, not to this
    file.
    """
    try:
        cursor.execute("SELECT COUNT(*) FROM venue_prospects")
        row = cursor.fetchone()
        existing = row[0] if not hasattr(row, "keys") else list(row)[0]
        if existing:
            return 0
        for tier, name, city, address, nights, fit in SEED:
            cursor.execute(
                "INSERT INTO venue_prospects (tier, name, city, address, nights, fit) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (tier, name, city, address, nights, fit),
            )
        return len(SEED)
    except Exception:
        # Seeding is a convenience, never a reason for the app not to boot.
        return 0
