import asyncio
import base64
import hashlib
import math
import random
import re
import time
from decimal import ROUND_FLOOR, Decimal
from urllib.parse import urljoin

import bs4

from .http import HttpClient, format_error
from .http import make_client as _make_http_client
from .logger import logger


class XClIdError(Exception): ...


class XClIdAccountError(XClIdError): ...


class XClIdParseError(XClIdError): ...


def _make_client(proxy: str | None = None, cookies: dict[str, str] | None = None) -> HttpClient:
    return _make_http_client(headers={"user-agent": "@chrome"}, proxy=proxy, cookies=cookies)


async def get_tw_page_text(url: str, clt: HttpClient) -> str:
    rep = await clt.get(url)

    rep.raise_for_status()
    if ">document.location =" not in rep.text:
        return rep.text

    url = rep.text.split('document.location = "')[1].split('"')[0]
    rep = await clt.get(url)
    rep.raise_for_status()
    if 'action="https://x.com/x/migrate" method="post"' not in rep.text:
        return rep.text

    data = {}
    for x in rep.text.split("<input")[1:]:
        name = x.split('name="')[1].split('"')[0]
        value = x.split('value="')[1].split('"')[0]
        data[name] = value

    rep = await clt.post("https://x.com/x/migrate", json=data)
    rep.raise_for_status()

    return rep.text


def script_url(k: str, v: str):
    return f"https://abs.twimg.com/responsive-web/client-web/{k}.{v}.js"


# Current X web build (Vite): script bundles are linked directly in the page
# HTML under https://abs.twimg.com/x-web/.../*.js (modulepreload links + entry).
ASSET_URL_RE = re.compile(r"https://[\w.-]+/x-web/[\w./-]+\.js")
RESPONSIVE_WEB_URL_RE = re.compile(r"https://[\w.-]+/responsive-web/client-web/[\w./~-]+\.js")
LEGACY_MAIN_RE = re.compile(r"/client-web/main\.([^.\"']+)\.js")
LOGGED_OUT_ENTRY_RE = re.compile(r"(?:^|/)entry-client-logged-out(?:[-.][^/?#]+)?\.js(?:[?#].*)?$")
CHALLENGE_SCRIPT_RE = re.compile(r"/cdn-cgi/challenge-platform/(?:scripts|h)/")


def get_scripts_list(text: str) -> list[str]:
    """
    Extract all known script URL formats from the X homepage HTML.

    Current x-web/Vite and responsive-web scripts can be linked directly. The
    legacy webpack build embeds two maps and requires URL reconstruction:
      - Hash map  {chunk_id: "hexchars"}             values are exactly 7 or 16 lowercase hex digits
      - Name map  {chunk_id: "human_readable_name"}  values contain non-hex characters
      URL format: https://abs.twimg.com/responsive-web/client-web/{name}.{hash}a.js
    """
    urls = ASSET_URL_RE.findall(text) + RESPONSIVE_WEB_URL_RE.findall(text)
    if main_match := LEGACY_MAIN_RE.search(text):
        urls.append(script_url("main", main_match.group(1)))

    # Cloudflare interstitial: the page only loads the challenge script and no
    # app bundles. Data would be mis-parsed, so fail with a precise error:
    # https://github.com/vladkens/twscrape/issues/330
    if not urls and CHALLENGE_SCRIPT_RE.search(text):
        raise XClIdParseError("Cloudflare challenge page served instead of X web app")

    # Hash map: values are exactly 7 or 16 lowercase hex digits (7 before 2026-08-24, 16 since;
    # distinguishes them from name-map values)
    hash_map = {
        m.group(1): m.group(2) for m in re.finditer(r'(\d+):"([0-9a-f]{7}|[0-9a-f]{16})"', text)
    }

    # Name map: values that are NOT exactly 7 or 16 hex digits (i.e. human-readable chunk names)
    name_map: dict[str, str] = {}
    for m in re.finditer(r'(\d+):"([^"]+)"', text):
        val = m.group(2)
        if not re.fullmatch(r"[0-9a-f]{7}|[0-9a-f]{16}", val):
            name_map[m.group(1)] = val

    urls.extend(
        script_url(name_map.get(chunk_id, chunk_id), hash_val + "a")
        for chunk_id, hash_val in hash_map.items()
    )
    if not urls:
        raise XClIdParseError("X web scripts not found")
    return list(dict.fromkeys(urls))


# MARK: XClientTxId parsing

# Code mostly taken from https://github.com/iSarabjitDhiman/XClientTransaction (MIT licensed)
# Many thanks to @SarabjitDhiman for the original code and investigating the algorithm.
# Articles with more details:
# https://antibot.blog/posts/1741552025433
# https://antibot.blog/posts/1741552092462
# https://antibot.blog/posts/1741552163416


INDICES_REGEX = re.compile(r"(\(\w{1}\[(\d{1,2})\],\s*16\))+", flags=(re.VERBOSE | re.MULTILINE))


class Cubic:
    # easing as Chromium evaluates it (ui/gfx/geometry/cubic_bezier.cc): X runs it as a CSS
    # animation, and plain bisection moves a digit of the key (Lqm1/x-client-transaction-id#26)
    EPSILON = 1e-7
    NEWTON_ITERATIONS = 4
    SPLINE_SAMPLES = 11
    SPLINE_STEP = 1.0 / (SPLINE_SAMPLES - 1)

    def __init__(self, curves: list[float]):
        x1, y1, x2, y2 = curves
        self.cx = 3.0 * x1
        self.bx = 3.0 * (x2 - x1) - self.cx
        self.ax = 1.0 - self.cx - self.bx
        self.cy = 3.0 * y1
        self.by = 3.0 * (y2 - y1) - self.cy
        self.ay = 1.0 - self.cy - self.by

        if x1 > 0:
            self.start_gradient = y1 / x1
        elif y1 == 0 and x2 > 0:
            self.start_gradient = y2 / x2
        elif y1 == 0 and y2 == 0:
            self.start_gradient = 1.0
        else:
            self.start_gradient = 0.0

        if x2 < 1:
            self.end_gradient = (y2 - 1) / (x2 - 1)
        elif y2 == 1 and x1 < 1:
            self.end_gradient = (y1 - 1) / (x1 - 1)
        elif y2 == 1 and y1 == 1:
            self.end_gradient = 1.0
        else:
            self.end_gradient = 0.0

        self.spline_samples = [self._x(i * self.SPLINE_STEP) for i in range(self.SPLINE_SAMPLES)]

    def get_value(self, time: float) -> float:
        if time < 0:
            return self.start_gradient * time
        if time > 1:
            return 1.0 + self.end_gradient * (time - 1.0)
        return self._y(self._solve_x(time))

    def _x(self, t: float) -> float:
        return ((self.ax * t + self.bx) * t + self.cx) * t

    def _y(self, t: float) -> float:
        return ((self.ay * t + self.by) * t + self.cy) * t

    def _dx(self, t: float) -> float:
        return (3.0 * self.ax * t + 2.0 * self.bx) * t + self.cx

    def _solve_x(self, x: float) -> float:
        t0, t1, t2 = 0.0, 1.0, x
        for i in range(1, self.SPLINE_SAMPLES):
            if x <= self.spline_samples[i]:
                t1 = self.SPLINE_STEP * i
                t0 = t1 - self.SPLINE_STEP
                t2 = t0 + (t1 - t0) * (x - self.spline_samples[i - 1]) / (
                    self.spline_samples[i] - self.spline_samples[i - 1]
                )
                break

        # Chromium also tests the residual of the point before the last Newton step.
        x2 = 0.0
        for _ in range(self.NEWTON_ITERATIONS):
            x2 = self._x(t2) - x
            if abs(x2) < self.EPSILON:
                return t2
            d2 = self._dx(t2)
            if abs(d2) < self.EPSILON:
                break
            t2 -= x2 / d2
        if abs(x2) < self.EPSILON:
            return t2

        while t0 < t1:
            x2 = self._x(t2)
            if abs(x2 - x) < self.EPSILON:
                return t2
            if x > x2:
                t0 = t2
            else:
                t1 = t2
            t2 = (t1 + t0) * 0.5
        return t2


def js_round(value: float) -> int:
    # JS Math.round: halves round up, unlike round()
    return math.floor(value + 0.5)


def js_to_fixed(value: float, digits: int) -> float:
    # JS Number(value.toFixed(digits)): from the exact binary value, a tie rounds away from zero
    scale = Decimal(10) ** digits
    scaled = Decimal(abs(value)) * scale
    lower = scaled.to_integral_value(rounding=ROUND_FLOOR)
    n = lower + 1 if scaled - lower >= Decimal("0.5") else lower
    return math.copysign(float(n / scale), value)


def matrix_numbers(value: float) -> list[float]:
    # numbers X's script reads from a printed matrix entry: Chromium prints %.6g and the script
    # splits on /[\d.-]+/g, so "5.68575e-05" gives 5.68575 and -5
    text = "0" if value == 0 else format(value, ".6g")
    return [float(x) for x in re.findall(r"[\d.-]+", text)]


def interpolate(from_list: list[float], to_list: list[float], f: float):
    assert len(from_list) == len(to_list), f"Mismatched interpolation args {from_list}: {to_list}"
    return [a * (1 - f) + b * f for a, b in zip(from_list, to_list)]


def get_rotation_matrix(rotation: float):
    rad = math.radians(rotation)
    return [math.cos(rad), -math.sin(rad), math.sin(rad), math.cos(rad)]


def solve(value: float, min_val: float, max_val: float, rounding: bool):
    result = value * (max_val - min_val) / 255 + min_val
    return math.floor(result) if rounding else js_round(result * 100) / 100


def float_to_hex(x):
    # todo: ?
    result = []
    quotient = int(x)
    fraction = x - quotient

    while quotient > 0:
        quotient = int(x / 16)
        remainder = int(x - (float(quotient) * 16))

        if remainder > 9:
            result.insert(0, chr(remainder + 55))
        else:
            result.insert(0, str(remainder))

        x = float(quotient)

    if fraction == 0:
        return "".join(result)

    result.append(".")

    while fraction > 0:
        fraction *= 16
        integer = int(fraction)
        fraction -= float(integer)

        if integer > 9:
            result.append(chr(integer + 55))
        else:
            result.append(str(integer))

    return "".join(result)


def cacl_anim_key(frames: list[float], target_time: float) -> str:
    # colour and rotation matrix at target_time, printed as X's script reads them from Chromium
    from_color, to_color = frames[:3], frames[3:6]
    to_rotation = solve(frames[6], 60.0, 360.0, True)
    curves = [solve(x, -1.0 if i % 2 else 0.0, 1.0, False) for i, x in enumerate(frames[7:])]
    val = Cubic(curves).get_value(target_time)

    # The eased value can overshoot [0, 1]; the browser clamps colour channels to 0..255.
    color = [
        format(js_round(max(0.0, min(255.0, channel))), "x")
        for channel in interpolate(from_color, to_color, val)
    ]
    rotation = interpolate([0.0], [to_rotation], val)[0]
    matrix = []
    for value in get_rotation_matrix(rotation):
        for number in matrix_numbers(value):
            hex_value = float_to_hex(abs(js_to_fixed(number, 2))).lower()
            matrix.append(f"0{hex_value}" if hex_value.startswith(".") else hex_value or "0")

    return re.sub(r"[.-]", "", "".join([*color, *matrix, "0", "0"]))


def animation_key(vk_bytes: list[int], anim_idx: list[int], frame_rows: list[list[float]]) -> str:
    # the frame row and time the key bytes select
    frame_time = 1
    for x in anim_idx[1:]:
        frame_time *= vk_bytes[x] % 16
    frame_row = frame_rows[vk_bytes[anim_idx[0]] % 16]
    return cacl_anim_key(frame_row, js_round(frame_time / 10) * 10 / 4096)


def parse_vk_bytes(soup: bs4.BeautifulSoup) -> list[int]:
    el = soup.find("meta", {"name": "twitter-site-verification", "content": True})
    el = str(el.get("content")) if isinstance(el, bs4.Tag) else None
    if not el:
        raise XClIdParseError("X verification key not found")

    try:
        return list(base64.b64decode(bytes(el, "utf-8"), validate=True))
    except ValueError as e:
        raise XClIdParseError("Invalid X verification key") from e


# File holding the animation indices: legacy build linked `ondemand.s.*.js`,
# current x-web build dynamically imports `sign.o-*.js` from a bundle chunk.
# \b guards against substring hits like `design.o-*.js`.
INDICES_FILE_RE = re.compile(r"(?:\.{0,2}/)?[\w./-]*?\b(?:ondemand\.s|sign\.o)[\w.-]*\.js")


# Hashed x-web builds (e.g. `assets/Cm5_4wZ7.js`) have no named reference: the
# signing chunk is a lazily loaded module whose default export is called, and it
# sits a few static imports below the page entry.
STATIC_IMPORT_RE = re.compile(r"""\b(?:from|import)\s*(["'`])([\w./-]+\.js)\1""")
DEFAULT_IMPORT_RE = re.compile(
    r"""\bimport\(\s*(["'`])([\w./-]+\.js)\1\s*\)\.then\(\s*\(?(\w+)\)?\s*=>\s*\3\.default\(\)"""
)
MAX_IMPORT_DEPTH = 2  # static import hops followed from the page scripts
MAX_IMPORTED_ASSETS = 32  # chunks fetched beyond the page scripts


async def _find_indices_url(scripts: list[str], clt: HttpClient) -> str:
    # The indices file is not linked in the page directly: a bundle chunk imports it by name
    # (sign.o-*.js) or, in hashed x-web builds, as `import(x).then(m=>m.default())`. Walk the
    # static imports from the page scripts level by level until one of them does.
    sem = asyncio.Semaphore(16)
    stats = {"loaded": 0, "failed": 0}
    seen = set(scripts)
    limit = len(seen) + MAX_IMPORTED_ASSETS

    async def fetch(url: str) -> tuple[str, str | None]:
        async with sem:
            try:
                rep = await clt.get(url)
                rep.raise_for_status()
                stats["loaded"] += 1
                return url, rep.text
            except Exception as e:
                logger.trace(f"XClId asset failed: {format_error(e)} - {url}")
                stats["failed"] += 1
                return url, None

    async def scan(urls: list[str]) -> tuple[str | None, dict[str, str]]:
        # stops at the first named reference and cancels the rest, else returns all texts
        texts: dict[str, str] = {}
        tasks = [asyncio.create_task(fetch(x)) for x in urls]
        try:
            for fut in asyncio.as_completed(tasks):
                url, text = await fut
                if text is None:
                    continue

                if m := INDICES_FILE_RE.search(text):
                    return urljoin(url, m.group(0)), texts
                texts[url] = text
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return None, texts

    def links(texts: dict[str, str], pattern: re.Pattern[str]) -> list[str]:
        urls = [
            urljoin(url, m.group(2)) for url, text in texts.items() for m in pattern.finditer(text)
        ]
        return list(dict.fromkeys(urls))

    level = list(dict.fromkeys(scripts))
    for _ in range(MAX_IMPORT_DEPTH + 1):
        found, texts = await scan(level)
        if found:
            return found

        # not filtered by seen: the signing chunk may also be preloaded by the page
        found, candidates = await scan(links(texts, DEFAULT_IMPORT_RE)[:MAX_IMPORTED_ASSETS])
        if found:
            return found

        # load_keys needs at least two indices: a single hit is an unrelated chunk
        for url, text in candidates.items():
            if len(INDICES_REGEX.findall(text)) >= 2:
                return url

        level = [x for x in links(texts, STATIC_IMPORT_RE) if x not in seen][: limit - len(seen)]
        seen.update(level)

    raise XClIdParseError(
        f"Signing script not found (assets: {stats['loaded']} loaded, {stats['failed']} failed). "
        "Enable TRACE logs for details"
    )


async def parse_anim_idx(text: str, clt: HttpClient) -> list[int]:
    scripts = get_scripts_list(text)
    x_web_scripts = [url for url in scripts if "/x-web/" in url]
    if x_web_scripts:
        if any(LOGGED_OUT_ENTRY_RE.search(url) for url in x_web_scripts):
            raise XClIdAccountError("Logged-out X web app")
        scripts = x_web_scripts

    # Legacy build links the indices file directly; the current x-web build
    # hides it behind a dynamic import inside a bundle chunk.
    direct = [x for x in scripts if INDICES_FILE_RE.search(x)]
    url = direct[0] if direct else await _find_indices_url(scripts, clt)

    text = await get_tw_page_text(url, clt)

    items = [int(x.group(2)) for x in INDICES_REGEX.finditer(text)]
    if not items:
        raise XClIdParseError("Signing indices not found")

    return items


def parse_anim_arr(soup: bs4.BeautifulSoup, vk_bytes: list[int]) -> list[list[float]]:
    # https://github.com/fa0311/twitter-tid-deobf/blob/c4fd61c36/output/a.js#L18
    els = list(soup.select("svg[id^='loading-x-anim'] g:first-child path:nth-child(2)"))
    els = [str(x.get("d") or "").strip() for x in els]
    if not els:
        raise XClIdParseError("Animation data not found")

    idx = vk_bytes[5] % len(els)
    dat = els[idx][9:].split("C")
    try:
        return [list(map(float, re.sub(r"[^\d]+", " ", x).split())) for x in dat]
    except (IndexError, ValueError) as e:
        raise XClIdParseError("Invalid animation data") from e


async def load_keys(soup: bs4.BeautifulSoup, clt: HttpClient) -> tuple[list[int], str]:
    anim_idx = await parse_anim_idx(str(soup), clt)
    vk_bytes = parse_vk_bytes(soup)
    anim_key = animation_key(vk_bytes, anim_idx, parse_anim_arr(soup, vk_bytes))
    return vk_bytes, anim_key


class XClIdGen:
    @staticmethod
    async def create(proxy: str | None = None, cookies: dict[str, str] | None = None) -> "XClIdGen":
        # X serves a different/legacy web build to authenticated vs anonymous
        # sessions. Only authenticated sessions reliably contain the indices
        # this parser depends on (see INDICES_FILE_RE).
        clt = _make_client(proxy=proxy, cookies=cookies)
        try:
            text = await get_tw_page_text("https://x.com/tesla", clt)
            soup = bs4.BeautifulSoup(text, "html.parser")
            vk_bytes, anim_key = await load_keys(soup, clt)
            return XClIdGen(vk_bytes, anim_key)
        finally:
            await clt.aclose()

    def __init__(self, vk_bytes: list[int], anim_key: str):
        self.vk_bytes = vk_bytes
        self.anim_key = anim_key

    def calc(self, method: str, path: str) -> str:
        ts = math.floor((time.time() * 1000 - 1682924400 * 1000) / 1000)
        ts_bytes = [(ts >> (i * 8)) & 0xFF for i in range(4)]

        dkw, drn = "obfiowerehiring", 3  # default keyword and random number
        pld = f"{method.upper()}!{path}!{ts}{dkw}{self.anim_key}"
        pld = list(hashlib.sha256(pld.encode()).digest())
        pld = [*self.vk_bytes, *ts_bytes, *pld[:16], drn]

        num = random.randint(0, 255)
        pld = bytearray([num, *[x ^ num for x in pld]])
        out = base64.b64encode(pld).decode("utf-8").strip("=")
        return out
