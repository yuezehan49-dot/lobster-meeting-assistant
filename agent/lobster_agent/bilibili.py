from __future__ import annotations

import gzip
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Optional

TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class VideoCandidate:
    title: str
    url: str
    author: str
    bvid: str
    views: int
    source: str  # "bilibili_search" | "bilibili_popular" | "search_fallback"


def _http_get_json(url: str, timeout: float = 5.0, cookie: str = "") -> dict:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.bilibili.com/",
        "Accept": "application/json, text/plain, */*",
        "Accept-Encoding": "gzip",
    }
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8", errors="replace"))


def _fetch_buvid3_cookie(timeout: float = 3.0) -> str:
    try:
        req = urllib.request.Request(
            "https://api.bilibili.com/x/frontend/finger/spi",
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                ),
                "Referer": "https://www.bilibili.com/",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            b3 = (data.get("data") or {}).get("b_3")
            if b3:
                return f"buvid3={b3}"
    except Exception:
        pass
    return ""


def _clean_title(text: str) -> str:
    return TAG_RE.sub("", text or "").replace("&amp;", "&").replace("&quot;", '"').strip()


def discover_hot_movie(query: str = "今日热映电影", timeout: float = 5.0) -> VideoCandidate:
    """
    Find a real playable movie video on Bilibili without fragile pixel clicking.
    Tier 1: Bilibili public video search API (with fresh buvid3 cookie, sorted by clicks)
    Tier 2: Bilibili popular API (only if matching movie/film keywords)
    Tier 3: Direct Bilibili search result URL (guaranteed accurate fallback for specific genres/titles)
    """
    q = (query or "今日热映电影").strip()
    encoded = urllib.parse.quote(q)

    # Tier 1: Search API with lightweight buvid3 spi cookie
    try:
        cookie = _fetch_buvid3_cookie(timeout=min(timeout, 3.0))
        search_url = (
            "https://api.bilibili.com/x/web-interface/search/type"
            f"?search_type=video&keyword={encoded}&order=click&page=1"
        )
        data = _http_get_json(search_url, timeout=timeout, cookie=cookie)
        results = (data.get("data") or {}).get("result") or []
        for item in results:
            bvid = str(item.get("bvid") or "").strip()
            title = _clean_title(str(item.get("title") or ""))
            if bvid and title:
                return VideoCandidate(
                    title=title,
                    url=f"https://www.bilibili.com/video/{bvid}",
                    author=str(item.get("author") or "B站UP主"),
                    bvid=bvid,
                    views=int(item.get("play") or 0),
                    source="bilibili_search",
                )
    except Exception:
        pass

    # Tier 2: Popular API (only pick entries clearly relevant to movies/film)
    try:
        pop_data = _http_get_json("https://api.bilibili.com/x/web-interface/popular?ps=25&pn=1", timeout=timeout)
        items = (pop_data.get("data") or {}).get("list") or []
        preferred = [
            it for it in items
            if any(k in str(it.get("title") or "") + str(it.get("tname") or "") for k in ("电影", "预告", "影视", "科幻", "大片"))
        ]
        if preferred and q in ("今日热映电影", "热门电影"):
            pick = preferred[0]
            bvid = str(pick.get("bvid") or "")
            if bvid:
                return VideoCandidate(
                    title=_clean_title(str(pick.get("title") or "热门影视视频")),
                    url=f"https://www.bilibili.com/video/{bvid}",
                    author=str((pick.get("owner") or {}).get("name") or "B站UP主"),
                    bvid=bvid,
                    views=int((pick.get("stat") or {}).get("view") or 0),
                    source="bilibili_popular",
                )
    except Exception:
        pass

    # Tier 3: Direct search page fallback (always accurate to requested genre/title)
    return VideoCandidate(
        title=f"{q}（B站热映搜索页）",
        url=f"https://search.bilibili.com/all?keyword={encoded}&order=click",
        author="哔哩哔哩",
        bvid="",
        views=0,
        source="search_fallback",
    )
