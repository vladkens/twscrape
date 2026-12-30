import email.utils
import json
import os
import random
import re
import string
import sys
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Generator, Optional, TypeVar, Union, cast

from .http import Response
from .logger import logger
from .utils import (
    QT_ID_PATH,
    RT_ID_PATH,
    find_item,
    find_obj,
    get_or,
    int_or,
    is_tweet_ref,
    to_old_obj,
    to_old_rep,
    to_old_rep_partial,
    to_old_user,
    utc,
)


class ParseError(Exception):
    """X sent an object that twscrape can't parse."""


class UserParseError(ParseError):
    """X sent a user that twscrape can't parse."""


@dataclass
class JSONTrait:
    def dict(self):
        return asdict(self)

    def json(self):
        return json.dumps(self.dict(), default=str)


@dataclass
class Coordinates(JSONTrait):
    longitude: float
    latitude: float

    @staticmethod
    def parse(tw_obj: dict):
        if tw_obj.get("coordinates"):
            coords = tw_obj["coordinates"]["coordinates"]
            return Coordinates(coords[0], coords[1])
        if tw_obj.get("geo"):
            coords = tw_obj["geo"]["coordinates"]
            return Coordinates(coords[1], coords[0])
        return None


@dataclass
class Place(JSONTrait):
    id: str
    fullName: str
    name: str
    type: str
    country: str
    countryCode: str

    @staticmethod
    def parse(obj: dict):
        return Place(
            id=obj["id"],
            fullName=obj["full_name"],
            name=obj["name"],
            type=obj["place_type"],
            country=obj["country"],
            countryCode=obj["country_code"],
        )


@dataclass
class TextLink(JSONTrait):
    url: str
    text: str | None
    tcourl: str | None

    @staticmethod
    def parse(obj: dict):
        url1 = obj.get("expanded_url")
        url2 = obj.get("url")
        text = obj.get("display_url")

        if not isinstance(url1, str) or not isinstance(url2, str):
            return None

        return TextLink(url=url1, text=text, tcourl=url2)


@dataclass
class AccountAbout(JSONTrait):
    screen_name: str
    name: str
    rest_id: int | None
    account_based_in: str | None
    location_accurate: bool | None
    affiliate_username: str | None
    source: str | None
    username_changes: int | None
    username_last_changed_at: int | None
    is_identity_verified: bool | None
    verified_since_msec: int | None

    @staticmethod
    def parse(obj: dict) -> "AccountAbout":
        about = obj.get("about_profile") or {}
        core = obj.get("core") or {}
        verification = obj.get("verification_info", {}) or {}
        reason = verification.get("reason", {}) or {}
        return AccountAbout(
            screen_name=core.get("screen_name", ""),
            name=core.get("name", ""),
            rest_id=int_or(obj, "rest_id"),
            account_based_in=about.get("account_based_in"),
            location_accurate=about.get("location_accurate"),
            affiliate_username=about.get("affiliate_username"),
            source=about.get("source"),
            username_changes=int_or(about.get("username_changes") or {}, "count"),
            username_last_changed_at=int_or(
                about.get("username_changes") or {}, "last_changed_at_msec"
            ),
            is_identity_verified=verification.get("is_identity_verified"),
            verified_since_msec=int_or(reason, "verified_since_msec"),
        )


@dataclass
class CommunityRule(JSONTrait):
    id_str: str
    name: str
    description: str

    @staticmethod
    def parse(obj: dict) -> "CommunityRule":
        return CommunityRule(
            id_str=str(obj.get("rest_id", obj.get("id_str", ""))),
            name=obj.get("name", ""),
            description=obj.get("description", ""),
        )


@dataclass
class Community(JSONTrait):
    id: int
    id_str: str
    name: str
    description: str | None
    memberCount: int
    moderatorCount: int
    rules: list[CommunityRule]
    topicId: str | None = None
    topicName: str | None = None
    isNsfw: bool | None = None

    @staticmethod
    def parse(obj: dict) -> "Community":
        id_str = str(obj.get("rest_id") or obj.get("id_str") or "")
        topic = obj.get("primary_community_topic") or {}
        rules = [CommunityRule.parse(x) for x in obj.get("rules", [])]
        return Community(
            id=int(id_str),
            id_str=id_str,
            name=obj.get("name", ""),
            description=obj.get("description"),
            memberCount=obj.get("member_count", 0),
            moderatorCount=obj.get("moderator_count", 0),
            rules=rules,
            topicId=topic.get("topic_id"),
            topicName=topic.get("topic_name"),
            isNsfw=obj.get("is_nsfw"),
        )


@dataclass
class UserRef(JSONTrait):
    id: int
    id_str: str
    username: str
    displayname: str
    _type: str = "snscrape.modules.twitter.UserRef"

    @staticmethod
    def parse(obj: dict):
        return UserRef(
            id=int(obj["id_str"]),
            id_str=obj["id_str"],
            username=obj["screen_name"],
            displayname=obj["name"],
        )


@dataclass
class User(JSONTrait):
    id: int
    id_str: str
    url: str
    username: str
    displayname: str
    rawDescription: str
    created: datetime
    followersCount: int
    friendsCount: int
    statusesCount: int
    favouritesCount: int
    listedCount: int
    mediaCount: int
    location: str
    profileImageUrl: str
    profileBannerUrl: str | None = None
    protected: bool | None = None
    verified: bool | None = None
    blue: bool | None = None
    blueType: str | None = None
    descriptionLinks: list[TextLink] = field(default_factory=list)
    pinnedIds: list[int] = field(default_factory=list)
    _type: str = "snscrape.modules.twitter.User"

    # todo:
    # link: typing.Optional[TextLink] = None
    # label: typing.Optional["UserLabel"] = None

    @staticmethod
    def parse(obj: dict, res=None) -> "User":
        return User(
            id=int(obj["id_str"]),
            id_str=obj["id_str"],
            url=f"https://x.com/{obj['screen_name'] or 'i/user/' + obj['id_str']}",
            username=obj["screen_name"],
            displayname=obj["name"],
            rawDescription=obj["description"],
            created=email.utils.parsedate_to_datetime(obj["created_at"])
            if obj.get("created_at")
            else datetime(1970, 1, 1, tzinfo=timezone.utc),
            followersCount=obj["followers_count"],
            friendsCount=obj["friends_count"],
            statusesCount=obj["statuses_count"],
            favouritesCount=obj["favourites_count"],
            listedCount=obj["listed_count"],
            mediaCount=obj["media_count"],
            location=obj["location"],
            profileImageUrl=obj["profile_image_url_https"],
            profileBannerUrl=obj.get("profile_banner_url"),
            verified=obj.get("verified"),
            blue=obj.get("is_blue_verified"),
            blueType=obj.get("verified_type"),
            protected=obj.get("protected"),
            descriptionLinks=_parse_links(obj, ["entities.description.urls", "entities.url.urls"]),
            pinnedIds=[int(x) for x in obj.get("pinned_tweet_ids_str", [])],
        )


@dataclass
class ArticleInlineStyleRange(JSONTrait):
    offset: int
    length: int
    style: str

    @staticmethod
    def parse(obj: dict):
        return ArticleInlineStyleRange(
            offset=obj.get("offset", 0),
            length=obj.get("length", 0),
            style=obj.get("style", ""),
        )


@dataclass
class ArticleEntityRange(JSONTrait):
    key: str
    offset: int
    length: int

    @staticmethod
    def parse(obj: dict):
        return ArticleEntityRange(
            key=str(obj.get("key", "")),
            offset=obj.get("offset", 0),
            length=obj.get("length", 0),
        )


@dataclass
class ArticleBlock(JSONTrait):
    key: str
    type: str
    text: str
    data: dict
    inlineStyleRanges: list[ArticleInlineStyleRange]
    entityRanges: list[ArticleEntityRange]

    @staticmethod
    def parse(obj: dict):
        return ArticleBlock(
            key=obj.get("key", ""),
            type=obj.get("type", "unstyled"),
            text=obj.get("text", ""),
            data=obj.get("data") or {},
            inlineStyleRanges=[
                ArticleInlineStyleRange.parse(x) for x in obj.get("inlineStyleRanges") or []
            ],
            entityRanges=[ArticleEntityRange.parse(x) for x in obj.get("entityRanges") or []],
        )


@dataclass
class ArticleEntity(JSONTrait):
    type: str
    mutability: str
    data: dict

    @staticmethod
    def parse(obj: dict):
        return ArticleEntity(
            type=obj.get("type", ""),
            mutability=obj.get("mutability", ""),
            data=obj.get("data") or {},
        )


@dataclass
class ArticleContentState(JSONTrait):
    blocks: list[ArticleBlock]
    entityMap: dict[str, ArticleEntity]

    @staticmethod
    def parse(obj: dict):
        return ArticleContentState(
            blocks=[ArticleBlock.parse(x) for x in obj.get("blocks") or []],
            entityMap={
                str(x.get("key", "")): ArticleEntity.parse(x.get("value") or {})
                for x in obj.get("entityMap") or []
            },
        )


@dataclass
class ArticleCoverMedia(JSONTrait):
    mediaId: str
    mediaKey: str
    mediaInfo: dict

    @staticmethod
    def parse(obj: dict):
        return ArticleCoverMedia(
            mediaId=obj.get("media_id", ""),
            mediaKey=obj.get("media_key", ""),
            mediaInfo=obj.get("media_info") or {},
        )


@dataclass
class Article(JSONTrait):
    id: int
    id_str: str
    title: str
    previewText: str
    publishedAt: datetime | None = None
    modifiedAt: datetime | None = None
    contentState: ArticleContentState | None = None
    coverMedia: ArticleCoverMedia | None = None
    mediaEntities: list[dict] = field(default_factory=list)
    summaryText: str | None = None
    isGrokSummaryEligible: bool | None = None

    @staticmethod
    def parse(obj: dict):
        def ts(res: dict, key: str):
            val = int_or(res, key)
            return datetime.fromtimestamp(val, timezone.utc) if val is not None else None

        # a malformed article must not drop its tweet, so any failure gives no article
        try:
            res = get_or(obj, "article.article_results.result")
            if not res:
                return None

            content_state = res.get("content_state")
            cover_media = res.get("cover_media")
            return Article(
                id=int(res["rest_id"]),
                id_str=res["rest_id"],
                title=res.get("title", ""),
                previewText=res.get("preview_text", ""),
                publishedAt=ts(res, "metadata.first_published_at_secs"),
                modifiedAt=ts(res, "lifecycle_state.modified_at_secs"),
                contentState=ArticleContentState.parse(content_state) if content_state else None,
                coverMedia=ArticleCoverMedia.parse(cover_media) if cover_media else None,
                mediaEntities=res.get("media_entities") or [],
                summaryText=res.get("summary_text"),
                isGrokSummaryEligible=res.get("is_grok_summary_eligible"),
            )
        except Exception as e:
            logger.warning(f"Failed to parse article of tweet {obj.get('id_str')}: {e!r}")
            return None


@dataclass
class Tweet(JSONTrait):
    id: int
    id_str: str
    url: str
    date: datetime
    user: User
    lang: str
    rawContent: str
    replyCount: int
    retweetCount: int
    likeCount: int
    quoteCount: int
    bookmarkedCount: int
    conversationId: int
    conversationIdStr: str
    hashtags: list[str]
    cashtags: list[str]
    mentionedUsers: list[UserRef]
    links: list[TextLink]
    media: "Media"
    viewCount: int | None = None
    retweetedTweet: Optional["Tweet"] = None
    retweetedTweetId: int | None = None
    retweetedTweetIdStr: str | None = None
    quotedTweet: Optional["Tweet"] = None
    quotedTweetId: int | None = None
    quotedTweetIdStr: str | None = None
    place: Place | None = None
    coordinates: Coordinates | None = None
    inReplyToTweetId: int | None = None
    inReplyToTweetIdStr: str | None = None
    inReplyToUser: UserRef | None = None
    source: str | None = None
    sourceUrl: str | None = None
    sourceLabel: str | None = None
    card: Union[
        None,
        "SummaryCard",
        "PollCard",
        "BroadcastCard",
        "AudiospaceCard",
        "MessageMeCard",
        "PeriscopeBroadcastCard",
        "PromoVideoConvoCard",
        "PromoImageConvoCard",
        "LiveEventCard",
        "AppCard",
    ] = None
    possibly_sensitive: bool | None = None
    isQuoteStatus: bool = False
    isTranslatable: bool = False
    # [start, end] of the part of rawContent X displays; None when X gives no range for
    # rawContent, like a long tweet's note
    displayTextRange: list[int] | None = None
    inReplyToScreenName: str | None = None
    editControl: dict | None = None
    voiceInfo: dict | None = None
    article: Article | None = None
    _type: str = "snscrape.modules.twitter.Tweet"

    # todo:
    # renderedContent: str
    # vibe: Optional["Vibe"] = None

    @staticmethod
    def parse(obj: dict, res: dict, author: dict | None = None) -> "Tweet":
        # author: flat user used when the tweet's own author has no profile in the response
        tw_usr = User.parse(_get_tweet_user_obj(obj, res, author))

        # kept even when the nested tweet is absent from the response
        rt_id = _first(obj, RT_ID_PATH)
        qt_id = _first(obj, QT_ID_PATH)
        rt_obj = get_or(res, f"tweets.{rt_id}")
        qt_obj = get_or(res, f"tweets.{qt_id}")

        # x.com/i/status/{id} serves any tweet, for a placeholder author without username
        url = f"https://x.com/{tw_usr.username or 'i'}/status/{obj['id_str']}"
        # a long tweet's text is its note; X's display_text_range is computed on the cut full_text
        note_text = get_or(obj, "note_tweet.note_tweet_results.result.text", None)
        doc = Tweet(
            id=int(obj["id_str"]),
            id_str=obj["id_str"],
            url=url,
            date=email.utils.parsedate_to_datetime(obj["created_at"]),
            user=tw_usr,
            lang=obj["lang"],
            rawContent=note_text if note_text is not None else obj["full_text"],
            replyCount=obj["reply_count"],
            retweetCount=obj["retweet_count"],
            likeCount=obj["favorite_count"],
            quoteCount=obj["quote_count"],
            bookmarkedCount=get_or(obj, "bookmark_count", 0),
            conversationId=int(obj["conversation_id_str"]),
            conversationIdStr=obj["conversation_id_str"],
            hashtags=[x["text"] for x in get_or(obj, "entities.hashtags", [])],
            cashtags=[x["text"] for x in get_or(obj, "entities.symbols", [])],
            mentionedUsers=[UserRef.parse(x) for x in get_or(obj, "entities.user_mentions", [])],
            links=_parse_links(
                obj, ["entities.urls", "note_tweet.note_tweet_results.result.entity_set.urls"]
            ),
            viewCount=_get_views(obj, rt_obj or {}),
            retweetedTweet=Tweet.parse(rt_obj, res, _referenced_author(obj, rt_obj))
            if rt_obj
            else None,
            retweetedTweetId=int(rt_id) if rt_id is not None else None,
            retweetedTweetIdStr=rt_id,
            quotedTweet=Tweet.parse(qt_obj, res, _referenced_author(obj, qt_obj))
            if qt_obj
            else None,
            quotedTweetId=int(qt_id) if qt_id is not None else None,
            quotedTweetIdStr=qt_id,
            place=Place.parse(obj["place"]) if obj.get("place") else None,
            coordinates=Coordinates.parse(obj),
            inReplyToTweetId=int_or(obj, "in_reply_to_status_id_str"),
            inReplyToTweetIdStr=get_or(obj, "in_reply_to_status_id_str"),
            inReplyToUser=_get_reply_user(obj, res),
            source=obj.get("source"),
            sourceUrl=_get_source_url(obj),
            sourceLabel=_get_source_label(obj),
            media=Media.parse(obj),
            card=_parse_card(obj, url),
            possibly_sensitive=obj.get("possibly_sensitive"),
            isQuoteStatus=obj.get("is_quote_status", False),
            isTranslatable=obj.get("is_translatable", False),
            displayTextRange=obj.get("display_text_range") if note_text is None else None,
            inReplyToScreenName=obj.get("in_reply_to_screen_name"),
            editControl=_parse_edit_control(obj),
            voiceInfo=obj.get("voice_info"),
            article=Article.parse(obj),
        )

        # issue #42 – restore full rt text
        rt = doc.retweetedTweet
        if rt is not None and doc.rawContent.endswith("…"):
            rt_msg = f"RT @{rt.user.username}: {rt.rawContent}"
            if doc.rawContent != rt_msg:
                doc.rawContent = rt_msg
                # issue #374 – X's range for a retweet covers its whole text, even what the
                # retweeted tweet hides, which is in retweetedTweet.displayTextRange
                doc.displayTextRange = [0, len(rt_msg)]

        return doc


@dataclass(kw_only=True)
class _MediaMeta(JSONTrait):
    # fields shared by photos, videos and gifs
    # the media ID: like a tweet's id_str, X sends it on every media
    id: int
    id_str: str
    # t.co link X puts in the tweet text for the media, distinct from the media file URL.
    # Empty on a unified card's media, as X sends it: not linked from the tweet text
    shortUrl: str
    # page the t.co link opens: the media on the tweet that uploaded it.
    # Empty on a unified card's media, as X sends it: not linked from the tweet text
    expandedUrl: str
    # tweet and author the media comes from, when the tweet reuses another tweet's media
    sourceTweetId: int | None = None
    sourceTweetIdStr: str | None = None
    sourceUserId: int | None = None
    sourceUserIdStr: str | None = None
    sourceUsername: str | None = None
    altText: str | None = None
    width: int | None = None
    height: int | None = None

    @staticmethod
    def parse_meta(obj: dict) -> dict[str, Any]:
        return {
            "shortUrl": obj["url"],
            "expandedUrl": obj["expanded_url"],
            "id": int(obj["id_str"]),
            "id_str": obj["id_str"],
            "sourceTweetId": int_or(obj, "source_status_id_str"),
            "sourceTweetIdStr": obj.get("source_status_id_str"),
            "sourceUserId": int_or(obj, "source_user_id_str"),
            "sourceUserIdStr": obj.get("source_user_id_str"),
            "sourceUsername": get_or(obj, "source_user_results.result.core.screen_name"),
            "altText": obj.get("ext_alt_text"),
            "width": int_or(obj, "original_info.width"),
            "height": int_or(obj, "original_info.height"),
        }


@dataclass
class MediaPhoto(_MediaMeta):
    url: str

    @staticmethod
    def parse(obj: dict):
        return MediaPhoto(url=obj["media_url_https"], **_MediaMeta.parse_meta(obj))


@dataclass
class MediaVideo(_MediaMeta):
    thumbnailUrl: str
    variants: list["MediaVideoVariant"]
    duration: int
    views: int | None = None

    @staticmethod
    def parse(obj: dict):
        return MediaVideo(
            thumbnailUrl=obj["media_url_https"],
            variants=[
                MediaVideoVariant.parse(x) for x in obj["video_info"]["variants"] if "bitrate" in x
            ],
            duration=obj["video_info"]["duration_millis"],
            views=int_or(obj, "mediaStats.viewCount"),
            **_MediaMeta.parse_meta(obj),
        )


@dataclass
class MediaAnimated(_MediaMeta):
    thumbnailUrl: str
    videoUrl: str

    @staticmethod
    def parse(obj: dict):
        return MediaAnimated(
            thumbnailUrl=obj["media_url_https"],
            videoUrl=obj["video_info"]["variants"][0]["url"],
            **_MediaMeta.parse_meta(obj),
        )


@dataclass
class MediaVideoVariant(JSONTrait):
    contentType: str
    bitrate: int
    url: str

    @staticmethod
    def parse(obj: dict):
        return MediaVideoVariant(
            contentType=obj["content_type"],
            bitrate=obj["bitrate"],
            url=obj["url"],
        )


@dataclass
class Media(JSONTrait):
    photos: list[MediaPhoto] = field(default_factory=list)
    videos: list[MediaVideo] = field(default_factory=list)
    animated: list[MediaAnimated] = field(default_factory=list)

    @staticmethod
    def parse(obj: dict):
        photos: list[MediaPhoto] = []
        videos: list[MediaVideo] = []
        animated: list[MediaAnimated] = []

        for x in get_or(obj, "extended_entities.media", []):
            if x["type"] == "video":
                videos.append(MediaVideo.parse(x))
                continue

            if x["type"] == "photo":
                photos.append(MediaPhoto.parse(x))
                continue

            if x["type"] == "animated_gif":
                animated.append(MediaAnimated.parse(x))
                continue

            logger.warning(f"Unknown media type: {x['type']}: {json.dumps(x)}")

        return Media(photos=photos, videos=videos, animated=animated)


@dataclass
class CardImage(JSONTrait):
    # an image of a card's binding values (`image_value`): not a media entity, no ID nor t.co
    url: str
    width: int
    height: int
    alt: str | None = None

    @staticmethod
    def parse(obj: dict):
        return CardImage(
            url=obj["url"], width=obj["width"], height=obj["height"], alt=obj.get("alt")
        )


@dataclass
class Card(JSONTrait):
    pass


@dataclass
class SummaryCard(Card):
    title: str
    description: str
    vanityUrl: str
    url: str
    # a unified card carries a media entity, the other summary cards a binding image
    photo: MediaPhoto | CardImage | None = None
    video: MediaVideo | None = None
    _type: str = "summary"


@dataclass
class PollOption(JSONTrait):
    label: str
    votesCount: int


@dataclass
class PollCard(Card):
    options: list[PollOption]
    finished: bool
    videoUrl: str | None = None
    durationSeconds: int | None = None
    photo: CardImage | None = None
    _type: str = "poll"


@dataclass
class BroadcastCard(Card):
    title: str
    url: str
    photo: CardImage | None = None
    _type: str = "broadcast"


@dataclass
class AudiospaceCard(Card):
    url: str
    _type: str = "audiospace"


@dataclass
class MessageMeCard(Card):
    url: str
    cta: str | None = None
    recipientId: str | None = None
    _type: str = "message_me"


@dataclass
class PeriscopeBroadcastCard(Card):
    title: str
    url: str
    state: str | None = None
    broadcasterUsername: str | None = None
    thumbnailUrl: str | None = None
    _type: str = "periscope_broadcast"


@dataclass
class LiveEventCard(Card):
    title: str
    url: str
    eventId: str | None = None
    subtitle: str | None = None
    category: str | None = None
    photo: CardImage | None = None
    _type: str = "live_event"


@dataclass
class PromoVideoConvoCard(Card):
    title: str
    thankYouText: str | None = None
    thankYouUrl: str | None = None
    videoUrl: str | None = None
    durationSeconds: int | None = None
    ctas: list[str] = field(default_factory=list)
    photo: CardImage | None = None
    _type: str = "promo_video_convo"


@dataclass
class PromoImageConvoCard(Card):
    title: str
    thankYouText: str | None = None
    thankYouUrl: str | None = None
    ctas: list[str] = field(default_factory=list)
    photo: CardImage | None = None
    _type: str = "promo_image_convo"


@dataclass
class AppCard(Card):
    title: str
    url: str
    description: str | None = None
    starRating: float | None = None
    numRatings: int | None = None
    photo: CardImage | None = None
    _type: str = "app"


@dataclass
class RequestParam(JSONTrait):
    key: str
    value: str


@dataclass
class TrendUrl(JSONTrait):
    url: str
    urlType: str
    urlEndpointOptions: list[RequestParam]

    @staticmethod
    def parse(obj: dict):
        params = []
        if "urtEndpointOptions" in obj:
            params = [
                RequestParam(key=x["key"], value=x["value"])
                for x in obj["urtEndpointOptions"]["requestParams"]
            ]
        return TrendUrl(
            url=obj["url"],
            urlType=obj["urlType"],
            urlEndpointOptions=params,
        )


@dataclass
class TrendMetadata(JSONTrait):
    domain_context: str | None
    meta_description: str | None
    url: TrendUrl

    @staticmethod
    def parse(obj: dict):
        return TrendMetadata(
            domain_context=obj.get("domain_context"),
            meta_description=obj.get("meta_description"),
            url=TrendUrl.parse(obj["url"]),
        )


@dataclass
class GroupedTrend(JSONTrait):
    name: str
    url: TrendUrl

    @staticmethod
    def parse(obj: dict):
        return GroupedTrend(name=obj["name"], url=TrendUrl.parse(obj["url"]))


@dataclass
class Trend(JSONTrait):
    id: str | None
    rank: str | int | None
    name: str
    trend_url: TrendUrl
    trend_metadata: TrendMetadata
    grouped_trends: list[GroupedTrend] = field(default_factory=list)
    _type: str = "timelinetrend"

    @staticmethod
    def parse(obj: dict, res=None) -> "Trend":
        grouped_trends = [GroupedTrend.parse(x) for x in obj.get("grouped_trends", [])]
        return Trend(
            id=f"trend-{obj['name']}",
            name=obj["name"],
            rank=int(obj["rank"]) if "rank" in obj else None,
            trend_url=TrendUrl.parse(obj["trend_url"]),
            trend_metadata=TrendMetadata.parse(obj["trend_metadata"]),
            grouped_trends=grouped_trends,
        )


def _parse_card_get_bool(values: list[dict], key: str):
    for x in values:
        if x["key"] == key:
            return x["value"]["boolean_value"]
    return False


def _parse_card_get_str(values: list[dict], key: str, defaultVal: str | None = None) -> str | None:
    for x in values:
        if x["key"] == key:
            return cast(str, x["value"]["string_value"])
    return defaultVal


Num = TypeVar("Num", int, float)


def _parse_card_get_num(
    values: list[dict], key: str, fn: Callable[[str], Num], url: str
) -> Num | None:
    val = _parse_card_get_str(values, key)
    if val is None:
        return None

    # a format not seen yet must not drop the tweet, but must be seen to be parsed later
    try:
        return fn(val)
    except ValueError:
        logger.warning(f"Unparsable card value {key}={val!r} on {url}")
        return None


def _parse_card_get_photo(values: list[dict], key: str):
    for x in values:
        if x["key"] == key and x["value"]["type"] == "IMAGE":
            return CardImage.parse(x["value"]["image_value"])
    return None


def _parse_card_extract_str(values: list[dict], key: str):
    pretenders = [x["value"]["string_value"] for x in values if x["key"] == key]
    new_values = [x for x in values if x["key"] != key]
    return pretenders[0] if pretenders else "", new_values


def _parse_card_extract_title(values: list[dict]):
    new_values, title, alt_texts = [], "", []
    # use title when present; fall back to the longest alt_text only without one
    for x in values:
        k = x["key"]
        if k == "title":
            title = title or x["value"]["string_value"]
        elif k.endswith("_alt_text"):
            alt_texts.append(x["value"]["string_value"])
        else:
            new_values.append(x)

    if title:
        return title, new_values

    alt_texts.sort(key=len, reverse=True)
    return alt_texts[0] if alt_texts else "", new_values


def _parse_card_extract_largest_photo(values: list[dict]):
    photos = [x for x in values if x["value"]["type"] == "IMAGE"]
    photos = sorted(photos, key=lambda x: x["value"]["image_value"]["height"], reverse=True)
    values = [x for x in values if x["value"]["type"] != "IMAGE"]
    if photos:
        return CardImage.parse(photos[0]["value"]["image_value"]), values
    else:
        return None, values


def _parse_card_prepare_values(obj: dict):
    values = get_or(obj, "card.legacy.binding_values", [])
    # values = sorted(values, key=lambda x: x["key"])
    # values = [x for x in values if x["key"] not in {"domain", "creator", "site"}]
    values = [x for x in values if x["value"]["type"] != "IMAGE_COLOR"]
    return values


def _parse_card(obj: dict, url: str):
    name = get_or(obj, "card.legacy.name", None)
    if not name:
        return None

    if name in {"summary", "summary_large_image", "player"}:
        val = _parse_card_prepare_values(obj)
        title, val = _parse_card_extract_title(val)
        description, val = _parse_card_extract_str(val, "description")
        vanity_url, val = _parse_card_extract_str(val, "vanity_url")
        card_url, val = _parse_card_extract_str(val, "card_url")
        photo, val = _parse_card_extract_largest_photo(val)

        return SummaryCard(
            title=title,
            description=description,
            vanityUrl=vanity_url,
            url=card_url,
            photo=photo,
        )

    if name == "unified_card":
        val = _parse_card_prepare_values(obj)
        val = [x for x in val if x["key"] == "unified_card"][0]["value"]["string_value"]
        val = json.loads(val)

        co = get_or(val, "component_objects", {})
        do = get_or(val, "destination_objects", {})
        me = list(get_or(val, "media_entities", {}).values())
        if len(me) > 1:
            logger.debug(f"[Card] Multiple media entities: {json.dumps(me, indent=2)}")

        me = me[0] if me else {}
        # The media ID of a card is its `id`: on a trending card (media_with_details_horizontal,
        # linking to x.com/i/trending/), X sends the image URL as `id_str`
        if me:
            me = {**me, "id_str": str(me["id"])}

        title = get_or(co, "details_1.data.title.content", "")
        description = get_or(co, "details_1.data.subtitle.content", "")
        vanity_url = get_or(do, "browser_with_docked_media_1.data.url_data.vanity", "")
        card_url = get_or(do, "browser_with_docked_media_1.data.url_data.url", "")
        video = MediaVideo.parse(me) if me and me["type"] == "video" else None
        photo = MediaPhoto.parse(me) if me and me["type"] == "photo" else None

        return SummaryCard(
            title=title,
            description=description,
            vanityUrl=vanity_url,
            url=card_url,
            photo=photo,
            video=video,
        )

    if re.match(r"(?:\d+:)?poll(?:\d+choice_(?:text_only|video|images?)|_choice_images)", name):
        val = _parse_card_prepare_values(obj)

        options = []
        for x in range(20):
            label = _parse_card_get_str(val, f"choice{x + 1}_label")
            votes = _parse_card_get_str(val, f"choice{x + 1}_count")
            if label is None or votes is None:
                break

            options.append(PollOption(label=label, votesCount=int(votes)))

        finished = _parse_card_get_bool(val, "counts_are_final")
        # duration_minutes = int(_parse_card_get_str(val, "duration_minutes") or "0")
        # end_datetime_utc = _parse_card_get_str(val, "end_datetime_utc")
        # print(json.dumps(val, indent=2))

        # poll{n}choice_video cards carry the video in binding_values only (not in
        # extended_entities). Lookup by key, not by IMAGE type: on poll_choice_images
        # cards the IMAGE bindings are the per-choice images, not a player thumbnail.
        photo = _parse_card_get_photo(val, "player_image_original")
        return PollCard(
            options=options,
            finished=finished,
            videoUrl=_parse_card_get_str(val, "player_hls_url"),
            durationSeconds=_parse_card_get_num(val, "content_duration_seconds", int, url),
            photo=photo,
        )

    if name == "745291183405076480:broadcast":
        val = _parse_card_prepare_values(obj)
        card_url = _parse_card_get_str(val, "broadcast_url")
        card_title = _parse_card_get_str(val, "broadcast_title")
        photo, _ = _parse_card_extract_largest_photo(val)
        if card_url is None or card_title is None:
            return None

        return BroadcastCard(title=card_title, url=card_url, photo=photo)

    if name == "3691233323:audiospace":
        # no more data in this object, possible extra api call needed to get card info
        val = _parse_card_prepare_values(obj)
        card_url = _parse_card_get_str(val, "card_url")
        if card_url is None:
            return None

        # print(json.dumps(val, indent=2))
        return AudiospaceCard(url=card_url)

    if name == "2586390716:message_me":
        val = _parse_card_prepare_values(obj)
        card_url = _parse_card_get_str(val, "card_url")
        if card_url is None:
            return None

        cta = _parse_card_get_str(val, "cta")
        recipient_id = next(
            (
                x["value"]["user_value"]["id_str"]
                for x in val
                if x["key"] == "recipient" and x["value"]["type"] == "USER"
            ),
            None,
        )
        return MessageMeCard(url=card_url, cta=cta, recipientId=recipient_id)

    if name == "3691233323:periscope_broadcast":
        val = _parse_card_prepare_values(obj)
        card_url = _parse_card_get_str(val, "url", _parse_card_get_str(val, "card_url"))
        card_title = _parse_card_get_str(val, "title")
        if card_url is None or card_title is None:
            return None

        return PeriscopeBroadcastCard(
            title=card_title,
            url=card_url,
            state=_parse_card_get_str(val, "broadcast_state"),
            broadcasterUsername=_parse_card_get_str(val, "broadcaster_username"),
            thumbnailUrl=_parse_card_get_str(val, "full_size_thumbnail_url"),
        )

    if name == "745291183405076480:live_event":
        val = _parse_card_prepare_values(obj)
        card_url = _parse_card_get_str(val, "card_url")
        card_title = _parse_card_get_str(val, "event_title")
        if card_url is None or card_title is None:
            return None

        return LiveEventCard(
            title=card_title,
            url=card_url,
            eventId=_parse_card_get_str(val, "event_id"),
            subtitle=_parse_card_get_str(val, "event_subtitle"),
            category=_parse_card_get_str(val, "event_category"),
            photo=_parse_card_get_photo(val, "event_thumbnail_original"),
        )

    if name in {"promo_video_convo", "promo_image_convo"}:
        val = _parse_card_prepare_values(obj)
        card_title = _parse_card_get_str(val, "title")
        if card_title is None:
            return None

        ctas = []
        for key in ("cta_one", "cta_two", "cta_three", "cta_four"):
            cta = _parse_card_get_str(val, key)
            if cta is not None:
                ctas.append(cta)

        thank_you_text = _parse_card_get_str(val, "thank_you_text")
        thank_you_url = _parse_card_get_str(val, "thank_you_url")

        if name == "promo_image_convo":
            return PromoImageConvoCard(
                title=card_title,
                thankYouText=thank_you_text,
                thankYouUrl=thank_you_url,
                ctas=ctas,
                photo=_parse_card_get_photo(val, "promo_image_original"),
            )

        return PromoVideoConvoCard(
            title=card_title,
            thankYouText=thank_you_text,
            thankYouUrl=thank_you_url,
            videoUrl=_parse_card_get_str(val, "player_stream_url"),
            durationSeconds=_parse_card_get_num(val, "content_duration_seconds", int, url),
            ctas=ctas,
            photo=_parse_card_get_photo(val, "player_image_original"),
        )

    if name == "app":
        val = _parse_card_prepare_values(obj)
        card_url = _parse_card_get_str(val, "card_url")
        card_title = _parse_card_get_str(val, "title")
        if card_url is None or card_title is None:
            return None

        # app_num_ratings is locale-formatted ("289,838"), but can be abbreviated ("1.2K")
        def num_ratings(x: str):
            return int(re.sub(r"[\s,.'\u00a0]", "", x))

        return AppCard(
            title=card_title,
            url=card_url,
            description=_parse_card_get_str(val, "description"),
            starRating=_parse_card_get_num(val, "app_star_rating", float, url),
            numRatings=_parse_card_get_num(val, "app_num_ratings", num_ratings, url),
            photo=_parse_card_get_photo(val, "thumbnail_original"),
        )

    logger.warning(f"Unknown card type '{name}' on {url}")
    if "PYTEST_CURRENT_TEST" in os.environ:  # help debugging tests
        print(f"Unknown card type '{name}' on {url}", file=sys.stderr)
        # print(json.dumps(obj["card"]["legacy"], indent=2))
    return None


# internal helpers


def _get_reply_user(tw_obj: dict, res: dict):
    user_id = tw_obj.get("in_reply_to_user_id_str")
    if user_id is None:
        return None

    if user_id in res["users"]:
        return UserRef.parse(res["users"][user_id])

    mentions = get_or(tw_obj, "entities.user_mentions", [])
    mention = find_item(mentions, lambda x: x["id_str"] == tw_obj["in_reply_to_user_id_str"])
    if mention:
        return UserRef.parse(mention)

    # Not found in users or mentions, e.g. a self-reply on a page sent without its author's
    # profile (see _get_tweet_user_obj): the reply still names the user
    screen_name = tw_obj.get("in_reply_to_screen_name")
    if screen_name:
        return UserRef(id=int(user_id), id_str=user_id, username=screen_name, displayname="")

    # todo: user not found in reply (probably deleted or hidden)
    return None


def _get_tweet_user_obj(tw_obj: dict, res: dict, fallback: dict | None = None) -> dict:
    """Return the referenced user, an embedded author, the fallback, or a placeholder."""
    user_id = tw_obj.get("user_id_str")
    users = res.get("users", {})
    if user_id is not None and user_id in users:
        return users[user_id]

    # Skip UserUnavailable and profile-less stubs: https://github.com/vladkens/twscrape/issues/342
    for path in ("core.user_results.result", "author_results.result"):
        user_obj = get_or(tw_obj, path)
        if isinstance(user_obj, dict) and (user := to_old_user(user_obj)):
            return user

    if fallback is not None:
        return fallback

    # X can also send a page whose tweets carry no profile of their author anywhere (a User
    # stub without core, empty user_results, no core), and the same page complete later.
    # The tweet itself is complete: keep it, with an author known only by its ID.
    if user_id is not None:
        # res is one response page: warn once per author on it
        warned = res.setdefault("placeholder_ids", set())
        if user_id not in warned:
            warned.add(user_id)
            logger.warning(f"Author {user_id} has no profile in the response, using a placeholder")

        return _placeholder_user(user_id)

    raise KeyError(f"user {user_id} not found in response payload")


def _placeholder_user(user_id: str, screen_name: str = "", name: str = "") -> dict:
    """
    Flat user for an author X sent without a profile, parseable by User.parse. Counts are 0
    and User.created is the Unix epoch. X sends every real user with an avatar URL, so the
    empty profileImageUrl marks a placeholder (see docs/api.md).
    """
    core = {"screen_name": screen_name, "name": name}
    return to_old_obj({"__typename": "User", "rest_id": user_id, "core": core})


def _referenced_author(ref_obj: dict, tw_obj: dict) -> dict | None:
    """
    Author of a retweeted or quoted tweet as described by the tweet referencing it.

    X can send that author without a profile (UserUnavailable, or a User stub without core)
    while the nested tweet itself is complete. The referencing tweet still names the author
    in its user_mentions (retweets), its "RT @handle: " text prefix (retweets without that
    mention) or quoted_status_permalink (quotes), so the nested tweet is kept with this
    minimal user instead of failing the referencing tweet:
    https://github.com/vladkens/twscrape/issues/342
    https://github.com/vladkens/twscrape/issues/343
    """
    user_id = tw_obj.get("user_id_str")
    if user_id is None:
        return None

    mentions = get_or(ref_obj, "entities.user_mentions", [])
    mention = find_item(mentions, lambda x: x.get("id_str") == user_id)
    screen_name, name = (mention["screen_name"], mention.get("name", "")) if mention else (None, "")

    # Only when tw_obj is the retweeted tweet: a retweet of a quote also references the quoted
    # tweet, whose author is not the one in the prefix
    if screen_name is None and _first(ref_obj, RT_ID_PATH) == tw_obj.get("id_str"):
        match = re.match(r"RT @(\w+): ", ref_obj.get("full_text", ""))
        if match:
            screen_name = match.group(1)

    if screen_name is None:
        link = get_or(ref_obj, "quoted_status_permalink.expanded", "")
        match = re.match(r"https?://(?:twitter|x)\.com/(\w+)/status/(\d+)", link)
        if match and match.group(2) == tw_obj.get("id_str"):
            screen_name = match.group(1)

    if screen_name is None:
        return None

    return _placeholder_user(user_id, screen_name, name)


def _get_source_url(tw_obj: dict):
    source = tw_obj.get("source")
    if source and (match := re.search(r'href=[\'"]?([^\'" >]+)', source)):
        return str(match.group(1))
    return None


def _get_source_label(tw_obj: dict):
    source = tw_obj.get("source")
    if source and (match := re.search(r">([^<]*)<", source)):
        return str(match.group(1))
    return None


def _parse_edit_control(obj: dict):
    edit = obj.get("edit_control")
    if not isinstance(edit, dict):
        return None

    initial = edit.get("edit_control_initial")
    if not isinstance(initial, dict):
        return edit

    return {**initial, **{k: v for k, v in edit.items() if k != "edit_control_initial"}}


def _parse_links(obj: dict, paths: list[str]):
    links = []
    for x in paths:
        links.extend(get_or(obj, x, []))

    links = [TextLink.parse(x) for x in links]
    links = [x for x in links if x is not None]

    return links


def _first(obj: dict, paths: list[str]):
    for x in paths:
        cid = get_or(obj, x, None)
        if cid is not None:
            return cid
    return None


def _get_views(obj: dict, rt_obj: dict):
    for x in [obj, rt_obj]:
        for y in ["ext_views.count", "views.count"]:
            k = int_or(x, y)
            if k is not None:
                return k
    return None


def _write_dump(kind: str, e: Exception, x: dict, obj: dict):
    uniq = "".join(random.choice(string.ascii_lowercase) for _ in range(5))
    time = utc.now().strftime("%Y-%m-%d_%H-%M-%S")
    dumpfile = f"/tmp/twscrape/twscrape_parse_error_{time}_{uniq}.txt"
    os.makedirs(os.path.dirname(dumpfile), exist_ok=True)

    with open(dumpfile, "w") as fp:
        msg = [
            f"Error parsing {kind}. Error: {type(e)}",
            traceback.format_exc(),
            json.dumps(x, default=str),
            json.dumps(obj, default=str),
        ]
        fp.write("\n\n".join(msg))

    logger.error(f"Failed to parse response of {kind}, writing dump to {dumpfile}")


ParsedItem = TypeVar("ParsedItem", Tweet, User, Trend)


def _parse_items(
    rep: Response | dict,
    kind: str,
    parser: Callable[[dict, dict], ParsedItem],
    limit: int = -1,
    seen_ids: set[int | str | None] | None = None,
    accept: Callable[[ParsedItem], bool] | None = None,
    errors: list[Exception] | None = None,
) -> Generator[ParsedItem, None, None]:
    key = kind if kind == "trends" else f"{kind}s"

    # check for dict, because Response can be mocked in tests with different type
    res = rep if isinstance(rep, dict) else rep.json()
    obj = to_old_rep(res)
    retweeted_ids = cast(set[str], obj.get("retweeted_ids", set()))
    quoted_ids = cast(set[str], obj.get("quoted_ids", set()))

    ids = seen_ids if seen_ids is not None else set()
    for x in obj[key].values():
        if kind == "tweet" and x.get("id_str") in retweeted_ids:
            continue
        # Quoted tweets are embedded in the quoting tweet and are not yielded on their own,
        # unless X lists them as timeline entries (see to_old_rep):
        # https://github.com/vladkens/twscrape/issues/315
        # https://github.com/vladkens/twscrape/issues/300
        if kind == "tweet" and x.get("id_str") in quoted_ids:
            continue
        if limit != -1 and len(ids) >= limit:
            # todo: move somewhere in configuration like force_limit
            # https://github.com/vladkens/twscrape/issues/26#issuecomment-1656875132
            # break
            pass

        try:
            tmp = parser(x, obj)
            if tmp.id not in ids and (accept is None or accept(tmp)):
                ids.add(tmp.id)
                yield tmp
        except Exception as e:
            _write_dump(kind, e, x, obj)
            if errors is not None:
                errors.append(e)
            continue


# public helpers


_TWEET_UNAVAILABLE = ("TweetTombstone", "TweetUnavailable")


def _find_raw_tweet(res: dict, twid: int) -> Any | None:
    """The requested tweet as X sent it: its timeline entry, else any full copy by rest_id."""

    def by_id(x: Any) -> bool:
        typename = x.get("__typename")
        if typename == "TweetWithVisibilityResults":
            x = x.get("tweet")
        elif typename != "Tweet":
            return False

        return isinstance(x, dict) and str(x.get("rest_id")) == str(twid) and not is_tweet_ref(x)

    entry = find_obj(res, lambda x: x.get("entryId") == f"tweet-{twid}")
    item = find_obj(entry, lambda x: isinstance(x.get("tweet_results"), dict))
    result = item["tweet_results"].get("result") if item else None
    unavailable = isinstance(result, dict) and result.get("__typename") in _TWEET_UNAVAILABLE
    return result if result and not unavailable else find_obj(res, by_id)


def parse_tweet(rep: Response | dict, twid: int) -> Tweet | None:
    # https://github.com/vladkens/twscrape/issues/348
    res = rep if isinstance(rep, dict) else rep.json()
    obj, errors = to_old_rep_partial(res)
    raw = _find_raw_tweet(res, twid)
    if raw is None:
        return None

    try:
        for broken, e in errors:
            if find_obj(raw, lambda x, broken=broken: x is broken):
                raise e

        x = obj["tweets"].get(str(twid))
        if x is None:
            raise ValueError(f"Unexpected tweet result: {raw!r:.100}")

        return Tweet.parse(x, obj)
    except Exception as e:
        _write_dump("tweet", e, raw, obj)
        raise ParseError(f"Failed to parse tweet {twid}: {e!r}") from e


def parse_tweets_by_ids(rep: Response | dict, twids: list[int]) -> list[Tweet | None]:
    # TweetResultsByRestIds answers one entry per requested ID, in request order, each shaped as
    # a timeline entry's tweet_results: {} when not found, TweetUnavailable when protected.
    # Parsed as the entry of the requested tweet: another tweet in its place raises
    res = rep if isinstance(rep, dict) else rep.json()
    results = get_or(res, "data.tweetResult", [])
    if len(results) != len(twids):
        raise ParseError(f"Failed to parse tweets: {len(results)} results for {len(twids)} IDs")

    return [
        parse_tweet({"entryId": f"tweet-{twid}", "tweet_results": x}, twid)
        for twid, x in zip(twids, results)
    ]


def parse_user(rep: Response | dict) -> User | None:
    # Propagate parsing failures instead of treating them as missing users:
    # https://github.com/vladkens/twscrape/issues/346
    errors: list[Exception] = []
    docs = list(_parse_items(rep, "user", User.parse, errors=errors))
    if len(docs) == 1:
        return docs[0]
    if not docs and errors:
        raise UserParseError(f"Failed to parse user: {errors[0]!r}") from errors[0]
    if not docs:
        res = rep if isinstance(rep, dict) else rep.json()
        user = get_or(res, "data.user", {}) or {}
        user = user.get("result")
        if isinstance(user, dict) and user.get("__typename") == "User":
            raise UserParseError(f"Failed to parse user {user.get('rest_id', '')}")

    return None


def parse_users_by_ids(rep: Response | dict) -> list[User | None]:
    # UsersByRestIds answers one entry per requested ID, in request order, each shaped as
    # UserByRestId's data.user: {} when not found, UserUnavailable when suspended or deactivated
    res = rep if isinstance(rep, dict) else rep.json()
    return [parse_user({"data": {"user": x}}) for x in get_or(res, "data.users", [])]


def parse_trend(rep: Response) -> Trend | None:
    errors: list[Exception] = []
    try:
        docs = list(_parse_items(rep, "trends", Trend.parse, errors=errors))
    except Exception as e:
        raise ParseError(f"Failed to parse trend: {e!r}") from e

    if len(docs) == 1:
        return docs[0]
    if not docs and errors:
        raise ParseError(f"Failed to parse trend: {errors[0]!r}") from errors[0]

    return None


def _get_result(res: dict, key: str) -> Any:
    return ((res.get("data") or {}).get(key) or {}).get("result")


def parse_about(rep: Response | dict) -> AccountAbout | None:
    res = rep if isinstance(rep, dict) else rep.json()
    obj: Any = None
    try:
        obj = _get_result(res, "user_result_by_screen_name")
        if not obj or obj.get("__typename") == "UserUnavailable":
            return None

        if obj.get("__typename", "User") != "User":
            raise ValueError(f"Unexpected __typename: {obj['__typename']}")

        return AccountAbout.parse(obj)
    except Exception as e:
        _write_dump("about", e, obj, res)
        raise ParseError(f"Failed to parse about profile: {e!r}") from e


def parse_community(rep: Response | dict) -> Community | None:
    res = rep if isinstance(rep, dict) else rep.json()
    obj: Any = None
    try:
        obj = _get_result(res, "communityResults")
        if not obj or obj.get("__typename") == "CommunityUnavailable":
            return None

        if obj.get("__typename", "Community") != "Community":
            raise ValueError(f"Unexpected __typename: {obj['__typename']}")

        return Community.parse(obj)
    except Exception as e:
        _write_dump("community", e, obj, res)
        raise ParseError(f"Failed to parse community: {e!r}") from e


def parse_tweets(
    rep: Response,
    limit: int = -1,
    seen_ids: set[int | str | None] | None = None,
    accept: Callable[[Tweet], bool] | None = None,
) -> Generator[Tweet, None, None]:
    return _parse_items(rep, "tweet", Tweet.parse, limit, seen_ids, accept)


def parse_users(
    rep: Response,
    limit: int = -1,
    seen_ids: set[int | str | None] | None = None,
    accept: Callable[[User], bool] | None = None,
) -> Generator[User, None, None]:
    return _parse_items(rep, "user", User.parse, limit, seen_ids, accept)


def parse_trends(
    rep: Response,
    limit: int = -1,
    seen_ids: set[int | str | None] | None = None,
    accept: Callable[[Trend], bool] | None = None,
) -> Generator[Trend, None, None]:
    return _parse_items(rep, "trends", Trend.parse, limit, seen_ids, accept)
