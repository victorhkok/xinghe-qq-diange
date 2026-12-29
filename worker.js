// 星河点歌 Cloudflare Worker 版（Webhook 回调，24 小时在线）
// 群发「点歌+歌名」-> 搜歌 -> 免费音源解析 -> 语音条回群，失败降级图文卡片
// 机密：QQBOT_SECRET、FEISHU_WEBHOOK_URL；变量：QQBOT_APPID、DIANGE_GROUPS

const XINGHE_API = "https://xinghe.victorhkok.cn";
const RESOLVER_API = "https://18767-agq7ztovg7ekpk5yasxkk3tvf4.instabox.tech";
let tokenCache = { value: "", expires: 0};
let keyCache = null;

function hex(buf) {
return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
function unhex(s) {
const out = new Uint8Array(s.length / 2);
for (let i = 0; i < out.length; i++) out[i] = parseInt(s.substr(i * 2, 2), 16);
return out;
}

async function deriveKeys(secret) {
if (keyCache) return keyCache;
let seedStr = secret;
while (seedStr.length < 32) seedStr += seedStr;
const seed = new TextEncoder().encode(seedStr.slice(0, 32));
const prefix = unhex("302e020100300506032b657004220420");
const pkcs8 = new Uint8Array(prefix.length + seed.length);
pkcs8.set(prefix); pkcs8.set(seed, prefix.length);
const priv = await crypto.subtle.importKey("pkcs8", pkcs8, { name: "Ed25519"}, true, ["sign"]);
const jwk = await crypto.subtle.exportKey("jwk", priv);
const pubRaw = Uint8Array.from(atob(jwk.x.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const pub = await crypto.subtle.importKey("raw", pubRaw, { name: "Ed25519"}, false, ["verify"]);
keyCache = { priv, pub};
return keyCache;
}

async function debugLog(text) {
  try { await caches.default.put(new Request("https://cache.diange/debug"),
    Response.json({ text, at: new Date().toISOString() }, { headers: { "Cache-Control": "max-age=3600" } })); } catch (e) {}
}
async function feishuAlert(env, text) {
  await debugLog(text);
if (!env.FEISHU_WEBHOOK_URL) return;
try {
await fetch(env.FEISHU_WEBHOOK_URL, {
method: "POST",
headers: { "Content-Type": "application/json"},
body: JSON.stringify({ msg_type: "text", content: { text: `【星河点歌故障】${text}`}}),
});
} catch (e) { /* ignore */}
}

async function accessToken(env) {
if (tokenCache.value && Date.now() < tokenCache.expires) return tokenCache.value;
const r = await fetch("https://bots.qq.com/app/getAppAccessToken", {
method: "POST",
headers: { "Content-Type": "application/json"},
body: JSON.stringify({ appId: env.QQBOT_APPID, clientSecret: env.QQBOT_SECRET}),
});
const data = await r.json();
tokenCache = { value: data.access_token, expires: Date.now() + (data.expires_in - 300) * 1000};
return tokenCache.value;
}

const norm = (s) => String(s || "").replace(/[\s\-_·・()（）\[\]]+/g, "").toLowerCase();

function pickSong(songs, keyword) {
const kw = norm(keyword);
let best = null, bestScore = -1e9;
(songs || []).forEach((s, i) => {
if (!s.id ||!s.name) return;
const name = norm(s.name), artists = norm(s.artists);
let v = name === kw? 100: name && kw.includes(name)? 60: 0;
if (artists && kw.includes(artists)) v += 50;
if (s.duration > 0 && s.duration < 60) v -= 40;
v -= i * 0.01;
if (v > bestScore) { bestScore = v; best = s;}
});
return best;
}

async function search(keyword, platform) {
const q = new URLSearchParams({ q: keyword, limit: "10", platform});
const cacheKey = new Request(`https://cache.diange/search?${q}`);
const cache = caches.default;
const hit = await cache.match(cacheKey);
if (hit) return (await hit.json()).songs || [];
const r = await fetch(`${XINGHE_API}/api/search?${q}`, { headers: { "User-Agent": "Mozilla/5.0 (xinghe-qq-bot)"}});
const data = await r.json();
if (data.code !== 0) return null;
const songs = (data.data || {}).songs || [];
if (songs.length) {
await cache.put(cacheKey, Response.json({ songs}, { headers: { "Cache-Control": "max-age=600"}}));
}
return songs;
}

async function handleDiange(env, event) {
const content = String(event.content || "").replace(/<@[^>]+>/g, "").trim();
const m = content.match(/^(点歌|歌词)\s*(.+)$/); const isRandom = /^(随机点歌|随机来一首|随机)$/.test(content);
if (!m && !isRandom) return; const mode = isRandom ? "random" : m[1];
const seeds = ["周杰伦","林俊杰","陈奕迅","邓紫棋","李荣浩","薛之谦","毛不易","汪苏泷","张杰","凤凰传奇","经典老歌","流行歌曲","民谣","摇滚"]; let keyword = isRandom ? seeds[Math.floor(Math.random()*seeds.length)] : m[2].trim().slice(0,50);
let wantPlatform = null;
const pm = keyword.match(/^(qq音乐|qq|网易云|网易|wy)\s*(.+)$/i);
if (pm) { wantPlatform = /网易|wy/i.test(pm[1]) ? "wy" : "qq"; keyword = pm[2].trim(); }
const group = event.group_openid || (event.group || {}).id;
const allowed = (env.DIANGE_GROUPS || "").split(",").map((s) => s.trim()).filter(Boolean);
if (allowed.length &&!allowed.includes(group)) return;

const [qqResult, token] = await Promise.all([search(keyword, wantPlatform || "qq"), accessToken(env)]);
const qqFailed = qqResult === null;
const qqSongs = qqResult || [];
const pool = qqSongs.filter((s)=>s.id&&s.name&&s.duration>60); let song = isRandom ? (pool[Math.floor(Math.random()*pool.length)]||null) : pickSong(qqSongs, keyword), platform = wantPlatform || "qq";
if (!song && !wantPlatform) { song = pickSong((await search(keyword, "wy")) || [], keyword); platform = "wy";}

const send = (body) => fetch(`https://api.sgroup.qq.com/v2/groups/${group}/messages`, {
method: "POST",
headers: { "Content-Type": "application/json", Authorization: `QQBot ${token}`},
body: JSON.stringify(body),
});

if (!song) {
await send({ msg_type: 0, msg_id: event.id, content: (wantPlatform === "qq" && qqFailed) ? "QQ音乐搜索暂时故障，换「点歌网易云 歌名 歌手」试试" : `没找到「${keyword}」，换个歌名或加上歌手试试`});
return;
}

if (mode === "歌词") { try { const lr = await fetch(`${RESOLVER_API}/api/lyric?id=${song.id}&platform=${platform}`); const lyric = ((await lr.json()).data||{}).lyric||""; const plain = lyric.replace(/\[[^\]]*\]/g,"").split("\n").map((s)=>s.trim()).filter(Boolean).join("\n"); await send({msg_type:0,msg_id:event.id,msg_seq:1,content: plain ? `🎵 ${song.name} · ${song.artists||""}\n${plain}`.slice(0,1800) : `没找到《${song.name}》的歌词`}); } catch(e) { await send({msg_type:0,msg_id:event.id,msg_seq:1,content:"歌词获取失败，稍后再试"}); } return; }
// 语音条优先：免费音源解析完整音频，群内直接听，不用会员
try {
const q = new URLSearchParams({ id: song.id, name: song.name, artists: song.artists || "", platform, quality: "128k"});
const rr = await fetch(`${RESOLVER_API}/api/url?${q}`, { headers: { "User-Agent": "Mozilla/5.0 (xinghe-qq-bot)"}});
let audio = null; try { audio = ((await rr.json()).data || {}).url; } catch (e) {}
if (!audio) { const alt = pickSong((await search(song.name + " " + (song.artists||""), platform === "qq" ? "wy" : "qq")) || [], song.name); if (alt) { const q2 = new URLSearchParams({id: alt.id, name: alt.name, artists: alt.artists||"", platform: platform === "qq" ? "wy" : "qq", quality: "128k"}); const rr2 = await fetch(`${RESOLVER_API}/api/url?${q2}`); try { audio = ((await rr2.json()).data || {}).url; } catch (e) {} } } globalThis.__dbg = `resolve ${rr.status} audio=${audio ? audio.slice(0,60) : "null"}`;
if (audio) { try { const hr = await fetch(audio, { method: "HEAD" }); const len = Number(hr.headers.get("content-length") || 0); if (len && len < 800000) audio = null; } catch (e) {} }
if (!audio && env.NETEASE_COOKIE) {
const wySong = platform === "wy" ? song : pickSong((await search(song.name + " " + (song.artists||""), "wy")) || [], song.name);
if (wySong) {
const cookie = env.NETEASE_COOKIE.includes("MUSIC_U=") ? env.NETEASE_COOKIE : `MUSIC_U=${env.NETEASE_COOKIE}`;
const nr = await fetch(`https://music.163.com/api/song/enhance/player/url/v1?ids=[${wySong.id}]&level=standard&encodeType=mp3`, { headers: { Cookie: cookie, Referer: "https://music.163.com/", "User-Agent": "Mozilla/5.0" } });
let nd = {}; try { nd = await nr.json(); } catch (e) {}
audio = ((nd.data || [])[0] || {}).url || null;
}
}
if (audio) {
const up = await fetch(`https://api.sgroup.qq.com/v2/groups/${group}/files`, {
method: "POST",
headers: { "Content-Type": "application/json", Authorization: `QQBot ${token}`},
body: JSON.stringify({ file_type: 3, url: audio, srv_send_msg: false}),
});
const upData = await up.json(); globalThis.__dbg += ` upload ${up.status} ${JSON.stringify(upData).slice(0,120)}`;
if (upData.file_info) {
await send({ msg_type: 0, msg_id: event.id, msg_seq: 1, content: `🎵 ${song.name} · ${song.artists || ""}`});
const vr = await send({ msg_type: 7, msg_id: event.id, msg_seq: 2, media: { file_info: upData.file_info}});
globalThis.__dbg += ` voice ${vr.status} ${(await vr.clone().text()).slice(0,120)}`; if (vr.ok) return;
}
}
} catch (e) { /* 降级卡片 */}

const url = platform === "qq"
? `https://y.qq.com/n/ryqq/songDetail/${song.id}`
: `https://music.163.com/song?id=${song.id}`;
const source = platform === "qq"? "QQ音乐": "网易云音乐";
const r = await send({
msg_type: 8, msg_id: event.id, msg_seq: 3,
card: { type: "tuwen", content: {
title: String(song.name).slice(0, 50),
description: `${song.artists || ""} · ${source}，点击播放`.slice(0, 200),
url, pic_url: song.pic || "https://xinghe.victorhkok.cn/favicon.ico",
}},
});
if (!r.ok) await feishuAlert(env, `卡片发送失败 HTTP ${r.status} ${(await r.text()).slice(0, 200)}`);
}

export default {
async fetch(req, env, ctx) {
const url = new URL(req.url);
if (req.method === "GET" && url.pathname === "/debug") { const hit = await caches.default.match(new Request("https://cache.diange/debug")); return hit || Response.json({ text: "none" }); }
if (req.method === "GET") return new Response("xinghe-diange worker ok");
if (url.pathname!== "/webhook") return new Response("not found", { status: 404});
const raw = await req.text();
let payload;
try { payload = JSON.parse(raw);} catch { return new Response("bad json", { status: 400});}
const { priv, pub} = await deriveKeys(env.QQBOT_SECRET);

if (payload.op === 13) {
const { plain_token, event_ts} = payload.d || {};
if (!/^[A-Za-z0-9_-]{1,128}$/.test(plain_token || "") ||!/^\d{1,20}$/.test(String(event_ts || ""))) {
return new Response("bad validation", { status: 400});
}
const sig = await crypto.subtle.sign("Ed25519", priv, new TextEncoder().encode(String(event_ts) + plain_token));
return Response.json({ plain_token, signature: hex(sig)});
}
if (payload.op === 1) return Response.json({ op: 11, d: payload.d});

const ts = req.headers.get("x-signature-timestamp") || "";
const sigHex = req.headers.get("x-signature-ed25519") || "";
let ok = false;
try {
ok = await crypto.subtle.verify("Ed25519", pub, unhex(sigHex),
new TextEncoder().encode(ts + raw));
} catch { ok = false;}
if (!ok) return new Response("bad signature", { status: 401});

if (payload.op === 0 && ["GROUP_MESSAGE_CREATE", "GROUP_AT_MESSAGE_CREATE"].includes(payload.t)) {
ctx.waitUntil(handleDiange(env, payload.d || {}).catch((e) => feishuAlert(env, `处理异常：${e.message}`)));
}
return Response.json({ op: 12, d: 0});
},
};
