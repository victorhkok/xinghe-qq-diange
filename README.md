# 星河点歌（xinghe-qq-diange）

QQ 开放平台官方机器人「星河点歌」：群成员在 QQ 群里发「点歌+歌名」（如 `点歌晴天`），机器人调用星河音乐搜索接口选出最佳匹配，直接回语音条在群里听，也可指定平台（`点歌qq 晴天` / `点歌网易云 晴天`）和查歌词（`歌词晴天`）。

不用 QQ 小号协议端，只用官方机器人接口。官方接口没有 QQ音乐原生音乐卡片，图文卡片是官方形态下的最接近方案；卡片底部域名由 QQ 客户端渲染，无法隐藏。

## 范围与权限

- 只在自己的 QQ 群使用，不私聊：服务只处理群消息事件，单聊一律不回。
- 个人主体机器人只能由创建者添加自己是群主/管理员的群；公开给任意群使用需要企业主体。
- 免 @ 触发需要群主在手机 QQ 把机器人「可获取的群聊消息范围」设为「获取群内全部消息」；未开启时用 `@星河点歌 点歌晴天`。
- 服务层有群白名单（`DIANGE_GROUPS`），不在白名单的群即使拉了机器人也不回复。
- 开放平台「服务范围」里保持关闭「允许添加到任意群聊（公开服务）」，群管理能力（撤回/进群/发言/@全体）全部关闭，点歌用不上。

## 文件

| 文件 | 说明 |
|---|---|
| `qq_official_service.py` | 主服务：WebSocket 长连接收事件、去重、白名单、发卡片、飞书故障告警；含渲染卡片图+按钮+语音条的备用实现（当前未启用） |
| `qq_official_diange.py` | 点歌逻辑：解析指令、调星河 `/api/search` 搜歌打分选歌、生成图文卡片 payload |
| `diange.py` | 早期小号协议端（NoneBot/OneBot）方案，已弃用，保留备查 |
| `README-部署说明.md` | 部署要点速记 |

## 部署

当前线上版是 `worker.js`，部署在 Cloudflare Workers（Webhook 回调）；`qq_official_service.py` 是早期 WebSocket 长连接版，保留备查。Worker 机密/变量：`QQBOT_APPID`、`QQBOT_SECRET`、`DIANGE_GROUPS`、`FEISHU_WEBHOOK_URL`，在 Cloudflare 后台填，绝不进仓库。

```bash
mkdir -p ~/xinghe-diange && cd ~/xinghe-diange
python3 -m venv venv
./venv/bin/pip install websockets pillow   # pillow 仅备用渲染卡片用
cp .env.example .env && chmod 600 .env     # 填入真实值，勿提交
```

systemd user unit（`~/.config/systemd/user/xinghe-diange.service`）：

```ini
[Unit]
Description=Xinghe Diange QQ Bot
After=network-online.target

[Service]
WorkingDirectory=/data/home/xinghe-diange
EnvironmentFile=/data/home/xinghe-diange/.env
ExecStart=/data/home/xinghe-diange/venv/bin/python qq_official_service.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now xinghe-diange
journalctl --user -u xinghe-diange -f   # 看到 [ready] gateway connected 即上线
```

## 配置（.env）

| 变量 | 说明 |
|---|---|
| `QQBOT_APPID` | QQ 开放平台机器人 AppID |
| `QQBOT_SECRET` | 机器人 AppSecret，只存服务器 `.env`，绝不进仓库/聊天 |
| `DIANGE_GROUPS` | 允许点歌的群 `group_openid`，逗号分隔；留空 = 所有群 |
| `FEISHU_WEBHOOK_URL` | 飞书告警群机器人 Webhook，网关断开/发送失败时推送，同类 30 分钟只发一次；留空不告警 |

## 备注

- 搜歌走星河公开接口 `https://xinghe.victorhkok.cn/api/search`，不需要音源。
- 备用方案（渲染卡片图 + 按钮回调 + 语音条群内播放）已实测跑通，依赖本地隔离解析实例与第三方音源，当前定版不用，代码保留在 `qq_official_service.py` 中未启用。
