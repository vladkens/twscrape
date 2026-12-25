<div align="center">

<h1>twscrape</h1>

**Search and read X/Twitter from Python or the terminal**

[<img src="https://badges.ws/pypi/v/twscrape" alt="version" />](https://pypi.org/project/twscrape)
[<img src="https://badges.ws/pypi/python/twscrape" alt="py versions" />](https://pypi.org/project/twscrape)
[<img src="https://badges.ws/pypi/dm/twscrape" alt="downloads" />](https://pypi.org/project/twscrape)
[<img src="https://badges.ws/github/license/vladkens/twscrape" alt="license" />](https://github.com/vladkens/twscrape/blob/main/LICENSE)
[<img src="https://badges.ws/badge/-/buy%20me%20a%20coffee/ff813f?icon=buymeacoffee&label" alt="donate" />](https://buymeacoffee.com/vladkens)

</div>

`twscrape` is an async Python library and CLI for X/Twitter's Search and GraphQL endpoints. It runs on your own pool of accounts, switches to the next one when an endpoint is rate-limited, and returns typed models or X's raw responses.

<div align="center">
  <img src="https://github.com/vladkens/twscrape/blob/assets/twscrape-v0.22.webp?raw=true" alt="twscrape in a terminal: add an account from cookies, read a profile, save its tweets" />
</div>

## 🌟 Features

- 🔎 **Search, profiles and timelines**, replies, followers, lists, communities, trends
- 🔄 **Switches accounts by itself** when one hits an endpoint's rate limit
- 🍪 **Your browser's cookies** are enough to add an account, no password needed
- 📦 Typed models for tweets and users, or X's raw JSON
- ⚡ Async: run many searches at the same time
- 🌍 A proxy for each account, or one for all
- 💾 Accounts, sessions and limits kept in one SQLite file
- ⌨️ A CLI that prints JSON Lines, ready for `jq`

## 📣 Promoted

<p align="center">
  <a href="https://readposts.pages.dev/?ref=twscrape"><img src=".github/readposts.png" alt="Readposts: X data API without accounts or proxies" width="100%"></a>
</p>

[**Readposts**](https://readposts.pages.dev/?ref=twscrape) is a planned X data API: raw posts or ready summaries, with no accounts to run. Tell us what you need.

## 📥 Installation

```sh
pip install twscrape
```

Requests go through [curl-cffi](https://github.com/lexiforest/curl_cffi) with a browser's TLS fingerprint, which some calls need, such as `user_by_id`. If something breaks, `TWS_HTTP_BACKEND=httpx` switches to `httpx`.

## 🍪 Start with cookies

`twscrape` requires authorized X/Twitter accounts. The most stable setup is to add an account from browser cookies containing `auth_token` and `ct0`. The recommended way to export them from your current browser profile is [unjar](https://github.com/vladkens/unjar):

```bash
unjar x.com -f header | twscrape add_cookie my_account
twscrape accounts
twscrape search "from:xdevelopers lang:en" --limit=20
```

`my_account` is a local identifier; `twscrape` does not verify that it matches the X username stored in the cookies. Run the same command again to replace its saved session while preserving credentials, statistics, locks, and proxy settings.

Alternatively, let the CLI prompt securely for cookies copied from x.com -> DevTools (F12) -> Application -> Cookies:

```bash
twscrape add_cookie my_account
```

Cookie accounts that include `auth_token` and `ct0` are activated immediately; no `login_accounts` step is needed.

Ready-to-use cookie accounts are available from [this provider](https://kutt.to/ueeM5f). This is a referral link.

X/Twitter's Terms of Service discourage using multiple accounts. Use this project responsibly and at your own discretion.

More ways to add accounts, a login by password, and what X limits: [docs/accounts.md](https://github.com/vladkens/twscrape/blob/main/docs/accounts.md).

## 🐍 Python

```python
import asyncio
from twscrape import API, gather


async def main():
    api = API()  # or API("accounts.db")

    # Add once; the session is stored in the account database.
    await api.pool.add_account_cookies("my_account", "auth_token=xxx; ct0=yyy")

    user = await api.user_by_login("xdevelopers")
    print(user.id, user.username, user.followersCount)

    tweets = await gather(api.search("from:xdevelopers lang:en", limit=20))
    for tweet in tweets:
        print(tweet.id, tweet.user.username, tweet.rawContent)


if __name__ == "__main__":
    asyncio.run(main())
```

Every method, raw responses and errors: [docs/api.md](https://github.com/vladkens/twscrape/blob/main/docs/api.md).

## ⌨️ CLI

```sh
twscrape search "python lang:en" --limit=20       # tweets from search, one JSON per line
twscrape user_by_login xdevelopers                # a profile
twscrape user_tweets 2244994945 --limit=20        # its tweets, by user ID
twscrape tweet_replies TWEET_ID --limit=20        # replies to a tweet
twscrape followers 2244994945 --limit=20 --raw    # X's raw responses
twscrape accounts                                 # your accounts and their state
twscrape --db research.db search "python"         # another account database
```

`twscrape` lists the commands, `twscrape search --help` the options of one.

## ⚙️ Environment

| Variable | What it does |
| --- | --- |
| `TWS_PROXY` | global proxy for all accounts |
| `TWS_WAIT_EMAIL_CODE` | email verification timeout in seconds, default `30` |
| `TWS_RAISE_WHEN_NO_ACCOUNT` | raise `NoAccountError` instead of waiting; accepts `false`, `0`, `true`, `1` |
| `TWS_HTTP_BACKEND` | `curl` (default) or `httpx` |
| `TWS_LOG_LEVEL` | logger level, default `INFO` |
| `TWS_TELEMETRY=0` | disable anonymous telemetry |

`twscrape` collects anonymous, aggregated telemetry about used GraphQL operation names and the selected HTTP backend. It does not collect usernames, cookies, proxies, queries, request URLs, or response bodies. Disable it with `TWS_TELEMETRY=0`.

## 🔍 See also

- [twitter-advanced-search](https://github.com/igorbrigadir/twitter-advanced-search) - guide on search filters
- [TweeterPy](https://github.com/iSarabjitDhiman/TweeterPy) - another X client
- [twitter-api-client](https://github.com/trevorhobenshield/twitter-api-client) - implementation of Twitter's v1, v2, and GraphQL APIs

## 🤝 Contributing

Pull requests are welcome, including ones made with agents: point yours at [agents.md](https://github.com/vladkens/twscrape/blob/main/agents.md).

## 📝 License

Distributed under the [MIT License](https://github.com/vladkens/twscrape/blob/main/LICENSE).
