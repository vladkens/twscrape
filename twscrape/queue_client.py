import asyncio
import json
import os
import re
from enum import Enum, auto
from typing import Any
from urllib.parse import urlparse

from . import telemetry
from .account import Account, has_required_cookies
from .accounts_pool import RESTRICTED_QUEUES, AccountsPool
from .http import (
    ConnectError,
    HttpClient,
    HttpMethod,
    HttpStatusError,
    NetworkError,
    Response,
    format_error,
)
from .logger import LogOnce, logger
from .utils import utc
from .xclid import XClIdAccountError, XClIdGen, XClIdParseError

ReqParams = dict[str, str | int] | None
MISSING_FEATURES_RE = re.compile(r"The following features cannot be null: ([^;]+)")
SUSPENDED_SEARCH_GATE = "LatestTabSrpDenySuspendedUsers"
TMP_TS = utc.now().isoformat().split(".")[0].replace("T", "_").replace(":", "-")[0:16]
VERIFY_CREDENTIALS_URL = "https://api.x.com/1.1/account/verify_credentials.json"
UNLISTED_QUEUE_LOCK = 24 * 60 * 60  # suspended account refused on a queue not in RESTRICTED_QUEUES


class HandledError(Exception): ...


class AbortReqError(Exception): ...


class Repeated404Error(AbortReqError):
    """X answered 404 to every x-client-transaction-id tried."""


class GqlFeaturesOutdatedError(AbortReqError):
    """GQL_FEATURES in api.py no longer matches the X API and self-healing did not resolve it."""


class ApiError(AbortReqError):
    """X answered with errors and without data."""

    # errors is optional so that pickle, which calls ApiError(msg), can rebuild it
    def __init__(self, msg: str, errors: list[str] | None = None):
        super().__init__(msg)
        self.errors = errors or []


class FailKind(Enum):
    TRANSPORT = auto()
    LOADSHED = auto()
    UNKNOWN = auto()


class XClIdGenStore:
    items: dict[str, XClIdGen] = {}

    @classmethod
    async def get(
        cls,
        username: str,
        proxy: str | None = None,
        cookies: dict[str, str] | None = None,
        fresh=False,
    ) -> XClIdGen:
        if username in cls.items and not fresh:
            return cls.items[username]

        clid_gen = await XClIdGen.create(proxy=proxy, cookies=cookies)
        cls.items[username] = clid_gen
        return clid_gen


class Ctx:
    def __init__(self, acc: Account, clt: HttpClient, proxy: str | None = None):
        self.req_count = 0
        self.acc = acc
        self.clt = clt
        self.proxy = proxy
        self.fails = {FailKind.TRANSPORT: 0, FailKind.LOADSHED: 0, FailKind.UNKNOWN: 0}

    def fail(self, kind: FailKind) -> bool:
        """Count a failed attempt of this kind, return whether it's still worth retrying."""
        fail_limit, total_fail_limit = 3, 4
        self.fails[kind] += 1
        return self.fails[kind] < fail_limit and sum(self.fails.values()) < total_fail_limit

    async def retry(self, kind: FailKind) -> bool:
        """Count a failure and back off while retry budget remains."""
        if not self.fail(kind):
            return False
        await asyncio.sleep(2 ** self.fails[kind])
        return True

    async def aclose(self):
        await self.clt.aclose()

    async def is_suspended(self) -> bool:
        """X's own flag for a suspended (read-only) account. Checks the transaction ID too."""
        gen = await XClIdGenStore.get(self.acc.username, proxy=self.proxy, cookies=self.acc.cookies)
        path = urlparse(VERIFY_CREDENTIALS_URL).path
        hdr = {"x-client-transaction-id": gen.calc("GET", path)}
        rep = await self.clt.request("GET", VERIFY_CREDENTIALS_URL, headers=hdr)
        return rep.status_code == 200 and rep.json().get("suspended") is True

    async def req(self, method: HttpMethod, url: str, params: ReqParams = None) -> Response:
        # if code 404 on first try then generate new x-client-transaction-id and retry
        # https://github.com/vladkens/twscrape/issues/248
        path = urlparse(url).path or "/"

        tries = 0
        while tries < 3:
            gen = await XClIdGenStore.get(
                self.acc.username,
                proxy=self.proxy,
                cookies=self.acc.cookies,
                fresh=tries > 0,
            )
            hdr = {"x-client-transaction-id": gen.calc(method, path)}
            rep = await self.clt.request(method, url, params=params, headers=hdr)
            if rep.status_code != 404:
                return rep

            tries += 1
            logger.debug(f"Retrying request with new x-client-transaction-id: {url}")
            await asyncio.sleep(1)

        raise Repeated404Error(
            "Failed to get XClIdGen. See: https://github.com/vladkens/twscrape/issues/248"
        )


def req_id(rep: Response):
    lr = str(rep.headers.get("x-rate-limit-remaining", -1))
    ll = str(rep.headers.get("x-rate-limit-limit", -1))
    sz = max(len(lr), len(ll))
    lr, ll = lr.rjust(sz), ll.rjust(sz)

    username = getattr(rep, "__username", "<UNKNOWN>")
    return f"{lr}/{ll} - {username}"


def has_data(rep: Response, res: Any) -> bool:
    """Return True for successful responses with at least one non-empty data field."""
    if rep.status_code != 200 or not isinstance(res, dict):
        return False

    # An empty field is no data: on a timeout X sends {"data": {"user": {}}}
    # with DeadlineExceeded at path user.result.
    data = res.get("data")
    return isinstance(data, dict) and any(value not in (None, {}, []) for value in data.values())


def has_error(errors: list[str], prefix: str) -> bool:
    return any(error.startswith(prefix) for error in errors)


def parse_missing_features(msg: str) -> list[str]:
    """Feature flags X named in a (336) error: "...cannot be null: a, b"."""
    match = MISSING_FEATURES_RE.search(msg)
    return [x.strip() for x in match.group(1).split(",") if x.strip()] if match else []


def add_missing_features(params: ReqParams, missing: list[str]) -> bool:
    """Set `missing` to true in params["features"]. False if there is nothing to patch."""
    if not isinstance(params, dict) or "features" not in params:
        return False

    features = params["features"]
    if isinstance(features, str):  # encode_params() has already run
        try:
            features = json.loads(features)
        except json.JSONDecodeError:
            return False

    if not isinstance(features, dict):
        return False

    if all(features.get(x) is True for x in missing):
        return False  # already true, so a retry would just loop

    features.update(dict.fromkeys(missing, True))
    params["features"] = json.dumps(features, separators=(",", ":"))
    return True


def dump_rep(rep: Response):
    count = getattr(dump_rep, "__count", -1) + 1
    setattr(dump_rep, "__count", count)

    acc = getattr(rep, "__username", "<unknown>")
    outfile = f"{count:05d}_{rep.status_code}_{acc}.txt"
    outfile = f"/tmp/twscrape-{TMP_TS}/{outfile}"
    os.makedirs(os.path.dirname(outfile), exist_ok=True)

    msg = []
    msg.append(f"{count:,d} - {req_id(rep)}")
    msg.append(f"{rep.status_code} {rep.request.method if rep.request else '?'} {rep.url}")
    msg.append("\n")
    # msg.append("\n".join([str(x) for x in list(rep.request.headers.items())]))
    msg.append("\n".join([str(x) for x in list(rep.headers.items())]))
    msg.append("\n")

    try:
        msg.append(json.dumps(rep.json(), indent=2))
    except json.JSONDecodeError:
        msg.append(rep.text)

    txt = "\n".join(msg)
    with open(outfile, "w") as f:
        f.write(txt)


class QueueClient:
    # Flags self-healed per operation, shared so later clients don't repeat the failed request
    healed_features: dict[str, set[str]] = {}

    def __init__(self, pool: AccountsPool, queue: str, debug=False, proxy: str | None = None):
        self.pool = pool
        self.queue = queue
        self.debug = debug
        self.ctx: Ctx | None = None
        self.proxy = proxy

    async def __aenter__(self):
        await self._get_ctx()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self._close_ctx()

    async def _close_ctx(self, reset_at=-1, inactive=False, msg: str | None = None):
        if self.ctx is None:
            return

        ctx, self.ctx, self.req_count = self.ctx, None, 0
        # the lease ends first and shielded: a caller's timeout must not leave the in-use lock
        try:
            await asyncio.shield(self._end_lease(ctx, reset_at, inactive, msg))
        finally:
            await ctx.aclose()

    async def _end_lease(self, ctx: Ctx, reset_at: int, inactive: bool, msg: str | None):
        username = ctx.acc.username
        if inactive:
            await self.pool.mark_inactive(username, msg)
            return

        if reset_at > 0:
            await self.pool.lock_until(username, self.queue, reset_at, ctx.req_count)
            return

        await self.pool.unlock(username, self.queue, ctx.req_count)

    async def _get_ctx(self) -> Ctx | None:
        if self.ctx:
            return self.ctx

        acc = await self.pool.get_for_queue_or_wait(self.queue)
        if acc is None:
            return None

        clt = acc.make_client(proxy=self.proxy)
        self.ctx = Ctx(acc, clt, proxy=acc.resolve_proxy(self.proxy))
        return self.ctx

    def _format_ctx_error(self, ctx: Ctx, error: Exception | str) -> str:
        message = format_error(error) if isinstance(error, Exception) else error
        return (
            f"{message}; username={ctx.acc.username}; queue={self.queue}; "
            f"backend={getattr(ctx.clt, 'backend', 'unknown')}; proxy={bool(ctx.proxy)}"
        )

    async def _check_rep(self, rep: Response) -> None:
        """
        This function can raise Exception and request will be retried or aborted
        Or if None is returned, response will passed to api parser as is
        """

        if self.debug:
            dump_rep(rep)

        html_error = "text/html" in rep.headers.get("content-type", "") and rep.status_code >= 400
        rate_limited_429 = rep.status_code == 429
        if html_error and not rate_limited_429:
            src = "Cloudflare" if "cf-ray" in rep.headers else "HTML"
            msg = f"Blocked by {src}: {rep.status_code} - {req_id(rep)}"
            # Cloudflare blocks the httpx TLS fingerprint on some ops (UserByRestId), see #337
            backend = getattr(self.ctx.clt, "backend", None) if self.ctx else None
            if src == "Cloudflare" and backend == "httpx":
                msg += "; retry with TWS_HTTP_BACKEND=curl or unset it"

            logger.warning(msg)
            raise AbortReqError(msg)

        try:
            res = rep.json()
        except json.JSONDecodeError:
            res: Any = {"_raw": rep.text}

        limit_remaining = int(rep.headers.get("x-rate-limit-remaining", -1))
        limit_reset = int(rep.headers.get("x-rate-limit-reset", -1))
        # limit_max = int(rep.headers.get("x-rate-limit-limit", -1))

        errors: list[str] = []
        if isinstance(res, dict) and "errors" in res:
            errors = [f"({x.get('code', -1)}) {x['message']}" for x in res["errors"]]
            errors = list(dict.fromkeys(errors))

        err_msg = "; ".join(errors) or "OK"
        log_key = (self.queue, rep.status_code, frozenset(errors))

        # Request logs identify an account; summaries group errors across accounts.
        request_log = f"{rep.status_code:3d} - {req_id(rep)} - {err_msg}"
        summary_log = f"{rep.status_code:3d} - {self.queue} - {err_msg}"
        logger.trace(request_log)

        # for dev: need to add some features in api.py
        if has_error(errors, "(336) The following features cannot be null"):
            raise GqlFeaturesOutdatedError(f"Update GQL_FEATURES in api.py: {err_msg}")

        # general api rate limit
        # Keep successful GraphQL answers, including valid empty results; lock after checking them.
        valid_empty = (
            rep.status_code == 200
            and not errors
            and isinstance(res, dict)
            and isinstance(res.get("data"), dict)
        )
        if limit_remaining == 0 and limit_reset > 0 and not has_data(rep, res) and not valid_empty:
            logger.debug(f"Rate limited: {request_log}")
            await self._close_ctx(limit_reset)
            raise HandledError()

        # no way to check is account banned in direct way, but this check should work
        rate_limited = has_error(errors, "(88) Rate limit exceeded") and not has_data(rep, res)
        if rate_limited and limit_remaining > 0 and not rate_limited_429:
            logger.warning(f"Ban detected: {request_log}")
            await self._close_ctx(-1, inactive=True, msg=err_msg)
            raise HandledError()

        # rate limit without x-rate-limit-* headers: https://github.com/vladkens/twscrape/issues/351
        if rate_limited_429 or rate_limited:
            logger.debug(f"Rate limited: {request_log}")
            await self._close_ctx(limit_reset if limit_reset > utc.ts() else utc.ts() + 60 * 15)
            raise HandledError()

        # https://github.com/vladkens/twscrape/issues/211
        suspended = has_error(errors, "(64) Your account is suspended")
        if suspended or has_error(errors, "(326) Authorization: Denied by access control"):
            logger.warning(f"Ban detected: {request_log}")
            await self._close_ctx(-1, inactive=True, msg=err_msg)
            raise HandledError()

        if has_error(errors, "(32) Could not authenticate you"):
            logger.warning(f"Session expired or banned: {request_log}")
            await self._close_ctx(-1, inactive=True, msg=err_msg)
            raise HandledError()

        # a 403 without a reason: usually a banned session, but working accounts get it too
        if err_msg == "OK" and rep.status_code == 403:
            if self.pool.deactivate_on_403:
                logger.warning(f"Session expired or banned: {request_log}")
                await self._close_ctx(-1, inactive=True, msg="(403) Forbidden without a reason")
            else:
                logger.warning(f"Forbidden without a reason, cooling for 15 minutes: {request_log}")
                await self._close_ctx(utc.ts() + 60 * 15)
            raise HandledError()

        # This gate names the account state directly, so no extra suspension check is needed.
        if (
            self.queue == "SearchTimeline"
            and self.ctx is not None
            and SUSPENDED_SEARCH_GATE in err_msg
        ):
            await self.pool.mark_restricted(self.ctx.acc.username)
            logger.warning(f"Account suspended by X, marked restricted: {request_log}")
            await self._close_ctx()
            raise HandledError()

        # content not found
        if rep.status_code == 200 and "_Missing: No status found with that ID" in err_msg:
            return  # ignore this error

        if err_msg != "OK":
            if has_data(rep, res):
                LogOnce.throttled(log_key, "DEBUG", f"API warning with data: {summary_log}")
                return

            # X is overloaded or timed out; retry without penalizing the account.
            if has_error(errors, "(-1) LoadShed") or has_error(errors, "(-1) DeadlineExceeded"):
                LogOnce.throttled(log_key, "WARNING", f"API busy: {summary_log}")
                ctx = self.ctx
                if ctx is not None and await ctx.retry(FailKind.LOADSHED):
                    raise HandledError()
            else:
                LogOnce.once(log_key, "WARNING", f"API unknown error: {summary_log}")

            # Without data the parser would find nothing, and the caller would read
            # a failure as an empty result.
            raise ApiError(f"API error: {summary_log}", errors)

        try:
            rep.raise_for_status()
        except HttpStatusError:
            logger.error(f"Unhandled API response code: {request_log}")
            await self._close_ctx(utc.ts() + 60 * 15)  # 15 minutes
            raise HandledError()

    async def get(self, url: str, params: ReqParams = None) -> Response | None:
        return await self.req("GET", url, params=params)

    async def req(self, method: HttpMethod, url: str, params: ReqParams = None) -> Response | None:
        healed = self.healed_features.setdefault(self.queue, set())
        if healed:
            add_missing_features(params, list(healed))

        features_retried = False
        while True:
            # 1. same ctx until _close_ctx() clears it — that's retry vs rotate
            # 2. no aclose() needed here, __aexit__ handles it
            ctx = await self._get_ctx()
            if ctx is None:
                return None

            if not has_required_cookies(ctx.acc.cookies):
                msg = "Missing authentication cookies"
                logger.warning(self._format_ctx_error(ctx, msg))
                await self._close_ctx(inactive=True, msg=msg)
                continue

            try:
                source = telemetry.current_source()
                telemetry.capture(
                    "gql_request",
                    {
                        "operation": self.queue,
                        "http_method": method,
                        "http_backend": getattr(ctx.clt, "backend", "unknown"),
                        "source": source,
                        "$current_url": f"{source}://twscrape/gql/{self.queue}",
                    },
                )
                rep = await ctx.req(method, url, params=params)
                setattr(rep, "__username", ctx.acc.username)
                await self._check_rep(rep)

                ctx.req_count += 1  # count only successful
                ctx.fails = dict.fromkeys(ctx.fails, 0)  # budget is per request, not per crawl

                # The last allowed request can succeed; the next one needs another account.
                if int(rep.headers.get("x-rate-limit-remaining", -1)) == 0:
                    limit_reset = int(rep.headers.get("x-rate-limit-reset", -1))
                    if limit_reset > 0:
                        logger.debug(f"Rate limited: {rep.status_code:3d} - {req_id(rep)}")
                        await self._close_ctx(limit_reset)
                return rep
            except GqlFeaturesOutdatedError as e:
                # X names the flags it wants, so set them and retry once. GQL_FEATURES still
                # needs a permanent update — the warning says so — but a stale dict shouldn't
                # take every caller down until the next release.
                missing = parse_missing_features(str(e))
                if features_retried or not add_missing_features(params, missing):
                    LogOnce.once((self.queue, str(e)), "ERROR", f"[DEV] {e}")
                    raise

                healed.update(missing)
                features_retried = True
                LogOnce.once(
                    (self.queue, "healed", frozenset(missing)),
                    "WARNING",
                    f"[DEV] Update required: {self.queue} needs GQL_FEATURES {missing}, "
                    "set true for now. Update GQL_FEATURES in api.py to fix this permanently.",
                )
                continue
            except Repeated404Error:
                # X refuses some endpoints to a suspended account with the same empty 404 as a
                # bad transaction ID; only verify_credentials tells them apart. A dead session
                # never gets here: X answers it 401, handled by _check_rep.
                if not await ctx.is_suspended():
                    raise

                await self.pool.mark_restricted(ctx.acc.username)
                msg = self._format_ctx_error(ctx, "404 with every transaction ID")
                msg = f"{msg}; account suspended by X, marked restricted"
                if self.queue in RESTRICTED_QUEUES:
                    logger.warning(msg)
                    await self._close_ctx()
                    continue

                # restricted doesn't keep the account off this queue: lock it so it isn't picked again
                logger.warning(f"{msg}. Report: https://github.com/vladkens/twscrape/issues")
                await self._close_ctx(utc.ts() + UNLISTED_QUEUE_LOCK)
                continue
            except AbortReqError:
                # abort all queries; raise rather than return None, which callers
                # can't tell from "no data"
                raise
            except HandledError:
                # retry with new account
                continue
            except XClIdAccountError as e:
                # X serves the logged-out app when the cookies no longer authenticate:
                # the API answers 401 "(32) Could not authenticate you" to the same session
                logger.warning(self._format_ctx_error(ctx, e))
                await self._close_ctx(inactive=True, msg=str(e))
                continue
            except XClIdParseError as e:
                logger.error(
                    f"{self._format_ctx_error(ctx, e)}; "
                    "Report: https://github.com/vladkens/twscrape/issues"
                )
                await self._close_ctx()
                raise
            except (NetworkError, ConnectError) as e:
                # transport failed, retry same account with backoff, then cool it down and rotate
                if await ctx.retry(FailKind.TRANSPORT):
                    continue

                logger.warning(f"{self._format_ctx_error(ctx, e)}; cooling account for 60s")
                await self._close_ctx(utc.ts() + 60)
                continue
            except Exception as e:
                if ctx.fail(FailKind.UNKNOWN):
                    continue

                msg = [
                    "Unknown error. Account timeouted for 15 minutes.",
                    "Create issue please: https://github.com/vladkens/twscrape/issues",
                    "If it mistake, you can unlock accounts with `twscrape reset_locks`. "
                    f"Err: {self._format_ctx_error(ctx, e)}",
                ]

                logger.warning(" ".join(msg))
                await self._close_ctx(utc.ts() + 60 * 15)  # 15 minutes
