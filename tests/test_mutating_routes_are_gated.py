"""Every route that changes something, for an entity named in its path,
checks that the caller may touch that entity.

2026-11-18. The GET side of this was swept by hand against a live app with
five accounts: a venue, an artist, and a stranger of each kind, asking all
106 entity-scoped GET routes. Two had no gate --
`GET /api/stripe/venue/{id}/payment-method` (card brand, last four, expiry,
`pm_` id) and `GET /api/stripe/gig/{id}/transaction-status` (charge amount,
status, the free-text cancel reason, the minute the sweep fires). Both were
closed the same day.

The mutating half cannot be swept that way -- a POST sweep against a live
app changes things -- so it is checked statically instead: a route whose
path carries `{venue_id}`, `{artist_id}`, `{gig_id}` or `{slot_id}` and
which is not a GET must reach an authorization check.

All twelve that this first flagged turned out to be gated, in two shapes
the scan has to understand:

  * a thin wrapper that delegates (`invite_user_to_venue` ->
    `_invite_user_to_entity`), so the scan follows one level of calls into
    the same module;
  * a route that only ever writes the CALLER's own row, keyed on `user.id`,
    where there is nothing to authorize (`hide_thread` hides a thread from
    your own inbox and no one else's).

Which makes this a tripwire rather than a finding: it is here so the next
route added without a gate fails a test instead of shipping.
"""
import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROUTES = ROOT / "backend/routes"
SERVICES = ROOT / "backend/services"

ENTITY_ID = re.compile(r"\{(venue_id|artist_id|gig_id|slot_id)\}")

# Anything that decides whether this caller may act on this entity.
GATE = re.compile(
    r"check_venue_access|check_artist_access|check_artist_payout_owner"
    r"|_venue_access_ok|_check_venue_access|_check_artist_access"
    r"|_check_entity_access|_require_venue|_pair_role|_get_user_role_for_gig"
    r"|check_admin|to_admin_bool|is_artist_owner|_artist_owner|assert_owner"
    r"|Not your|Access denied|not authorized|HTTPException\(403"
    r"|user_id'\] != user\.id|user_id\"\] != user\.id"
    r"|!= user\.id|== user\.id"
    # The inline shape, written out in a dozen endpoints: select the entity
    # by id, requiring the caller to own it or hold an `entity_users` row.
    r"|entity_users eu[\s\S]{0,200}eu\.user_id\s*=\s*:uid"
    r"|user_id = :uid OR EXISTS")

# Routes that write only the caller's own row. Each keyed on `user.id`, so
# another entity's id in the path buys the caller nothing but a row in their
# own inbox. Listed by name, with the reason, rather than pattern-matched.
OWN_ROW_ONLY = {
    "hide_thread":    "writes gig_message_hides WHERE user_id = caller",
    "restore_thread": "deletes gig_message_hides WHERE user_id = caller",
}

# Routes with NO caller to authorize. There is nobody signed in, so an
# authorization check is not a thing they can have -- what they must have
# instead is a scope: the path's own ids, required to agree with each other,
# answering 404 rather than acting when they do not.
#
# Listed by name with the reason, like OWN_ROW_ONLY, and held honest by
# `test_the_public_exemptions_stay_public_and_scoped` below, which fails if
# one of them ever grows a `get_current_user` dependency (at which point it
# has a caller and owes a real gate) or loses its scope helper.
PUBLIC_BY_DESIGN = {
    # 2026-11-21, the owner: *"on gig modal allow random people to enter
    # name email and choose yes/maybe/no"*. A walk-up reply to a showcase
    # from the artist's own public calendar -- the point is that a stranger
    # with no account can answer.
    #
    # Scoped by `_showcase_for_public_gig`, which requires the showcase AND
    # its calendar gig to belong to the artist named in the path, and to be
    # uncancelled. External gig ids are sequential and guessable, so without
    # that agreement any artist's page would be a door onto every other
    # artist's showcases.
    "public_gig_rsvp": ("no account by design; scoped by "
                        "_showcase_for_public_gig on (artist_id, gig_id)"),
}


def _module_functions(src, tree):
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = ast.get_source_segment(src, node) or ""
    return out


def _all_functions():
    """Every top-level function in routes/ and services/, by bare name.

    Cross-module, because `DELETE /api/artists/{id}` is gated by
    `services/entity_delete.delete_artist`, which calls `assert_owner` --
    the gate is two files away from the route, and a scan that only reads
    the route body calls the most destructive endpoint on the platform
    ungated.
    """
    out = {}
    for d in (ROUTES, SERVICES):
        for f in sorted(d.glob("*.py")):
            src = f.read_text()
            for name, body in _module_functions(src, ast.parse(src)).items():
                # First definition wins; a same-named helper in another
                # module is resolved by whichever is found first, which is
                # fine for "is there a gate anywhere down this path".
                out.setdefault(name, []).append(body)
    return out


def _strip_comments(body):
    return "\n".join(l for l in body.splitlines()
                     if not l.lstrip().startswith("#"))


_ROUTE_CACHE = []


def _routes():
    """[(file, method, path, func_name, searchable_body)]

    Cached: building it parses every module in routes/ and services/ and
    walks three levels of calls, which is a second or two -- and four tests
    in this file ask for it.
    """
    if _ROUTE_CACHE:
        return _ROUTE_CACHE
    ALL = _all_functions()
    found = []
    for f in sorted(ROUTES.glob("*.py")):
        src = f.read_text()
        tree = ast.parse(src)
        funcs = _module_functions(src, tree)
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not (isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute)):
                    continue
                method = dec.func.attr.upper()
                if method not in ("POST", "PUT", "DELETE", "PATCH"):
                    continue
                if not (dec.args and isinstance(dec.args[0], ast.Constant)):
                    continue
                path = str(dec.args[0].value)
                if not ENTITY_ID.search(path):
                    continue
                body = _strip_comments(funcs.get(node.name, ""))
                # Follow delegation transitively, across modules: a thin
                # wrapper (`invite_user_to_venue` -> `_invite_user_to_entity`)
                # or a route whose work lives in a service
                # (`delete_artist` -> `entity_delete.delete_artist` ->
                # `assert_owner`) is gated by what it calls. Three levels is
                # enough for every chain in the tree today, and bounded so
                # the scan cannot wander into the whole codebase.
                # `from backend.services.entity_delete import delete_artist
                #  as _delete_artist` -- resolve the local alias back to the
                # real function name, or the two entity DELETEs (the most
                # destructive endpoints here) read as ungated.
                aliases = dict(re.findall(
                    r"import\s+(\w+)\s+as\s+(\w+)", body))
                for real, alias in aliases.items():
                    if real in ALL:
                        ALL.setdefault(alias, []).extend(ALL[real])
                seen = {node.name}
                frontier = [body]
                for _depth in range(3):
                    nxt = []
                    for chunk in frontier:
                        for called in set(re.findall(r"\b(\w+)\(", chunk)):
                            if called in seen or called not in ALL:
                                continue
                            seen.add(called)
                            for b in ALL[called]:
                                b = _strip_comments(b)
                                body += "\n" + b
                                nxt.append(b)
                    frontier = nxt
                    if not frontier:
                        break
                found.append((f.name, method, path, node.name, body))
    _ROUTE_CACHE.extend(found)
    return found


def test_the_scan_sees_the_routes_it_is_meant_to():
    """A scan that found nothing would pass this file trivially."""
    rows = _routes()
    assert len(rows) >= 60, f"only {len(rows)} mutating entity routes found"
    paths = {p for _, _, p, _, _ in rows}
    # Three that must always be in scope, from three different modules.
    assert "/api/venues/{venue_id}/email-notifications" in paths
    assert any("/cancel" in p for p in paths)
    assert any(p.startswith("/api/entity-users/") for p in paths)


def test_every_mutating_entity_route_has_a_gate():
    ungated = []
    for fname, method, path, func, body in _routes():
        if func in OWN_ROW_ONLY or func in PUBLIC_BY_DESIGN:
            continue
        if not GATE.search(body):
            ungated.append(f"{method} {path}  ({fname}:{func})")
    assert not ungated, (
        "these change something for an entity named in the path and reach no "
        "authorization check: " + "; ".join(ungated))


def test_the_two_gets_the_sweep_found_stay_gated():
    """Pinned by name: both were reachable by any logged-in account."""
    src = (ROUTES / "stripe_connect.py").read_text()

    i = src.index("def get_venue_payment_method")
    fn = src[i:src.index("\n@router.", i)]
    assert "check_venue_access(db, venue_id, user.id)" in fn
    # And the gate runs before Stripe is touched.
    assert fn.index("check_venue_access(db") < fn.index("init_stripe(db)")
    # So does the early return: a venue with NO payment method on file is
    # answered without a Stripe call at all, which is what keeps the
    # Payments tab from being a 500 on an install whose keys are not
    # entered yet. (Mutation M14: moving `init_stripe` back above the
    # return broke nothing else, so this is the only line that notices.)
    assert fn.index('return {"has_card": False}') < fn.index("init_stripe(db)"), (
        "init_stripe must not run before the no-method-on-file return")

    i = src.index("def get_gig_transaction_status")
    fn = src[i:src.index("\n@router.", i)]
    assert "check_venue_access(db, int(_row[\"venue_id\"]), user.id)" in fn


def test_the_public_exemptions_stay_public_and_scoped():
    """An unauthenticated route is exempt only while it really has no
    caller and really has a scope.

    Two ways the exemption could rot. It grows a `get_current_user`
    dependency, at which point it HAS a caller and owes a real
    authorization check rather than a line in this list. Or it keeps the
    dependency-free signature and quietly drops the scope that stands in
    for one, which is worse -- the route then writes to whatever ids the
    request names.
    """
    src = (ROUTES / "showcases.py").read_text()

    def _to_next(text_, start, marker):
        """From `start` to the next `marker`, or to end of file.

        `src.index` raises when the function under test is the LAST route
        in the module, which this one currently is -- so a bare index()
        turns "the route is where I left it" into a ValueError that reads
        like a broken test rather than a passing one.
        """
        j = text_.find(marker, start + 1)
        return text_[start:] if j < 0 else text_[start:j]

    for func, reason in PUBLIC_BY_DESIGN.items():
        i = src.index(f"def {func}(")
        body = _to_next(src, i, "\n@router.")
        assert "get_current_user" not in body, (
            f"{func} is in PUBLIC_BY_DESIGN but now takes a signed-in "
            f"caller -- it owes a real gate, not an exemption")
        # The scope named in the reason has to actually be called...
        at = body.find("_showcase_for_public_gig(db, artist_id, external_gig_id)")
        assert at >= 0, (
            f"{func} lost the scope that stands in for a gate: {reason}")
        # ...and BEFORE anything is written. The route reads the scope
        # again at the end to report the fresh tally, so merely finding the
        # call proves nothing -- a route that scoped only afterwards would
        # satisfy that and still write first. Ordering is also the exact
        # shape of two real bugs this week, where a generic branch sat
        # above the logic meant to gate it.
        writes = [w for w in ("public_rsvp(", "db.execute(") if w in body]
        assert writes, f"{func} writes nothing; is it still a mutating route?"
        first_write = min(body.index(w) for w in writes)
        assert at < first_write, (
            f"{func} writes before it scopes: scope at {at}, "
            f"first write at {first_write}")
        # And a miss must refuse rather than fall through to a write.
        assert "raise HTTPException(404" in body, func

    # The scope itself: both ids in the predicate, and the gig/showcase
    # artist agreement. Dropping either one is what makes a guessable id
    # into a door.
    i = src.index("def _showcase_for_public_gig(")
    scope = _to_next(src, i, "\ndef ")
    assert "s.artist_id = :a" in scope, scope
    assert "s.external_gig_id = :e" in scope, scope
    assert "e.artist_id = s.artist_id" in scope, scope
    assert "status != 'cancelled'" in scope, scope


def test_the_exemption_list_stays_honest():
    """An exempt route must really key its writes on the caller."""
    src = (ROUTES / "messages.py").read_text()
    for func in OWN_ROW_ONLY:
        i = src.index(f"def {func}(")
        body = src[i:src.index("\n@router.", i)]
        assert "gig_message_hides" in body, func
        assert "user_id = :uid" in body, func
        assert '"uid": user.id' in body, func
        # It must not touch anything else.
        tables = set(re.findall(r"(?:FROM|INTO|UPDATE)\s+(\w+)", body))
        assert tables <= {"gig_message_hides"}, (func, tables)
