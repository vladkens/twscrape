import argparse
import asyncio
import io
import json

import pytest

from tests.test_parser import TWEETS_BY_IDS, fake_rep
from twscrape import ApiError, ParseError, UserParseError, XClIdParseError, cli


def test_reactivate_command(tmp_path, monkeypatch):
    db_path = tmp_path / "accounts.db"
    pool = cli.AccountsPool(db_path)

    async def add_inactive_accounts():
        for x in ("user1", "user2"):
            await pool.add_account(x, "pass1", "email1", "ep1", cookies="auth_token=a; ct0=b")
            await pool.mark_inactive(x, "session expired")

    asyncio.run(add_inactive_accounts())
    monkeypatch.setenv("TWS_TELEMETRY", "0")
    argv = ["twscrape", "--db", str(db_path), "reactivate", "user1", "user2"]
    monkeypatch.setattr(cli.sys, "argv", argv)

    cli.run()

    for x in ("user1", "user2"):
        account = asyncio.run(pool.get(x))
        assert account.active is True
        assert account.error_msg is None


def test_deactivate_command(tmp_path, monkeypatch):
    db_path = tmp_path / "accounts.db"
    pool = cli.AccountsPool(db_path)

    async def add_active_accounts():
        for x in ("user1", "user2"):
            await pool.add_account(x, "pass1", "email1", "ep1", cookies="auth_token=a; ct0=b")

    asyncio.run(add_active_accounts())
    monkeypatch.setenv("TWS_TELEMETRY", "0")
    argv = ["twscrape", "--db", str(db_path), "deactivate", "user1", "user2"]
    monkeypatch.setattr(cli.sys, "argv", argv)

    cli.run()

    for x in ("user1", "user2"):
        account = asyncio.run(pool.get(x))
        assert account.active is False
        assert account.error_msg == "Deactivated manually"


@pytest.mark.parametrize(
    "error",
    [
        ApiError("API error: 200 - UserByRestId - (-1) Dependency: Unspecified"),
        XClIdParseError("Signing script not found"),
        UserParseError("Failed to parse user 123"),
        ParseError("Failed to parse tweet 123"),
    ],
)
def test_request_error_exits_with_one_line(tmp_path, monkeypatch, error):
    async def mock_user_by_id(self, uid, kv=None):
        raise error

    logs = []
    monkeypatch.setenv("TWS_TELEMETRY", "0")
    monkeypatch.setattr(cli.API, "user_by_id", mock_user_by_id)
    monkeypatch.setattr(cli.logger, "error", logs.append)
    db_path = str(tmp_path / "accounts.db")
    monkeypatch.setattr(cli.sys, "argv", ["twscrape", "--db", db_path, "user_by_id", "123"])

    with pytest.raises(SystemExit) as exc:
        cli.run()

    assert exc.value.code == 1
    assert logs == [f"{type(error).__name__}: {error}"]


async def test_add_cookie_uses_arg_cookies(tmp_path, monkeypatch):
    called = {}

    async def mock_add_account_cookies(self, username, cookies):
        called["username"] = username
        called["cookies"] = cookies

    monkeypatch.setattr(cli.AccountsPool, "add_account_cookies", mock_add_account_cookies)

    args = argparse.Namespace(
        command="add_cookie",
        debug=False,
        db=str(tmp_path / "test.db"),
        email_first=False,
        manual=False,
        username="user1",
        cookies="auth_token=token; ct0=csrf",
    )

    await cli.main(args)

    assert called == {"username": "user1", "cookies": "auth_token=token; ct0=csrf"}


async def test_add_cookie_prompts_securely_when_missing(tmp_path, monkeypatch):
    called = {}

    async def mock_add_account_cookies(self, username, cookies):
        called["username"] = username
        called["cookies"] = cookies

    def mock_getpass(prompt):
        called["prompt"] = prompt
        return "auth_token=prompted; ct0=csrf"

    monkeypatch.setattr(cli.AccountsPool, "add_account_cookies", mock_add_account_cookies)
    monkeypatch.setattr(cli.getpass, "getpass", mock_getpass)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)

    args = argparse.Namespace(
        command="add_cookie",
        debug=False,
        db=str(tmp_path / "test.db"),
        email_first=False,
        manual=False,
        username="user1",
        cookies=None,
    )

    await cli.main(args)

    assert called == {
        "prompt": "cookies (e.g. auth_token=xxx; ct0=yyy): ",
        "username": "user1",
        "cookies": "auth_token=prompted; ct0=csrf",
    }


async def test_add_cookie_reads_stdin(tmp_path, monkeypatch):
    called = {}

    async def mock_add_account_cookies(self, username, cookies):
        called["username"] = username
        called["cookies"] = cookies

    monkeypatch.setattr(cli.AccountsPool, "add_account_cookies", mock_add_account_cookies)
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("auth_token=token; ct0=csrf\n"))

    args = argparse.Namespace(
        command="add_cookie",
        debug=False,
        db=str(tmp_path / "test.db"),
        email_first=False,
        manual=False,
        username="user1",
        cookies=None,
    )

    await cli.main(args)

    assert called == {"username": "user1", "cookies": "auth_token=token; ct0=csrf"}


async def test_add_accounts_prints_next_step(tmp_path, monkeypatch, capsys):
    called = {}

    async def mock_load_from_file(self, file_path, line_format):
        called["file_path"] = file_path
        called["line_format"] = line_format

    monkeypatch.setattr(cli.AccountsPool, "load_from_file", mock_load_from_file)

    args = argparse.Namespace(
        command="add_accounts",
        debug=False,
        db=str(tmp_path / "test.db"),
        email_first=False,
        manual=False,
        file_path="accounts.txt",
        line_format="username:password:email:email_password",
    )

    await cli.main(args)

    out = capsys.readouterr().out
    assert called == {
        "file_path": "accounts.txt",
        "line_format": "username:password:email:email_password",
    }
    assert "twscrape login_accounts" in out


async def test_search_prints_parsed_tweets(tmp_path, monkeypatch, capsys):
    async def mock_search_raw(self, q, limit=-1, kv=None):
        yield fake_rep("raw_search")

    monkeypatch.setattr(cli.API, "search_raw", mock_search_raw)

    args = argparse.Namespace(
        command="search",
        debug=False,
        db=str(tmp_path / "test.db"),
        email_first=False,
        manual=False,
        raw=False,
        arg_name="query",
        query="elon musk lang:en",
        limit=1,
    )

    await cli.main(args)

    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) > 0
    doc = json.loads(out[0])
    assert isinstance(doc["id"], int)
    assert doc["user"]["username"] is not None


async def test_user_by_id_prints_parsed_user(tmp_path, monkeypatch, capsys):
    async def mock_user_by_id_raw(self, uid, kv=None):
        return fake_rep("raw_user_by_id")

    monkeypatch.setattr(cli.API, "user_by_id_raw", mock_user_by_id_raw)

    args = argparse.Namespace(
        command="user_by_id",
        debug=False,
        db=str(tmp_path / "test.db"),
        email_first=False,
        manual=False,
        raw=False,
        arg_name="user_id",
        user_id=2244994945,
    )

    await cli.main(args)

    doc = json.loads(capsys.readouterr().out.strip())
    assert doc["id"] == 2244994945
    assert doc["username"] == "XDevelopers"


async def test_user_by_login_prints_parsed_user(tmp_path, monkeypatch, capsys):
    async def mock_user_by_login_raw(self, login, kv=None):
        return fake_rep("raw_user_by_login")

    monkeypatch.setattr(cli.API, "user_by_login_raw", mock_user_by_login_raw)

    args = argparse.Namespace(
        command="user_by_login",
        debug=False,
        db=str(tmp_path / "test.db"),
        email_first=False,
        manual=False,
        raw=False,
        arg_name="username",
        username="xdevelopers",
    )

    await cli.main(args)

    doc = json.loads(capsys.readouterr().out.strip())
    assert doc["id"] == 2244994945
    assert doc["username"] == "XDevelopers"


def test_users_by_ids_prints_one_line_per_id(tmp_path, monkeypatch, capsys):
    async def mock_users_by_ids_raw(self, uids, kv=None):
        assert uids == [44196397, 49074665, 429952163, 68001309]
        return fake_rep("_users_by_ids_states")

    monkeypatch.setenv("TWS_TELEMETRY", "0")
    monkeypatch.setattr(cli.API, "users_by_ids_raw", mock_users_by_ids_raw)
    db_path = str(tmp_path / "accounts.db")
    ids = ["44196397", "49074665", "429952163", "68001309"]
    monkeypatch.setattr(cli.sys, "argv", ["twscrape", "--db", db_path, "users_by_ids", *ids])

    cli.run()

    lines = capsys.readouterr().out.strip().split("\n")
    assert json.loads(lines[0])["id"] == 44196397
    assert lines[1:] == [cli.to_str(None)] * 3


def test_tweets_by_ids_prints_one_line_per_id(tmp_path, monkeypatch, capsys):
    async def mock_tweets_by_ids_raw(self, twids, kv=None):
        assert twids == TWEETS_BY_IDS
        return fake_rep("_tweets_by_ids_states")

    monkeypatch.setenv("TWS_TELEMETRY", "0")
    monkeypatch.setattr(cli.API, "tweets_by_ids_raw", mock_tweets_by_ids_raw)
    db_path = str(tmp_path / "accounts.db")
    ids = [str(x) for x in TWEETS_BY_IDS]
    monkeypatch.setattr(cli.sys, "argv", ["twscrape", "--db", db_path, "tweets_by_ids", *ids])

    cli.run()

    lines = capsys.readouterr().out.strip().split("\n")
    assert [json.loads(lines[i])["id"] for i in (0, 3)] == [TWEETS_BY_IDS[0], TWEETS_BY_IDS[3]]
    assert lines[1:3] == [cli.to_str(None)] * 2


async def test_tweet_details_raw_prints_raw_json(tmp_path, monkeypatch, capsys):
    async def mock_tweet_details_raw(self, twid, kv=None):
        return fake_rep("raw_tweet_details")

    monkeypatch.setattr(cli.API, "tweet_details_raw", mock_tweet_details_raw)

    args = argparse.Namespace(
        command="tweet_details",
        debug=False,
        db=str(tmp_path / "test.db"),
        email_first=False,
        manual=False,
        raw=True,
        arg_name="tweet_id",
        tweet_id=1649191520250245121,
    )

    await cli.main(args)

    doc = json.loads(capsys.readouterr().out.strip())
    assert "data" in doc
    assert "threaded_conversation_with_injections_v2" in json.dumps(doc)


async def test_run_flushes_telemetry(monkeypatch):
    called = []

    async def mock_main(args):
        called.append(("main", args.command))

    async def mock_flush():
        called.append(("flush", None))

    args = argparse.Namespace(command="version")
    monkeypatch.setattr(cli, "main", mock_main)
    monkeypatch.setattr(cli.telemetry, "flush", mock_flush)

    await cli._run(args)

    assert called == [("main", "version"), ("flush", None)]


async def test_run_flushes_telemetry_on_error(monkeypatch):
    called = []

    async def mock_main(args):
        called.append(("main", args.command))
        raise RuntimeError("boom")

    async def mock_flush():
        called.append(("flush", None))

    args = argparse.Namespace(command="version")
    monkeypatch.setattr(cli, "main", mock_main)
    monkeypatch.setattr(cli.telemetry, "flush", mock_flush)

    with pytest.raises(RuntimeError, match="boom"):
        await cli._run(args)

    assert called == [("main", "version"), ("flush", None)]
