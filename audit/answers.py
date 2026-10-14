"""A provider ANSWERED -- with something we could not read.

Its own type because it is neither of the two things it used to be filed
as (Track D, 2026-10-14: "malformed provider responses ... get an honest
outcome and never read as success"). A Helius page whose `token_accounts`
was not a list raised AttributeError inside the holder reader, which the
outcome vocabulary rightly calls "internal error" -- a bug of ours -- and
nobody retries a bug. An explorer answering an HTML error page with a 200
was "the explorer would not answer", which it had: badly.

`services.scan_outcome` files it MALFORMED_RESPONSE (retryable, never quota
evidence). A ValueError, so every caller that already catches one still
does. Pure: no provider, no store.
"""


class MalformedResponse(ValueError):
    """The provider answered, but not in a shape we can read. The message
    names the provider and the call, never a URL (a key rides in some)."""
