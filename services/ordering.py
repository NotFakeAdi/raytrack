"""One place that turns "order by this, that way" into SQL.

Every ranked listing in `services/` keeps an `ORDERS` map of key -> column
expression, written descending because that is how every one of them is read
by default: the biggest discovery value, the longest gap, the best signal.

Direction arrived later, when the dashboard's table headers were wired to the
backend. Before that a header click sorted **the fetched page** while a
separate dropdown ordered the whole set, so the arrow on the column and the
rows under it were answering different questions -- the two-places-deciding-
one-fact problem, with the disagreement rendered on screen.

Flipping the direction lives here rather than in each listing because there
are four of them and a copy that forgets `NULLS LAST` is a copy that floats
every unknown to the top of an ascending sort. "We do not know" is not the
smallest value; it is not a value, and it sinks either way.
"""

# Written into every ORDERS expression, and the half that must survive a flip.
DESC = "DESC NULLS LAST"
ASC = "ASC NULLS LAST"

DIRECTIONS = ("desc", "asc")


def direction(value: str | None) -> str:
    """`asc` or `desc`, from whatever the query string carried."""
    got = (value or "").strip().lower()
    return got if got in DIRECTIONS else "desc"


def clause(orders: dict[str, str], key: str | None, default: str,
           dir_: str | None = None) -> str:
    """The ORDER BY body for this listing, in the direction asked for.

    `orders` is a module constant and `dir_` is validated to one of two
    literals, so nothing user-supplied reaches the SQL -- an unknown key falls
    back to the listing's own default rather than being interpolated.
    """
    expr = orders.get(key or "") or orders[default]
    if direction(dir_) == "asc":
        # Only the leading direction of each term is flipped. An expression
        # that tie-breaks on a second column keeps that tie-break pointing the
        # way its author meant it to.
        expr = expr.replace(DESC, ASC)
    return expr


def keys(orders: dict[str, str]) -> list[str]:
    """What a caller may ask to be ordered by. Served to the frontend so the
    table can tell a column the database can sort from one it cannot, rather
    than offering an arrow that quietly sorts the page only."""
    return sorted(orders)
