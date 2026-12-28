"""QQ 群点歌插件（NoneBot2 + OneBot v11 / SnowLuma）

群里发「点歌晴天」或「点歌 晴天 周杰伦」：
  1. 调星河音乐搜索接口 GET {XINGHE_API}/api/search?q=..&platform=qq
  2. 按歌名精确度 + 歌手命中打分选最佳一首
  3. 回 OneBot music 消息段（type=qq, id=songmid），QQ 里显示原生
     QQ音乐卡片，点开直接在 QQ音乐播放（效果同截图里的美妞点歌）
  QQ 平台搜不到时降级网易云卡片（type=163）；卡片发送失败降级链接卡片。

环境变量（.env.prod）：
  XINGHE_API=https://xinghe.victorhkok.cn   # 星河接口基址，可选
  DIANGE_GROUPS=123456,789012               # 允许点歌的群号，留空=所有群
"""
import os
import re
import time

try:
    import httpx
    from nonebot import on_regex
    from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageSegment
    _HAS_NONEBOT = True
except ImportError:  # 允许脱离 NoneBot 单独测选歌逻辑
    _HAS_NONEBOT = False

XINGHE_API = os.environ.get("XINGHE_API", "https://xinghe.victorhkok.cn").rstrip("/")
DIANGE_GROUPS = {g.strip() for g in os.environ.get("DIANGE_GROUPS", "").split(",") if g.strip()}
COOLDOWN_SEC = 10
_last_at = {}  # (group_id, user_id) -> ts


def _norm(s):
    return re.sub(r"[\s\-_·・()（）【】\[\]]+", "", str(s or "")).lower()


def score_song(song, keyword):
    """选歌打分：歌名全等 > 歌名包含 > 歌手命中；时长过短（试听/片段）扣分。"""
    kw = _norm(keyword)
    name = _norm(song.get("name"))
    artists = _norm(song.get("artists"))
    score = 0
    if name and name == kw:
        score += 100
    elif name and (name in kw or kw.startswith(name)):
        score += 60
    if artists and artists in kw:
        score += 50
    elif artists and any(_norm(a) in kw for a in str(song.get("artists", "")).split("/") if a):
        score += 30
    dur = song.get("duration") or 0
    if 0 < dur < 60:
        score -= 40
    return score


def pick_song(songs, keyword):
    songs = [s for s in songs if s.get("id") and s.get("name")]
    if not songs:
        return None
    return max(enumerate(songs), key=lambda p: (score_song(p[1], keyword), -p[0]))[1]


async def search_xinghe(keyword, platform):
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "Mozilla/5.0 (xinghe-qq-bot)"}) as client:
        r = await client.get(
            f"{XINGHE_API}/api/search",
            params={"q": keyword, "limit": 10, "platform": platform},
        )
        r.raise_for_status()
        data = r.json()
    if data.get("code") != 0:
        raise RuntimeError(data.get("message") or "星河搜索失败")
    return (data.get("data") or {}).get("songs") or []


if _HAS_NONEBOT:
    diange = on_regex(r"^点歌\s*(.+)$", priority=10, block=True)

    @diange.handle()
    async def _(event: GroupMessageEvent):
        if DIANGE_GROUPS and str(event.group_id) not in DIANGE_GROUPS:
            return
        keyword = event.get_plaintext().strip()[2:].strip()
        if not keyword or len(keyword) > 50:
            return
        key = (event.group_id, event.user_id)
        now = time.time()
        if now - _last_at.get(key, 0) < COOLDOWN_SEC:
            return
        _last_at[key] = now

        song, seg_type = None, "qq"
        try:
            song = pick_song(await search_xinghe(keyword, "qq"), keyword)
            if not song:
                song = pick_song(await search_xinghe(keyword, "wy"), keyword)
                seg_type = "163"
        except Exception:
            song = None
        if not song:
            await diange.finish(f"没找到「{keyword}」，换个歌名或加上歌手试试")
        try:
            await diange.finish(MessageSegment.music(seg_type, str(song["id"])))
        except Exception:
            # 协议端不支持 music 段时降级为链接分享卡片
            if seg_type == "qq":
                url = f"https://y.qq.com/n/ryqq/songDetail/{song['id']}"
            else:
                url = f"https://music.163.com/song?id={song['id']}"
            await diange.finish(MessageSegment.share(
                url, f"{song['name']} - {song.get('artists', '')}",
                content="点击播放", image=song.get("pic") or None,
            ))
