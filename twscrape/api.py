from collections import deque
from contextlib import aclosing
from typing import Literal

from .accounts_pool import AccountsPool
from .http import Response
from .logger import logger, set_log_level
from .models import (
    AccountAbout,
    Community,
    Tweet,
    User,
    parse_about,
    parse_community,
    parse_trends,
    parse_tweet,
    parse_tweets,
    parse_user,
    parse_users,
    parse_users_by_ids,
)
from .queue_client import QueueClient
from .utils import encode_params, find_obj, get_by_path

# GraphQL operation IDs used by this module.
# If you add a new endpoint, add it here manually.
# Update this block with: `uv run scripts/update-gql-ops.py`
# This script rewrites the whole block automatically.

# GQL_OPS_CODEGEN
OP_AboutAccountQuery = "TzOG2twZEfhr9KmClvVVqA/AboutAccountQuery"
OP_BlueVerifiedFollowers = "HP_mH6gi0qyrYpnRxVovew/BlueVerifiedFollowers"
OP_Bookmarks = "fjf5b5Lu82lYMSBRhppK2g/Bookmarks"
OP_CommunityQuery = "-ElI1vg3dYbttVMhBhGdLw/CommunityQuery"
OP_CommunityTweetsTimeline = "bKYFeT4aNUQDMHx4gyXIoQ/CommunityTweetsTimeline"
OP_Followers = "Xe3y9_ndZ9-RtWz8zd_wpg/Followers"
OP_Following = "eDqlbOS46zda8jDT8dEQ_Q/Following"
OP_GenericTimelineById = "UToImY30uYcerTaw8gu21w/GenericTimelineById"
OP_ListLatestTweetsTimeline = "UMc_lPEeKz_WiKSY8ZT7yw/ListLatestTweetsTimeline"
OP_ListMembers = "vgA6FHTOKJQ1rJ7iiHc0xw/ListMembers"
OP_Retweeters = "VzgCyBwfqzAvPjK2E4U2vA/Retweeters"
OP_SearchTimeline = "vLHjqbDv7TPFMBkIIO1nOA/SearchTimeline"
OP_TweetDetail = "dQDdKtt882nl-Km98FJGSQ/TweetDetail"
OP_UserByRestId = "mxaYWwt52eAb6OAzYHMVzg/UserByRestId"
OP_UserByScreenName = "AMIBMjtxEEATh4z8V9GtRg/UserByScreenName"
OP_UserCreatorSubscriptions = "mdZ9ngiV6niOd2neFHNDSA/UserCreatorSubscriptions"
OP_UserMedia = "iTSlWbsmD00dAE7Sk9xvIw/UserMedia"
OP_UserTweets = "D6z-FJI2pKuwEeYYxVIGbg/UserTweets"
OP_UserTweetsAndReplies = "FmuxExUC21Xn_C2NwtX5sQ/UserTweetsAndReplies"
OP_UsersByRestIds = "ubfbnAM4qTlMTOYleYhXSg/UsersByRestIds"
OP_membersSliceTimeline_Query = "woAp_YdzAdqnWDrqLTNpAw/membersSliceTimeline_Query"
OP_moderatorsSliceTimeline_Query = "0oYT9GRiWUhrz5xoqFE9uw/moderatorsSliceTimeline_Query"
# GQL_OPS_CODEGEN

GQL_URL = "https://x.com/i/api/graphql"
ARTICLE_FIELD_TOGGLES = {
    "withArticleRichContentState": True,
    "withArticlePlainText": False,
    "withArticleSummaryText": True,
    "withArticleVoiceOver": True,
    "withGrokAnalyze": False,
    "withDisallowedReplyControls": False,
}

GQL_FEATURES = {  # search values here (view source) https://x.com/
    "articles_preview_enabled": True,
    "c9s_tweet_anatomy_moderator_badge_enabled": True,
    "communities_web_enable_tweet_community_results_fetch": True,
    "creator_subscriptions_quote_tweet_preview_enabled": False,
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "freedom_of_speech_not_reach_fetch_enabled": True,
    "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
    "longform_notetweets_consumption_enabled": True,
    "longform_notetweets_inline_media_enabled": True,
    "longform_notetweets_rich_text_read_enabled": True,
    "responsive_web_edit_tweet_api_enabled": True,
    "responsive_web_enhance_cards_enabled": False,
    "responsive_web_graphql_exclude_directive_enabled": True,
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
    "responsive_web_grok_community_note_auto_translation_is_enabled": False,
    "responsive_web_graphql_timeline_navigation_enabled": True,
    "responsive_web_grok_imagine_annotation_enabled": False,
    "responsive_web_media_download_video_enabled": False,
    "responsive_web_profile_redirect_enabled": True,
    "responsive_web_twitter_article_tweet_consumption_enabled": True,
    "rweb_tipjar_consumption_enabled": True,
    "rweb_video_timestamps_enabled": True,
    "standardized_nudges_misinfo": True,
    "tweet_awards_web_tipping_enabled": False,
    "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
    "tweet_with_visibility_results_prefer_gql_media_interstitial_enabled": False,
    "tweetypie_unmention_optimization_enabled": True,
    "verified_phone_label_enabled": False,
    "view_counts_everywhere_api_enabled": True,
    "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
    "premium_content_api_read_enabled": False,
    "profile_label_improvements_pcf_label_in_post_enabled": False,
    "responsive_web_grok_share_attachment_enabled": False,
    "responsive_web_grok_analyze_post_followups_enabled": False,
    "responsive_web_grok_image_annotation_enabled": False,
    "responsive_web_grok_analysis_button_from_backend": False,
    "responsive_web_jetfuel_frame": False,
    "rweb_video_screen_enabled": True,
    "responsive_web_grok_show_grok_translated_post": True,
}


# SearchTimeline feature flags captured from the X web client (2026-12-09).
# Keep this operation-specific: other GraphQL operations continue using GQL_FEATURES.
SEARCH_GQL_FEATURES = {
    "rweb_video_screen_enabled": False,
    "rweb_cashtags_enabled": True,
    "profile_label_improvements_pcf_label_in_post_enabled": True,
    "responsive_web_profile_redirect_enabled": True,
    "rweb_tipjar_consumption_enabled": False,
    "verified_phone_label_enabled": False,
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "responsive_web_graphql_timeline_navigation_enabled": True,
    "premium_content_api_read_enabled": False,
    "communities_web_enable_tweet_community_results_fetch": True,
    "c9s_tweet_anatomy_moderator_badge_enabled": True,
    "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
    "responsive_web_grok_analyze_post_followups_enabled": True,
    "rweb_cashtags_composer_attachment_enabled": True,
    "responsive_web_jetfuel_frame": True,
    "rweb_sports_post_context_enabled": True,
    "x_elections_post_context_enabled": True,
    "responsive_web_grok_share_attachment_enabled": True,
    "responsive_web_grok_annotations_enabled": True,
    "articles_preview_enabled": True,
    "responsive_web_edit_tweet_api_enabled": True,
    "rweb_conversational_replies_downvote_enabled": False,
    "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
    "view_counts_everywhere_api_enabled": True,
    "longform_notetweets_consumption_enabled": True,
    "responsive_web_twitter_article_tweet_consumption_enabled": True,
    "content_disclosure_indicator_enabled": True,
    "content_disclosure_ai_generated_indicator_enabled": True,
    "responsive_web_grok_show_grok_translated_post": True,
    "responsive_web_grok_analysis_button_from_backend": True,
    "post_ctas_fetch_enabled": True,
    "freedom_of_speech_not_reach_fetch_enabled": True,
    "standardized_nudges_misinfo": True,
    "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
    "longform_notetweets_rich_text_read_enabled": True,
    "longform_notetweets_inline_media_enabled": False,
    "responsive_web_nested_quote_preview_enabled": True,
    "responsive_web_grok_image_annotation_enabled": True,
    "responsive_web_grok_imagine_annotation_enabled": True,
    "responsive_web_made_on_x_label_enabled": False,
    "responsive_web_grok_community_note_auto_translation_is_enabled": True,
    "responsive_web_enhance_cards_enabled": False,
}

KV = dict | None
TrendId = Literal["trending", "news", "sport", "entertainment"] | str


async def _parsed_pages(raw_pages, parser, limit: int, accept=None):
    # Keep parser context for each page, then deduplicate accepted items across pages.
    # Repeats come from adjacent pages and from the pinned tweet on the first page, so
    # only those ids are kept: a set of every id grows without bound on long crawls.
    first_ids: set[int | str | None] = set()
    recent_ids: deque[set[int | str | None]] = deque(maxlen=10)
    count, duplicate_pages = 0, 0
    async with aclosing(raw_pages) as gen:
        async for rep in gen:
            seen_ids = first_ids.union(*recent_ids)
            page_ids: set[int | str | None] = set()
            for item in parser(rep, seen_ids=seen_ids, accept=accept):
                page_ids.add(item.id)
                count += 1
                yield item
                if limit > 0 and count >= limit:
                    return

            if first_ids:
                recent_ids.append(page_ids)
            else:
                first_ids = page_ids

            duplicate_pages = 0 if page_ids else duplicate_pages + 1
            if duplicate_pages >= 3:
                logger.warning("Stopping after 3 pages without new parsed items")
                return


class API:
    # Note: kv is variables, ft is features from original GQL request
    pool: AccountsPool

    def __init__(
        self,
        pool: AccountsPool | str | None = None,
        debug=False,
        proxy: str | None = None,
        raise_when_no_account=False,
        wait_timeout: float | None = None,
        wait_interval: float = 5.0,
    ):
        if isinstance(pool, AccountsPool):
            self.pool = pool
        elif isinstance(pool, str):
            self.pool = AccountsPool(
                db_file=pool,
                raise_when_no_account=raise_when_no_account,
                wait_timeout=wait_timeout,
                wait_interval=wait_interval,
            )
        else:
            self.pool = AccountsPool(
                raise_when_no_account=raise_when_no_account,
                wait_timeout=wait_timeout,
                wait_interval=wait_interval,
            )

        self.proxy = proxy
        self.debug = debug
        if self.debug:
            set_log_level("DEBUG")

    # general helpers

    def _is_end(self, rep: Response, q: str, res: list, cur: str | None, cnt: int, lim: int):
        new_count = len(res)
        new_total = cnt + new_count

        is_res = new_count > 0
        is_cur = cur is not None
        is_lim = lim > 0 and new_total >= lim

        return rep if is_res else None, new_total, is_cur and not is_lim

    def _is_stalled(self, q: str, res: list, cur: str | None, seen: set[tuple[str, ...]]):
        keys: list[tuple[str, ...]] = [("cursor", cur)] if cur is not None else []
        if q == "SearchTimeline":
            entry_ids = tuple(
                str(x.get("entryId"))
                for x in res
                if isinstance(x, dict) and x.get("entryId") is not None
            )
            if entry_ids:
                keys.append(("entries", *entry_ids))

        if any(x in seen for x in keys):
            return True

        # Not sure whether A → B → A should count as a stall, so only compare the last page.
        seen.clear()  # Comment this out to detect repeats across all pages.
        seen.update(keys)
        return False

    def _get_cursor(self, obj: dict, cursor_type="Bottom") -> str | None:
        # standard timeline cursor: {cursorType: "Bottom", value: "..."}
        # fallback: community endpoints use slice_info.next_cursor (plain string)
        cur = find_obj(obj, lambda x: x.get("cursorType") == cursor_type)
        value = cur.get("value") if cur else get_by_path(obj, "next_cursor")
        return value if isinstance(value, str) else None

    def _gql_entries(self, obj: dict) -> list:
        # standard timelines put items in "entries"; community endpoints use "items_results"
        els = get_by_path(obj, "entries") or get_by_path(obj, "items_results") or []
        if els and "entryId" in (els[0] or {}):
            # filter out pagination cursors and non-content module entries
            els = [
                x
                for x in els
                if not x["entryId"].startswith(
                    ("cursor-", "messageprompt-", "module-", "who-to-follow-")
                )
            ]
        return els

    # gql helpers

    async def _gql_items(
        self,
        op: str,
        kv: dict,
        ft: dict | None = None,
        limit=-1,
        cursor_type="Bottom",
        toggles: dict | None = None,
        use_default_features: bool = True,
    ):
        queue, cur, cnt, active = op.split("/")[-1], None, 0, True
        kv = {**kv}
        ft = {**GQL_FEATURES, **(ft or {})} if use_default_features else {**(ft or {})}
        empty_pages = 0
        seen: set[tuple[str, ...]] = set()

        async with QueueClient(self.pool, queue, self.debug, proxy=self.proxy) as client:
            while active:
                params = {"variables": kv, "features": ft}
                if cur is not None:
                    params["variables"]["cursor"] = cur
                if toggles:
                    params["fieldToggles"] = toggles

                rep = await client.get(f"{GQL_URL}/{op}", params=encode_params(params))
                if rep is None:
                    return

                obj = rep.json()
                els = self._gql_entries(obj)
                cur = self._get_cursor(obj, cursor_type)

                if self._is_stalled(queue, els, cur, seen):
                    logger.warning(f"{queue} pagination stalled, stopping")
                    return

                rep, cnt, active = self._is_end(rep, queue, els, cur, cnt, limit)
                if rep is None:
                    # cursor exists → data may follow after empty/filtered pages (e.g. promo)
                    if cur is not None:
                        empty_pages += 1
                        if empty_pages >= 3:
                            logger.debug(f"{queue} – {empty_pages} empty pages in a row, stopping")
                            return
                        continue
                    return

                empty_pages = 0
                yield rep

    async def _gql_item(
        self, op: str, kv: dict, ft: dict | None = None, toggles: dict | None = None
    ):
        ft = ft or {}
        queue = op.split("/")[-1]
        async with QueueClient(self.pool, queue, self.debug, proxy=self.proxy) as client:
            params = {"variables": {**kv}, "features": {**GQL_FEATURES, **ft}}
            if toggles:
                params["fieldToggles"] = toggles
            return await client.get(f"{GQL_URL}/{op}", params=encode_params(params))

    # search

    async def search_raw(self, q: str, limit=-1, kv: KV = None):
        op = OP_SearchTimeline
        kv = {
            "rawQuery": q,
            "count": 20,
            "product": "Top",
            "querySource": "typed_query",
            "withGrokTranslatedBio": True,
            "withQuickPromoteEligibilityTweetFields": False,
            **(kv or {}),
        }
        # Match the browser's SearchTimeline request: operation-specific features,
        # no fieldToggles parameter, and no unrelated global feature flags.
        async with aclosing(
            self._gql_items(
                op,
                kv,
                ft=SEARCH_GQL_FEATURES,
                limit=limit,
                toggles=None,
                use_default_features=False,
            )
        ) as gen:
            async for x in gen:
                yield x

    async def search(self, q: str, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.search_raw(q, limit=-1, kv=kv), parse_tweets, limit)
        ) as gen:
            async for x in gen:
                yield x

    async def search_user(self, q: str, limit=-1, kv: KV = None):
        kv = {"product": "People", **(kv or {})}
        async with aclosing(
            _parsed_pages(self.search_raw(q, limit=-1, kv=kv), parse_users, limit)
        ) as gen:
            async for x in gen:
                yield x

    # user_by_id

    async def user_by_id_raw(self, uid: int, kv: KV = None):
        op = OP_UserByRestId
        kv = {"userId": str(uid), "withSafetyModeUserFields": True, **(kv or {})}
        ft = {
            "highlights_tweets_tab_ui_enabled": True,
            "hidden_profile_likes_enabled": True,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "hidden_profile_subscriptions_enabled": True,
            "subscriptions_verification_info_verified_since_enabled": True,
            "subscriptions_verification_info_is_identity_verified_enabled": False,
            "responsive_web_twitter_article_notes_tab_enabled": False,
            "subscriptions_feature_can_gift_premium": False,
            "profile_label_improvements_pcf_label_in_post_enabled": False,
        }
        return await self._gql_item(op, kv, ft)

    async def user_by_id(self, uid: int, kv: KV = None) -> User | None:
        rep = await self.user_by_id_raw(uid, kv=kv)
        return parse_user(rep) if rep else None

    # users_by_ids

    async def users_by_ids_raw(self, uids: list[int], kv: KV = None):
        op = OP_UsersByRestIds
        kv = {"userIds": [str(x) for x in uids], **(kv or {})}
        ft = {  # as the web client sends them
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": True,
            "rweb_tipjar_consumption_enabled": False,
            "verified_phone_label_enabled": False,
            "responsive_web_graphql_timeline_navigation_enabled": True,
        }
        return await self._gql_item(op, kv, ft)

    async def users_by_ids(self, uids: list[int], kv: KV = None) -> list[User | None] | None:
        rep = await self.users_by_ids_raw(uids, kv=kv)
        return parse_users_by_ids(rep) if rep else None

    # user_by_login

    async def user_by_login_raw(self, login: str, kv: KV = None):
        op = OP_UserByScreenName
        kv = {"screen_name": login, "withSafetyModeUserFields": True, **(kv or {})}
        ft = {
            "highlights_tweets_tab_ui_enabled": True,
            "hidden_profile_likes_enabled": True,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "hidden_profile_subscriptions_enabled": True,
            "subscriptions_verification_info_verified_since_enabled": True,
            "subscriptions_verification_info_is_identity_verified_enabled": False,
            "responsive_web_twitter_article_notes_tab_enabled": False,
            "subscriptions_feature_can_gift_premium": False,
            "profile_label_improvements_pcf_label_in_post_enabled": False,
        }
        return await self._gql_item(op, kv, ft)

    async def user_by_login(self, login: str, kv: KV = None) -> User | None:
        rep = await self.user_by_login_raw(login, kv=kv)
        return parse_user(rep) if rep else None

    async def user_about_raw(self, username: str, kv: KV = None):
        op = OP_AboutAccountQuery
        kv = {"screenName": username, **(kv or {})}
        ft = {"responsive_web_graphql_timeline_navigation_enabled": True}
        return await self._gql_item(op, kv, ft)

    async def user_about(self, username: str, kv: KV = None) -> AccountAbout | None:
        rep = await self.user_about_raw(username, kv=kv)
        return parse_about(rep) if rep else None

    # tweet_details

    async def tweet_details_raw(self, twid: int, kv: KV = None):
        op = OP_TweetDetail
        kv = {
            "focalTweetId": str(twid),
            "with_rux_injections": True,
            "includePromotedContent": True,
            "withCommunity": True,
            "withQuickPromoteEligibilityTweetFields": True,
            "withBirdwatchNotes": True,
            "withVoice": True,
            "withV2Timeline": True,
            **(kv or {}),
        }
        return await self._gql_item(op, kv, toggles=ARTICLE_FIELD_TOGGLES)

    async def tweet_details(self, twid: int, kv: KV = None) -> Tweet | None:
        rep = await self.tweet_details_raw(twid, kv=kv)
        return parse_tweet(rep, twid) if rep else None

    # tweet_replies
    # note: uses same op as tweet_details, see: https://github.com/vladkens/twscrape/issues/104

    async def tweet_replies_raw(self, twid: int, limit=-1, kv: KV = None):
        op = OP_TweetDetail
        kv = {
            "focalTweetId": str(twid),
            "referrer": "tweet",
            "with_rux_injections": True,
            "includePromotedContent": True,
            "withCommunity": True,
            "withQuickPromoteEligibilityTweetFields": True,
            "withBirdwatchNotes": True,
            "withVoice": True,
            "withV2Timeline": True,
            **(kv or {}),
        }
        async with aclosing(
            self._gql_items(op, kv, limit=limit, cursor_type="ShowMoreThreads")
        ) as gen:
            async for x in gen:
                yield x

    async def tweet_replies(self, twid: int, limit=-1, kv: KV = None):
        raw = self.tweet_replies_raw(twid, limit=-1, kv=kv)
        async with aclosing(
            _parsed_pages(raw, parse_tweets, limit, lambda x: x.inReplyToTweetId == twid)
        ) as gen:
            async for x in gen:
                yield x

    # tweet_thread
    # Same TweetDetail family as tweet_replies, but configured to return the
    # full thread timeline and then filtered by conversationId instead of
    # only direct replies via inReplyToTweetId.

    async def tweet_thread_raw(self, twid: int, limit=-1, kv: KV = None):
        op = OP_TweetDetail
        kv = {
            "focalTweetId": str(twid),
            "referrer": "profile",
            "with_rux_injections": False,
            "includePromotedContent": True,
            "withCommunity": True,
            "withQuickPromoteEligibilityTweetFields": True,
            "withBirdwatchNotes": True,
            "withVoice": True,
            "withV2Timeline": True,
            **(kv or {}),
        }
        ft = {
            "rweb_video_screen_enabled": False,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "rweb_tipjar_consumption_enabled": True,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "responsive_web_jetfuel_frame": False,
            "responsive_web_grok_share_attachment_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "tweet_awards_web_tipping_enabled": False,
            "responsive_web_grok_show_grok_translated_post": False,
            "responsive_web_grok_analysis_button_from_backend": True,
            "creator_subscriptions_quote_tweet_preview_enabled": False,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_enhance_cards_enabled": False,
        }
        async with aclosing(self._gql_items(op, kv, ft=ft, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def tweet_thread(self, twid: int, limit=-1, kv: KV = None):
        raw = self.tweet_thread_raw(twid, limit=-1, kv=kv)
        async with aclosing(
            _parsed_pages(raw, parse_tweets, limit, lambda x: x.conversationId == twid)
        ) as gen:
            async for x in gen:
                yield x

    # followers

    async def followers_raw(self, uid: int, limit=-1, kv: KV = None):
        op = OP_Followers
        kv = {"userId": str(uid), "count": 20, "includePromotedContent": False, **(kv or {})}
        ft = {"responsive_web_twitter_article_notes_tab_enabled": False}
        async with aclosing(self._gql_items(op, kv, limit=limit, ft=ft)) as gen:
            async for x in gen:
                yield x

    async def followers(self, uid: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.followers_raw(uid, limit=-1, kv=kv), parse_users, limit)
        ) as gen:
            async for x in gen:
                yield x

    # verified_followers

    async def verified_followers_raw(self, uid: int, limit=-1, kv: KV = None):
        op = OP_BlueVerifiedFollowers
        kv = {"userId": str(uid), "count": 20, "includePromotedContent": False, **(kv or {})}
        ft = {
            "responsive_web_twitter_article_notes_tab_enabled": True,
        }
        async with aclosing(self._gql_items(op, kv, limit=limit, ft=ft)) as gen:
            async for x in gen:
                yield x

    async def verified_followers(self, uid: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.verified_followers_raw(uid, limit=-1, kv=kv), parse_users, limit)
        ) as gen:
            async for x in gen:
                yield x

    # following

    async def following_raw(self, uid: int, limit=-1, kv: KV = None):
        op = OP_Following
        kv = {"userId": str(uid), "count": 20, "includePromotedContent": False, **(kv or {})}
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def following(self, uid: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.following_raw(uid, limit=-1, kv=kv), parse_users, limit)
        ) as gen:
            async for x in gen:
                yield x

    # subscriptions

    async def subscriptions_raw(self, uid: int, limit=-1, kv: KV = None):
        op = OP_UserCreatorSubscriptions
        kv = {"userId": str(uid), "count": 20, "includePromotedContent": False, **(kv or {})}
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def subscriptions(self, uid: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.subscriptions_raw(uid, limit=-1, kv=kv), parse_users, limit)
        ) as gen:
            async for x in gen:
                yield x

    # retweeters

    async def retweeters_raw(self, twid: int, limit=-1, kv: KV = None):
        op = OP_Retweeters
        kv = {"tweetId": str(twid), "count": 20, "includePromotedContent": True, **(kv or {})}
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def retweeters(self, twid: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.retweeters_raw(twid, limit=-1, kv=kv), parse_users, limit)
        ) as gen:
            async for x in gen:
                yield x

    # user_tweets

    async def user_tweets_raw(self, uid: int, limit=-1, kv: KV = None):
        op = OP_UserTweets
        kv = {
            "userId": str(uid),
            "count": 40,
            "includePromotedContent": True,
            "withQuickPromoteEligibilityTweetFields": True,
            "withVoice": True,
            "withV2Timeline": True,
            **(kv or {}),
        }
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def user_tweets(self, uid: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.user_tweets_raw(uid, limit=-1, kv=kv), parse_tweets, limit)
        ) as gen:
            async for x in gen:
                yield x

    # user_tweets_and_replies

    async def user_tweets_and_replies_raw(self, uid: int, limit=-1, kv: KV = None):
        op = OP_UserTweetsAndReplies
        kv = {
            "userId": str(uid),
            "count": 40,
            "includePromotedContent": True,
            "withCommunity": True,
            "withVoice": True,
            "withV2Timeline": True,
            **(kv or {}),
        }
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def user_tweets_and_replies(self, uid: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(
                self.user_tweets_and_replies_raw(uid, limit=-1, kv=kv), parse_tweets, limit
            )
        ) as gen:
            async for x in gen:
                yield x

    # user_media

    async def user_media_raw(self, uid: int, limit=-1, kv: KV = None):
        op = OP_UserMedia
        kv = {
            "userId": str(uid),
            "count": 40,
            "includePromotedContent": False,
            "withClientEventToken": False,
            "withBirdwatchNotes": False,
            "withVoice": True,
            "withV2Timeline": True,
            **(kv or {}),
        }
        toggles = {"withArticlePlainText": False}
        async with aclosing(self._gql_items(op, kv, limit=limit, toggles=toggles)) as gen:
            async for x in gen:
                yield x

    async def user_media(self, uid: int, limit=-1, kv: KV = None):
        # Some UserMedia entries have no attached media.
        raw = self.user_media_raw(uid, limit=-1, kv=kv)

        def accept(x: Tweet) -> bool:
            return bool(x.media and (x.media.photos or x.media.videos or x.media.animated))

        async with aclosing(_parsed_pages(raw, parse_tweets, limit, accept)) as gen:
            async for x in gen:
                yield x

    # list_timeline

    async def list_timeline_raw(self, list_id: int, limit=-1, kv: KV = None):
        op = OP_ListLatestTweetsTimeline
        kv = {"listId": str(list_id), "count": 20, **(kv or {})}
        toggles = {"withArticleRichContentState": False}
        async with aclosing(self._gql_items(op, kv, limit=limit, toggles=toggles)) as gen:
            async for x in gen:
                yield x

    async def list_timeline(self, list_id: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.list_timeline_raw(list_id, limit=-1, kv=kv), parse_tweets, limit)
        ) as gen:
            async for x in gen:
                yield x

    # trends

    async def trends_raw(self, trend_id: TrendId, limit=-1, kv: KV = None):
        # padded base64, as ExplorePage returns them: X rejects these ids without padding
        map = {
            "trending": "VGltZWxpbmU6DAC2CwABAAAACHRyZW5kaW5nAAA=",
            "news": "VGltZWxpbmU6DAC2CwABAAAABG5ld3MAAA==",
            "sport": "VGltZWxpbmU6DAC2CwABAAAABnNwb3J0cwAA",
            "entertainment": "VGltZWxpbmU6DAC2CwABAAAADWVudGVydGFpbm1lbnQAAA==",
        }
        trend_id = map.get(trend_id, trend_id)

        op = OP_GenericTimelineById
        kv = {
            "timelineId": trend_id,
            "count": 20,
            "withQuickPromoteEligibilityTweetFields": True,
            **(kv or {}),
        }
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def trends(self, trend_id: TrendId, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.trends_raw(trend_id, limit=-1, kv=kv), parse_trends, limit)
        ) as gen:
            async for x in gen:
                yield x

    async def search_trend(self, q: str, limit=-1, kv: KV = None):
        kv = {
            "querySource": "trend_click",
            **(kv or {}),
        }
        async with aclosing(
            _parsed_pages(self.search_raw(q, limit=-1, kv=kv), parse_tweets, limit)
        ) as gen:
            async for x in gen:
                yield x

    # Get current user bookmarks

    async def bookmarks_raw(self, limit=-1, kv: KV = None):
        op = OP_Bookmarks
        kv = {
            "count": 20,
            "includePromotedContent": False,
            "withClientEventToken": False,
            "withBirdwatchNotes": False,
            "withVoice": True,
            "withV2Timeline": True,
            **(kv or {}),
        }
        ft = {
            "graphql_timeline_v2_bookmark_timeline": True,
        }
        async with aclosing(self._gql_items(op, kv, ft, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def bookmarks(self, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.bookmarks_raw(limit=-1, kv=kv), parse_tweets, limit)
        ) as gen:
            async for x in gen:
                yield x

    # list members of a List

    async def list_members_raw(self, list_id: int, limit: int = -1, kv: KV = None):
        op = OP_ListMembers
        kv = {"listId": str(list_id), "count": 20, **(kv or {})}
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for page in gen:
                yield page

    async def list_members(self, list_id: int, limit: int = -1, kv: KV = None):
        async with aclosing(
            _parsed_pages(self.list_members_raw(list_id, limit=-1, kv=kv), parse_users, limit)
        ) as gen:
            async for user in gen:
                yield user

    # Community members

    async def community_members_raw(self, community_id: int, limit=-1, kv: KV = None):
        op = OP_membersSliceTimeline_Query
        kv = {
            "communityId": str(community_id),
            "count": 20,
            "includePromotedContent": False,
            **(kv or {}),
        }
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def community_members(self, community_id: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(
                self.community_members_raw(community_id, limit=-1, kv=kv), parse_users, limit
            )
        ) as gen:
            async for x in gen:
                yield x

    # Community moderators

    async def community_moderators_raw(self, community_id: int, limit=-1, kv: KV = None):
        op = OP_moderatorsSliceTimeline_Query
        kv = {
            "communityId": str(community_id),
            "count": 20,
            "includePromotedContent": False,
            **(kv or {}),
        }
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def community_moderators(self, community_id: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(
                self.community_moderators_raw(community_id, limit=-1, kv=kv), parse_users, limit
            )
        ) as gen:
            async for x in gen:
                yield x

    # Community tweets timeline

    async def community_tweets_raw(self, community_id: int, limit=-1, kv: KV = None):
        op = OP_CommunityTweetsTimeline
        kv = {
            "communityId": str(community_id),
            "count": 40,
            "displayLocation": "Community",
            "rankingMode": "Relevance",
            "withCommunity": True,
            "includePromotedContent": False,
            "withQuickPromoteEligibilityTweetFields": True,
            "withVoice": True,
            "withV2Timeline": True,
            **(kv or {}),
        }
        async with aclosing(self._gql_items(op, kv, limit=limit)) as gen:
            async for x in gen:
                yield x

    async def community_tweets(self, community_id: int, limit=-1, kv: KV = None):
        async with aclosing(
            _parsed_pages(
                self.community_tweets_raw(community_id, limit=-1, kv=kv), parse_tweets, limit
            )
        ) as gen:
            async for x in gen:
                yield x

    async def community_info_raw(self, community_id: int, kv: KV = None):
        op = OP_CommunityQuery
        kv = {"communityId": str(community_id), **(kv or {})}
        ft = {
            "c9s_list_members_action_api_enabled": False,
            "c9s_superc9s_indication_enabled": False,
        }
        return await self._gql_item(op, kv, ft)

    async def community_info(self, community_id: int, kv: KV = None) -> Community | None:
        rep = await self.community_info_raw(community_id, kv=kv)
        return parse_community(rep) if rep else None
