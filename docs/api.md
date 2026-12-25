# Python API

`gather()` is a convenience helper. You can stream results directly:

```python
async for tweet in api.search("open source lang:en", limit=100):
    print(tweet.id, tweet.rawContent)
```

Configure what happens when no account is immediately available:

```python
api = API(raise_when_no_account=True, wait_timeout=30, wait_interval=1)
```

`wait_timeout` limits how long to wait for a locked account, `wait_interval` controls how often the pool checks again, and `raise_when_no_account` raises `NoAccountError` instead of ending the operation. By default, twscrape waits indefinitely while active accounts are locked.

X answers a banned session with a 403 that gives no reason, so twscrape deactivates the account on it. Working accounts sometimes get it too: `API(deactivate_on_403=False)` cools the account for 15 minutes instead, at the cost of retrying a banned one every 15 minutes.

X sometimes sends a tweet without its author's profile. The tweet is still returned, with a placeholder `tweet.user` (the same goes for retweeted and quoted tweets): only `id` is known, plus `username` and sometimes `displayname` when the referencing tweet names the author. Its counts are 0, `created` is the Unix epoch and `profileImageUrl` is empty, which never happens for a real profile, so check `tweet.user.profileImageUrl == ""` before storing user stats.

Search defaults to the Latest tab. Pass `kv={"product": "Top"}` or `kv={"product": "Media"}` to use another search product:

```python
tweets = await gather(api.search("python", limit=20, kv={"product": "Top"}))
```

Every parsed method has a `_raw` version for the original response wrapper:

```python
async for rep in api.search_raw("from:xdevelopers", limit=20):
    print(rep.status_code, rep.json())
```

When breaking out of an async generator early, close it with `contextlib.aclosing` so the account lock is released promptly:

```python
from contextlib import aclosing

async with aclosing(api.search("elon musk")) as gen:
    async for tweet in gen:
        if tweet.id < 200:
            break
```

## Methods

Search:

```python
await gather(api.search("elon musk", limit=20))  # list[Tweet]
await gather(api.search("elon musk", limit=20, kv={"product": "Top"}))  # Top tab
await gather(api.search_user("openai", limit=20))  # list[User]
await gather(api.search_trend("python", limit=20))  # list[Trend]
```

Tweets:

```python
tweet_id = 20

await api.tweet_details(tweet_id)  # Tweet
await api.tweets_by_ids([tweet_id, 1649191520250245121])  # list[Tweet | None], in request order
await gather(api.tweet_replies(tweet_id, limit=20))  # list[Tweet]
await gather(api.tweet_thread(tweet_id, limit=20))  # list[Tweet]
await gather(api.retweeters(tweet_id, limit=20))  # list[User]
await gather(api.bookmarks(limit=20))  # list[Tweet]
```

Users and timelines:

```python
user_login = "xdevelopers"
user_id = 2244994945

await api.user_by_id(user_id)  # User
await api.users_by_ids([user_id, 783214])  # list[User | None], in request order
await api.user_by_login(user_login)  # User
await api.user_about(user_login)  # AccountAbout
await gather(api.following(user_id, limit=20))  # list[User]
await gather(api.followers(user_id, limit=20))  # list[User]
await gather(api.verified_followers(user_id, limit=20))  # list[User]
await gather(api.subscriptions(user_id, limit=20))  # list[User]
await gather(api.user_tweets(user_id, limit=20))  # list[Tweet]
await gather(api.user_tweets_and_replies(user_id, limit=20))  # list[Tweet]
await gather(api.user_media(user_id, limit=20))  # list[Tweet]
```

Lists:

```python
list_id = 123456789

await gather(api.list_timeline(list_id, limit=20))  # list[Tweet]
await gather(api.list_members(list_id, limit=20))  # list[User]
```

Communities:

```python
community_id = 1501272736215322629

await api.community_info(community_id)  # Community
await gather(api.community_members(community_id, limit=20))  # list[User]
await gather(api.community_moderators(community_id, limit=20))  # list[User]
await gather(api.community_tweets(community_id, limit=20))  # list[Tweet]
```

Trends:

```python
await gather(api.trends("news"))  # list[Trend]
await gather(api.trends("sport"))  # list[Trend]
await gather(api.trends("entertainment"))  # list[Trend]
await gather(api.trends("VGltZWxpbmU6DAC2CwABAAAACHRyZW5kaW5nAAA="))  # list[Trend]
```

Parsed `Tweet`, `User`, `Community`, and trend objects can be converted with `.dict()` or `.json()`.

## Errors

A failed request raises instead of looking like an empty result:

- `AbortReqError` when twscrape gives up on a request, for example on an HTML block page, including `GqlFeaturesOutdatedError` when X requires GraphQL features twscrape can't enable
- `ApiError`, its subclass, when X answers with errors and no data; a busy or timed-out X (`LoadShed`, `DeadlineExceeded`) is retried a few times first
- `XClIdParseError` when the X client transaction ID can't be generated
- `ParseError` when `tweet_details()`, `tweets_by_ids()`, `user_about()` or `community_info()` gets the requested object but twscrape can't parse it; its subclass `UserParseError` for `user_by_id()`, `users_by_ids()` and `user_by_login()`

A paginated method raises on the page that failed, after yielding the earlier pages, and skips single items it can't parse. `None` from `tweet_details()`, `user_by_id()`, `user_by_login()`, `user_about()` or `community_info()`, or in place of an item in the `users_by_ids()` or `tweets_by_ids()` list, means X has no such object (or no account was available and `raise_when_no_account` is off). In the CLI, a failed request exits with code 1 without a traceback.
