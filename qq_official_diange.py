"""QQ 开放平台官方机器人版点歌（不用小号）

接在现有 webhook 接收端（ir5c qqbot.victorhkok.cn）事件处理里：
收到 GROUP_AT_MESSAGE_CREATE / GROUP_MESSAGE_CREATE 事件后调用
handle_event(event) -> 要 POST 到 /v2/groups/{group_openid}/messages
的 payload（msg_type=8 图文卡片），不是点歌指令返回 None。

官方机器人没有 QQ音乐原生音乐卡片，图文卡片点击跳转 QQ音乐歌曲页。
"""
import json
import re
import urllib.parse
import urllib.request

XINGHE_API = "https://xinghe.victorhkok.cn"
UA = {"User-Agent": "Mozilla/5.0 (xinghe-qq-bot)"}


def _norm(s):
    return re.sub(r"[\s\-_·・()（）【】\[\]]+", "", str(s or "")).lower()


def pick_song(songs, keyword):
    def score(s):
        kw, name, artists = _norm(keyword), _norm(s.get("name")), _norm(s.get("artists"))
        v = 100 if name == kw else 60 if name and name in kw else 0
        if artists and artists in kw:
            v += 50
        if 0 < (s.get("duration") or 0) < 60:
            v -= 40
        return v
    songs = [s for s in songs if s.get("id") and s.get("name")]
    return max(enumerate(songs), key=lambda p: (score(p[1]), -p[0]))[1] if songs else None


def search(keyword, platform):
    q = urllib.parse.urlencode({"q": keyword, "limit": 10, "platform": platform})
    req = urllib.request.Request(f"{XINGHE_API}/api/search?{q}", headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    return (data.get("data") or {}).get("songs") or []


def build_card_payload(song, platform, msg_id):
    if platform == "qq":
        url = f"https://y.qq.com/n/ryqq/songDetail/{song['id']}"
        source = "QQ音乐"
    else:
        url = f"https://music.163.com/song?id={song['id']}"
        source = "网易云音乐"
    return {
        "msg_type": 8,
        "msg_id": msg_id,
        "card": {
            "type": "tuwen",
            "content": {
                "title": song["name"][:50],
                "description": f"{song.get('artists', '')} · {source}，点击播放"[:200],
                "url": url,
                "pic_url": song.get("pic") or "https://xinghe.victorhkok.cn/favicon.ico",
            },
        },
    }

def handle_event(event):
    """event 为开放平台推送的 d 字段。返回 (group_openid, payload) 或 None。"""
    content = re.sub(r"<@[^>]+>", "", event.get("content") or "").strip()
    m = re.match(r"^点歌\s*(.+)$", content)
    if not m:
        return None
    keyword = m.group(1).strip()[:50]
    group_openid = event.get("group_openid") or (event.get("group") or {}).get("id")
    song, platform = pick_song(search(keyword, "qq"), keyword), "qq"
    if not song:
        song, platform = pick_song(search(keyword, "wy"), keyword), "wy"
    if not song:
        return group_openid, {"msg_type": 0, "msg_id": event.get("id"),
                              "content": f"没找到「{keyword}」，换个歌名或加上歌手试试"}
    return group_openid, build_card_payload(song, platform, event.get("id"))
