import base64
import json
import os
from typing import Any

import pytest

from twscrape.account import Account
from twscrape.accounts_pool import NoAccountError
from twscrape.api import API, SEARCH_GQL_FEATURES
from twscrape.models import parse_tweets
from twscrape.queue_client import AbortReqError, ApiError
from twscrape.utils import gather, get_env_bool

from .mock_http import MockClient

DATA_DIR = os.path.join(os.path.dirname(__file__), "mocked-data")

CLOUDFLARE_BLOCK = {
    "status_code": 403,
    "text": "<html>blocked</html>",
    "headers": {"content-type": "text/html", "cf-ray": "abc123"},
}
# Seen in production: "API unknown error: 200 - ... - (-1) DeadlineExceeded: Unspecified"
DEADLINE_EXCEEDED = {"json": {"errors": [{"code": -1, "message": "DeadlineExceeded: Unspecified"}]}}


class MockedError(Exception):
    pass


def load(name: str) -> Any:
    with open(os.path.join(DATA_DIR, f"{name}.json")) as f:
        return json.load(f)


# Seen in production on UserByRestId: the error comes with an empty `user`
DEADLINE_EXCEEDED_EMPTY_USER = {"json": load("_issue_346_deadline_exceeded_empty_user")}

FAILED_REQUESTS = [
    (CLOUDFLARE_BLOCK, 1, AbortReqError),
    # DeadlineExceeded is retried on the same account before it raises
    (DEADLINE_EXCEEDED, 3, ApiError),
    (DEADLINE_EXCEEDED_EMPTY_USER, 3, ApiError),
]


@pytest.fixture
def api_http(api_mock: API, monkeypatch):
    async def fake_sleep(secs):
        pass

    mock = MockClient()
    monkeypatch.setattr("twscrape.queue_client.asyncio.sleep", fake_sleep)
    monkeypatch.setattr(Account, "make_client", lambda self, proxy=None: mock)
    return api_mock, mock


GQL_GEN = [
    "search",
    "tweet_replies",
    "tweet_thread",
    "retweeters",
    "followers",
    "following",
    "user_tweets",
    "user_tweets_and_replies",
    "list_timeline",
    "trends",
    "list_members",
    "community_members",
    "community_moderators",
    "community_tweets",
]


async def test_gql_params(api_mock: API, monkeypatch):
    for func in GQL_GEN:
        args = []

        def mock_gql_items(*a, **kw):
            args.append((a, kw))
            raise MockedError()

        try:
            monkeypatch.setattr(api_mock, "_gql_items", mock_gql_items)
            await gather(getattr(api_mock, func)("user1", limit=100, kv={"count": 100}))
        except MockedError:
            pass

        assert len(args) == 1, f"{func} not called once"
        # Parsed generators count unique items, so raw pagination runs until
        # enough distinct results have passed the parser.
        assert args[0][1]["limit"] == -1, f"raw limit not disabled in {func}"
        assert args[0][0][1]["count"] == 100, f"count not changed in {func}"


async def test_search_timeline_matches_x_web_request(api_mock: API, monkeypatch):
    calls = []

    def mock_gql_items(*args, **kwargs):
        calls.append((args, kwargs))
        raise MockedError()

    monkeypatch.setattr(api_mock, "_gql_items", mock_gql_items)

    with pytest.raises(MockedError):
        await gather(api_mock.search("الهام حمیدی", limit=20))

    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[0].endswith("/SearchTimeline")
    assert args[1] == {
        "rawQuery": "الهام حمیدی",
        "count": 20,
        "product": "Top",
        "querySource": "typed_query",
        "withGrokTranslatedBio": True,
        "withQuickPromoteEligibilityTweetFields": False,
    }
    assert kwargs["ft"] == SEARCH_GQL_FEATURES
    assert kwargs["use_default_features"] is False
    assert kwargs["toggles"] is None
    assert kwargs["limit"] == -1


async def test_search_timeline_variables_can_be_overridden(api_mock: API, monkeypatch):
    calls = []

    def mock_gql_items(*args, **kwargs):
        calls.append((args, kwargs))
        raise MockedError()

    monkeypatch.setattr(api_mock, "_gql_items", mock_gql_items)

    with pytest.raises(MockedError):
        await gather(
            api_mock.search(
                "python",
                limit=10,
                kv={
                    "product": "Latest",
                    "count": 40,
                    "withGrokTranslatedBio": False,
                },
            )
        )

    variables = calls[0][0][1]
    assert variables["product"] == "Latest"
    assert variables["count"] == 40
    assert variables["withGrokTranslatedBio"] is False


async def test_trends_timeline_ids(api_mock: API, monkeypatch):
    # X answers an unpadded timelineId with "(-1) Internal server error"
    sent = []

    def mock_gql_items(*a, **kw):
        sent.append(a[1]["timelineId"])
        raise MockedError()

    monkeypatch.setattr(api_mock, "_gql_items", mock_gql_items)
    tabs = ("trending", "news", "sport", "entertainment")
    for tab in tabs:
        with pytest.raises(MockedError):
            await gather(api_mock.trends(tab))

    for tab, timeline_id in zip(tabs, sent):
        assert len(timeline_id) % 4 == 0, f"{tab}: {timeline_id} is not padded"
        decoded = base64.b64decode(timeline_id, validate=True)
        assert decoded.startswith(b"Timeline:") and tab.encode() in decoded, tab


async def test_article_rich_content_only_in_tweet_details(api_mock: API, monkeypatch):
    # full article content state is ~80 KB per tweet, so timelines request previews only
    args = []

    def mock_gql_items(*a, **kw):
        args.append(kw)
        raise MockedError()

    async def mock_gql_item(*a, **kw):
        args.append(kw)

    monkeypatch.setattr(api_mock, "_gql_items", mock_gql_items)
    monkeypatch.setattr(api_mock, "_gql_item", mock_gql_item)
    for func in ("search", "list_timeline"):
        with pytest.raises(MockedError):
            await gather(getattr(api_mock, func)("1", limit=10))

    await api_mock.tweet_details(1)
    assert [x.get("toggles") for x in args] == [
        None,  # SearchTimeline mirrors the browser request and omits fieldToggles
        {"withArticleRichContentState": False},
        {"withArticleRichContentState": True},
    ]


async def test_users_by_ids_sends_ids_as_strings(api_mock: API, monkeypatch):
    args = []

    async def mock_gql_item(*a, **kw):
        args.append(a)

    monkeypatch.setattr(api_mock, "_gql_item", mock_gql_item)
    await api_mock.users_by_ids_raw([44196397, 49074665])

    op, kv = args[0][:2]
    assert op.endswith("/UsersByRestIds")
    assert kv == {"userIds": ["44196397", "49074665"]}


async def test_raise_when_no_account(api_mock: API):
    await api_mock.pool.delete_accounts(["user1"])
    assert len(await api_mock.pool.get_all()) == 0

    assert get_env_bool("TWS_RAISE_WHEN_NO_ACCOUNT") is False
    os.environ["TWS_RAISE_WHEN_NO_ACCOUNT"] = "1"
    assert get_env_bool("TWS_RAISE_WHEN_NO_ACCOUNT") is True

    with pytest.raises(NoAccountError):
        await gather(api_mock.search("foo", limit=10))

    with pytest.raises(NoAccountError):
        await api_mock.user_by_id(123)

    del os.environ["TWS_RAISE_WHEN_NO_ACCOUNT"]
    assert get_env_bool("TWS_RAISE_WHEN_NO_ACCOUNT") is False


# https://github.com/vladkens/twscrape/issues/346
# A failed request must raise; None (or an empty generator) is kept for X's own
# "no data" answers, recorded from X in the _issue_346_*.json files.


@pytest.mark.parametrize(
    "method,arg,data",
    [
        ("user_by_id", 1, "_issue_346_user_by_id_not_found"),
        ("user_by_login", "coalition_peaks", "_issue_346_user_by_login_not_found"),
        ("user_by_id", 17161988, "_issue_346_user_suspended"),
    ],
)
async def test_user_lookup_returns_none_when_x_has_no_user(api_http, method, arg, data):
    api, mock = api_http
    mock.add_response(json=load(data))

    assert await getattr(api, method)(arg) is None


async def test_users_by_ids_keeps_request_order(api_http):
    # One entry per requested ID, in request order: normal, not found ({}), suspended and
    # deactivated (UserUnavailable)
    api, mock = api_http
    mock.add_response(json=load("_users_by_ids_states"))

    users = await api.users_by_ids([44196397, 49074665, 429952163, 68001309])
    assert users is not None
    assert [x.id if x else None for x in users] == [44196397, None, None, None]


@pytest.mark.parametrize("response,tries,error", FAILED_REQUESTS)
@pytest.mark.parametrize(
    "method,arg",
    [("user_by_id", 123), ("user_by_login", "someone"), ("users_by_ids", [123, 456])],
)
async def test_user_lookup_raises_when_request_fails(api_http, method, arg, response, tries, error):
    api, mock = api_http
    for _ in range(tries):
        mock.add_response(**response)

    with pytest.raises(error):
        await getattr(api, method)(arg)


async def test_user_tweets_of_unavailable_user_ends_without_error(api_http):
    # Protected or suspended account: X answers with UserUnavailable and no timeline
    api, mock = api_http
    mock.add_response(json=load("_issue_346_user_tweets_unavailable"))

    assert await gather(api.user_tweets(123)) == []


@pytest.mark.parametrize("response,tries,error", FAILED_REQUESTS)
async def test_user_tweets_raises_when_page_fails_mid_pagination(api_http, response, tries, error):
    api, mock = api_http
    page = load("raw_user_tweets")  # has a Bottom cursor
    mock.add_response(json=page)
    for _ in range(tries):
        mock.add_response(**response)

    tweets = []
    with pytest.raises(error):
        async for tweet in api.user_tweets(123):
            tweets.append(tweet)

    # the caller keeps what was yielded before the failure
    assert [x.id for x in tweets] == [x.id for x in parse_tweets(page)]
    assert mock._queue == []
