# Accounts, limits and proxies

## Accounts

Add username/password accounts from a file:

```bash
twscrape add_accounts ./accounts.txt username:password:email:email_password
twscrape login_accounts
```

`twscrape login_accounts` starts the login flow for each inactive account. If X asks for email verification and `email_password` is available, twscrape tries to read the code through IMAP and saves the resulting cookies for later use. When X refuses password login, the log shows `(366) flow name login is currently not accessible`: add such accounts from browser cookies, see [Start with cookies](../readme.md#-start-with-cookies).

`line_format` describes how each line is split. Supported tokens:

- `username` - required
- `password` - required
- `email` - required
- `email_password` - used to fetch email verification codes through IMAP
- `cookies` - cookie string, JSON, base64, or another format accepted by the parser
- `_` - skip column

Example account file:

```text
username:password:email:email password:user_agent:cookies
```

Command:

```bash
twscrape add_accounts ./accounts.txt username:password:email:email_password:_:cookies
```

If IMAP is unavailable, enter verification codes manually:

```bash
twscrape login_accounts --manual
twscrape relogin user1 user2 --manual
twscrape relogin_failed --manual
```

Inspect and maintain the pool:

```bash
twscrape accounts
twscrape stats
twscrape relogin user1 user2
twscrape relogin_failed
twscrape reactivate user1 user2
twscrape deactivate user1 user2
twscrape reset_locks
twscrape delete_inactive
twscrape del_accounts user1 user2
```

`twscrape accounts` prints the current account state:

```text
username  logged_in  active  restricted  last_used            total_req  error_msg
user1     True       True    False       2023-05-20 03:20:40  100        None
user2     True       True    True        2023-05-20 03:25:45  120        None
user3     False      False   False       None                 120        Login error
```

## Limits

`limit` is the target number of parsed objects, not a page size. X/Twitter controls page size per endpoint, so a call can return fewer or more objects than requested.

Rate limits are tracked per account and per endpoint. When an account is limited for one operation, twscrape locks it for that operation until the reset time and tries another active account.

X suspends some accounts into a read-only mode: they still work on most operations, but `SearchTimeline`, `UsersByRestIds` and `ListLatestTweetsTimeline` answer them with a 404. After three 404s in a row on any operation, twscrape asks X whether the account is suspended; if so, it marks the account `restricted`, no longer uses it for those operations, and tries another active account. `twscrape reactivate` clears the mark.

When `SearchTimeline` explicitly rejects a suspended account with the `LatestTabSrpDenySuspendedUsers` error, twscrape applies the same restriction immediately.

`user_tweets` and `user_tweets_and_replies` are limited by X/Twitter to about 3200 tweets.

## Proxy

Use a proxy per account, per API instance, or for CLI commands:

```python
await api.pool.add_account(
    "user1",
    "pass1",
    "user1@example.com",
    "email_pass1",
    proxy="http://login:pass@example.com:8080",
)

api = API(proxy="http://login:pass@example.com:8080")
doc = await api.user_by_login("xdevelopers")
```

```bash
TWS_PROXY=socks5://user:pass@127.0.0.1:1080 twscrape user_by_login xdevelopers
```

Proxy priority:

1. `api.proxy`
2. `TWS_PROXY`
3. account proxy

Do not set `api.proxy` or `TWS_PROXY` when you want per-account proxies to be used.
