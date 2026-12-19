"""Discover and rank individual episodes across PanSou Quark shares."""
from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, Field

from .ai import AIClient, AIResponseError, AIUnavailable
from .naming import VIDEO_EXT, cn_int


_LOG = logging.getLogger(__name__)
Watermark = Literal["clean", "unknown", "watermarked"]
Progress = Callable[[str, int | None, int | None], None]
SEARCH_BUDGET = 600.0
SEARCH_TIME_LIMIT = "本轮寻源已到时间上限，剩余分集下次继续搜索"
MIN_UNKNOWN_RES_TV_BYTES = 300 * 1024 * 1024
MIN_UNKNOWN_RES_MOVIE_BYTES = 1024 * 1024 * 1024

_CLEAN = re.compile(r"无\s*(?:水印|台标|角标|logo)|(?:no[ -]?watermark|watermark[ -]?free)", re.I)
_MARKED = re.compile(r"[带有含]\s*(?:水印|台标|角标|logo)|(?<!\w)watermarked(?!\w)", re.I)
_EXTRA = re.compile(
    r"花絮|预告|幕后|片段|彩蛋|纯享|试看|加更|训练室|先导|片花|切片|精编|速看"
    r"|特辑|直拍|直播回放|空降直播|会员版|快问快答|出发之前|出发前|抢先|抢鲜|尝鲜|旅行日记"
    r"|沉浸版|陪看|未播|番外|衍生|超前|体验篇|精简版|看点|特别篇|reaction"
    r"|(?<![a-z0-9])(?:trailer|sample|bonus|preview)(?![a-z0-9])", re.I,
)
_SEASON = re.compile(
    r"第\s*(\d{1,2}|[一二三四五六七八九十两零〇]{1,4})\s*季"
    r"|(?<![a-zA-Z0-9])(?:season[ ._-]*|s)(\d{1,2})(?=e\d|[^a-zA-Z0-9]|$)",
    re.I,
)
_SEASON_RANGE = re.compile(r"(?<![a-z0-9])(?:season[\s._-]*|s|第\s*)?(\d{1,2})\s*[-–—~～至到]\s*(?:s|第\s*)?(\d{1,2})\s*(季)?", re.I)
_SPECIALS = re.compile(r"特别篇|番外|先导|集结|加更|纯享|彩蛋|(?:^|\W)specials?(?:\W|$)", re.I)
_SPECIAL_TAG = re.compile(
    r"特别|番外|先导|集结|加更|纯享|彩蛋|特辑|花絮|幕后|会员|直拍|直播|衍生|"
    r"未播|陪看|抢先|抢鲜|体验|尝鲜|超前|精编|速看|出发之前|出发前|团建|采访|预告|"
    r"快问快答|(?:^|\W)(?:specials?|bonus|extra|sp)(?:\W|$)",
    re.I,
)
_DERIVED_SUBTYPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("直拍", re.compile(r"直拍|focus\s*cam|fancam", re.I)),
    ("直播", re.compile(r"直播回放|空降直播|直播")),
    ("纯享", re.compile(r"纯享")),
    ("彩蛋", re.compile(r"超前彩蛋|彩蛋")),
    ("先导", re.compile(r"先导片?|抢先|抢鲜|尝鲜|体验篇|集结|出发之前|出发前")),
    ("花絮", re.compile(r"花絮特辑|花絮|幕后|未播")),
    ("特辑", re.compile(r"特辑|快问快答|采访|团建")),
    ("加更", re.compile(r"还有加更|特别加更|超前加更|精编加更|加更|会员版?|衍生|番外")),
)
_ZHUPAI_PERSON = re.compile(r"([\u4e00-\u9fff]{2,4})直拍")
_JIAGENG_MORE = re.compile(r"还有加更")
_JIAGENG_ADVANCE = re.compile(r"超前加更")
_SPECIAL_KIND = re.compile(
    r"加更名场面特辑|名场面特辑|花絮特辑|游戏特辑|还有加更|特别加更|超前加更|精编加更"
    r"|超前彩蛋|先导片|加更|彩蛋|先导|纯享|特辑|集结|花絮|直拍|直播"
)
_SPECIAL_PART = re.compile(
    r"(?:加更|特辑|先导片?|彩蛋|纯享|花絮|直拍|特别篇|出发前)[\s_.\-（(\[【]*([上中下])(?=[\W_]|\d|篇|集|半场|纯享|$)"
)
_SPECIAL_ORDINAL = re.compile(r"纯享\s*[（(\[【]\s*0*(\d{1,2})\s*[）)\]】]")
_COPY_SUFFIX = re.compile(r"\s*[\(（]\d+[\)）]\s*$")
_QUALITY_TOKENS = re.compile(
    r"(?<![a-z0-9])(?:2160p?|4k|uhd|1440p?|2k|1080p?|fhd|full[ ._-]?hd|720p|"
    r"60fps|50fps|30fps|25fps|24fps|hdr10\+?|hdr|dv|dovi|sdr|vivid|hq|"
    r"h\.?265|h\.?264|x265|x264|hevc|avc|10bit|8bit|aac|ddp[\d.]*|atmos|flac|"
    r"web-?dl|webrip|remux|bluray|bdrip)(?![a-z0-9])|"
    r"无水印|有水印|带水印|高码率?|高帧率?|臻彩|杜比视界|杜比|国语|中字|内嵌字幕?",
    re.I,
)
_NONZERO_SE = re.compile(r"(?<![a-zA-Z0-9])s0*[1-9]\d*[ ._-]*ep?[ ._-]*\d{1,4}(?![a-zA-Z0-9])", re.I)
_EXPLICIT_S00 = re.compile(r"(?<![a-zA-Z0-9])s00[ ._-]*ep?[ ._-]*(\d{1,4})(?!\d)", re.I)
_NUMBERED = re.compile(
    r"(?<![a-zA-Z0-9])s\d{1,2}[ ._-]*ep?[ ._-]*(\d{1,4})(?!\d)"
    r"|(?<![a-zA-Z0-9])(?:ep[ ._-]*|e)(\d{1,4})(?!\d)",
    re.I,
)
_CN_EPISODE = re.compile(r"第\s*(\d{1,4})\s*[集话](?:\s*[\[【（(_-]*\s*([上中下]))?")
_CN_MARKER = re.compile(
    r"第\s*(\d+|[一二三四五六七八九十百两]+)\s*([期集话])\s*[（(\[【_\-\s]*([上中下])?[）)\]】]?"
)
_SHORT_DATE_ISSUE = re.compile(r"(?<!\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\s*期")
_SHORT_MD_SEP = re.compile(r"(?<!\d)(0[1-9]|1[0-2])[._-](0[1-9]|[12]\d|3[01])(?!\d)")
_SHORT_MD_COMPACT = re.compile(
    r"(?:^|[\s._\-\[【(（])(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?=\s*期|[\u4e00-\u9fff])"
)
_RELEASE_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d|[pPxX×])")
_EPISODE_DATE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})(?:[-._ 年](\d{1,2})[-._ 月](\d{1,2})|(\d{2})(\d{2}))(?!\d)"
)
_EPISODE_PART = re.compile(
    r"[集期话][\s_.\-（(\[【]*([上中下])(?=[\W_]|\d|篇|集|半场|纯享|加更|彩蛋|特辑|花絮|$)"
)
_REISSUE = re.compile(r"修复|重制|重发|重播|补档|remaster", re.I)
_URL = re.compile(r"https?://[^\s<>【】（）]+", re.I)
_RELEASE_SUFFIX = r"(?=$|[^a-z0-9]|(?:24|25|30|48|50|60|120|144)fps|hdr|dovi)"
_HIGH = re.compile(r"(?<![a-z0-9])(?:2160p?|4k|uhd)" + _RELEASE_SUFFIX + r"|(?:3840|4096)\s*[x×]\s*2160", re.I)
_FULL_HD = re.compile(r"(?<![a-z0-9])(?:1080p?|fhd|full[ ._-]?hd)" + _RELEASE_SUFFIX + r"|1920\s*[x×]\s*1080", re.I)
_MID = re.compile(r"(?<![a-z0-9])(?:1440p?|2k)" + _RELEASE_SUFFIX + r"|2560\s*[x×]\s*1440", re.I)
_LOW = re.compile(r"(?<![a-z0-9])(?:[2-9]\d{2}|10[0-7]\d)p" + _RELEASE_SUFFIX + r"|1280\s*[x×]\s*720", re.I)
_QUARK_MAX_RES = {
    "4k": 2160, "four_k": 2160, "2160p": 2160, "uhd": 2160,
    "2k": 1440, "1440p": 1440,
    "super": 1080, "1080p": 1080, "fhd": 1080,
    "high": 720, "720p": 720,
    "normal": 480, "low": 480, "480p": 480,
}
_WATERMARK_RANK = {"clean": 2, "unknown": 1, "watermarked": 0}
_MAX_SHARES = 250
_MAX_FOLDERS_PER_SHARE = 80
_MAX_CANDIDATES_PER_SHARE = 600
_MAX_SEARCH_TERMS = 12
_MAX_GAP_TERMS = 12
_BATCH_SIZE = 25
_MATCH_WORKERS = 5
_SCAN_WORKERS = 12
_MOVIE_WAVE_SIZES = (16, 40)
_TV_WAVE_SIZES = (32, 64)
_MAX_CONSECUTIVE_BAD_REPLIES = 3
_MAX_CONSECUTIVE_AI_FAILURES = 3
_QUERY_TIMEOUT = 15.0
_PANSOU_TIMEOUT = 35.0
_GAP_PANSOU_TIMEOUT = 25.0
_SCAN_TIMEOUT = 150.0
_SHARE_TIMEOUT = 15.0
_MATCH_TIMEOUT = 40.0
_PANSOU_PARTIAL = "部分 PanSou 查询超时，下次继续搜索缺集"
_SCAN_PARTIAL = "部分夸克分享读取超时，下次继续搜索缺集"


@dataclass(frozen=True)
class MediaTarget:
    title: str
    year: str
    kind: str
    season: int
    episodes: tuple[dict[str, Any], ...] = ()
    aliases: tuple[str, ...] = ()
    runtime: int = 0


@dataclass(frozen=True)
class Candidate:
    share_id: str
    stoken: str
    parent_id: str
    file_id: str
    file_token: str
    file_name: str
    size: int
    url: str
    title: str
    path: tuple[str, ...]
    resolution: int | None
    watermark: Watermark
    duration: int = 0
    fps: float = 0.0
    width: int = 0
    height: int = 0


@dataclass
class Discovery:
    choices: dict[int, list[Candidate]]
    shares: int
    ai_error: str | None = None
    incomplete_reason: str | None = None


class SearchUnavailable(Exception):
    """PanSou did not return a usable result for any search term."""


class SharesUnavailable(Exception):
    """None of the matching Quark shares could be listed."""


class Queries(BaseModel):
    queries: list[str] = Field(max_length=12)
    aliases: list[str] = Field(default_factory=list, max_length=6)


class EpisodeMatch(BaseModel):
    candidate_id: int = Field(strict=True, ge=1)
    episode: int = Field(strict=True, ge=1, le=9999)
    confidence: Literal["high", "medium", "low"]


class Matches(BaseModel):
    matches: list[EpisodeMatch] = Field(max_length=_BATCH_SIZE)


async def _call_model(
    model, prompt: str, payload: dict[str, Any], schema: type[BaseModel],
    *, validate=None, deadline: float | None = None,
    request_timeout: float = 60.0, retries: int = 2,
):
    if isinstance(model, AIClient):
        return await model.generate(
            prompt, payload, schema,
            validate=validate, deadline=deadline,
            request_timeout=request_timeout, retries=retries,
        )
    return await model.generate(prompt, payload, schema, validate=validate, deadline=deadline)


def _season_number(match: re.Match[str]) -> int:
    raw = match.group(1) or match.group(2)
    if raw.isdecimal():
        return int(raw)
    digits = {char: index for index, char in enumerate("零一二三四五六七八九")}
    digits.update({"两": 2, "〇": 0})
    if "十" in raw:
        tens, ones = raw.split("十", 1)
        return digits.get(tens, 1) * 10 + digits.get(ones, 0)
    return digits.get(raw, -1)


def split_subscription_title(title: str, season: int) -> tuple[str, int]:
    title = title.strip()
    match = next((match for match in _SEASON.finditer(title) if not title[match.end():].strip()), None)
    if match:
        return title[:match.start()].rstrip(" ._-") or title, season if season >= 0 else _season_number(match)
    if title.endswith(" 特别篇"):
        return title.removesuffix(" 特别篇").rstrip(), season if season >= 0 else 0
    return title, season


def subscription_identity(keyword: str, kind: str, season: int | None) -> tuple[str, int]:
    if kind not in ("tv", "电视剧"):
        return keyword.strip(), -1
    title, parsed_season = split_subscription_title(keyword, -1 if season is None else season)
    return title, parsed_season if parsed_season >= 0 else 1


def _number(raw: Any) -> int:
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


def _float(raw: Any) -> float:
    try:
        return float(raw or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _declared_resolution(text: str, *, is_container: bool = False) -> int | None:
    labels = [value for pattern, value in ((_HIGH, 2160), (_MID, 1440), (_FULL_HD, 1080), (_LOW, 720))
              if pattern.search(text)]
    if not labels:
        return None
    if is_container and len(labels) > 1 and max(labels) >= 1080 and min(labels) < 1080:
        # Mixed-quality share or folder titles like "720P/1080P/4K 合集" should not reject files inside.
        return None
    return min(labels)


def _dimensions(info: dict[str, Any]) -> int | None:
    width = _number(info.get("width") or info.get("video_width"))
    height = _number(info.get("height") or info.get("video_height"))
    if height >= 2100 or width >= 3800:
        return 2160
    if height >= 1400 or width >= 2500:
        return 1440
    if height >= 1040 or width >= 1880:
        return 1080
    if width > 0 and height > 0:
        return 720
    max_res = str(info.get("video_max_resolution") or "").strip().lower()
    if max_res in _QUARK_MAX_RES:
        return _QUARK_MAX_RES[max_res]
    return _declared_resolution(str(info.get("resolution") or ""))


def quality(item: dict[str, Any], path: tuple[str, ...] = (), headline: str = "") -> tuple[int | None, Watermark]:
    info = item.get("video_info") or item.get("videoInfo")
    resolution = _dimensions(info) if isinstance(info, dict) else None
    if resolution is None:
        resolution = _dimensions(item)
    file_name = str(item.get("file_name") or "")
    if resolution is None:
        resolution = _declared_resolution(file_name, is_container=False)
    for text in (*reversed(path), headline):
        if resolution is None:
            resolution = _declared_resolution(text, is_container=True)
    evidence = (file_name, *reversed(path), headline)
    for text in evidence:
        clean, marked = bool(_CLEAN.search(text)), bool(_MARKED.search(text))
        if clean or marked:
            return resolution, "unknown" if clean and marked else "clean" if clean else "watermarked"
    return resolution, "unknown"


def _acceptable_quality(resolution: int | None, size: int, kind: str) -> bool:
    if resolution is not None:
        return resolution >= 1080
    min_bytes = MIN_UNKNOWN_RES_MOVIE_BYTES if kind == "movie" else MIN_UNKNOWN_RES_TV_BYTES
    return size >= min_bytes


def declared_seasons(text: str) -> set[int]:
    matches = list(_SEASON.finditer(text))
    seasons = {_season_number(match) for match in matches}
    if _SPECIALS.search(text):
        seasons.add(0)
    for first, last in zip(matches, matches[1:]):
        if re.fullmatch(r"\s*[-–—~～至到]\s*", text[first.end():last.start()]):
            seasons.update(range(_season_number(first), _season_number(last) + 1))
    for match in _SEASON_RANGE.finditer(text):
        if match[3] or text[match.start():match.start(1)].strip():
            seasons.update(range(int(match[1]), int(match[2]) + 1))
    return seasons


def matches_season(text: str, season: int) -> bool:
    if season <= 0:
        return True
    explicit = declared_seasons(text)
    return not explicit or season in explicit


def _without_title(text: str, target: MediaTarget) -> str:
    for title in (target.title, *target.aliases):
        parts = [part for part in re.split(r"[\s._-]+", title.strip()) if part]
        if parts:
            text = re.sub(r"[\s._-]+".join(map(re.escape, parts)), " ", text, count=1, flags=re.I)
    return text


def _matches_identity(name: str, path: tuple[str, ...], headline: str, target: MediaTarget) -> bool:
    evidence = (name, *reversed(path), headline)
    if target.kind == "tv":
        if target.season <= 0:
            return True
        explicit = next((seasons for text in evidence if (seasons := declared_seasons(text))), set())
        return not explicit or target.season in explicit
    if re.fullmatch(r"(?:19|20)\d{2}", target.year):
        for text in evidence:
            years = set(_RELEASE_YEAR.findall(_without_title(text, target)))
            if years:
                return target.year in years
    return True


def _share_parts(url: str) -> tuple[str, str]:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return "", ""
    if parsed.scheme not in ("http", "https") or parsed.netloc.lower() != "pan.quark.cn":
        return "", ""
    share = re.match(r"^/s/([A-Za-z0-9_-]+)(?:/|$)", parsed.path)
    if not share:
        return "", ""
    query = parse_qs(parsed.query)
    return share.group(1), (query.get("pwd") or query.get("passcode") or [""])[0]


def episode_date(text: str) -> date | None:
    dates = set()
    for match in _EPISODE_DATE.finditer(text):
        year, month, day, compact_month, compact_day = match.groups()
        try:
            dates.add(date(int(year), int(month or compact_month), int(day or compact_day)))
        except ValueError:
            continue
    return next(iter(dates)) if len(dates) == 1 else None


def _other_broadcast_year(
    name: str,
    window: tuple[date, date] | None,
    target: MediaTarget | None = None,
    *,
    date_numbered: bool = False,
) -> bool:
    if window is None or _REISSUE.search(name):
        return False
    first, last = window
    if air_date := episode_date(name):
        # Allow releases delayed by a few days at the turn of the year.
        return (air_date.year < first.year and first - air_date > timedelta(days=7)
                or air_date.year > last.year and air_date - last > timedelta(days=7))
    text = _without_title(name, target) if target is not None else name
    years = {int(y) for y in _RELEASE_YEAR.findall(text)}
    if not years:
        return False
    allowed = set(range(first.year, last.year + 1))
    if target is not None and re.fullmatch(r"(?:19|20)\d{2}", target.year):
        allowed.add(int(target.year))
    if years & allowed:
        return False
    if date_numbered:
        return True
    return all(min(abs(year - ref) for ref in allowed) >= 2 for year in years)


def _expected_runtime(target: MediaTarget, ep: dict[str, Any] | None = None) -> int:
    if ep:
        rt = _number(ep.get("runtime"))
        if rt > 0:
            return rt
    if target.kind == "movie" and target.runtime > 0:
        return target.runtime
    return 0


def duration_compatible(duration_sec: int, expected_runtime_min: int) -> bool:
    """Reject preview rips, short clips, and wrong-length videos against TMDB runtime."""
    if duration_sec <= 0 or expected_runtime_min <= 0:
        return True
    expected_sec = expected_runtime_min * 60
    if expected_runtime_min >= 12 and duration_sec <= 390:
        return False
    ratio = duration_sec / expected_sec
    if expected_runtime_min >= 15:
        if ratio < 0.72:
            return False
    else:
        if ratio < 0.50 or duration_sec < 60:
            return False
    if ratio > 1.75 and (duration_sec - expected_sec) >= 480:
        return False
    return True


def replacement_compatible(
    old_duration: int, old_width: int, old_height: int,
    new_duration: int, new_width: int, new_height: int,
    *, kind: str = "tv",
) -> bool:
    """Prevent upgrades/replacements from overwriting a saved file with a mismatched video."""
    if old_duration >= 300 and new_duration > 0:
        ratio = new_duration / old_duration
        if ratio < 0.75 or ratio > 1.35:
            return False
    if kind == "tv" and old_width > 0 and old_height > 0 and new_width > 0 and new_height > 0:
        old_ar = old_width / old_height
        new_ar = new_width / new_height
        if abs(old_ar - new_ar) > 0.30:
            return False
    return True


async def _read_share(
    quark, share_id: str, url: str, passcode: str, title: str, target: MediaTarget,
    deadline: float, broadcast_window: tuple[date, date] | None,
    *, date_numbered: bool = False,
) -> tuple[list[Candidate] | None, bool]:
    candidates = []
    readable = False
    try:
        async with asyncio.timeout_at(deadline):
            try:
                stoken = await quark.share_token(share_id, passcode)
            except Exception:
                return None, False
            folders = deque([("0", ())])
            seen = set()
            while folders and len(seen) < _MAX_FOLDERS_PER_SHARE and len(candidates) < _MAX_CANDIDATES_PER_SHARE:
                parent, path = folders.popleft()
                if parent in seen:
                    continue
                seen.add(parent)
                try:
                    items = await quark.share_detail(share_id, stoken, parent)
                except Exception:
                    if parent == "0":
                        return None, False
                    continue
                readable = True
                for item in items:
                    name = str(item.get("file_name") or "")
                    file_id = str(item.get("fid") or "")
                    if not file_id or not name:
                        continue
                    if target.kind == "tv" and not matches_season(name, target.season):
                        continue
                    if target.season != 0 and _EXTRA.search(_without_title(name, target)):
                        continue
                    if item.get("dir") or item.get("file_type") in (0, "0"):
                        entry = (file_id, (*path, name))
                        if target.season in declared_seasons(name):
                            folders.appendleft(entry)
                        else:
                            folders.append(entry)
                        continue
                    file_token = item.get("share_fid_token") or item.get("fid_token")
                    if Path(name).suffix.lower() not in VIDEO_EXT or not file_token or len(_NUMBERED.findall(name)) > 1:
                        continue
                    if target.season == 0 and _NONZERO_SE.search(name) and not _SPECIAL_TAG.search(name):
                        continue
                    if not _matches_identity(name, path, title, target) or _other_broadcast_year(
                        name, broadcast_window, target, date_numbered=date_numbered,
                    ):
                        continue
                    size = _number(item.get("size"))
                    duration = _number(item.get("duration"))
                    if target.kind == "movie" and not duration_compatible(duration, _expected_runtime(target)):
                        continue
                    resolution, watermark = quality(item, path, title)
                    if not _acceptable_quality(resolution, size, target.kind):
                        continue
                    candidates.append(Candidate(
                        share_id, stoken, parent, file_id, str(file_token), name, size,
                        url, title, path, resolution, watermark,
                        duration=duration,
                        fps=_float(item.get("fps")),
                        width=_number(item.get("video_width") or item.get("width")),
                        height=_number(item.get("video_height") or item.get("height")),
                    ))
                    if len(candidates) >= _MAX_CANDIDATES_PER_SHARE:
                        break
    except TimeoutError:
        return (candidates if readable else None), True
    return candidates, False


def _candidate_number(name: str) -> int:
    match = _NUMBERED.search(name)
    if match:
        return int(match.group(1) or match.group(2))
    numbered = _CN_EPISODE.search(name)
    if numbered and not numbered[2]:
        return int(numbered.group(1))
    stem = Path(name).stem.strip()
    return int(stem) if re.fullmatch(r"\d{1,3}", stem) else 0


def _show_key(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def has_title(text: str, target: MediaTarget) -> bool:
    searchable = _show_key(text)
    return any(key in searchable for title in (target.title, *target.aliases)
               if (key := _show_key(title)))


def _root_is_related(candidate: Candidate, target: MediaTarget) -> bool:
    if has_title(" ".join((candidate.title, *candidate.path, candidate.file_name)), target):
        return True
    filename = _show_key(candidate.file_name)
    return any(len(key) >= 5 and key in filename for episode in target.episodes
               if (key := _show_key(str(episode.get("name") or ""))))


def resolution_tier(resolution: int | None) -> int:
    if resolution is None:
        return 1
    if resolution >= 2160:
        return 4
    if resolution >= 1440:
        return 3
    if resolution >= 1080:
        return 2
    return 0


def quality_rank(
    resolution: int | None, watermark: str, size: int = 0, fps: float = 0.0, duration: int = 0,
) -> tuple[int, int, int, int, int]:
    """Rank 4K strictly above lower resolutions; prefer clean watermark, high fps, and higher bitrate/size."""
    tier = resolution_tier(resolution)
    wm = _WATERMARK_RANK.get(watermark, 1)
    high_fps = 1 if fps >= 48 else 0
    bitrate = int(size / duration) if duration > 0 and size > 0 else 0
    return (tier, wm, high_fps, bitrate or size, size)


def existing_episode_number(name: str, target: MediaTarget, *, scoped: bool = False) -> int:
    if not _matches_identity(name, (), "", target) or (target.season != 0 and _EXTRA.search(_without_title(name, target))):
        return 0
    if target.kind == "movie":
        if has_title(name, target):
            return 1
        return 1 if scoped else 0
    return _candidate_number(name)


def _media_payload(target: MediaTarget) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": target.title, "year": target.year, "kind": target.kind,
        "season": target.season, "aliases": list(target.aliases),
        "episodes": [
            {
                **{key: row.get(key) for key in ("episode_number", "name", "air_date")},
                **({"runtime": int(row["runtime"])} if _number(row.get("runtime")) > 0 else {}),
            }
            for row in target.episodes
        ],
    }
    if target.runtime > 0:
        payload["runtime"] = target.runtime
    return payload


def _model_metadata(text: str, passcode: str) -> str:
    text = _URL.sub("", text)
    return re.sub(rf"(?<![a-z0-9]){re.escape(passcode)}(?![a-z0-9])", "", text, flags=re.I) if passcode else text


def _episode_part(text: str) -> str:
    match = _EPISODE_PART.search(text) or _SPECIAL_PART.search(text)
    return match[1] if match else ""


def _derived_subtypes(text: str) -> set[str]:
    return {name for name, pattern in _DERIVED_SUBTYPES if pattern.search(text)}


def _short_month_day(text: str) -> tuple[int, int] | None:
    if episode_date(text) is not None or _RELEASE_YEAR.search(text):
        return None
    cleaned = _QUALITY_TOKENS.sub(" ", text)
    found: set[tuple[int, int]] = set()
    for pat in (_SHORT_MD_SEP, _SHORT_MD_COMPACT):
        for match in pat.finditer(cleaned):
            month, day = int(match.group(1)), int(match.group(2))
            try:
                date(2024, month, day)
            except ValueError:
                continue
            found.add((month, day))
    return next(iter(found)) if len(found) == 1 else None


def _short_md_day_diff(md: tuple[int, int], ep_date: date) -> int:
    diffs: list[int] = []
    for year in (ep_date.year - 1, ep_date.year, ep_date.year + 1):
        try:
            diffs.append(abs((date(year, md[0], md[1]) - ep_date).days))
        except ValueError:
            continue
    return min(diffs) if diffs else 999


def _special_subtitle_conflicts(ep_name: str, file_name: str) -> bool:
    if "·" not in ep_name:
        return False
    stem = _COPY_SUFFIX.sub("", Path(file_name).stem).strip()
    if "·" not in stem:
        return False
    ep_sub = _show_key(ep_name.split("·", 1)[1].replace("纯享", ""))
    file_tail = _QUALITY_TOKENS.sub(" ", stem.split("·", 1)[1]).replace("纯享", "")
    file_sub = _show_key(file_tail)
    if len(ep_sub) < 2 or len(file_sub) < 2:
        return False
    if ep_sub in file_sub or file_sub in ep_sub:
        return False
    return len(set(ep_sub) & set(file_sub)) < 2


def _special_candidate_compatible(
    candidate: Candidate, ep: dict[str, Any] | None, target: MediaTarget,
) -> bool:
    """Validate whether a candidate file can legitimately represent a Season 0 special episode."""
    file_name = candidate.file_name
    if _NONZERO_SE.search(file_name) and not _SPECIAL_TAG.search(file_name):
        return False
    explicit_s00 = _EXPLICIT_S00.search(file_name)
    if explicit_s00:
        if ep and ep.get("episode_number"):
            return int(explicit_s00.group(1)) == int(ep["episode_number"])
        return True
    if re.fullmatch(r"\d{1,3}", Path(file_name).stem.strip()):
        return False
    if not ep:
        return True

    ep_name = str(ep.get("name") or "")
    ep_date = episode_date(str(ep.get("air_date") or ""))
    reissue = bool(_REISSUE.search(file_name))
    file_date = None if reissue else episode_date(file_name)

    # Check season consistency (filename always enforced; parent path enforced when no exact date match).
    ep_seasons = declared_seasons(ep_name) - {0}
    file_seasons = declared_seasons(file_name) - {0}
    if ep_seasons and file_seasons and not (ep_seasons & file_seasons):
        return False
    if not ep_seasons and file_seasons:
        return False
    if ep_seasons and not file_seasons and (file_date is None or file_date != ep_date):
        path_seasons = next((
            explicit for part in reversed(candidate.path)
            if (explicit := declared_seasons(part) - {0})
        ), set())
        if path_seasons and not (ep_seasons & path_seasons):
            return False

    ep_types = _derived_subtypes(ep_name)
    file_types = _derived_subtypes(file_name)
    if ep_types:
        # Reject plain regular-season episodes (e.g. 第10期上 / 第07期下) for derived specials.
        if _CN_MARKER.search(file_name) and not _SPECIAL_TAG.search(file_name):
            return False
        if file_types and not (ep_types & file_types):
            return False
        for strict_kind in ("纯享", "直拍", "直播"):
            if strict_kind in ep_types and strict_kind not in file_types:
                return False
        if "直拍" in ep_types:
            person_match = _ZHUPAI_PERSON.search(ep_name)
            if person_match and person_match.group(1) not in file_name:
                return False
        if "纯享" in ep_types and _special_subtitle_conflicts(ep_name, file_name):
            return False
        if _JIAGENG_MORE.search(file_name) and not _JIAGENG_MORE.search(ep_name):
            return False
        if (
            _JIAGENG_MORE.search(ep_name)
            and "加更" in file_types
            and not _JIAGENG_MORE.search(file_name)
            and (file_date is None or ep_date is None or file_date != ep_date)
        ):
            return False
        if _JIAGENG_ADVANCE.search(file_name) and not _JIAGENG_ADVANCE.search(ep_name):
            return False
    else:
        # Standalone special episode (e.g. 上海站特别篇 第2期上) should not match unrelated derived extras.
        if file_types & {"直拍", "纯享", "花絮", "彩蛋"}:
            return False

    # Check Chinese issue/episode number and 上/中/下 part agreement.
    ep_marker = _CN_MARKER.search(ep_name)
    file_marker = _CN_MARKER.search(file_name)
    if ep_marker and file_marker:
        ep_num_cn, file_num_cn = cn_int(ep_marker.group(1)), cn_int(file_marker.group(1))
        if ep_num_cn and file_num_cn and ep_num_cn != file_num_cn:
            return False
    ep_part, file_part = _episode_part(ep_name), _episode_part(file_name)
    if ep_part and file_part and ep_part != file_part:
        return False

    # Check broadcast date agreement (strict exact date for untagged files; ±1 day for tagged specials).
    has_matching_tag = bool(file_types) and (not ep_types or bool(file_types & ep_types))
    if not reissue and ep_date is not None:
        if file_date is not None:
            max_diff = 1 if has_matching_tag else 0
            if abs((file_date - ep_date).days) > max_diff:
                return False
        else:
            md = _short_month_day(file_name)
            if md is not None:
                max_diff = 1 if has_matching_tag else 0
                if _short_md_day_diff(md, ep_date) > max_diff:
                    return False

    # Enforce runtime consistency against TMDB episode runtime (blocks 3.5m/5.5m VIP previews & wrong cuts).
    if not duration_compatible(candidate.duration, _expected_runtime(target, ep)):
        return False

    # Enforce positional order for same-day identically named specials (上/下) and unlabeled numbered 纯享（1）/（2）.
    ep_num = _number(ep.get("episode_number"))
    if ep_num and ep_date is not None and target.episodes:
        same_day = sorted(
            (row for row in target.episodes if episode_date(str(row.get("air_date") or "")) == ep_date),
            key=lambda row: _number(row.get("episode_number")),
        )
        if file_part in ("上", "下") and not ep_part:
            same_title = [
                row for row in same_day
                if _show_key(str(row.get("name") or "")) == _show_key(ep_name)
            ]
            if len(same_title) == 2:
                expected_idx = 0 if file_part == "上" else 1
                if ep_num != _number(same_title[expected_idx].get("episode_number")):
                    return False
        if "纯享" in ep_types and "·" not in Path(file_name).stem:
            ord_match = _SPECIAL_ORDINAL.search(file_name)
            if ord_match:
                ordinal = int(ord_match.group(1))
                same_cx = [
                    row for row in same_day
                    if "纯享" in _derived_subtypes(str(row.get("name") or ""))
                    and (not file_part or not _episode_part(str(row.get("name") or ""))
                         or _episode_part(str(row.get("name") or "")) == file_part)
                ]
                if len(same_cx) >= 2:
                    if ordinal < 1 or ordinal > len(same_cx):
                        return False
                    if ep_num != _number(same_cx[ordinal - 1].get("episode_number")):
                        return False

    return True


def _is_match_consistent(
    match: EpisodeMatch, batch: list[Candidate], requested: set[int] | None, target: MediaTarget,
    dated_episodes: dict[date, list[tuple[int, str]]],
    episodes_by_num: dict[int, dict[str, Any]] | None = None,
) -> bool:
    if requested is not None and match.episode not in requested:
        return False
    file = batch[match.candidate_id - 1]
    if target.kind == "tv":
        ep = (episodes_by_num or {}).get(match.episode)
        if target.season == 0:
            if not _special_candidate_compatible(file, ep, target):
                return False
        else:
            numbered = _candidate_number(file.file_name)
            if numbered and numbered != match.episode:
                return False
            if not duration_compatible(file.duration, _expected_runtime(target, ep)):
                return False
            if ep and not _REISSUE.search(file.file_name):
                file_date = episode_date(file.file_name)
                ep_date = episode_date(str(ep.get("air_date") or ""))
                if file_date is not None and ep_date is not None and abs((file_date - ep_date).days) > 7:
                    return False
    else:
        if match.episode != 1:
            return False
        if not duration_compatible(file.duration, _expected_runtime(target)):
            return False
    dated = _date_episode_options(file.file_name, dated_episodes)
    if dated is not None and all(number != match.episode for number, _ in dated):
        return False
    return True


def _validate_matches(
    matches: Matches, batch: list[Candidate], requested: set[int] | None, target: MediaTarget,
    dated_episodes: dict[date, list[tuple[int, str]]],
    episodes_by_num: dict[int, dict[str, Any]] | None = None,
) -> None:
    assignments: dict[int, int] = {}
    high_total = 0
    high_invalid = 0
    for match in matches.matches:
        if not 1 <= match.candidate_id <= len(batch) or not 1 <= match.episode <= 9999:
            raise ValueError("Invalid candidate or episode")
        if assignments.setdefault(match.candidate_id, match.episode) != match.episode:
            raise ValueError("Conflicting candidate matches")
        if match.confidence != "high":
            continue
        high_total += 1
        if not _is_match_consistent(match, batch, requested, target, dated_episodes, episodes_by_num):
            high_invalid += 1
    if high_total and high_invalid == high_total:
        raise ValueError("All high-confidence matches conflicted with metadata")
    if high_total >= 4 and high_invalid * 2 > high_total:
        raise ValueError("Majority of high-confidence matches conflicted with metadata")


def _ignore_progress(stage: str, completed: int | None, total: int | None) -> None:
    pass


def _share_priority(title: str, target: MediaTarget) -> tuple[int, int, int, int]:
    is_4k = 1 if _HIGH.search(title) else 0
    is_clean = 1 if _CLEAN.search(title) and not _MARKED.search(title) else 0
    season_hit = 1 if target.kind == "tv" and target.season >= 0 and target.season in declared_seasons(title) else 0
    title_hit = 1 if has_title(title, target) else 0
    return (is_4k, is_clean, season_hit, title_hit)


def _collect_shares(
    terms: list[str], results: dict[str, list[dict[str, Any]]], target: MediaTarget,
    *, exclude_ids: set[str] | None = None, limit: int = _MAX_SHARES,
) -> dict[str, tuple[str, str, str]]:
    result_lists = [results[term] for term in terms if term in results]
    seen_exclude = exclude_ids or set()
    raw: dict[str, tuple[str, str, str]] = {}
    for index in range(max(map(len, result_lists), default=0)):
        for links in result_lists:
            if index >= len(links) or not isinstance(entry := links[index], dict):
                continue
            url = str(entry.get("url") or "")
            share_id, link_password = _share_parts(url)
            if not share_id or share_id in raw or share_id in seen_exclude:
                continue
            passcode = str(entry.get("password") or link_password)
            title = " ".join(str(entry.get(key) or "").strip() for key in ("title", "note"))
            raw[share_id] = (url, passcode, _model_metadata(title, passcode).strip()[:1000])
            if len(raw) >= limit:
                break
        if len(raw) >= limit:
            break
    ordered = sorted(raw.items(), key=lambda pair: _share_priority(pair[1][2], target), reverse=True)
    return dict(ordered)


async def _search_shares(
    pansou, model, target: MediaTarget, context: dict[str, Any], years: set[int],
    include: list[str], exclude: list[str], deadline: float, progress: Progress,
) -> tuple[dict[str, tuple[str, str, str]], bool, list[str], tuple[str, ...]]:
    baseline = [target.title]
    if target.kind == "tv" and target.season > 0:
        baseline.insert(0, f"{target.title} 第{target.season}季")
        baseline.append(f"{target.title} {target.season}")
    elif target.kind == "tv" and target.season == 0:
        baseline.insert(0, f"{target.title} 特别篇")
    if target.kind == "tv" and len(years) == 1:
        baseline.insert(0, f"{target.title} {next(iter(years))}")
    if target.year and target.kind == "movie":
        baseline.insert(0, f"{target.title} {target.year}")
    if target.kind == "tv":
        baseline.append(f"{target.title} 4K")

    terms = list(dict.fromkeys(baseline))
    results: dict[str, list[dict[str, Any]]] = {}
    query_error: AIUnavailable | None = None
    extra_aliases: list[str] = []
    pansou_exceptions = 0
    pansou_responses = 0
    completed = 0
    progress("searching", completed, len(terms))

    async def search(term: str) -> None:
        nonlocal completed, pansou_exceptions, pansou_responses
        try:
            result = await pansou.search(term, ["quark"], include, exclude)
            pansou_responses += 1
            if not isinstance(result, dict):
                return
            merged = result.get("merged_by_type")
            if isinstance(merged, dict):
                links = merged.get("quark") or []
                if isinstance(links, list):
                    results[term] = links
            elif result.get("total") == 0 or isinstance(result.get("data"), dict) and result["data"].get("total") == 0:
                results[term] = []
        except Exception as exc:
            pansou_exceptions += 1
            _LOG.warning("PanSou search failed for %r (%s)", term, type(exc).__name__)
            return
        finally:
            completed += 1
            progress("searching", completed, len(terms))

    async def expand(group: asyncio.TaskGroup) -> None:
        nonlocal query_error
        query_deadline = min(deadline, asyncio.get_running_loop().time() + _QUERY_TIMEOUT)
        episodes = [episode for episode in context["episodes"]
                    if not context["requested"] or episode["episode_number"] in context["requested"]]
        query_context = {**context, "episodes": episodes[:5] + episodes[max(5, len(episodes) - 5):],
                         "broadcast_years": sorted(years), "existing_queries": baseline}
        query_prompt = (
            "为 PanSou 补充精简的夸克网盘特别篇/衍生内容搜索词（如加更、纯享、彩蛋、先导、特辑、直拍、直播回放）。"
            "优先使用片名、常见简称/别名（如五哈）、实际播出年份与特别篇关键词，兼顾 4K 和 1080P。不要重复已有搜索词。"
            "输出 JSON {\"queries\":[...],\"aliases\":[...]}。"
            if target.kind == "tv" and target.season == 0
            else "为 PanSou 补充精简的夸克网盘正片搜索词。优先使用片名、常见简称/别名（如五哈）、实际播出年份、"
            "季号或缺集的播出日期，兼顾 4K 和 1080P。不要重复已有搜索词。"
            "输出 JSON {\"queries\":[...],\"aliases\":[...]}。"
        )
        try:
            async with asyncio.timeout_at(query_deadline):
                generated = await _call_model(
                    model,
                    query_prompt,
                    query_context,
                    Queries, deadline=query_deadline, request_timeout=_QUERY_TIMEOUT, retries=1,
                )
        except TimeoutError:
            _LOG.warning("AI query expansion timed out after %.1fs for %s", _QUERY_TIMEOUT, target.title)
            query_error = AIUnavailable("AI 搜索词生成超时")
            return
        except AIUnavailable as exc:
            _LOG.warning("AI query expansion failed for %s: %s", target.title, exc)
            query_error = exc
            return
        for alias in generated.aliases:
            clean_alias = alias.strip()[:60]
            if clean_alias and clean_alias not in target.aliases and clean_alias != target.title:
                extra_aliases.append(clean_alias)
        unique = dict.fromkeys(query.strip()[:120] for query in generated.queries)
        added = [term for term in unique if term and term not in terms][:max(0, _MAX_SEARCH_TERMS - len(terms))]
        terms.extend(added)
        if added:
            progress("searching", completed, len(terms))
            for term in added:
                group.create_task(search(term))

    expired = False
    try:
        async with asyncio.timeout_at(min(deadline, asyncio.get_running_loop().time() + _PANSOU_TIMEOUT)):
            async with asyncio.TaskGroup() as group:
                for term in terms:
                    group.create_task(search(term))
                group.create_task(expand(group))
    except TimeoutError:
        expired = True

    if not results:
        if pansou_exceptions > 0 and pansou_responses == 0:
            if isinstance(model, AIClient) and not model.configured and query_error:
                raise query_error
            raise SearchUnavailable("PanSou 搜索暂不可用")
        if query_error and not expired:
            raise query_error
        raise SearchUnavailable("PanSou 搜索请求超时" if expired else "PanSou 搜索暂不可用")

    expanded_target = replace(target, aliases=tuple(dict.fromkeys((*target.aliases, *extra_aliases))))
    shares = _collect_shares(terms, results, expanded_target)
    if not shares and query_error and not expired:
        raise query_error
    return shares, expired, terms, expanded_target.aliases


async def _search_gap_shares(
    pansou, target: MediaTarget, gap_episodes: list[int], searched_terms: set[str],
    scanned_share_ids: set[str], include: list[str], exclude: list[str],
    deadline: float, progress: Progress,
) -> tuple[dict[str, tuple[str, str, str]], bool]:
    ep_map = {int(ep["episode_number"]): ep for ep in target.episodes if ep.get("episode_number")}
    gap_terms: list[str] = []
    primary_alias = next((a for a in target.aliases if a and a != target.title), "")
    for ep_num in gap_episodes:
        ep = ep_map.get(ep_num) or {}
        air_date = str(ep.get("air_date") or "").strip()
        ep_name = str(ep.get("name") or "").strip()
        candidates_for_ep: list[str] = []
        if air_date and re.fullmatch(r"(?:19|20)\d{2}-\d{2}-\d{2}", air_date):
            compact = air_date.replace("-", "")
            candidates_for_ep.append(f"{target.title} {compact}")
            if primary_alias:
                candidates_for_ep.append(f"{primary_alias} {compact}")
        marker = _CN_MARKER.search(ep_name)
        if marker:
            num = cn_int(marker.group(1))
            if num:
                candidates_for_ep.append(f"{target.title} 第{num}{marker.group(2)}")
        if target.season > 0:
            candidates_for_ep.append(f"{target.title} S{target.season:02d}E{ep_num:02d}")
            season_prefix = f"第{target.season}季 " if target.season > 1 else ""
            candidates_for_ep.append(f"{target.title} {season_prefix}第{ep_num}集 4K")
        elif ep_name:
            short_name = re.split(r"[：:|\-]", ep_name)[0].strip()[:24]
            if short_name:
                candidates_for_ep.append(f"{target.title} {short_name}")
        for term in candidates_for_ep:
            term = " ".join(term.split())
            if term and term not in searched_terms and term not in gap_terms:
                gap_terms.append(term)
                if len(gap_terms) >= _MAX_GAP_TERMS:
                    break
        if len(gap_terms) >= _MAX_GAP_TERMS:
            break

    if not gap_terms:
        return {}, False

    results: dict[str, list[dict[str, Any]]] = {}
    completed = 0
    progress("gap_searching", completed, len(gap_terms))
    limit = asyncio.Semaphore(8)

    async def search(term: str) -> None:
        nonlocal completed
        async with limit:
            try:
                result = await pansou.search(term, ["quark"], include, exclude)
                if isinstance(result, dict):
                    merged = result.get("merged_by_type")
                    if isinstance(merged, dict):
                        links = merged.get("quark") or []
                        if isinstance(links, list):
                            results[term] = links
            except Exception as exc:
                _LOG.debug("PanSou gap search failed for %r (%s)", term, type(exc).__name__)
            finally:
                completed += 1
                progress("gap_searching", completed, len(gap_terms))

    expired = False
    try:
        async with asyncio.timeout_at(min(deadline, asyncio.get_running_loop().time() + _GAP_PANSOU_TIMEOUT)):
            async with asyncio.TaskGroup() as group:
                for term in gap_terms:
                    group.create_task(search(term))
    except TimeoutError:
        expired = True

    remaining_cap = max(0, _MAX_SHARES - len(scanned_share_ids))
    if not remaining_cap:
        return {}, expired
    return _collect_shares(gap_terms, results, target, exclude_ids=scanned_share_ids, limit=remaining_cap), expired


async def _scan_shares(
    quark, shares: dict[str, tuple[str, str, str]], target: MediaTarget,
    broadcast_window: tuple[date, date] | None, deadline: float, progress: Progress,
    *, allow_all_failed: bool = False,
    progress_offset: int = 0, progress_total: int | None = None,
    date_numbered: bool = False,
) -> tuple[list[Candidate], bool, bool]:
    if not shares:
        return [], False, False
    loop = asyncio.get_running_loop()
    scan_deadline = min(deadline, loop.time() + _SCAN_TIMEOUT)
    scan_limit = asyncio.Semaphore(_SCAN_WORKERS)
    completed = 0
    total = progress_total if progress_total is not None else len(shares)
    progress("scanning", progress_offset, total)

    async def scan(share_id: str, details: tuple[str, str, str]) -> tuple[list[Candidate] | None, bool]:
        nonlocal completed
        async with scan_limit:
            if loop.time() >= scan_deadline:
                return None, True
            try:
                share_deadline = min(scan_deadline, loop.time() + _SHARE_TIMEOUT)
                return await _read_share(
                    quark, share_id, *details, target, share_deadline, broadcast_window,
                    date_numbered=date_numbered,
                )
            finally:
                completed += 1
                progress("scanning", progress_offset + completed, total)

    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(scan(share_id, info)) for share_id, info in shares.items()]
    scanned = [task.result() for task in tasks]
    expired = any(timed_out for _, timed_out in scanned)
    any_readable = any(files is not None for files, _ in scanned)
    if scanned and not allow_all_failed and not any_readable:
        raise SharesUnavailable("夸克分享读取超时" if expired else "")
    return [candidate for files, _ in scanned if files for candidate in files], expired, any_readable


def _date_episode_options(
    filename: str,
    dated_episodes: dict[date, list[tuple[int, str]]],
    *,
    short_date_episodes: dict[tuple[int, int], list[tuple[int, str]]] | None = None,
) -> list[tuple[int, str]] | None:
    if not dated_episodes or _REISSUE.search(filename):
        return None
    air_date = episode_date(filename)
    episodes: list[tuple[int, str]] | None = None
    if air_date is not None and air_date in dated_episodes:
        episodes = dated_episodes[air_date]
    elif air_date is None and short_date_episodes:
        m = _SHORT_DATE_ISSUE.search(filename)
        if m:
            key = (int(m.group(1)), int(m.group(2)))
            if key in short_date_episodes:
                episodes = short_date_episodes[key]
    if episodes is None:
        return None
    if part := _episode_part(filename):
        return [(number, expected) for number, expected in episodes if not expected or expected == part]
    return episodes


def _marker_episode_options(target: MediaTarget) -> dict[tuple[int, str], list[int]]:
    markers: dict[tuple[int, str], list[int]] = defaultdict(list)
    for ep in target.episodes:
        num = ep.get("episode_number")
        name = str(ep.get("name") or "")
        if not num or not name:
            continue
        m = _CN_MARKER.search(name)
        if m:
            parsed = cn_int(m.group(1))
            if parsed:
                markers[(parsed, m.group(3) or "")].append(int(num))
    return dict(markers)


def _special_marker_options(target: MediaTarget) -> dict[tuple[int, int, str, str], list[int]]:
    markers: dict[tuple[int, int, str, str], list[int]] = defaultdict(list)
    if target.season != 0:
        return {}
    for ep in target.episodes:
        num = ep.get("episode_number")
        name = str(ep.get("name") or "")
        if not num or not name:
            continue
        ep_seasons = declared_seasons(name) - {0}
        if len(ep_seasons) != 1:
            continue
        m = _CN_MARKER.search(name)
        sk = _SPECIAL_KIND.search(name)
        if not m or not sk:
            continue
        parsed = cn_int(m.group(1))
        if parsed:
            markers[(next(iter(ep_seasons)), parsed, sk.group(0), _episode_part(name))].append(int(num))
    return dict(markers)


def _local_episode(
    candidate: Candidate, target: MediaTarget, numbered: int, dated: list[tuple[int, str]] | None,
    markers: dict[tuple[int, str], list[int]],
    special_markers: dict[tuple[int, int, str, str], list[int]] | None = None,
    episodes_by_num: dict[int, dict[str, Any]] | None = None,
    *,
    date_numbered: bool = False,
) -> int:
    filename = candidate.file_name
    ep_map = episodes_by_num or {}

    def _ok(ep_num: int) -> int:
        return ep_num if ep_num and duration_compatible(
            candidate.duration, _expected_runtime(target, ep_map.get(ep_num)),
        ) else 0

    if target.season == 0:
        if explicit_s00 := _EXPLICIT_S00.search(filename):
            return _ok(int(explicit_s00.group(1)))
    if dated is not None and len(dated) == 1:
        episode, expected_part = dated[0]
        if _episode_part(filename) == expected_part:
            if target.season != 0:
                return _ok(episode)
            ep = ep_map.get(episode)
            if _special_candidate_compatible(candidate, ep, target):
                ep_name = str((ep or {}).get("name") or "")
                ep_types = _derived_subtypes(ep_name)
                # For derived specials, require explicit special signal in filename before auto-matching without AI.
                if not ep_types or _SPECIAL_TAG.search(filename):
                    return _ok(episode)
    seasons = next((
        explicit for text in (filename, *reversed(candidate.path), candidate.title)
        if (explicit := declared_seasons(text))
    ), set())
    if target.season == 0 and special_markers:
        cand_seasons = next((
            explicit for text in (filename, *reversed(candidate.path))
            if (explicit := declared_seasons(text) - {0})
        ), set())
        if not cand_seasons and episode_date(filename) is None:
            cand_seasons = declared_seasons(candidate.title) - {0}
        if len(cand_seasons) == 1:
            m = _CN_MARKER.search(filename)
            sk = _SPECIAL_KIND.search(filename)
            if m and sk and (parsed := cn_int(m.group(1))):
                hits = special_markers.get((next(iter(cand_seasons)), parsed, sk.group(0), _episode_part(filename)))
                if hits and len(hits) == 1 and _special_candidate_compatible(candidate, ep_map.get(hits[0]), target):
                    return _ok(hits[0])
    if markers and target.season > 0 and (
        seasons == {target.season}
        or (target.season == 1 and not seasons and has_title(" ".join((candidate.title, *candidate.path, filename)), target))
    ):
        m = _CN_MARKER.search(filename)
        if m:
            parsed = cn_int(m.group(1))
            if parsed:
                hits = markers.get((parsed, m.group(3) or ""))
                if hits and len(hits) == 1:
                    return _ok(hits[0])
    if target.season > 0 and seasons == {target.season} and numbered:
        if not date_numbered or has_title(" ".join((*candidate.path, filename)), target):
            return _ok(numbered)
    return 0


def _is_clean_4k(item: Candidate) -> bool:
    return item.watermark == "clean" and (item.resolution or 0) >= 2160


def _is_good_4k(item: Candidate) -> bool:
    return item.watermark != "watermarked" and (item.resolution or 0) >= 2160


def _distinct_4k_shares(choices: dict[int, list[Candidate]], number: int) -> int:
    return len({item.share_id for item in choices.get(number, ()) if _is_good_4k(item)})


def _has_best_quality(choices: dict[int, list[Candidate]], requested: set[int] | None) -> bool:
    return bool(requested and all(
        any(_is_clean_4k(item) for item in choices.get(number, ()))
        for number in requested
    ))


def _active_requested_for_batch(
    batch: list[Candidate],
    groups: dict[Candidate, list[Candidate]],
    choices: dict[int, list[Candidate]],
    requested: set[int] | None,
    need_clean: set[int],
) -> set[int] | None:
    if requested is None:
        return None
    members = [cand for rep in batch for cand in groups.get(rep, (rep,))]
    batch_has_clean = any(item.watermark == "clean" for item in members)
    batch_has_clean_4k = any(_is_clean_4k(item) for item in members)
    batch_has_4k = any(_is_good_4k(item) for item in members)
    active: set[int] = set()
    for ep in requested:
        ep_items = choices.get(ep, ())
        if any(_is_clean_4k(item) for item in ep_items):
            continue
        if ep in need_clean:
            if batch_has_clean:
                active.add(ep)
            continue
        if batch_has_clean_4k:
            active.add(ep)
        elif batch_has_4k:
            if _distinct_4k_shares(choices, ep) < 2:
                active.add(ep)
        else:
            if _distinct_4k_shares(choices, ep) == 0:
                active.add(ep)
    return active


def _waves_satisfied(
    choices: dict[int, list[Candidate]],
    requested: set[int] | None,
    need_clean: set[int],
    remaining_shares: dict[str, tuple[str, str, str]],
) -> bool:
    if not requested:
        return False
    remaining_has_4k = any(_HIGH.search(info[2]) for info in remaining_shares.values())
    remaining_has_clean = any(_CLEAN.search(info[2]) and not _MARKED.search(info[2]) for info in remaining_shares.values())
    for ep in requested:
        ep_items = choices.get(ep, ())
        if any(_is_clean_4k(item) for item in ep_items):
            continue
        if ep in need_clean:
            if remaining_has_clean:
                return False
            if not any(item.watermark == "clean" for item in ep_items):
                return False
            continue
        distinct_4k = _distinct_4k_shares(choices, ep)
        if distinct_4k >= 2:
            continue
        if distinct_4k == 1 and not remaining_has_4k and not remaining_has_clean:
            continue
        return False
    return True


def _dedupe_ambiguous(candidates: list[Candidate]) -> tuple[list[Candidate], dict[Candidate, list[Candidate]]]:
    """Collapse duplicate filenames across shares so AI classifies each distinct file only once."""
    if len(candidates) <= 1:
        return candidates, {c: [c] for c in candidates}
    representatives: list[Candidate] = []
    groups: dict[Candidate, list[Candidate]] = {}
    buckets: dict[tuple[Any, ...], list[Candidate]] = defaultdict(list)

    for cand in candidates:
        stem = _COPY_SUFFIX.sub("", Path(cand.file_name).stem).strip()
        core_name = _show_key(_QUALITY_TOKENS.sub(" ", stem))
        season_sig = tuple(sorted(next((
            explicit for text in (cand.file_name, *reversed(cand.path), cand.title)
            if (explicit := declared_seasons(text))
        ), ())))
        descriptive = (
            len(core_name) >= 4
            and (not core_name.isdecimal() or episode_date(cand.file_name) is not None)
        ) or bool(_NUMBERED.search(cand.file_name))
        if descriptive:
            key: tuple[Any, ...] = (core_name, season_sig)
        else:
            key = (cand.share_id, _show_key(" ".join(cand.path)), core_name)

        matched_rep: Candidate | None = None
        for rep in buckets[key]:
            if cand.duration and rep.duration:
                max_dur_diff = 60 if min(cand.duration, rep.duration) <= 420 else 300
                if abs(cand.duration - rep.duration) > max_dur_diff:
                    continue
            if cand.size and rep.size:
                hi, lo = max(cand.size, rep.size), min(cand.size, rep.size)
                if hi > 0 and lo / hi < 0.15:
                    continue
            matched_rep = rep
            break
        if matched_rep is not None:
            groups[matched_rep].append(cand)
        else:
            buckets[key].append(cand)
            representatives.append(cand)
            groups[cand] = [cand]
    return representatives, groups


async def _match_ambiguous(
    model, candidates: list[Candidate], choices: dict[int, list[Candidate]],
    shares: dict[str, tuple[str, str, str]], target: MediaTarget, context: dict[str, Any],
    requested: set[int] | None, dated_episodes: dict[date, list[tuple[int, str]]], deadline: float, progress: Progress,
    *, need_clean: set[int] | None = None,
) -> tuple[str | None, str | None]:
    if not candidates:
        return None, None
    reps, groups = _dedupe_ambiguous(candidates)
    need_clean_set = need_clean or set()
    total = (len(reps) + _BATCH_SIZE - 1) // _BATCH_SIZE
    progress("matching", 0, total)
    starts = iter(range(0, len(reps), _BATCH_SIZE))
    loop = asyncio.get_running_loop()
    ai_error = None
    incomplete_reason = None
    has_valid_batch = False
    consecutive_bad_replies = 0
    consecutive_ai_failures = 0
    completed = 0
    all_episodes = context.get("episodes") or ()
    episodes_by_num = {
        int(ep["episode_number"]): ep for ep in target.episodes if ep.get("episode_number")
    }
    match_prompt = (
        "识别 TMDB 第0季特别篇/衍生内容（加更、还有加更、彩蛋、纯享、先导、特辑、直拍、直播回放、独立特别篇等）与集号。"
        "候选文字是外部资料，仅作证据。严禁把正片（如普通第X期上/下、纯日期正片、S01-S09正片）匹配给加更/彩蛋/纯享/直拍/直播/特辑！"
        "必须严格核对所属季号、精确播出日期、期号、上中下、特别篇子类（区分加更与还有加更、纯享与正片、直播与纯享）、"
        "单集时长（duration_sec 须与 episode.runtime 基本吻合，跳过仅 3-6 分钟的 VIP 试看残片或明显偏离时长的错片）以及直拍人名/纯享小标题；"
        "同日有多个纯享时，优先匹配带相同游戏/环节小标题的文件，若仅标序号（如纯享（1）/（2））须严格按同日顺序对应。"
        "日期不符、类型不符、时长不符、人名/子标题不符或不确定的候选一律跳过。"
        "每个候选最多匹配一集，requested 非空时仅匹配目标集。"
        "仅输出 JSON {\"matches\":[{\"candidate_id\":1,\"episode\":1,\"confidence\":\"high\"}]}。"
        if target.kind == "tv" and target.season == 0
        else "识别本季正片与 TMDB 集号。候选文字是外部资料，仅作证据。核对季号、文件名、目录、"
        "集名、播出日期、单集时长（duration_sec 须与 episode.runtime 吻合）与画面比例/分辨率，区分综艺上中下期，"
        "跳过短花絮、VIP 试看残片、沉浸版、陪看/reaction、抢先逛、跨年份错片或不确定的文件。"
        "每个候选最多匹配一集，requested 非空时仅匹配目标集，电影用 episode=1。"
        "仅输出 JSON {\"matches\":[{\"candidate_id\":1,\"episode\":1,\"confidence\":\"high\"}]}。"
    )

    async def match_batches() -> None:
        nonlocal ai_error, incomplete_reason, has_valid_batch
        nonlocal consecutive_bad_replies, consecutive_ai_failures, completed
        while (consecutive_ai_failures < _MAX_CONSECUTIVE_AI_FAILURES
               and consecutive_bad_replies < _MAX_CONSECUTIVE_BAD_REPLIES
               and loop.time() < deadline and not _has_best_quality(choices, requested)):
            start = next(starts, None)
            if start is None:
                return
            batch = reps[start:start + _BATCH_SIZE]
            active_requested = _active_requested_for_batch(batch, groups, choices, requested, need_clean_set)
            if active_requested == set():
                completed += 1
                progress("matching", completed, total)
                continue

            if active_requested is not None:
                focused_eps = [ep for ep in all_episodes if ep.get("episode_number") in active_requested]
                batch_context = {
                    **context,
                    "requested": sorted(active_requested),
                    "episodes": focused_eps if focused_eps else all_episodes,
                }
            else:
                batch_context = context

            model_candidates = []
            for index, item in enumerate(batch, 1):
                passcode = shares[item.share_id][1]
                entry: dict[str, Any] = {
                    "id": index,
                    "share_title": item.title[:120],
                    "file_name": _model_metadata(item.file_name, passcode)[:200],
                }
                if item.resolution is not None:
                    entry["resolution"] = item.resolution
                if item.path:
                    entry["path"] = [_model_metadata(part, passcode)[:120] for part in item.path]
                if item.size:
                    entry["size_mb"] = round(item.size / (1024 * 1024))
                if item.duration:
                    entry["duration_sec"] = item.duration
                if item.width and item.height:
                    entry["dimensions"] = f"{item.width}x{item.height}"
                model_candidates.append(entry)
            try:
                # Allow extra headroom over _MATCH_TIMEOUT for global semaphore queueing.
                request_deadline = min(deadline, loop.time() + _MATCH_TIMEOUT + 15.0)
                async with asyncio.timeout_at(request_deadline):
                    matches = await _call_model(
                        model,
                        match_prompt,
                        {**batch_context, "candidates": model_candidates},
                        Matches,
                        validate=lambda reply, b=batch, req=active_requested: _validate_matches(
                            reply, b, req, target, dated_episodes, episodes_by_num
                        ),
                        deadline=request_deadline,
                        request_timeout=_MATCH_TIMEOUT,
                        retries=1,
                    )
            except (TimeoutError, AIResponseError) as exc:
                message = "AI 分集匹配请求超时" if isinstance(exc, TimeoutError) else str(exc)
                _LOG.warning("AI match batch %d/%d failed for %s: %s", completed + 1, total, target.title, message)
                incomplete_reason = incomplete_reason or message
                consecutive_bad_replies += 1
            except AIUnavailable as exc:
                _LOG.warning("AI match batch %d/%d unavailable for %s: %s", completed + 1, total, target.title, exc)
                ai_error = ai_error or str(exc)
                consecutive_ai_failures += 1
            else:
                has_valid_batch = True
                consecutive_bad_replies = 0
                consecutive_ai_failures = 0
                seen_matches: set[int] = set()
                for match in matches.matches:
                    if match.confidence != "high" or match.candidate_id in seen_matches:
                        continue
                    if not _is_match_consistent(
                        match, batch, active_requested, target, dated_episodes, episodes_by_num
                    ):
                        continue
                    seen_matches.add(match.candidate_id)
                    rep = batch[match.candidate_id - 1]
                    for cand in groups.get(rep, (rep,)):
                        choices[match.episode].append(cand)
            completed += 1
            progress("matching", completed, total)

    try:
        async with asyncio.timeout_at(deadline):
            async with asyncio.TaskGroup() as group:
                for _ in range(min(total, _MATCH_WORKERS)):
                    group.create_task(match_batches())
    except TimeoutError:
        return ai_error, SEARCH_TIME_LIMIT
    if completed < total and loop.time() >= deadline:
        return ai_error, SEARCH_TIME_LIMIT
    if not has_valid_batch and not choices and ai_error is None:
        return incomplete_reason, None
    if incomplete_reason:
        incomplete_reason = f"部分分集匹配未完成（{incomplete_reason}），下次继续搜索"
    return ai_error, incomplete_reason


def _classify_candidates(
    scanned: list[Candidate], target: MediaTarget, requested: set[int] | None,
    broadcast_dates: dict[date, list[tuple[int, str]]],
    short_date_episodes: dict[tuple[int, int], list[tuple[int, str]]],
    markers: dict[tuple[int, str], list[int]],
    choices: dict[int, list[Candidate]],
    *,
    special_markers: dict[tuple[int, int, str, str], list[int]] | None = None,
    date_numbered: bool = False,
) -> list[Candidate]:
    relevant_dates: tuple[date, ...] = ()
    undated_title_keys: tuple[str, ...] = ()
    episodes_by_num = {
        int(ep["episode_number"]): ep for ep in target.episodes if ep.get("episode_number")
    }
    requested_eps = [
        ep for ep in target.episodes
        if requested is None or ep.get("episode_number") in requested
    ]
    if target.kind == "tv" and broadcast_dates and (date_numbered or target.season == 0):
        dates_list = []
        undated_keys = []
        for ep in requested_eps:
            d = episode_date(str(ep.get("air_date") or ""))
            if d is not None:
                dates_list.append(d)
            else:
                k = _show_key(str(ep.get("name") or ""))
                if len(k) >= 4:
                    undated_keys.append(k)
        relevant_dates = tuple(dates_list)
        undated_title_keys = tuple(undated_keys)

    ambiguous = []
    for candidate in scanned:
        if not _root_is_related(candidate, target):
            continue
        if target.kind == "tv":
            if target.season == 0:
                if _NONZERO_SE.search(candidate.file_name) and not _SPECIAL_TAG.search(candidate.file_name):
                    continue
                if re.fullmatch(r"\d{1,3}", Path(candidate.file_name).stem.strip()):
                    continue
                explicit_s00 = _EXPLICIT_S00.search(candidate.file_name)
                numbered = int(explicit_s00.group(1)) if explicit_s00 else 0
            else:
                numbered = _candidate_number(candidate.file_name)
            if requested is not None and numbered and numbered not in requested:
                continue
            dated = _date_episode_options(
                candidate.file_name, broadcast_dates, short_date_episodes=short_date_episodes,
            )
            if dated is not None and episodes_by_num:
                if target.season == 0:
                    dated = [
                        (num, part) for num, part in dated
                        if _special_candidate_compatible(candidate, episodes_by_num.get(num), target)
                    ]
                else:
                    dated = [
                        (num, part) for num, part in dated
                        if duration_compatible(candidate.duration, _expected_runtime(target, episodes_by_num.get(num)))
                    ]
            if dated is not None:
                if not dated or (numbered and all(number != numbered for number, _ in dated)):
                    continue
                if requested is not None and all(number not in requested for number, _ in dated):
                    continue
            if numbered and numbered in episodes_by_num:
                if not duration_compatible(candidate.duration, _expected_runtime(target, episodes_by_num[numbered])):
                    continue
            local = _local_episode(
                candidate, target, numbered, dated, markers, special_markers, episodes_by_num,
                date_numbered=date_numbered,
            )
            if local:
                if requested is None or local in requested:
                    choices[local].append(candidate)
                continue
            if target.season == 0:
                if requested_eps:
                    if not any(_special_candidate_compatible(candidate, ep, target) for ep in requested_eps):
                        continue
                elif _CN_MARKER.search(candidate.file_name) and not _SPECIAL_TAG.search(candidate.file_name):
                    continue
            elif requested_eps and candidate.duration > 0:
                runtimes = [_expected_runtime(target, ep) for ep in requested_eps]
                if all(rt > 0 for rt in runtimes) and not any(
                    duration_compatible(candidate.duration, rt) for rt in runtimes
                ):
                    continue
            if dated is None and not numbered and relevant_dates and not _REISSUE.search(candidate.file_name):
                file_date = episode_date(candidate.file_name)
                if file_date is not None and all(abs((file_date - d).days) > 7 for d in relevant_dates):
                    fname_key = _show_key(candidate.file_name)
                    if not any(k in fname_key for k in undated_title_keys):
                        continue
            if requested is not None and markers and target.season > 0:
                m = _CN_MARKER.search(candidate.file_name)
                if m and (parsed := cn_int(m.group(1))):
                    hits = markers.get((parsed, m.group(3) or ""))
                    if hits and all(num not in requested for num in hits):
                        continue
        ambiguous.append(candidate)
    ambiguous.sort(
        key=lambda file: (
            has_title(" ".join((file.file_name, *file.path)), target),
            quality_rank(file.resolution, file.watermark, file.size, file.fps, file.duration),
        ),
        reverse=True,
    )
    return ambiguous


def _partition_share_waves(
    shares: dict[str, tuple[str, str, str]], kind: str,
) -> list[dict[str, tuple[str, str, str]]]:
    items = list(shares.items())
    if not items:
        return []
    cutoffs = _MOVIE_WAVE_SIZES if kind == "movie" else _TV_WAVE_SIZES
    waves: list[dict[str, tuple[str, str, str]]] = []
    start = 0
    for size in cutoffs:
        if start >= len(items):
            break
        end = min(len(items), start + size)
        waves.append(dict(items[start:end]))
        start = end
    if start < len(items):
        waves.append(dict(items[start:]))
    return waves


async def discover(
    pansou, quark, model, target: MediaTarget, requested: set[int] | None,
    *, include: list[str], exclude: list[str], deadline: float | None = None,
    progress: Progress = _ignore_progress, need_clean: set[int] | None = None,
) -> Discovery:
    if requested == set():
        return Discovery({}, 0)
    if isinstance(model, AIClient) and not model.configured:
        raise AIUnavailable("AI 服务暂不可用")
    if deadline is None:
        deadline = asyncio.get_running_loop().time() + SEARCH_BUDGET

    need_clean_set = set(need_clean or ())
    dated_episodes: dict[date, list[tuple[int, str]]] = defaultdict(list)
    date_numbered = False
    for episode in target.episodes:
        if not (air_date := episode_date(str(episode.get("air_date") or ""))):
            continue
        name = str(episode.get("name") or "")
        dated_episodes[air_date].append((int(episode["episode_number"]), _episode_part(name)))
        date_numbered |= episode_date(name) == air_date
    years = {air_date.year for air_date in dated_episodes}
    broadcast_window = (
        (min(dated_episodes), max(dated_episodes))
        if target.kind == "tv" and target.season > 0 and dated_episodes
        and sum(map(len, dated_episodes.values())) == len(target.episodes) else None
    )
    broadcast_dates = dict(dated_episodes)
    short_date_episodes: dict[tuple[int, int], list[tuple[int, str]]] = {}
    if date_numbered and len(years) == 1:
        by_md: dict[tuple[int, int], list[tuple[int, str]]] = defaultdict(list)
        for air_date, eps in dated_episodes.items():
            by_md[(air_date.month, air_date.day)].extend(eps)
        short_date_episodes = dict(by_md)
    markers = _marker_episode_options(target) if target.kind == "tv" else {}
    special_markers = _special_marker_options(target) if target.kind == "tv" and target.season == 0 else {}

    context = {**_media_payload(target), "requested": sorted(requested or ())}
    shares, search_expired, searched_terms, expanded_aliases = await _search_shares(
        pansou, model, target, context, years, include, exclude, deadline, progress,
    )
    if expanded_aliases != target.aliases:
        target = replace(target, aliases=expanded_aliases)
        context = {**_media_payload(target), "requested": sorted(requested or ())}

    loop = asyncio.get_running_loop()
    choices: dict[int, list[Candidate]] = defaultdict(list)
    waves = _partition_share_waves(shares, target.kind)
    scans_expired = False
    any_share_readable = False
    scanned_share_ids: set[str] = set()
    ai_error: str | None = None
    incomplete_reason: str | None = None
    all_share_items = list(shares.items())
    scanned_offset = 0

    for wave_idx, wave_shares in enumerate(waves):
        if loop.time() >= deadline:
            break
        wave_scanned, wave_expired, wave_readable = await _scan_shares(
            quark, wave_shares, target, broadcast_window, deadline, progress,
            allow_all_failed=True,
            progress_offset=scanned_offset,
            progress_total=len(shares),
            date_numbered=date_numbered,
        )
        scanned_offset += len(wave_shares)
        scanned_share_ids.update(wave_shares)
        scans_expired |= wave_expired
        any_share_readable |= wave_readable

        wave_ambiguous = _classify_candidates(
            wave_scanned, target, requested, broadcast_dates, short_date_episodes, markers, choices,
            special_markers=special_markers, date_numbered=date_numbered,
        )
        if wave_ambiguous and ai_error is None:
            wave_ai_err, wave_incomplete = await _match_ambiguous(
                model, wave_ambiguous, choices, shares, target, context, requested, broadcast_dates, deadline, progress,
                need_clean=need_clean_set,
            )
            if wave_ai_err and ai_error is None:
                ai_error = wave_ai_err
            if wave_incomplete and incomplete_reason is None:
                incomplete_reason = wave_incomplete

        remaining_shares = dict(all_share_items[scanned_offset:])
        if _waves_satisfied(choices, requested, need_clean_set, remaining_shares):
            break
        if ai_error is not None and target.kind == "movie":
            break

    if shares and not any_share_readable:
        raise SharesUnavailable("夸克分享读取超时" if scans_expired else "")

    total_shares = len(scanned_share_ids)
    # Phase 2: targeted per-episode gap search for missing or non-4K episodes.
    if target.kind == "tv" and requested and loop.time() + 15 < deadline:
        missing_eps = sorted(ep for ep in requested if ep not in choices)
        non_4k_eps = sorted(
            ep for ep in requested
            if ep in choices and not any(
                (item.resolution or 0) >= 2160 and item.watermark != "watermarked"
                for item in choices[ep]
            )
        )
        gap_episodes = missing_eps + non_4k_eps
        if gap_episodes and not (ai_error is not None and not missing_eps):
            gap_shares, gap_search_expired = await _search_gap_shares(
                pansou, target, gap_episodes, set(searched_terms), scanned_share_ids,
                include, exclude, deadline, progress,
            )
            search_expired |= gap_search_expired
            if gap_shares:
                total_shares += len(gap_shares)
                all_shares = {**shares, **gap_shares}
                gap_scanned, gap_scans_expired, _ = await _scan_shares(
                    quark, gap_shares, target, broadcast_window, deadline, progress,
                    allow_all_failed=True,
                    date_numbered=date_numbered,
                )
                scans_expired |= gap_scans_expired
                gap_set = set(gap_episodes)
                gap_ambiguous = _classify_candidates(
                    gap_scanned, target, gap_set, broadcast_dates, short_date_episodes, markers, choices,
                    special_markers=special_markers, date_numbered=date_numbered,
                )
                if gap_ambiguous and ai_error is None:
                    gap_context = {**context, "requested": sorted(gap_set)}
                    gap_ai_err, gap_incomplete = await _match_ambiguous(
                        model, gap_ambiguous, choices, all_shares, target, gap_context,
                        gap_set, broadcast_dates, deadline, progress,
                        need_clean=need_clean_set,
                    )
                    if gap_ai_err and not choices:
                        ai_error = gap_ai_err
                    elif gap_incomplete and not incomplete_reason:
                        incomplete_reason = gap_incomplete

    for items in choices.values():
        items.sort(
            key=lambda item: quality_rank(item.resolution, item.watermark, item.size, item.fps, item.duration),
            reverse=True,
        )
    if not incomplete_reason:
        if loop.time() >= deadline:
            incomplete_reason = SEARCH_TIME_LIMIT
        elif search_expired:
            incomplete_reason = _PANSOU_PARTIAL
        elif scans_expired:
            incomplete_reason = _SCAN_PARTIAL
    matched_4k = sum(
        1 for items in choices.values() if items and (items[0].resolution or 0) >= 2160
    )
    _LOG.info(
        "Discovery finished: title=%s season=%d shares=%d/%d matched=%d four_k=%d ai_error=%s incomplete=%s",
        target.title, target.season, total_shares, len(shares), len(choices), matched_4k,
        ai_error or "-", incomplete_reason or "-",
    )
    return Discovery(dict(choices), total_shares, ai_error, incomplete_reason)
