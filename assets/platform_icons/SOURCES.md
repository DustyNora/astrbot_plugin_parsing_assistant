# 平台品牌图标来源

本目录下的 `*.png` 是 128×128 的 8 位透明蒙版（白色字形只保留 alpha），运行时由
`core/platform_icons.py` 按前景色着色并缓存，不需要 SVG 渲染库或联网。

所有图标都是开源图标库里的**现成品牌图标**，构建期通过 jsDelivr 下载对应 Iconify
数据包（`@iconify-json/<collection>/icons.json`），用 resvg 光栅化为单色蒙版
（`currentColor` → 白色；线稿类图标统一 3.2 描边宽度；去掉 `fill-opacity`）。

| 资源 | 平台 | 来源集合 | 图标 id | 上游许可 |
|---|---|---|---|---|
| `tiktok.png` | 抖音 / TikTok | Simple Icons (`simple-icons`) | `tiktok` | CC0-1.0 |
| `xiaohongshu.png` | 小红书 | Simple Icons | `xiaohongshu` | CC0-1.0 |
| `bilibili.png` | 哔哩哔哩 / 哔哩哔哩漫画 | Simple Icons | `bilibili` | CC0-1.0 |
| `kuaishou.png` | 快手 | Simple Icons | `kuaishou` | CC0-1.0 |
| `weibo.png` | 微博 | Simple Icons | `sinaweibo` | CC0-1.0 |
| `wechat.png` | 微信 / 微信公众号 | Simple Icons | `wechat` | CC0-1.0 |
| `zhihu.png` | 知乎 | Simple Icons | `zhihu` | CC0-1.0 |
| `x.png` | X（Twitter） | Simple Icons | `x` | CC0-1.0 |
| `telegram.png` | Telegram | Simple Icons | `telegram` | CC0-1.0 |
| `youtube.png` | YouTube | Simple Icons | `youtube` | CC0-1.0 |
| `instagram.png` | Instagram | Simple Icons | `instagram` | CC0-1.0 |
| `netease_music.png` | 网易云音乐 | Simple Icons | `neteasecloudmusic` | CC0-1.0 |
| `github.png` | GitHub | Simple Icons | `github` | CC0-1.0 |
| `gitlab.png` | GitLab | Simple Icons | `gitlab` | CC0-1.0 |
| `gitee.png` | Gitee | Simple Icons | `gitee` | CC0-1.0 |
| `juejin.png` | 稀土掘金 | Simple Icons | `juejin` | CC0-1.0 |
| `douban.png` | 豆瓣 | Simple Icons | `douban` | CC0-1.0 |
| `steam.png` | Steam | Simple Icons | `steam` | CC0-1.0 |
| `v2ex.png` | V2EX | Simple Icons | `v2ex` | CC0-1.0 |
| `csdn.png` | CSDN | Simple Icons | `csdn` | CC0-1.0 |
| `mihoyo.png` | 米游社 | Simple Icons | `mihoyo` | CC0-1.0 |
| `qwen.png` | 通义千问 | Simple Icons | `qwen` | CC0-1.0 |
| `toutiao.png` | 今日头条 | IconPark (`icon-park`, 字节跳动) | `jinritoutiao` | Apache-2.0 |
| `xigua.png` | 西瓜视频 | IconPark | `xigua` | Apache-2.0 |
| `fanqie.png` | 番茄小说 | IconPark | `fanqiexiaoshuo` | Apache-2.0 |
| `doubao.png` | 豆包 | theSVG (`thesvg`) | `doubao` | MIT |
| `jimeng.png` | 即梦 AI | theSVG | `jimeng` | MIT |
| `yuanbao.png` | 腾讯元宝 | theSVG | `yuanbao` | MIT |
| `huya.png` | 虎牙 | Arcticons (`arcticons`) | `huya-live` | CC-BY-SA-4.0 |
| `xianyu.png` | 闲鱼 | Arcticons | `xianyu` | CC-BY-SA-4.0 |
| `pinduoduo.png` | 拼多多 | Arcticons | `pinduoduo` | CC-BY-SA-4.0 |
| `dewu.png` | 得物 | Arcticons | `dewu` | CC-BY-SA-4.0 |
| `lofter.png` | 网易 LOFTER | Arcticons | `lofter` | CC-BY-SA-4.0 |
| `coolapk.png` | 酷安 | Arcticons | `coolapk` | CC-BY-SA-4.0 |
| `taptap.png` | TapTap | Arcticons | `taptap` | CC-BY-SA-4.0 |
| `nga.png` | NGA | Arcticons | `nga-client` | CC-BY-SA-4.0 |
| `tieba.png` | 贴吧 | Arcticons | `baidu-tieba` | CC-BY-SA-4.0 |
| `qqmusic.png` | QQ 音乐 | Arcticons | `qq-music` | CC-BY-SA-4.0 |
| `channels.png` | 视频号 | Remix Icon (`ri`) | `wechat-channels-fill` | Apache-2.0 |
| `music.png` | 酷狗音乐（无品牌图标，用通用音符） | Remix Icon | `music-2-fill` | Apache-2.0 |
| `web.png` | 网页通用 / 空平台名 | Remix Icon | `global-fill` | Apache-2.0 |

虎扑、AcFun、喜马拉雅、博客园、雪球、蓝奏云在 Simple Icons / IconPark / theSVG /
Arcticons / Remix Icon 中都没有品牌图标，运行时回退为粗体首字（如「虎」「A」「喜」）。

品牌名称与标识归各平台所有，此处仅作平台识别用途。