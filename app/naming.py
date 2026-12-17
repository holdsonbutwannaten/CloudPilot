#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""命名清洗：把发布组垃圾名字洗成海报墙能认的名字（不依赖 TMDB 也能用）。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".mov", ".ts", ".m2ts", ".wmv", ".rmvb", ".rm", ".webm"}
SUB_EXT = {".srt", ".ass", ".ssa", ".vtt", ".sup"}

NOISE = {
    "4k", "8k", "2160p", "1080p", "720p", "uhd", "hdr", "hdr10", "dv", "dolby", "vision",
    "bluray", "blu", "ray", "remux", "web", "webdl", "webrip", "hq", "高码", "高码版",
    "hevc", "h264", "h265", "x264", "x265", "avc", "10bit", "8bit", "60fps", "60帧",
    "truehd", "atmos", "dts", "aac", "flac", "ddp", "dd", "5", "1", "7", "2", "0", "6ch",
    "国语", "国粤", "粤语", "中字", "中文字幕", "中英", "双语", "多音轨", "特效字幕", "字幕",
    "完整版", "未删减", "修复版", "高码率", "单集", "全", "集", "帧率版本", "高清", "超清",
    "dl", "hybrid", "psa", "ben", "men", "版", "nf", "amzn", "dsnp", "max",
}
SITE_RE = re.compile(r"(?i)(高清影视之家|高清剧集网|www\.[a-z0-9.]+|zmk\.pw|ssdsse|qqhdtv|hdbthd)")
BRACKET_RE = re.compile(r"【[^】]*】|\[[^\]]*\]|（[^）]*）|\([^)]*\)|\{[^}]*\}")
YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
SE_RE = [
    re.compile(r"(?i)\bS(\d{1,2})[\s._-]*E(\d{1,4})\b"),
    re.compile(r"(?i)\b(\d{1,2})x(\d{2,4})\b"),
    re.compile(r"第\s*([0-9一二三四五六七八九十]{1,3})\s*季.*?第\s*([0-9一二三四五六七八九十]{1,4})\s*[集话話期]"),
    re.compile(r"第\s*([0-9一二三四五六七八九十]{1,4})\s*[集话話期]"),
    re.compile(r"(?i)\bEP?\.?\s?(\d{1,4})\b"),
]
CN = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
      "十": 10, "十一": 11, "十二": 12, "十三": 13, "十四": 14, "十五": 15, "十六": 16,
      "十七": 17, "十八": 18, "十九": 19, "二十": 20, "二十一": 21, "二十二": 22,
      "二十三": 23, "二十四": 24}


def cn_int(t: str) -> Optional[int]:
    return int(t) if str(t).isdigit() else CN.get(t)


def parse_episode(name: str) -> tuple[Optional[int], Optional[int]]:
    stem = Path(name).stem
    for i, pat in enumerate(SE_RE):
        m = pat.search(stem)
        if not m:
            continue
        g = m.groups()
        if len(g) == 2:
            return cn_int(g[0]), cn_int(g[1])
        return 1, cn_int(g[0])
    return None, None


def clean_title(raw: str) -> tuple[str, Optional[int]]:
    """返回 (清洗后的片名, 年份)。"""
    s = raw
    year: Optional[int] = None
    m = YEAR_RE.search(s)
    if m:
        year = int(m.group(1))
    s = BRACKET_RE.sub(" ", s)
    parts = re.split(r"[.\s_\-]+", s)
    keep: list[str] = []
    for tok in parts:
        t = tok.strip("-&·丨|（）()【】[]")
        if not t:
            continue
        if t.lower() in NOISE:
            continue
        if re.fullmatch(r"(19|20)\d{2}", t):
            continue
        if SITE_RE.search(t):
            continue
        if re.search(r"国语|粤语|中字|字幕|双语|多音轨|特效|配音|简繁|内嵌|外挂", t):
            continue
        if re.fullmatch(r"[0-9.]+", t):
            continue
        if re.fullmatch(r"[A-Za-z]", t):
            continue
        if re.fullmatch(r"[A-Z][A-Z0-9+]{1,6}", t) and t.lower() not in ("it",):
            continue
        keep.append(t)
    title = " ".join(keep)
    title = re.sub(r"[丨|（）()【】]", "", title)
    title = re.sub(r"^[A-Za-z][\s.\-_]*", "", title).strip()
    return (title or Path(raw).stem), year


def safe(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|]', " ", s or "")
    return re.sub(r"\s{2,}", " ", s).strip()


def season_directory(season: int) -> str:
    return f"Season {season:02d}" if season > 0 else "Specials"


def standard_media_filename(
    title: str, year: str, kind: str, season: int, episode: int, original_name: str,
) -> str:
    """Build standard media-wall filename: 'Title (Year) - S01E01.ext' or 'Title (Year).ext'."""
    ext = Path(original_name).suffix.lower() or ".mkv"
    clean_year = str(year or "").strip()
    base = safe(f"{title} ({clean_year})" if clean_year else title) or "media"
    if kind == "movie" or season < 0:
        return safe(f"{base}{ext}")
    return safe(f"{base} - S{season:02d}E{episode:02d}{ext}")


def plan_item(entry_name: str, files: list[dict[str, Any]], root_kind: str,
              movie_tpl: str, tv_tpl: str) -> dict[str, Any]:
    """生成单个条目（一部电影 / 一季剧）的整理计划。"""
    title, year = clean_title(entry_name)
    videos = [f for f in files if Path(f["name"]).suffix.lower() in VIDEO_EXT]
    seasons = {parse_episode(f["name"]) for f in videos}
    has_ep = any(e for _, e in seasons)

    # 一个目录里多个视频文件，基本可以当剧集处理
    kind = "tv" if (root_kind == "tv" or has_ep or len(videos) > 1) else "movie"
    base = f"{title} ({year})" if year else title
    base = safe(base)

    planned: list[dict[str, Any]] = []
    if kind == "tv":
        for f in videos + [x for x in files if Path(x["name"]).suffix.lower() in SUB_EXT]:
            season, episode = parse_episode(f["name"])
            if not episode:
                continue
            ext = Path(f["name"]).suffix.lower()
            new_name = safe(f"{base} - S{season:02d}E{episode:02d}{ext}")
            planned.append({"src": f["name"], "dst": new_name,
                            "dir": f"{base}/Season {season:02d}"})
        return {"kind": "tv", "title": title, "year": year, "base": base, "files": planned}

    for f in videos:
        ext = Path(f["name"]).suffix.lower()
        planned.append({"src": f["name"], "dst": f"{base}{ext}", "dir": base})
    for f in files:
        if Path(f["name"]).suffix.lower() in SUB_EXT:
            stem = Path(f["name"]).stem
            tail = ""
            if f["name"].lower().startswith(videos[0]["name"].rsplit(".", 1)[0].lower()) if videos else False:
                tail = stem[len(videos[0]["name"].rsplit(".", 1)[0]):]
            major, minor = Path(f["name"]).suffix, ""
            planned.append({"src": f["name"], "dst": safe(base + tail + major.lower()), "dir": base})
    return {"kind": "movie", "title": title, "year": year, "base": base, "files": planned}
