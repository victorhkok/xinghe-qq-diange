"""星河点歌 QQ 官方机器人服务（WebSocket 长连接版）

只处理群消息（GROUP_AT_MESSAGE_CREATE / GROUP_MESSAGE_CREATE），
不处理私聊。群里发「点歌+歌名」→ 星河搜歌 → 回图文卡片。

环境变量：
  QQBOT_APPID / QQBOT_SECRET   开放平台机器人凭据（只存服务器 .env，勿进聊天）
  DIANGE_GROUPS                允许的群 group_openid，逗号分隔，留空=所有群
依赖：pip install websockets
"""
import asyncio
import json
import os
import time
import urllib.request

from qq_official_diange import handle_event

APPID = os.environ["QQBOT_APPID"]
SECRET = os.environ["QQBOT_SECRET"]
ALLOWED_GROUPS = {g.strip() for g in os.environ.get("DIANGE_GROUPS", "").split(",") if g.strip()}
API = "https://api.sgroup.qq.com"
_token = {"value": "", "expires": 0}
_seen = {}  # msg_id -> ts，去重（平台可能重复推送）
_pending = {}  # play_key -> card，按钮回调时取歌


FEISHU_WEBHOOK = os.environ.get("FEISHU_WEBHOOK_URL", "")
_last_alert = {}


def feishu_alert(key, text):
    """故障通知到飞书告警群，同类告警 30 分钟内只发一次。"""
    if not FEISHU_WEBHOOK:
        return
    now = time.time()
    if now - _last_alert.get(key, 0) < 1800:
        return
    _last_alert[key] = now
    try:
        body = json.dumps({"msg_type": "text",
                           "content": {"text": f"【星河点歌故障】{text}"}}).encode()
        req = urllib.request.Request(FEISHU_WEBHOOK, data=body,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        print(f"[feishu-alert-fail] {e}", flush=True)


def http_json(url, payload=None, token=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"QQBot {token}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def access_token():
    if time.time() < _token["expires"] - 60:
        return _token["value"]
    d = http_json("https://bots.qq.com/app/getAppAccessToken",
                  {"appId": APPID, "clientSecret": SECRET})
    _token["value"] = d["access_token"]
    _token["expires"] = time.time() + int(d.get("expires_in", 7200))
    return _token["value"]


def send_group_card(group_openid, payload):
    payload = dict(payload)
    payload.setdefault("msg_seq", int(time.time() * 1000) % 100000000)
    return http_json(f"{API}/v2/groups/{group_openid}/messages",
                     payload, token=access_token())


def render_card_png(card):
    """渲染图二式卡片图：左文案、右圆形封面、底部来源。"""
    import io
    from PIL import Image, ImageDraw, ImageFont
    W, H = 600, 240
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    font_b = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
    font_r = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
    try:
        f_title = ImageFont.truetype(font_b, 36)
        f_sub = ImageFont.truetype(font_r, 26)
        f_foot = ImageFont.truetype(font_r, 24)
    except Exception:
        f_title = f_sub = f_foot = ImageFont.load_default()
    d.text((30, 40), card["title"][:16], font=f_title, fill=(20, 20, 20))
    d.text((30, 96), card["artist"][:20], font=f_sub, fill=(120, 120, 120))
    # 平台 logo：QQ音乐=绿色圆角方块+白色音符，网易云=红色圆+白色音符
    is_qq = "QQ" in card["source"]
    logo_c = (49, 194, 124) if is_qq else (215, 60, 60)
    lx, ly, ls = 30, 182, 30
    if is_qq:
        d.rounded_rectangle((lx, ly, lx + ls, ly + ls), radius=8, fill=logo_c)
    else:
        d.ellipse((lx, ly, lx + ls, ly + ls), fill=logo_c)
    d.ellipse((lx + 7, ly + 17, lx + 16, ly + 24), fill="white")
    d.rectangle((lx + 14, ly + 7, lx + 17, ly + 21), fill="white")
    d.polygon([(lx + 14, ly + 7), (lx + 23, ly + 10), (lx + 23, ly + 15), (lx + 14, ly + 12)], fill="white")
    d.text((lx + ls + 10, ly + 2), card["source"], font=f_foot, fill=(120, 120, 120))
    if card.get("pic"):
        try:
            req = urllib.request.Request(card["pic"], headers={"User-Agent": "Mozilla/5.0"})
            cover = Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=15).read())).convert("RGB")
            size = 168
            cover = cover.resize((size, size))
            mask = Image.new("L", (size, size), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
            cx, cy = W - size - 30, (H - size) // 2
            img.paste(cover, (cx, cy), mask)
            d.ellipse((cx + size//2 - 34, cy + size//2 - 34,
                       cx + size//2 + 34, cy + size//2 + 34), fill=(255, 255, 255))
            d.polygon([(cx + size//2 - 11, cy + size//2 - 17),
                       (cx + size//2 - 11, cy + size//2 + 17),
                       (cx + size//2 + 18, cy + size//2)], fill=(30, 30, 30))
        except Exception as e:
            print(f"[card-cover-fail] {e}", flush=True)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def upload_material(png):
    """卡片图上传为 Markdown 素材，返回 (qqbot-media 引用, image_id)。"""
    import hashlib
    md5 = hashlib.md5(png).hexdigest()
    prep = http_json(f"{API}/v2/media-images/prepare",
                     {"file_name": "card.png", "file_size": len(png),
                      "content_type": "image/png", "md5": md5,
                      "sha1": hashlib.sha1(png).hexdigest()},
                     token=access_token())
    req = urllib.request.Request(prep["presigned_url"], data=png, method="PUT",
                                 headers={"Content-Type": "image/png"})
    urllib.request.urlopen(req, timeout=30).read()
    done = http_json(f"{API}/v2/media-images/complete",
                     {"upload_id": prep["upload_id"], "md5": md5},
                     token=access_token())
    return done["url"], done.get("image_id")


def send_image_card(group_openid, card, msg_id):
    png = render_card_png(card)
    keyboard = {"content": {"rows": [{"buttons": [{
        "id": "play",
        "render_data": {"label": "▶ 点击播放", "visited_label": "已发送", "style": 1},
        "action": {"type": 1, "permission": {"type": 2}, "data": card["play_key"]},
    }]}]}}
    try:
        # 单条消息：卡片图进 Markdown + 按钮挂同一条，最接近原生卡片
        ref, image_id = upload_material(png)
        resp = send_group_card(group_openid, {
            "msg_type": 2, "msg_id": msg_id,
            "markdown": {"content": f"![卡片 #300px #120px]({ref})"},
            "keyboard": keyboard,
        })
        if image_id:  # 已发送消息不受影响，删素材释放 100 张配额
            try:
                req = urllib.request.Request(
                    f"{API}/v2/media-images/{image_id}/delete", method="DELETE",
                    headers={"Authorization": f"QQBot {access_token()}"})
                urllib.request.urlopen(req, timeout=15).read()
            except Exception:
                pass
        return resp
    except Exception as e:
        print(f"[material-fail] {e}, fallback two messages", flush=True)
    import base64
    up = http_json(f"{API}/v2/groups/{group_openid}/files",
                   {"file_type": 1, "file_data": base64.b64encode(png).decode(),
                    "srv_send_msg": False},
                   token=access_token())
    resp = send_group_card(group_openid, {
        "msg_type": 7, "msg_id": msg_id,
        "media": {"file_info": up["file_info"]},
    })
    send_group_card(group_openid, {
        "msg_type": 2, "msg_id": msg_id,
        "markdown": {"content": f"**{card['title']}** · {card['artist']}"},
        "keyboard": keyboard,
    })
    return resp

def resolve_audio_url(card):
    import urllib.parse
    q = urllib.parse.urlencode({"id": card["song_id"], "name": card["title"],
        "artists": card["artist"], "platform": card["platform"], "quality": "128k"})
    d = http_json(f"http://127.0.0.1:18767/api/url?{q}")
    return (d.get("data") or {}).get("url")


def send_voice(group_openid, card, msg_id):
    audio = resolve_audio_url(card)
    if not audio:
        raise RuntimeError("音源解析失败")
    up = http_json(f"{API}/v2/groups/{group_openid}/files",
                   {"file_type": 3, "url": audio, "srv_send_msg": False},
                   token=access_token())
    payload = {"msg_type": 7, "media": {"file_info": up["file_info"]}}
    if msg_id:
        payload["msg_id"] = msg_id
    return send_group_card(group_openid, payload)


async def handle_interaction(d):
    # 按钮回调：确认互动后把整首歌作为语音条发回群里，群内直接播放
    iid = d.get("id")
    try:
        req = urllib.request.Request(f"{API}/interactions/{iid}",
            data=json.dumps({"code": 0}).encode(), method="PUT",
            headers={"Content-Type": "application/json",
                     "Authorization": f"QQBot {access_token()}"})
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        print(f"[interaction-ack-fail] {e}", flush=True)
    data = ((d.get("data") or {}).get("resolved") or {}).get("button_data") or ""
    card = _pending.get(data)
    group_openid = d.get("group_openid")
    print(f"[interaction] key={data} group={group_openid} found={bool(card)}", flush=True)
    if not card or not group_openid:
        return
    try:
        resp = await asyncio.to_thread(send_voice, group_openid, card, card.get("msg_id"))
        print(f"[sent-voice] resp_id={resp.get('id')}", flush=True)
    except Exception as e:
        print(f"[voice-fail] {e}", flush=True)


async def handle_dispatch(t, d):
    if t == "INTERACTION_CREATE":
        await handle_interaction(d)
        return
    if t not in ("GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE"):
        return  # 私聊等其他事件一律不处理
    msg_id = d.get("id")
    now = time.time()
    if msg_id in _seen and now - _seen[msg_id] < 300:
        return
    _seen[msg_id] = now
    group_openid = d.get("group_openid")
    if ALLOWED_GROUPS and group_openid not in ALLOWED_GROUPS:
        print(f"[skip] group not allowed: {group_openid}", flush=True)
        return
    result = await asyncio.to_thread(handle_event, d)
    if not result:
        return
    gid, payload = result
    fallback = payload.pop("_fallback_card", None)
    card = payload.pop("_card", None)
    if card:
        card["play_key"] = f"play:{payload.get('msg_id')}"
        card["msg_id"] = payload.get("msg_id")
        _pending[card["play_key"]] = card
        try:
            resp = await asyncio.to_thread(send_image_card, gid, card, payload.get("msg_id"))
            print(f"[sent-image-card] group={gid} resp_id={resp.get('id')}", flush=True)
            return
        except Exception as e:
            print(f"[image-card-fail] {e}", flush=True)
    try:
        resp = await asyncio.to_thread(send_group_card, gid, payload)
        print(f"[sent] group={gid} resp_id={resp.get('id')}", flush=True)
    except Exception as e:
        print(f"[send-fail] markdown: {e}", flush=True)
        feishu_alert("send", f"卡片发送失败：{e}")
        if fallback:
            try:
                resp = await asyncio.to_thread(send_group_card, gid, fallback)
                print(f"[sent-fallback] group={gid} resp_id={resp.get('id')}", flush=True)
            except Exception as e2:
                print(f"[send-fail] fallback: {e2}", flush=True)


async def run():
    import websockets
    while True:
        try:
            gw = http_json(f"{API}/gateway", token=access_token())
            async with websockets.connect(gw["url"]) as ws:
                hello = json.loads(await ws.recv())
                interval = hello["d"]["heartbeat_interval"] / 1000
                await ws.send(json.dumps({
                    "op": 2,
                    "d": {"token": f"QQBot {access_token()}",
                          "intents": (1 << 25) | (1 << 26),  # 群消息 + 按钮互动，只处理群
                          "shard": [0, 1], "properties": {}},
                }))
                seq = None

                async def heartbeat():
                    while True:
                        await asyncio.sleep(interval)
                        await ws.send(json.dumps({"op": 1, "d": seq}))

                hb = asyncio.create_task(heartbeat())
                try:
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("s") is not None:
                            seq = msg["s"]
                        if msg.get("op") == 0:
                            if msg.get("t") == "READY":
                                print("[ready] gateway connected", flush=True)
                            await handle_dispatch(msg.get("t"), msg.get("d") or {})
                finally:
                    hb.cancel()
        except Exception as e:
            print(f"[reconnect] {e}", flush=True)
            feishu_alert("gateway", f"网关断开重连中：{e}")
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(run())
