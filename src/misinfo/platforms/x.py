"""X adapter: the official X API v2 with an app-only bearer token.

Its only job is translation: turn X's request and response formats into
the shared FetchResult / PlatformPost / PlatformAccount classes. Nothing
outside this file knows what X's JSON looks like.

Facts this file relies on (checked against docs.x.com, December 2026):
* Pay-per-use: $0.005 per post read, $0.010 per user read, billed per
  item returned. The same item read twice in one UTC day is billed once,
  so our cost records are upper bounds.
* Recent search covers only the last 7 days; full-archive search covers
  everything and is available on pay-per-use. Chosen automatically.
* Page sizes: search 10-100 (recent) or 10-500 (full archive); a user's
  timeline 5-100.
* Rate limits: recent search 450 requests / 15 min, full-archive search
  1 request / second, timelines 10,000 / 15 min. Responses carry
  x-rate-limit-remaining / x-rate-limit-reset headers; HTTP 429 means
  "wait", usually with a retry-after header.
* Some docs pages call two fields referenced_tweets / note_tweet and
  others referenced_posts / note_post. We read both spellings.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import requests

from misinfo.platforms.base import (FETCH_ACCOUNT, SEARCH, SEARCH_ACCOUNT, CountResult, FetchResult, Platform,
                                   PlatformAccount, PlatformError, PlatformFatalError,
                                   PlatformPost)

BASE_URL = "https://api.x.com/2"
RECENT_SEARCH = "/tweets/search/recent"
ARCHIVE_SEARCH = "/tweets/search/all"
TIMELINE = "/users/{id}/tweets"
RECENT_COUNTS = "/tweets/counts/recent"
ARCHIVE_COUNTS = "/tweets/counts/all"

# Counts are billed per REQUEST, not per post counted.
COUNT_PRICE_PER_REQUEST = {RECENT_COUNTS: Decimal("0.005"), ARCHIVE_COUNTS: Decimal("0.010")}
# The docs don't say how many days one counts request covers. In practice
# one full-archive request covered a whole 30-day window (14 terms, 14
# requests), so the page cap grows with the window: one page per 30 days
# plus 2 spare, never fewer than 4. It bounds the cost; if it is ever
# reached, the result is marked incomplete.
MIN_COUNT_PAGES = 4
DAYS_PER_COUNT_PAGE = 30


def max_count_pages(start: date, end: date) -> int:
    days = (end - start).days + 1
    return max(MIN_COUNT_PAGES, -(-days // DAYS_PER_COUNT_PAGE) + 2)

# Which fields to ask for. Asking only for what we use keeps responses small.
TWEET_FIELDS = "created_at,author_id,referenced_tweets,note_tweet,lang,public_metrics,conversation_id"
USER_FIELDS = "username,name,public_metrics,protected,verified"

PAGE_SIZES = {RECENT_SEARCH: (10, 100), ARCHIVE_SEARCH: (10, 500), TIMELINE: (5, 100)}
# Note: since 2026-12-04 X applies OR before AND in queries. Our queries
# use no OR; any future OR must be wrapped in explicit parentheses.
MIN_SECONDS_BETWEEN = {ARCHIVE_SEARCH: 1.1}    # full archive allows 1 request/second
MAX_QUERY_LENGTH = 512                         # the stricter (recent search) limit
MAX_PAGES = 20                                 # safety stop for pagination loops
MAX_ATTEMPTS = 3                               # retries for network errors / 5xx
MAX_RATE_LIMIT_WAIT = 16 * 60                  # never wait longer than one window

# X labels a post's relationship to another post. If a post has several
# (e.g. a reply that also quotes), the first match in this list wins.
REFERENCE_TYPES = [("retweeted", "repost"), ("quoted", "quote"), ("replied_to", "reply")]


class XPlatform(Platform):
    name = "x"
    service = "x"
    price_per_post_read = Decimal("0.005")
    price_per_user_read = Decimal("0.010")
    min_page_size = {SEARCH: 10, FETCH_ACCOUNT: 5, SEARCH_ACCOUNT: 10}

    def __init__(self, bearer_token: str, language: str | None = None,
                 session: requests.Session | None = None,
                 sleep=time.sleep, now=lambda: datetime.now(timezone.utc)) -> None:
        # session/sleep/now can be swapped out in tests, so tests never
        # touch the network, never actually wait, and control "now".
        self._headers = {"Authorization": f"Bearer {bearer_token}"}
        self.language = language
        self.session = session or requests.Session()
        self.sleep = sleep
        self.now = now
        self._rate_state: dict[str, dict] = {}   # endpoint -> remaining/reset/last call

    def __repr__(self) -> str:   # never show the token, even in a traceback
        return "XPlatform(<token hidden>)"

    # -----------------------------------------------------------------
    # Platform interface
    # -----------------------------------------------------------------

    def search_posts(self, term: str, start: date, end: date, max_results: int) -> FetchResult:
        window = self._time_window(start, end)
        if window is None:
            return FetchResult([], 0, 0)
        start_time, end_time = window
        endpoint = RECENT_SEARCH if self._recent_ok(start_time) else ARCHIVE_SEARCH

        params = {
            "query": build_query(term, self.language),
            "start_time": _iso(start_time),
            "end_time": _iso(end_time),
            "sort_order": "recency",
            "tweet.fields": TWEET_FIELDS,
            "expansions": "author_id",
            "user.fields": USER_FIELDS,
        }
        tweets, users, post_reads, user_reads = self._paginate(
            endpoint, endpoint, params, max_results, token_param="next_token")

        accounts = {uid: to_account(u) for uid, u in users.items()}
        posts = []
        for tweet in tweets:
            author = accounts.get(tweet.get("author_id")) or unknown_account(tweet.get("author_id"))
            posts.append(to_post(tweet, author))
        return FetchResult(posts, post_reads, user_reads)

    def fetch_account_posts(self, account: PlatformAccount, start: date, end: date,
                            max_results: int) -> FetchResult:
        window = self._time_window(start, end)
        if window is None:
            return FetchResult([], 0, 0)
        start_time, end_time = window

        params = {
            "start_time": _iso(start_time),
            "end_time": _iso(end_time),
            "tweet.fields": TWEET_FIELDS,
        }
        path = TIMELINE.format(id=account.platform_account_id)
        tweets, _users, post_reads, _ = self._paginate(
            path, TIMELINE, params, max_results, token_param="pagination_token")
        posts = [to_post(t, account) for t in tweets]
        return FetchResult(posts, post_reads, user_reads=0)

    def search_account_posts(self, account: PlatformAccount, terms: list[str],
                             start: date, end: date, max_results: int) -> FetchResult:
        """Search one account's posts for topic terms (see build_account_query).

        Uses the same search endpoints as discovery, but without the author
        expansion: we already know the author, so X returns (and bills) no
        user objects.
        """
        window = self._time_window(start, end)
        if window is None:
            return FetchResult([], 0, 0)
        start_time, end_time = window
        endpoint = RECENT_SEARCH if self._recent_ok(start_time) else ARCHIVE_SEARCH

        params = {
            "query": build_account_query(account.platform_account_id, terms, self.language),
            "start_time": _iso(start_time),
            "end_time": _iso(end_time),
            "sort_order": "recency",
            "tweet.fields": TWEET_FIELDS,
        }
        tweets, _users, post_reads, _ = self._paginate(
            endpoint, endpoint, params, max_results, token_param="next_token")
        return FetchResult([to_post(t, account) for t in tweets], post_reads, user_reads=0)

    def count_posts(self, term: str, start: date, end: date) -> CountResult:
        query = build_query(term, self.language)   # same query discovery would send
        window = self._time_window(start, end)
        if window is None:
            return CountResult(query, 0, {}, 0, Decimal("0"))
        start_time, end_time = window
        endpoint = RECENT_COUNTS if self._recent_ok(start_time) else ARCHIVE_COUNTS

        params = {"query": query, "start_time": _iso(start_time),
                  "end_time": _iso(end_time), "granularity": "day"}
        daily: dict[str, int] = {}
        requests_made = 0
        token = None
        for _ in range(max_count_pages(start, end)):
            if token:
                params["next_token"] = token
            body = self._get(endpoint, endpoint, params)
            requests_made += 1
            for bucket in body.get("data") or []:
                day = bucket["start"][:10]
                # Docs pages disagree on the field name; accept both.
                count = bucket.get("tweet_count", bucket.get("post_count", 0))
                daily[day] = daily.get(day, 0) + int(count)
            token = (body.get("meta") or {}).get("next_token")
            if not token:
                break

        return CountResult(
            query=query,
            total=sum(daily.values()),
            daily=dict(sorted(daily.items())),
            requests=requests_made,
            cost_usd=requests_made * COUNT_PRICE_PER_REQUEST[endpoint],
            complete=token is None,
        )

    def worst_case_count_cost(self, start: date, end: date) -> Decimal:
        window = self._time_window(start, end)
        if window is None:
            return Decimal("0")
        endpoint = RECENT_COUNTS if self._recent_ok(window[0]) else ARCHIVE_COUNTS
        return max_count_pages(start, end) * COUNT_PRICE_PER_REQUEST[endpoint]

    def _recent_ok(self, start_time: datetime) -> bool:
        """Recent endpoints only accept start times within the last 7 days."""
        return start_time > self.now() - timedelta(days=7) + timedelta(hours=1)

    # -----------------------------------------------------------------
    # HTTP: pagination, rate limits, retries, errors
    # -----------------------------------------------------------------

    def _paginate(self, path: str, endpoint: str, params: dict, limit: int,
                  token_param: str) -> tuple[list[dict], dict[str, dict], int, int]:
        """Request pages until we have `limit` posts or there are no more.

        Returns (posts kept, author objects by id, billed post reads,
        billed user reads). Billed counts include everything X returned,
        even posts beyond `limit` that we then discard.
        """
        smallest, largest = PAGE_SIZES[endpoint]
        kept: list[dict] = []
        users: dict[str, dict] = {}
        post_reads = user_reads = 0
        token = None

        for _ in range(MAX_PAGES):
            remaining = limit - len(kept)
            if remaining <= 0:
                break
            page_params = dict(params, max_results=max(smallest, min(largest, remaining)))
            if token:
                page_params[token_param] = token

            body = self._get(path, endpoint, page_params)
            data = body.get("data") or []
            page_users = (body.get("includes") or {}).get("users") or []

            if not data and body.get("errors"):
                # e.g. a suspended or protected account: HTTP 200, but an error instead of data.
                raise PlatformError(f"X returned no data: {_describe_errors(body['errors'])}")

            post_reads += len(data)
            user_reads += len(page_users)
            users.update({u["id"]: u for u in page_users})
            kept.extend(data[:remaining])

            token = (body.get("meta") or {}).get("next_token")
            if not token:
                break

        return kept, users, post_reads, user_reads

    def _get(self, path: str, endpoint: str, params: dict) -> dict:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._respect_rate_limit(endpoint)
            try:
                response = self.session.get(BASE_URL + path, params=params,
                                            headers=self._headers, timeout=30)
            except requests.RequestException as error:
                if attempt == MAX_ATTEMPTS:
                    raise PlatformError(f"network error: {type(error).__name__}") from None
                self.sleep(2 ** attempt)
                continue

            self._remember_rate_limit(endpoint, response.headers)
            status = response.status_code

            if status == 200:
                return response.json()

            if status == 429:
                wait = self._seconds_until_retry(response.headers)
                if wait > MAX_RATE_LIMIT_WAIT:
                    raise PlatformFatalError(f"rate limited for {wait / 60:.0f} more minutes")
                print(f"    X rate limit reached; waiting {wait:.0f} seconds")
                self.sleep(wait)
                continue

            if status >= 500 and attempt < MAX_ATTEMPTS:
                self.sleep(2 ** attempt)
                continue

            detail = _error_detail(response)
            if status in (400, 401, 402, 403):
                # Bad request format, bad token, or no credits/spend limit
                # reached: every later request would fail the same way.
                raise PlatformFatalError(f"X API returned {status}: {detail}")
            raise PlatformError(f"X API returned {status}: {detail}")

        raise PlatformError("X API kept failing after retries")

    def _respect_rate_limit(self, endpoint: str) -> None:
        state = self._rate_state.get(endpoint, {})
        now = time.time()
        if state.get("remaining") == 0 and state.get("reset", 0) > now:
            wait = state["reset"] - now + 1
            print(f"    X rate limit used up; waiting {wait:.0f} seconds")
            self.sleep(wait)
        min_gap = MIN_SECONDS_BETWEEN.get(endpoint)
        if min_gap and "last_call" in state:
            gap = time.time() - state["last_call"]
            if gap < min_gap:
                self.sleep(min_gap - gap)
        self._rate_state.setdefault(endpoint, {})["last_call"] = time.time()

    def _remember_rate_limit(self, endpoint: str, headers) -> None:
        state = self._rate_state.setdefault(endpoint, {})
        if "x-rate-limit-remaining" in headers:
            state["remaining"] = int(headers["x-rate-limit-remaining"])
        if "x-rate-limit-reset" in headers:
            state["reset"] = int(headers["x-rate-limit-reset"])

    @staticmethod
    def _seconds_until_retry(headers) -> float:
        if headers.get("retry-after"):
            return float(headers["retry-after"])
        if headers.get("x-rate-limit-reset"):
            return max(1.0, int(headers["x-rate-limit-reset"]) - time.time() + 1)
        return 60.0

    def _time_window(self, start: date, end: date) -> tuple[datetime, datetime] | None:
        """Whole days in UTC, with the end clamped to slightly before now."""
        start_time = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)
        end_time = datetime.combine(end + timedelta(days=1), datetime.min.time(),
                                    tzinfo=timezone.utc)
        end_time = min(end_time, self.now() - timedelta(seconds=30))
        return (start_time, end_time) if end_time > start_time else None


# ---------------------------------------------------------------------
# Translating X's JSON into the shared data classes
# ---------------------------------------------------------------------

def build_query(term: str, language: str | None) -> str:
    """Search query for one term.

    -is:retweet: discovery should find people WRITING with the hashtag,
    not everyone who reshared someone else's post. (Reposts are still
    collected later, from each selected account's own timeline.)
    """
    term = term.strip()
    if " " in term and not term.startswith('"'):
        term = f'"{term}"'             # multi-word keyword = exact phrase
    parts = [term, "-is:retweet"]
    if language:
        parts.append(f"lang:{language}")
    query = " ".join(parts)
    if len(query) > MAX_QUERY_LENGTH:
        raise PlatformFatalError(f"search query is longer than {MAX_QUERY_LENGTH} characters")
    return query


def build_account_query(account_id: str, terms: list[str], language: str | None) -> str:
    """Query for one account's posts about the topic:

        from:12345 (#vaccines OR vaccine OR "seed oil") -is:retweet lang:en

    from: takes the numeric account ID, which never changes (usernames can).
    The parentheses matter: X now applies OR before AND, and explicit
    grouping makes the meaning clear either way. -is:retweet keeps only the
    account's own words, matching the authored/shared rule.
    """
    quoted = []
    for term in terms:
        term = term.strip()
        if " " in term and not term.startswith('"'):
            term = f'"{term}"'
        quoted.append(term)
    parts = [f"from:{account_id}", f"({' OR '.join(quoted)})", "-is:retweet"]
    if language:
        parts.append(f"lang:{language}")
    query = " ".join(parts)
    if len(query) > MAX_QUERY_LENGTH:
        raise PlatformFatalError(f"account search query is {len(query)} characters; "
                                 f"the limit is {MAX_QUERY_LENGTH}. Use fewer topic terms.")
    return query


def to_account(user: dict) -> PlatformAccount:
    username = user.get("username")
    return PlatformAccount(
        platform_account_id=user["id"],
        username=username,
        display_name=user.get("name"),
        profile_url=f"https://x.com/{username}" if username else f"https://x.com/i/user/{user['id']}",
        follower_count=(user.get("public_metrics") or {}).get("followers_count"),
        raw=user,
    )


def unknown_account(user_id: str | None) -> PlatformAccount:
    """Used when X returns a post without its author's details."""
    if not user_id:
        raise PlatformError("post has no author_id")
    return PlatformAccount(user_id, None, None, f"https://x.com/i/user/{user_id}", None, {})


def to_post(tweet: dict, author: PlatformAccount) -> PlatformPost:
    post_type, referenced_id = classify_references(
        tweet.get("referenced_tweets") or tweet.get("referenced_posts") or [])

    # Long posts (>280 characters): the full text is in a separate field.
    long_form = tweet.get("note_tweet") or tweet.get("note_post") or {}
    text = long_form.get("text") or tweet.get("text") or None

    post_id = tweet["id"]
    url = (f"https://x.com/{author.username}/status/{post_id}" if author.username
           else f"https://x.com/i/web/status/{post_id}")
    return PlatformPost(
        platform_post_id=post_id,
        author=author,
        text=text,
        url=url,
        posted_at=_parse_time(tweet.get("created_at")),
        post_type=post_type,
        referenced_platform_post_id=referenced_id,
        raw=tweet,
    )


def classify_references(references: list[dict]) -> tuple[str, str | None]:
    if not references:
        return "original", None
    by_type = {ref.get("type"): ref.get("id") for ref in references}
    for x_type, our_type in REFERENCE_TYPES:
        if x_type in by_type:
            return our_type, by_type[x_type]
    return "unknown", references[0].get("id")


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _describe_errors(errors: list[dict]) -> str:
    first = errors[0]
    return str(first.get("detail") or first.get("title") or first.get("message") or first)[:300]


def _error_detail(response) -> str:
    try:
        body = response.json()
    except ValueError:
        return (response.text or "")[:300]
    if isinstance(body, dict):
        if body.get("errors"):
            return _describe_errors(body["errors"])
        return str(body.get("detail") or body.get("title") or body)[:300]
    return str(body)[:300]
