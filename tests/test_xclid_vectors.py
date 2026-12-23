import json
import re
from pathlib import Path

import bs4

from twscrape.xclid import animation_key, parse_anim_arr, parse_vk_bytes

DATA = Path(__file__).parent / "xclid-vectors"
INDICES = [14, 20, 19, 30]  # the key-byte indices of the recorded ondemand.s script


def test_animation_keys_match_chromium():
    # X answers an empty 404 when the animation key differs from what Chromium computes
    page = (DATA / "live_page.html").read_text()
    vectors = json.loads((DATA / "vectors.json").read_text())["keys"]

    mismatches = []
    for key, expected in vectors:
        html = re.sub(r'(name="twitter-site-verification" content=")[^"]*', rf"\g<1>{key}", page)
        soup = bs4.BeautifulSoup(html, "html.parser")
        vk_bytes = parse_vk_bytes(soup)
        got = animation_key(vk_bytes, INDICES, parse_anim_arr(soup, vk_bytes))
        if got != expected:
            mismatches.append(key)

    assert len(vectors) == 1000
    assert mismatches == []
