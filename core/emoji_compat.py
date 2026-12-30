"""Cross-platform inline emoji compatibility.

Chinese social platforms store inline "small emoji" either as bracketed
shortcodes (``[捂脸R]`` on Xiaohongshu, ``[doge]`` on Bilibili/Weibo, ``#(滑稽)``
on Tieba/Coolapk, ``[s:ac:哭笑]`` on NGA) or as tiny ``<img>`` tags whose
``alt``/URL carries the emoji name.  Card fonts cannot draw those proprietary
image packs and the parsers used to strip them; this module maps the common
codes to standard Unicode emoji and keeps unknown proprietary codes visible as
their original token instead of silently dropping them.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from urllib.parse import unquote, urlsplit

# Keys are shortcode names *without* surrounding brackets.  Chinese aliases are
# shared by Weibo / WeChat / Douyin / Bilibili / QQ; Xiaohongshu codes add a
# trailing ``R``/``H`` which :func:`lookup_emoji` strips before retrying.
EMOJI_ALIASES: dict[str, str] = {
    # --- faces / moods -------------------------------------------------
    "微笑": "🙂",
    "呵呵": "🙂",
    "开心": "😄",
    "大笑": "😆",
    "哈哈": "😆",
    "嘻嘻": "😁",
    "笑": "😄",
    "笑哭": "😂",
    "哭笑不得": "😂",
    "破涕为笑": "😂",
    "允悲": "😅",
    "苦笑": "😅",
    "尴尬": "😅",
    "黑线": "😅",
    "汗": "😓",
    "流汗": "😓",
    "冷汗": "😓",
    "擦汗": "😅",
    "汗颜": "😓",
    "捂脸": "🤦",
    "偷笑": "🤭",
    "坏笑": "😏",
    "阴险": "😏",
    "奸笑": "😏",
    "斜眼": "😏",
    "邪笑": "😏",
    "悠闲": "😏",
    "得意": "😎",
    "酷": "😎",
    "墨镜": "😎",
    "色": "😍",
    "色色": "😍",
    "花痴": "😍",
    "喜欢": "😍",
    "可爱": "😊",
    "害羞": "☺️",
    "羞涩": "☺️",
    "羞": "☺️",
    "萌萌哒": "🥰",
    "爱你": "🥰",
    "喜欢喜欢": "🥰",
    "亲亲": "😘",
    "飞吻": "😘",
    "kiss": "😘",
    "献吻": "😘",
    "调皮": "😜",
    "吐舌": "😛",
    "吐舌头": "😛",
    "鬼脸": "😜",
    "眨眼": "😉",
    "勾引": "😉",
    "可怜": "🥺",
    "委屈": "🥺",
    "快哭了": "😢",
    "泪": "😢",
    "流泪": "😢",
    "悲伤": "😢",
    "伤心": "💔",
    "哭": "😭",
    "大哭": "😭",
    "泪奔": "😭",
    "泪崩": "😭",
    "哭惹": "😭",
    "抽泣": "😢",
    "捂嘴哭": "😭",
    "完啦": "😭",
    "笑哭了": "😂",
    "尬住": "😅",
    "呃": "😅",
    "扶额": "🤦",
    "好喜欢": "🥰",
    "超喜欢": "🥰",
    "心心眼": "😍",
    "亲一个": "😘",
    "苦涩": "😭",
    "衰": "😢",
    "怒": "😠",
    "生气": "😠",
    "发怒": "😡",
    "怒骂": "🤬",
    "咒骂": "🤬",
    "抓狂": "😫",
    "折磨": "😩",
    "扶墙": "😩",
    "无语": "😑",
    "抠鼻": "😑",
    "白眼": "🙄",
    "翻白眼": "🙄",
    "鄙视": "😒",
    "嫌弃": "😒",
    "撇嘴": "😒",
    "失望": "😞",
    "难过": "😞",
    "不高兴": "☹️",
    "委屈巴巴": "🥺",
    "叹气": "😮‍💨",
    "困": "😴",
    "睡": "😴",
    "睡觉": "😴",
    "哈欠": "🥱",
    "晕": "😵",
    "发呆": "😳",
    "惊讶": "😲",
    "吃瓜": "🍉",
    "吃惊": "😲",
    "哇": "😲",
    "震惊": "😱",
    "惊恐": "😱",
    "吓": "😱",
    "害怕": "😨",
    "怕": "😨",
    "冷": "🥶",
    "发抖": "🥶",
    "吐": "🤮",
    "馋": "🤤",
    "馋嘴": "🤤",
    "舔屏": "🤤",
    "吧唧": "😋",
    "饥饿": "😋",
    "好吃": "😋",
    "思考": "🤔",
    "疑问": "❓️",
    "问号": "❓️",
    "what": "❓️",
    "黑人问号": "❓️",
    "黑薯问号": "❓️",
    "灵光一闪": "💡",
    "灵机一动": "💡",
    "哼": "😤",
    "傲慢": "😤",
    "左哼哼": "😤",
    "右哼哼": "😤",
    "怄火": "😤",
    "闭眼": "😌",
    "闭嘴": "🤐",
    "憨笑": "😄",
    "开心心": "😄",
    "嘿哈": "😆",
    "激动": "🤩",
    "星星眼": "🤩",
    "黄金薯": "🌟",
    "吃糖": "🍬",
    "呵呵哒": "🙂",
    "Emm": "🤔",
    "emm": "🤔",
    # --- hands / gestures ----------------------------------------------
    "赞": "👍",
    "点赞": "👍",
    "赞赞": "👍",
    "强": "👍",
    "棒": "👍",
    "厉害": "👍",
    "绝": "👍",
    "good": "👍",
    "666": "👍",
    "弱": "👎",
    "踩": "👎",
    "差劲": "👎",
    "鼓掌": "👏",
    "拍手": "👏",
    "妙啊": "👏",
    "握手": "🤝",
    "好的": "👌",
    "ok": "👌",
    "OK": "👌",
    "okay": "👌",
    "耶": "✌️",
    "胜利": "✌️",
    "剪刀手": "✌️",
    "拳头": "👊",
    "加油": "💪",
    "奋斗": "💪",
    "给力": "💪",
    "上": "💪",
    "抱拳": "🙏",
    "作揖": "🙏",
    "谢谢": "🙏",
    "感谢": "🙏",
    "合十": "🙏",
    "瑞斯拜": "🙏",
    "抱抱": "🤗",
    "拥抱": "🤗",
    "比心": "🫰",
    "支持": "👍",
    "no": "🙅",
    "NO": "🙅",
    "拒绝": "🙅",
    "不行": "🙅",
    "摊手": "🤷",
    "跪了": "🧎",
    "磕头": "🙇",
    "敬礼": "🫡",
    "投降": "🏳️",
    "举手": "🙋",
    "回头": "↩️",
    "再见": "👋",
    "挥手": "👋",
    "自拍": "🤳",
    "拍立得": "📸",
    "买爆": "🛒",
    # --- hearts / symbols ----------------------------------------------
    "爱心": "❤️",
    "红心": "❤️",
    "心": "❤️",
    "红色心形": "❤️",
    "黄色心形": "💛",
    "绿色心形": "💚",
    "蓝色心形": "💙",
    "紫色心形": "💜",
    "心碎": "💔",
    "裂开": "💔",
    "爱情": "💑",
    "示爱": "😘",
    "送心": "💝",
    "两颗心": "💕",
    "星星": "🌟",
    "星": "⭐️",
    "闪光": "✨️",
    "氛围感": "✨️",
    "火": "🔥",
    "爆炸": "💥",
    "炸弹": "💣",
    "礼物": "🎁",
    "蛋糕": "🎂",
    "蜡烛": "🕯️",
    "红包": "🧧",
    "钱": "💰",
    "钱袋": "💰",
    "福": "🧧",
    "发财": "💰",
    "庆祝": "🎉",
    "派对": "🎉",
    "爆竹": "🧨",
    "鞭炮": "🧨",
    "烟花": "🎆",
    "气球": "🎈",
    "礼花": "🎊",
    "啤酒": "🍺",
    "干杯": "🍻",
    "咖啡": "☕️",
    "奶茶": "🧋",
    "喝奶茶": "🧋",
    "西瓜": "🍉",
    "蛋糕块": "🍰",
    "饭": "🍚",
    # --- nature / animals / objects ------------------------------------
    "玫瑰": "🌹",
    "鲜花": "💐",
    "花": "🌸",
    "樱花": "🌸",
    "郁金香": "🌷",
    "凋谢": "🥀",
    "向日葵": "🌻",
    "太阳": "☀️",
    "月亮": "🌙",
    "晚安": "🌙",
    "新月": "🌙",
    "满月": "🌕",
    "彩虹": "🌈",
    "雨": "🌧️",
    "雪": "❄️",
    "闪电": "⚡️",
    "风": "🌬️",
    "doge": "🐶",
    "Doge": "🐶",
    "狗头": "🐶",
    "狗": "🐶",
    "旺柴": "🐶",
    "二哈": "🐕",
    "喵": "🐱",
    "喵喵": "🐱",
    "猫": "🐱",
    "猪头": "🐷",
    "猪": "🐷",
    "牛": "🐮",
    "熊猫": "🐼",
    "兔子": "🐰",
    "老虎": "🐯",
    "虎": "🐯",
    "鸡": "🐔",
    "鱼": "🐟",
    "海豚": "🐬",
    "蜜蜂": "🐝",
    "蝴蝶": "🦋",
    "乌龟": "🐢",
    "蜗牛": "🐌",
    "瓢虫": "🐞",
    "便便": "💩",
    "大便": "💩",
    "骷髅": "💀",
    "草": "🌿",
    "种草": "🌱",
    "拔草": "🌿",
    "树": "🌳",
    "四叶草": "🍀",
    "书": "📚",
    "笔": "✏️",
    "药": "💊",
    "刀": "🔪",
    "菜刀": "🔪",
    "辣椒": "🌶️",
    "黄瓜": "🥒",
    "葡萄": "🍇",
    "草莓": "🍓",
    "桃子": "🍑",
    "红薯": "🍠",
    "栗子": "🌰",
    "糖": "🍬",
    "candy": "🍬",
    "足球": "⚽️",
    "篮球": "🏀",
    "乒乓": "🏓",
    # --- lifestyle / Xiaohongshu objects ------------------------------
    "红书": "📕",
    "ootd": "👗",
    "OOTD": "👗",
    "购物车": "🛒",
    "清单": "📋",
    "电影": "🎬",
    "拍立得相机": "📸",
    "薯券": "🎟️",
    "优惠券": "🎟️",
    "探店": "🏪",
    "同款": "🛍️",
    "打卡": "📍",
    "开箱": "📦",
    "私信": "✉️",
    "请文明": "🤝",
    "请友好": "🌈",
    "学生党": "🎓",
    "集美": "👭",
    "仙女": "🧚",
    "看": "👀",
    "暗中观察": "👀",
    "放大镜": "🔍",
    "露营": "🏕️",
    "天幕": "⛺️",
    "折叠椅": "🪑",
    "营地车": "🛒",
    "露营灯": "🏮",
    "渔夫帽": "👒",
    "登山鞋": "🥾",
    "背包": "🎒",
    "马甲": "🦺",
    "骑行服": "🚴",
    "手套": "🧤",
    "头盔": "⛑️",
    "风镜": "🥽",
    "公路车": "🚴",
    "折叠车": "🚲",
    "飞盘": "🥏",
    "冲浪板": "🏄",
    "双翘滑板": "🛹",
    "陆冲板": "🛹",
    "长板": "🛹",
    "蹲后续": "⏳️",
    "扯脸": "🥴",
    "石化": "🗿",
    "吐舌脸": "😛",
    "皱眉": "😟",
    "卡式炉": "🔥",
    "向右": "➡️",
    "飞机": "✈️",
    "生日蛋糕": "🎂",
    "发": "💰",
    # --- Tieba / Coolapk #(name) / NGA [s:ac:name] ---------------------
    "滑稽": "😏",
    "喷": "😤",
    "笑眼": "😊",
    "乖": "🥺",
    "泪奔": "😭",
    "大滑稽": "🤪",
    "你懂的": "🤫",
    "阴险笑": "😏",
    "喝茶": "🍵",
    "茶": "🍵",
    "花痴脸": "😍",
    "心": "❤️",
    "赞同": "👍",
    "goodjob": "👍",
    "s:ac:哭笑": "😂",
    "s:ac:汗": "😅",
    "s:ac:茶": "🍵",
    "s:ac:怕": "😨",
    "s:ac:哼": "😤",
    "s:ac:白眼": "🙄",
    "s:ac:喷": "😤",
    "s:ac:花痴": "😍",
    "s:ac:心": "❤️",
    "s:ac:赞同": "👍",
    "s:ac:反对": "👎",
    "s:ac:无语": "😑",
    "s:ac:哭": "😭",
    "s:ac:惊": "😲",
    "s:ac:怒": "😡",
    "s:ac:囧": "😅",
    "s:ac:瞎": "🙈",
    "s:ac:羞": "😊",
    "s:ac:冷": "🥶",
    "s:ac:doge": "🐶",
    "s:ac:goodjob": "👍",
    "s:ac:上": "💪",
    "s:ac:中枪": "🤕",
    "s:ac:擦汗": "😓",
    "s:ac:邪笑": "😏",
    "s:ac:偷笑": "🤭",
    "s:ac:闪光": "✨️",
    "s:ac:喘": "😮‍💨",
    "s:ac:汗颜": "😓",
    "s:ac:委屈": "🥺",
    "s:ac:抓狂": "😫",
    "s:ac:叹气": "😮‍💨",
    "s:ac:吃瓜": "🍉",
    "s:ac:加油": "💪",
    "s:ac:抱拳": "🙏",
    "s:ac:微笑": "🙂",
    "s:ac:大笑": "😆",
    "s:ac:偷笑2": "🤭",
    "ac:哭笑": "😂",
    # QQ / WeChat built-in face names
    "惊讶": "😲",
    "色": "😍",
    "流泪": "😢",
    "闭嘴": "🤐",
    "大哭": "😭",
    "发怒": "😡",
    "呲牙": "😁",
    "难过": "😞",
    "抓狂": "😫",
    "偷笑": "🤭",
    "可爱": "😊",
    "饥饿": "😋",
    "流汗": "😓",
    "憨笑": "😄",
    "悠闲": "😏",
    "奋斗": "💪",
    "疑问": "❓️",
    "嘘": "🤫",
    "衰": "😢",
    "敲打": "🔨",
    "发抖": "🥶",
    "爱情": "💑",
    "蛋糕": "🎂",
    "足球": "⚽️",
    "便便": "💩",
    "咖啡": "☕️",
    "饭": "🍚",
    "凋谢": "🥀",
    "啤酒": "🍺",
    "篮球": "🏀",
    "乒乓": "🏓",
    "示爱": "😘",
    "拥抱": "🤗",
    "差劲": "👎",
    "转圈": "💫",
    "跳绳": "🪢",
    "乱舞": "🕺",
    "激动": "🤩",
    "左太极": "☯️",
    "右太极": "☯️",
    "让我看看": "👀",
    "社会社会": "😎",
    "哇": "😲",
    "好的": "👌",
    "Emm": "🤔",
    "旺柴": "🐶",
    "苦涩": "😭",
    "裂开": "💔",
    "合十": "🙏",
    "666": "👍",
    "NO": "🙅",
    "OK": "👌",
    "猪头": "🐷",
    "菜刀": "🔪",
    "西瓜": "🍉",
    "爱心": "❤️",
    "示爱": "😘",
    "玫瑰": "🌹",
    "礼物": "🎁",
    "太阳": "☀️",
    "月亮": "🌙",
    "赞": "👍",
    "踩": "👎",
    "握手": "🤝",
    "胜利": "✌️",
    "飞吻": "😘",
    "怄火": "😤",
    "鼓掌": "👏",
    "坏笑": "😏",
    "哈欠": "🥱",
    "鄙视": "😒",
    "委屈": "🥺",
    "快哭了": "😢",
    "阴险": "😏",
    "亲亲": "😘",
    "可怜": "🥺",
    "示爱": "😘",
    "抱拳": "🙏",
    "勾引": "😉",
    "拳头": "👊",
    "爱你": "🥰",
    "转圈": "💫",
    "磕头": "🙇",
    "回头": "↩️",
    "投降": "🏳️",
    "激动": "🤩",
    "乱舞": "🕺",
    "献吻": "😘",
    # --- Weibo / Bilibili / Douyin common aliases ----------------------
    "喜极而泣": "🥲",
    "辣眼睛": "🙈",
    "怪我咯": "🤷",
    "太开心": "😄",
    "挤眼": "😉",
    "傻瓜": "🤪",
    "打脸": "🤕",
    "笑cry": "😂",
    "挖鼻": "😑",
    "费解": "😕",
    "抱一抱": "🤗",
    "给你小心心": "💝",
    "好爱哦": "🥰",
    "中国赞": "👍",
    "围观": "👀",
    "泣不成声": "😭",
    "看": "👀",
    "灵机一动": "💡",
    "摸头": "🤗",
    "摸头杀": "🤗",
    "开心到飞起": "🤸",
    "打call": "👍",
    "大拇指": "👍",
    "叹号": "❗️",
    "感叹号": "❗️",
    "热词系列_好活": "👍",
    "热词系列_妙啊": "👏",
    "热词系列_三连": "👍",
    "热词系列_知识增加": "🧠",
    "热词系列_可以": "👌",
    "热词系列_有道理": "💡",
    "热词系列_燃起来了": "🔥",
    "热词系列_破防了": "💔",
    "热词系列_泪目": "😭",
    "热词系列_打卡": "📍",
    "热词系列_爱了爱了": "😍",
    "热词系列_awsl": "😍",
    "热词系列_真香": "😋",
    "热词系列_秀": "😎",
    "热词系列_稳": "👌",
    "热词系列_不愧是你": "👏",
    "热词系列_好耶": "🥳",
    "2233娘_大笑": "😆",
    "2233娘_卖萌": "🥺",
    "2233娘_吃惊": "😲",
    "2233娘_无语": "😑",
    "2233娘_疑问": "❓️",
    "2233娘_委屈": "🥺",
    "2233娘_赞": "👍",
    "小电视_笑": "😄",
    "小电视_哭泣": "😭",
    "小电视_赞": "👍",
    "小电视_吃惊": "😲",
    "小电视_无语": "😑",
    "小电视_害羞": "😊",
    # --- Bilibili shortcode aliases (Unicode fallback) ---------------------
    "歪嘴": "😏",
    "嗑瓜子": "🍉",
    "脱单doge": "🐶",
    "给心心": "❤️",
    "脸红": "😊",
    "哦呼": "😲",
    "酸了": "🍋",
    "惊喜": "🤩",
    "傲娇": "😤",
    "疼": "😖",
    # --- Xiaohongshu newer redclub / H-suffix aliases (plain-text fallback) ---
    "奋笔疾书": "✍️",
    "好家伙": "😲",
    "走起": "🚀",
    "尊嘟假嘟": "🤔",
    # --- Tieba official preset aliases (plain-text fallback) ---
    "期待": "😊",
    "没眼看": "🙈",
    "前面的别走": "🤗",
    "左捂脸": "🤦",
    "祈福": "🙏",
    "亲吻": "😘",
    "加油啊": "💪",
    # --- Douyin official shortcode aliases (Unicode fallback) ---------------
    "击掌": "🙌",
    "左上": "👆",
    "18禁": "🔞",
    "不看": "🙈",
    "囧": "🙄",
    "左边": "👈",
    "右边": "👉",
    "大金牙": "🦷",
    "生病": "😷",
    "恐惧": "😱",
    "愉快": "😄",
    "嘴唇": "👄",
    "胡瓜": "🥒",
    "我想静静": "😑",
    "听歌": "🎧",
    "绝望的凝视": "😞",
    "熊吉": "🐻",
    "黑脸": "🌚",
    "红脸": "😳",
    "尬笑": "😅",
    "做鬼脸": "😜",
    "吐彩虹": "🌈",
    "强壮": "💪",
    "碰拳": "🤛",
    "黄脸干杯": "🍻",
    "黄脸祈祷": "🙏",
    "抱抱你": "🤗",
    "求抱抱": "🤗",
    "尴尬流汗": "😓",
    "无语流汗": "😓",
    "哭哭": "😭",
    "吐舌小狗": "🐶",
    "爱心手": "🫶",
    "一起加油": "💪",
    "冷漠": "😐",
    "好开心": "😄",
    "不是吧": "😲",
    "鞠躬": "🙇",
    "一头乱麻": "🤯",
    "噢买尬": "🫤",
    "精选": "⭐",
    "愤怒": "😡",
    "okk": "🆗",
    "V5": "✌️",
    "给跪了": "🧎",
    "雪花": "❄️",
    "圣诞树": "🎄",
    "平安果": "🍎",
    "圣诞帽": "🎅",
    "糖果": "🍬",
    "糖葫芦": "🍡",
    "巧克力": "🍫",
    "戒指": "💍",
    "棒棒糖": "🍭",
    "粽子": "🍙",
    "热化了": "🫠",
    "懵": "😵",
    "送花": "💐",
    "贴贴": "🥰",
    "干饭人": "🍚",
    "栓Q": "😅",
    "加鸡腿": "🍗",
    "蕉绿": "🍌",
    "扎心": "💔",
    "握爪": "🐾",
    "柴犬": "🐕",
    "眼含热泪": "🥹",
    "敢怒不敢言": "😠",
    "撒花": "🎉",
    "鞭炮": "🧨",
    "烟花": "🎆",
    "星星眼": "🤩",
}

# ASCII aliases are matched case-insensitively; Chinese names stay exact.
_ASCII_EMOJI: dict[str, str] = {
    key.lower(): value for key, value in EMOJI_ALIASES.items() if key.isascii()
}
# Official Xiaohongshu inline emoji images (shortcode -> CDN PNG).
# Extracted from the xiaohongshu.com web bundle's emoji map so cards show
# the real platform artwork instead of a look-alike Unicode emoji.
XHS_EMOJI_IMAGES: dict[str, str] = {
    "[微笑R]": "https://picasso-static.xiaohongshu.com/fe-platform/6ae82231880cc1f1961709f0870d75c9fda9117e.png",
    "[害羞R]": "https://picasso-static.xiaohongshu.com/fe-platform/b3e24005247a1af7081e545f32d81ce4d46ceca4.png",
    "[失望R]": "https://picasso-static.xiaohongshu.com/fe-platform/274d668da630d35a120e8e2f6f4c6f92e564c310.png",
    "[汗颜R]": "https://picasso-static.xiaohongshu.com/fe-platform/a3792d9dfe45d2d5fe508fd6a76c071094478f07.png",
    "[哇R]": "https://picasso-static.xiaohongshu.com/fe-platform/4bf9381c930ba0769a15f6acb3ccc2b4339a0fe3.png",
    "[喝奶茶R]": "https://picasso-static.xiaohongshu.com/fe-platform/183e8a8fa3f3bae442e4a85c42bd0ab46156bb57.png",
    "[自拍R]": "https://picasso-static.xiaohongshu.com/fe-platform/c53a77c2b4c87094120e4b31074475bf159d2cf0.png",
    "[偷笑R]": "https://picasso-static.xiaohongshu.com/fe-platform/0e549ce3e730b934cd54dc64626c430594cd23ec.png",
    "[飞吻R]": "https://picasso-static.xiaohongshu.com/fe-platform/b0621834bba2ec0b8261d192403e888aa95e4521.png",
    "[石化R]": "https://picasso-static.xiaohongshu.com/fe-platform/6dd6a2465801fc620967ed968cf051eadaf3644d.png",
    "[笑哭R]": "https://picasso-static.xiaohongshu.com/fe-platform/eba2fc6cf81cc80f26a9c94c8fea0b0b50e92427.png",
    "[赞R]": "https://picasso-static.xiaohongshu.com/fe-platform/3d2764c92f61959bece9598fc02742653ff7d286.png",
    "[暗中观察R]": "https://picasso-static.xiaohongshu.com/fe-platform/8c0039f06846f50a569a3f47785d672c92fea808.png",
    "[买爆R]": "https://picasso-static.xiaohongshu.com/fe-platform/8e050cfccdcaed5aa5b782cc7fe5b2a6d22b811a.png",
    "[大笑R]": "https://picasso-static.xiaohongshu.com/fe-platform/c80b00b248813330c081eeb2f11a38506e88100b.png",
    "[色色R]": "https://picasso-static.xiaohongshu.com/fe-platform/eecb2c239e376fe66f282a3ae3eefa12efb5961e.png",
    "[生气R]": "https://picasso-static.xiaohongshu.com/fe-platform/d756269a0b362c89a74cb189489a97744c9232f5.png",
    "[哭惹R]": "https://picasso-static.xiaohongshu.com/fe-platform/e69746a30a0362ccd1eccde8571866f0225c58f2.png",
    "[萌萌哒R]": "https://picasso-static.xiaohongshu.com/fe-platform/42f30cb59e9b8230ba0b6202e2dab23717a91af0.png",
    "[斜眼R]": "https://picasso-static.xiaohongshu.com/fe-platform/4d0295283b67bf0513fcfef07ec4a57d0ebfda91.png",
    "[可怜R]": "https://picasso-static.xiaohongshu.com/fe-platform/ebc690ef847746c3259e9d7492a1563920a4d26f.png",
    "[鄙视R]": "https://picasso-static.xiaohongshu.com/fe-platform/99dc85d9a79d09352a6e876e0af65241fb05efab.png",
    "[皱眉R]": "https://picasso-static.xiaohongshu.com/fe-platform/b38cd520632fe0ce51379fb2df743baa67f09f3d.png",
    "[抓狂R]": "https://picasso-static.xiaohongshu.com/fe-platform/18670d01d153c42a3e547ca89f8ac40e7bf4ae8e.png",
    "[捂脸R]": "https://picasso-static.xiaohongshu.com/fe-platform/9fdeb5b943fc0ac1d867b65b478dbca6732b2394.png",
    "[派对R]": "https://picasso-static.xiaohongshu.com/fe-platform/ed1ef2cb6cd8e3a48ff3b752b01317bb4e0d0cac.png",
    "[吧唧R]": "https://picasso-static.xiaohongshu.com/fe-platform/f3daf7ec77dd0722065e451cf015c3c2f97f7904.png",
    "[惊恐R]": "https://picasso-static.xiaohongshu.com/fe-platform/da18c61d523830bb9822a4c8b6cd8e2e1f1fbf7d.png",
    "[抠鼻R]": "https://picasso-static.xiaohongshu.com/fe-platform/b55e0508dcfc5449269d0b524578fdc10999810c.png",
    "[再见R]": "https://picasso-static.xiaohongshu.com/fe-platform/53d7029df310ccdbb67587018fbc3747fab823fc.png",
    "[叹气R]": "https://picasso-static.xiaohongshu.com/fe-platform/a5a07ebdeb0ac0f208f0ef428f66ba5f1f7eaef4.png",
    "[睡觉R]": "https://picasso-static.xiaohongshu.com/fe-platform/dfb2c7f84e6042435f2cc6663e6b63cf0ca246b4.png",
    "[得意R]": "https://picasso-static.xiaohongshu.com/fe-platform/f30923a7b86fe8ca74819acf152a51c6e5e02fdb.png",
    "[吃瓜R]": "https://picasso-static.xiaohongshu.com/fe-platform/0330af4d8b15e80c629eb9cbb158cc7522c82583.png",
    "[扶墙R]": "https://picasso-static.xiaohongshu.com/fe-platform/0e12d96d712f3839c218f2dedf7b6821e78a8e3a.png",
    "[黑薯问号R]": "https://picasso-static.xiaohongshu.com/fe-platform/a72932f04f2e89d3839547762a2037d218c62b31.png",
    "[黄金薯R]": "https://picasso-static.xiaohongshu.com/fe-platform/79efc4110f6dec2deac59573f94a64b7e9cfdae4.png",
    "[吐舌头H]": "https://picasso-static.xiaohongshu.com/fe-platform/5aa0b2c07643a215a88f2f805ae2ced7dd150ee6.png",
    "[扯脸H]": "https://picasso-static.xiaohongshu.com/fe-platform/229221a73144192a7b7c3e949853f550a5ef24a4.png",
    "[doge]": "https://picasso-static.xiaohongshu.com/fe-platform/16a941439d3f2fc3c23ece4128e7c90c38cf6a87.png",
    "[惊吓H]": "https://picasso-static.xiaohongshu.com/fe-platform/da18c61d523830bb9822a4c8b6cd8e2e1f1fbf7d.png",
}
_XHS_PLATFORM_HINTS = ("小红书", "xiaohongshu", "rednote", "xhs")

# Platforms whose inline emoji artwork is discovered at parse time (the API
# response carries each shortcode's own image URL).  Tokens are namespaced to
# the platform (``[bili:doge]``) so identical names never collide with another
# platform's artwork in the bitmap cache.
PLATFORM_EMOJI_PREFIX: dict[str, str] = {
    "哔哩哔哩": "bili",
    "bilibili": "bili",
    "B站": "bili",
    "AcFun": "acfun",
    "微博": "weibo",
    "酷安": "cool",
    "coolapk": "cool",
    "贴吧": "tieba",
    "百度贴吧": "tieba",
    "tieba": "tieba",
}
_OFFICIAL_EMOJI_URLS: dict[str, str] = {}
_OFFICIAL_EMOJI_LOCK = threading.Lock()
_MAX_SHORTCODE_NAME = 34

# Bundled Coolapk emoji artwork (official app PNGs, ``assets/coolapk_emoji``).
# Tokens are namespaced as ``[cool:流汗滑稽]`` and resolve to local files via
# the ``asset://coolapk_emoji/<name>.png`` pseudo URL handled by emoji_assets.
_COOLAPK_BUNDLED_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "coolapk_emoji"
)
_COOLAPK_BUNDLED_NAMES: set[str] = set()
_COOLAPK_BUNDLED_LOADED = False
_COOLAPK_ASSET_SCHEME = "asset://coolapk_emoji/"
COOLAPK_EMOJI_ASSET_PREFIX = _COOLAPK_ASSET_SCHEME

# Bundled Bilibili emoji artwork (96px RGBA PNG).
# Tokens use the existing ``[bili:<shortcode>]`` namespace, so API-provided
# image URLs still win when present and cached remote emoji keep working.
_BILIBILI_BUNDLED_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "bilibili_emoji"
)
_BILIBILI_BUNDLED_MAP: dict[str, str] | None = None
_BILIBILI_BUNDLED_LOCK = threading.Lock()
_BILIBILI_ASSET_SCHEME = "asset://bilibili_emoji/"


def _bilibili_bundled_map() -> dict[str, str]:
    """Shortcode name -> bundled PNG filename (case-insensitive lookup)."""
    global _BILIBILI_BUNDLED_MAP
    if _BILIBILI_BUNDLED_MAP is not None:
        return _BILIBILI_BUNDLED_MAP
    mapping: dict[str, str] = {}
    try:
        data = json.loads(
            (_BILIBILI_BUNDLED_DIR / "index.json").read_text(encoding="utf-8")
        )
        if isinstance(data, dict):
            for name, filename in data.items():
                key = str(name or "").strip()
                value = str(filename or "").strip()
                if key and value and "/" not in value and ".." not in value:
                    mapping[key] = value
    except Exception:
        mapping = {}
    with _BILIBILI_BUNDLED_LOCK:
        _BILIBILI_BUNDLED_MAP = mapping
    return mapping


def bilibili_bundled_name(name: str) -> str | None:
    """Canonical bundled shortcode name for ``name`` (e.g. ``ok`` -> ``OK``)."""
    value = str(name or "").strip().strip("[]").strip()
    if not value:
        return None
    mapping = _bilibili_bundled_map()
    if value in mapping:
        return value
    low = value.lower()
    for key in mapping:
        if key.lower() == low:
            return key
    return None


def bilibili_bundled_file(name: str) -> str | None:
    canonical = bilibili_bundled_name(name)
    if canonical is None:
        return None
    return _bilibili_bundled_map().get(canonical)


def bilibili_emoji_names() -> set[str]:
    """Shortcodes of the bundled Bilibili emoji artwork."""
    return set(_bilibili_bundled_map())


# Bundled Xiaohongshu official emoji artwork extracted from the Android APK
# (``assets/xhs_emoji``, 185 shortcodes -> 166 RGBA PNGs).  Covers the newer
# redclub cat/dog pack (``[泪崩R]`` …) that is missing from the public web
# bundle, so cards no longer fall back to Unicode or download from CDN.
_XHS_BUNDLED_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "xhs_emoji"
)
_XHS_BUNDLED_MAP: dict[str, str] | None = None
_XHS_BUNDLED_LOCK = threading.Lock()
_XHS_ASSET_SCHEME = "asset://xhs_emoji/"
XHS_EMOJI_ASSET_PREFIX = _XHS_ASSET_SCHEME


def _xhs_bundled_map() -> dict[str, str]:
    """Bracketed shortcode (``[泪崩R]``) -> bundled PNG filename."""
    global _XHS_BUNDLED_MAP
    if _XHS_BUNDLED_MAP is not None:
        return _XHS_BUNDLED_MAP
    mapping: dict[str, str] = {}
    try:
        data = json.loads(
            (_XHS_BUNDLED_DIR / "index.json").read_text(encoding="utf-8")
        )
        if isinstance(data, dict):
            for name, filename in data.items():
                key = str(name or "").strip()
                value = str(filename or "").strip()
                if (
                    key.startswith("[")
                    and key.endswith("]")
                    and value
                    and "/" not in value
                    and "\\" not in value
                    and ".." not in value
                ):
                    mapping[key] = value
    except Exception:
        mapping = {}
    with _XHS_BUNDLED_LOCK:
        _XHS_BUNDLED_MAP = mapping
    return mapping


def xhs_bundled_file(token: str) -> str | None:
    """Bundled PNG filename for a Xiaohongshu shortcode, else ``None``."""
    value = str(token or "").strip()
    if not value:
        return None
    if not (value.startswith("[") and value.endswith("]")):
        value = "[" + value.strip("[]") + "]"
    return _xhs_bundled_map().get(value)


def xhs_bundled_names() -> set[str]:
    """Shortcodes covered by the bundled Xiaohongshu official artwork."""
    return set(_xhs_bundled_map())


# Bundled Tieba official preset emoji artwork extracted from the Android APK
# (``assets/emotion/com.baidu.spswitch.emotion.preset.zip`` -> 32 shortcodes,
# ``assets/tieba_emoji``).  Tokens are namespaced as ``[tieba:滑稽]``.
_TIEBA_BUNDLED_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "tieba_emoji"
)
_TIEBA_BUNDLED_MAP: dict[str, str] | None = None
_TIEBA_BUNDLED_LOCK = threading.Lock()
_TIEBA_ASSET_SCHEME = "asset://tieba_emoji/"
TIEBA_EMOJI_ASSET_PREFIX = _TIEBA_ASSET_SCHEME


def _tieba_bundled_map() -> dict[str, str]:
    """Bare Tieba emoji name (``滑稽``) -> bundled PNG filename."""
    global _TIEBA_BUNDLED_MAP
    if _TIEBA_BUNDLED_MAP is not None:
        return _TIEBA_BUNDLED_MAP
    mapping: dict[str, str] = {}
    try:
        data = json.loads(
            (_TIEBA_BUNDLED_DIR / "index.json").read_text(encoding="utf-8")
        )
        if isinstance(data, dict):
            for name, filename in data.items():
                key = str(name or "").strip().strip("[]").strip()
                value = str(filename or "").strip()
                if (
                    key
                    and value
                    and "/" not in value
                    and "\\" not in value
                    and ".." not in value
                ):
                    mapping[key] = value
    except Exception:
        mapping = {}
    with _TIEBA_BUNDLED_LOCK:
        _TIEBA_BUNDLED_MAP = mapping
    return mapping


def tieba_bundled_name(token: str) -> str | None:
    """Bundled Tieba emoji name for a shortcode, else ``None``."""
    value = str(token or "").strip()
    if value.startswith("[tieba:") and value.endswith("]"):
        value = value[len("[tieba:"):-1]
    elif value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    value = value.strip()
    return value if value in _tieba_bundled_map() else None


def tieba_bundled_file(token: str) -> str | None:
    """Bundled PNG filename for a Tieba emoji name, else ``None``."""
    name = tieba_bundled_name(token)
    return _tieba_bundled_map().get(name) if name else None


def tieba_bundled_names() -> set[str]:
    """Bare names covered by the bundled Tieba official artwork."""
    return set(_tieba_bundled_map())

# Unicode fallbacks for Coolapk-only emoji names (plain-text channels /
# bitmap missing); existing shared aliases take precedence.
_COOLAPK_UNICODE: dict[str, str] = {
    "流汗滑稽": "😅", "变态滑稽": "😏", "打脸滑稽": "😅", "受虐滑稽": "😣",
    "墨镜滑稽": "😎", "斗鸡眼滑稽": "😵", "cos滑稽": "😏", "doge": "🐶",
    "二哈": "🐶", "二哈盯": "👀", "亲亲": "😘", "再见": "👋", "发怒": "😠",
    "可怜": "🥺", "吃瓜": "🍉", "喷": "😤", "嘿哈": "😆", "坏笑": "😏",
    "委屈": "🥺", "心碎": "💔", "惊讶": "😲", "托腮": "🤔", "抱拳": "🙏",
    "捂嘴笑": "🤭", "机智": "🤓", "流泪": "😭", "疑问": "❓", "菜刀": "🔪",
    "鄙视": "😒", "酷": "😎", "阴险": "😏", "白眼": "🙄", "发呆": "😳",
    "害羞": "😊", "汗": "😓", "呵呵": "😄", "黑线": "😑", "喝酒": "🍺",
    "欢呼": "🙌", "火把": "🔥", "可爱": "😊", "抠鼻": "😏", "玫瑰": "🌹",
    "喵喵": "🐱", "耐克嘴": "😄", "难过": "😞", "撇嘴": "😒", "强": "👍",
    "弱": "👎", "色": "😍", "吐舌": "😜", "微笑": "🙂", "捂脸": "🤦",
    "无奈": "😑", "无语": "😑", "笑哭": "😂", "笑眼": "😊", "耶": "✌️",
    "皱眉": "😣", "爱心": "❤️", "傲慢": "😤", "哈哈哈": "😂",
    "微微一笑": "😊", "我最美": "💁", "扑": "😵", "ok": "👌", "酷安": "😎",
    "绿帽": "🟢", "宽绿帽": "🟢", "绿药丸": "💊", "红药丸": "💊",
    "牛啤": "🍺", "牛逼": "👍", "吐血": "🤮", "喷血": "🤮", "呲牙": "😁",
    "龇牙": "😁", "睡觉": "😴", "睡": "😴", "瞌睡": "😴", "叼烟": "😗",
    "酷币": "🪙", "py交易": "🤝", "QQdoge": "🐶", "qqdoge": "🐶",
    "doge和吃": "🐶", "doge笑哭": "🐶", "doge原谅他": "🐶", "宽": "😅",
}


def _coolapk_bundled_names() -> set[str]:
    global _COOLAPK_BUNDLED_NAMES, _COOLAPK_BUNDLED_LOADED
    if _COOLAPK_BUNDLED_LOADED:
        return _COOLAPK_BUNDLED_NAMES
    names: set[str] = set()
    try:
        data = json.loads(
            (_COOLAPK_BUNDLED_DIR / "index.json").read_text(encoding="utf-8")
        )
        if isinstance(data, dict):
            for key in data:
                name = str(key or "").strip()
                if name and len(name) <= 20:
                    names.add(name)
    except Exception:
        names = set()
    _COOLAPK_BUNDLED_NAMES = names
    _COOLAPK_BUNDLED_LOADED = True
    return names


def is_coolapk_platform(platform: str) -> bool:
    return platform_emoji_prefix(platform) == "cool"


def coolapk_emoji_names() -> set[str]:
    """Names of Coolapk emojis shipped as bundled official bitmaps."""
    return set(_coolapk_bundled_names())


def platform_emoji_prefix(platform: str) -> str:
    name = str(platform or "").strip()
    if not name:
        return ""
    if name in PLATFORM_EMOJI_PREFIX:
        return PLATFORM_EMOJI_PREFIX[name]
    low = name.lower()
    for key, prefix in PLATFORM_EMOJI_PREFIX.items():
        if key.lower() in low or low in key.lower():
            return prefix
    return ""


def supports_official_emoji(platform: str) -> bool:
    """True when cards can show the platform's real emoji artwork."""
    return is_xhs_platform(platform) or bool(platform_emoji_prefix(platform))


def register_official_emoji(platform: str, name: str, url: str) -> str | None:
    """Register one platform emoji image; return its inline bitmap token.

    ``name`` is the platform shortcode with or without brackets (``[doge]`` /
    ``doge``); the returned token is ``[<prefix>:<name>]`` (e.g. ``[bili:doge]``)
    which survives text normalization and resolves to ``url`` when cards
    prefetch emoji bitmaps.
    """
    prefix = platform_emoji_prefix(platform)
    key = str(name or "").strip().strip("[]").strip()
    image_url = str(url or "").strip()
    if image_url.startswith("//"):
        image_url = "https:" + image_url
    if not prefix or not key or not image_url.startswith(("http://", "https://")):
        return None
    if len(key) > _MAX_SHORTCODE_NAME:
        return None
    token = f"[{prefix}:{key}]"
    with _OFFICIAL_EMOJI_LOCK:
        _OFFICIAL_EMOJI_URLS[token] = image_url
    return token


def registered_official_emoji_url(token: str) -> str | None:
    key = str(token or "")
    with _OFFICIAL_EMOJI_LOCK:
        url = _OFFICIAL_EMOJI_URLS.get(key)
    if url:
        return url
    if key.startswith("[cool:") and key.endswith("]"):
        name = key[len("[cool:"):-1]
        if name in _coolapk_bundled_names():
            return _COOLAPK_ASSET_SCHEME + name + ".png"
    if key.startswith("[bili:") and key.endswith("]"):
        name = key[len("[bili:"):-1]
        filename = bilibili_bundled_file(name)
        if filename:
            return _BILIBILI_ASSET_SCHEME + filename
    if key.startswith("[tieba:") and key.endswith("]"):
        name = key[len("[tieba:"):-1]
        filename = tieba_bundled_file(name)
        if filename:
            return _TIEBA_ASSET_SCHEME + filename
    return None


def clear_official_emoji_registry() -> None:
    """Drop runtime-registered platform emoji URLs (tests)."""
    with _OFFICIAL_EMOJI_LOCK:
        _OFFICIAL_EMOJI_URLS.clear()


def is_xhs_platform(platform: str) -> bool:
    name = str(platform or "").strip().lower()
    if not name:
        return False
    return any(hint in name for hint in _XHS_PLATFORM_HINTS)


def official_emoji_url(platform: str, token: str) -> str | None:
    """Return the platform's official emoji image URL for a shortcode token."""
    if not token:
        return None
    registered = registered_official_emoji_url(token)
    if registered:
        return registered
    if not is_xhs_platform(platform):
        return None
    key = str(token).strip()
    if not (key.startswith("[") and key.endswith("]")):
        key = f"[{key}]"
    filename = xhs_bundled_file(key)
    if filename:
        return _XHS_ASSET_SCHEME + filename
    return XHS_EMOJI_IMAGES.get(key)


def collect_official_emoji_tokens(texts: object, platform: str) -> list[str]:
    """Collect official emoji shortcodes (e.g. ``[笑哭R]`` / ``[bili:doge]``)."""
    xhs = is_xhs_platform(platform)
    if not xhs:
        with _OFFICIAL_EMOJI_LOCK:
            has_registered = bool(_OFFICIAL_EMOJI_URLS)
        if not has_registered and platform_emoji_prefix(platform) not in ("cool", "bili", "tieba"):
            return []
    found: list[str] = []
    seen: set[str] = set()
    bili = platform_emoji_prefix(platform) == "bili"
    tieba = platform_emoji_prefix(platform) == "tieba"
    for text in texts or []:  # type: ignore[union-attr]
        raw_text = str(text or "")
        for match in _BRACKET_TOKEN_RE.finditer(raw_text):
            token = match.group(0)
            inner = match.group(1)
            if bili:
                candidate = token
                if not token.startswith("[bili:"):
                    canonical = bilibili_bundled_name(inner)
                    if canonical:
                        candidate = f"[bili:{canonical}]"
                if candidate in seen:
                    continue
                if registered_official_emoji_url(candidate):
                    seen.add(candidate)
                    found.append(candidate)
                continue
            if tieba:
                candidate = token
                if not token.startswith("[tieba:"):
                    canonical = tieba_bundled_name(inner)
                    if canonical:
                        candidate = f"[tieba:{canonical}]"
                if candidate in seen:
                    continue
                if registered_official_emoji_url(candidate):
                    seen.add(candidate)
                    found.append(candidate)
                continue
            if token in seen:
                continue
            if xhs and (xhs_bundled_file(token) or token in XHS_EMOJI_IMAGES):
                seen.add(token)
                found.append(token)
            elif registered_official_emoji_url(token):
                seen.add(token)
                found.append(token)
        if tieba and "#(" in raw_text:
            for match in _COOLAPK_TOKEN_RE.finditer(raw_text):
                name = match.group(1)
                candidate = (
                    f"[tieba:{name}]" if name in tieba_bundled_names() else ""
                )
                if not candidate or candidate in seen:
                    continue
                if registered_official_emoji_url(candidate):
                    seen.add(candidate)
                    found.append(candidate)
    return found


# ---------------------------------------------------------------------------
# Apple-style emoji artwork
#
# Cards do not use the operating system's emoji font (Segoe UI Emoji on
# Windows looks different from what phone users see in the original post).
# Standard Unicode emoji are drawn with Apple-style PNGs from the
# ``emoji-datasource-apple`` image set, cached on disk by core.emoji_assets.
# ``assets/apple_emoji/index.json`` maps a normalized emoji sequence (lowercase
# hex code points without FE0F, e.g. ``2764`` for ❤️) to the image file stem.
# ---------------------------------------------------------------------------
APPLE_EMOJI_TOKEN_PREFIX = "apple:"
APPLE_EMOJI_CDN = (
    "https://cdn.jsdelivr.net/npm/emoji-datasource-apple@15.1.2/img/apple/64/{name}.png"
)
_APPLE_INDEX_PATH = (
    Path(__file__).resolve().parent.parent / "assets" / "apple_emoji" / "index.json"
)
_APPLE_INDEX: dict[str, str] | None = None
_APPLE_INDEX_LOCK = threading.Lock()
# Code point ranges that default to colourful emoji presentation.
_APPLE_EMOJI_RANGES: tuple[tuple[int, int], ...] = (
    (0x1F000, 0x1FAFF),
    (0x2300, 0x23FF),
    (0x2600, 0x27BF),
    (0x2B00, 0x2BFF),
)


def apple_emoji_index() -> dict[str, str]:
    """Load the normalized-codepoint -> image stem table (cached)."""
    global _APPLE_INDEX
    if _APPLE_INDEX is not None:
        return _APPLE_INDEX
    with _APPLE_INDEX_LOCK:
        if _APPLE_INDEX is None:
            index: dict[str, str] = {}
            try:
                data = json.loads(_APPLE_INDEX_PATH.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    index = {str(k): str(v) for k, v in data.items()}
            except Exception:
                index = {}
            _APPLE_INDEX = index
    return _APPLE_INDEX


def apple_emoji_key(cluster: str) -> str | None:
    """Return the normalized index key for an emoji cluster, else ``None``.

    Text-presentation symbols (©, ™, arrows without VS16) return ``None`` so
    ordinary typography is never turned into an emoji picture.
    """
    if not cluster:
        return None
    cps: list[int] = []
    has_vs16 = False
    for ch in cluster:
        cp = ord(ch)
        if cp == 0xFE0F:
            has_vs16 = True
            continue
        if cp == 0xFE0E:  # explicit text presentation
            return None
        cps.append(cp)
    if not cps:
        return None
    emoji_presentation = has_vs16 or 0x20E3 in cps or 0x200D in cps
    if not emoji_presentation:
        for cp in cps:
            for lo, hi in _APPLE_EMOJI_RANGES:
                if lo <= cp <= hi:
                    emoji_presentation = True
                    break
            if emoji_presentation:
                break
    if not emoji_presentation:
        return None
    return "-".join(f"{cp:04x}" for cp in cps)


def apple_emoji_token(cluster: str) -> str | None:
    """Return the inline bitmap token (``apple:1f602``) for an emoji cluster."""
    key = apple_emoji_key(cluster)
    if not key or key not in apple_emoji_index():
        return None
    return APPLE_EMOJI_TOKEN_PREFIX + key


def is_apple_emoji_token(token: str) -> bool:
    return str(token or "").startswith(APPLE_EMOJI_TOKEN_PREFIX)


def apple_emoji_url(token: str) -> str | None:
    """CDN URL of the Apple-style PNG for an ``apple:`` token."""
    if not is_apple_emoji_token(token):
        return None
    name = apple_emoji_index().get(str(token)[len(APPLE_EMOJI_TOKEN_PREFIX):])
    if not name:
        return None
    return APPLE_EMOJI_CDN.format(name=name)


def collect_apple_emoji_tokens(texts: object) -> list[str]:
    """Collect Apple emoji tokens used by ``texts`` (deduplicated, in order)."""
    try:
        from .text_layout import grapheme_clusters
    except Exception:  # pragma: no cover
        return []
    found: list[str] = []
    seen: set[str] = set()
    for text in texts or []:  # type: ignore[union-attr]
        value = str(text or "")
        if not value:
            continue
        for cluster in grapheme_clusters(value):
            token = apple_emoji_token(cluster)
            if token and token not in seen:
                seen.add(token)
                found.append(token)
    return found


_WECHAT_FACE_EMOJIS: tuple[str, ...] = (
    "🙂", "😒", "😍", "😳", "😎", "😭", "☺️", "🤐", "😴", "😭", "😅", "😡",
    "😜", "😁", "😲", "😞", "😎", "😓", "😫", "🤮", "🤭", "😊", "🙄", "😤",
    "😋", "😪", "😱", "😰", "😄", "😏", "💪", "🤬", "❓️", "🤫", "😵", "😩",
    "😢", "💀", "🔨", "👋", "😅", "😑", "👏", "😳", "😏", "😤", "😤", "🥱",
    "😒", "🥺", "😢", "😏", "😘", "😱", "🥺", "🔪", "🍉", "🍺", "🏀", "🏓",
    "☕️", "🍚", "🐷", "🌹", "🥀", "😘", "❤️", "💔", "🎂", "⚡️", "💣", "🔪",
    "⚽️", "🐞", "💩", "🌙", "☀️", "🎁", "🤗", "👍", "👎", "🤝", "✌️", "🙏",
    "😉", "👊", "👎", "🥰", "🙅", "👌", "💑", "😘", "🕺", "🥶", "😤", "💫",
    "🙇", "↩️", "🪢", "🏳️", "🤩", "🕺", "😘", "☯️", "☯️",
)

_BRACKET_TOKEN_RE = re.compile(r"\[([^\[\]\r\n]{1,40})\]")
_COOLAPK_TOKEN_RE = re.compile(r"#\(([^()\r\n]{1,20})\)")
_IMG_ALT_BRACKET_RE = re.compile(r"^\[([^\[\]\r\n]{1,40})\]$")
_CLASS_EMOJI_RE = re.compile(
    r"(?:^|[\s_-])(emoji|emojis|emoticon|emoticons|smiley|bde_smiley|emotion|"
    r"emote|js_emoji|face_icon|faceicon|emojione|emoji-font)(?:$|[\s_-])",
    re.I,
)
_EMOJI_URL_HINTS = (
    "face.t.sinajs.cn",
    "/bfs/emote/",
    "/emote/",
    "/emoticon",
    "/emotions/",
    "bde_smiley",
    "/tb/editor/images",
    "/mpres/htmledition/images/icon/emotion",
    "/emotion/",
    "image_emoticon",
    "res.wx.qq.com/",
)
_NON_EMOJI_ALTS = {
    "图片", "图", "照片", "截图", "附件", "image", "photo", "img", "picture", "gif",
}


def _lookup_emoji_name(key: str) -> str | None:
    hit = EMOJI_ALIASES.get(key)
    if hit:
        return hit
    hit = _ASCII_EMOJI.get(key.lower())
    if hit:
        return hit
    # Xiaohongshu appends an R / H suffix to nearly every emoji code.
    if len(key) > 1 and key[-1] in "RH":
        base = key[:-1]
        hit = EMOJI_ALIASES.get(base)
        if hit:
            return hit
        hit = _ASCII_EMOJI.get(base.lower())
        if hit:
            return hit
    hit = _COOLAPK_UNICODE.get(key)
    if hit:
        return hit
    low = key.lower()
    if low != key:
        hit = _COOLAPK_UNICODE.get(low)
        if hit:
            return hit
    return None


def lookup_emoji(name: str) -> str | None:
    """Return Unicode emoji for a platform shortcode name, or ``None``."""
    key = str(name or "").strip()
    if not key:
        return None
    hit = _lookup_emoji_name(key)
    if hit:
        return hit
    # Namespaced platform tokens such as ``bili:doge`` fall back to the bare
    # shortcode name when no artwork bitmap is available (plain-text channels).
    # Only known platform prefixes are stripped so codes like NGA's
    # ``s:ac:哭笑`` keep their own alias entries.
    if ":" in key:
        prefix, _, bare = key.partition(":")
        if prefix in PLATFORM_EMOJI_PREFIX.values() and bare.strip():
            return _lookup_emoji_name(bare.strip())
    return None


def normalize_emoji_text(
    text: str, platform: str = "", *, keep_official: bool | None = None
) -> str:
    """Normalize inline emoji shortcodes in text.

    * Xiaohongshu official shortcodes (``[笑哭R]`` …) are kept verbatim by
      default so card rendering can draw the platform's real emoji bitmap
      (:mod:`core.emoji_assets`); pass ``keep_official=False`` (or use
      :func:`plain_emoji_text`) for plain-text channels where only Unicode
      emoji can be shown.
    * Other known shortcodes map to standard Unicode emoji.
    * Unknown codes are preserved verbatim so the reader still sees that an
      emoji was there (instead of a hole in the sentence).
    """
    if not text:
        return text
    value = str(text)
    if "[" not in value and "#(" not in value:
        return value
    if keep_official is None:
        keep_official = supports_official_emoji(platform)
    xhs_platform = is_xhs_platform(platform)
    cool_platform = is_coolapk_platform(platform)
    bili_platform = platform_emoji_prefix(platform) == "bili"
    tieba_platform = platform_emoji_prefix(platform) == "tieba"
    cool_names = _coolapk_bundled_names() if cool_platform else set()
    if xhs_platform:
        # Xiaohongshu note payloads encode topics as ``#话题[话题]#``; the
        # ``[话题]#`` suffix is an app-internal marker, not display text.
        value = re.sub(r"\[话题\]#?", "", value)
        if "[" not in value and "#(" not in value:
            return value

    if "[" in value:
        def _bracket(match: re.Match[str]) -> str:
            raw = match.group(0)
            if keep_official and (
                (
                    xhs_platform
                    and (xhs_bundled_file(raw) or raw in XHS_EMOJI_IMAGES)
                )
                or registered_official_emoji_url(raw)
            ):
                return raw
            inner = match.group(1)
            # Bilibili shortcodes (``[笑哭]`` / ``[doge]``) use bundled
            # official PNGs when the API response did not provide an emote URL.
            if bili_platform and keep_official:
                canonical = bilibili_bundled_name(inner)
                if canonical:
                    return f"[bili:{canonical}]"
            # Tieba preset emoji (``[滑稽]`` / ``[微笑]``) use the 32 official
            # PNGs extracted from the Android APK preset package.
            if tieba_platform and keep_official:
                canonical = tieba_bundled_name(inner)
                if canonical:
                    return f"[tieba:{canonical}]"
            # Coolapk writes its emoji as ``[流汗滑稽]``; promote to the
            # namespaced bitmap token while the official asset is available.
            if cool_platform and keep_official and inner in cool_names:
                return f"[cool:{inner}]"
            mapped = lookup_emoji(inner)
            if mapped:
                return mapped
            if ":" in inner:
                prefix, _, bare = inner.partition(":")
                if prefix in PLATFORM_EMOJI_PREFIX.values() and bare.strip():
                    return f"[{bare.strip()}]"
            return raw

        value = _BRACKET_TOKEN_RE.sub(_bracket, value)
    if "#(" in value:
        def _coolapk(match: re.Match[str]) -> str:
            name = match.group(1)
            if tieba_platform and keep_official:
                canonical = tieba_bundled_name(name)
                if canonical:
                    return f"[tieba:{canonical}]"
            if cool_platform and keep_official and name in cool_names:
                return f"[cool:{name}]"
            mapped = lookup_emoji(name)
            return mapped if mapped else match.group(0)

        value = _COOLAPK_TOKEN_RE.sub(_coolapk, value)
    return value


def plain_emoji_text(text: str, platform: str = "") -> str:
    """Emoji conversion for plain-text output (chat summary, previews)."""
    return normalize_emoji_text(text, platform, keep_official=False)


def _is_emoji_marker(attrs: dict[str, str], url: str) -> bool:
    cls = str(attrs.get("class") or "")
    if cls and _CLASS_EMOJI_RE.search(cls):
        return True
    if str(attrs.get("data-bd-face") or "").strip():
        return True
    if str(attrs.get("data-emoji") or "").strip():
        return True
    low_url = str(url or "").lower()
    if low_url and any(hint in low_url for hint in _EMOJI_URL_HINTS):
        return True
    return False


def _wechat_face_from_url(url: str) -> str | None:
    low = str(url or "").lower()
    if "res.wx.qq.com" not in low and "/emotion/" not in low:
        return None
    match = re.search(r"/emotion/(\d+)\.(?:gif|png|jpg)", low)
    if not match:
        return None
    index = int(match.group(1))
    if 0 <= index < len(_WECHAT_FACE_EMOJIS):
        return _WECHAT_FACE_EMOJIS[index]
    return None


def _contains_emoji_char(text: str) -> bool:
    for ch in str(text or ""):
        cp = ord(ch)
        if 0x1F000 <= cp <= 0x1FAFF or cp in (0x2764, 0x2728, 0x2B50, 0x263A, 0x2639):
            return True
    return False


def _is_non_emoji_alt(value: str) -> bool:
    name = str(value or "").strip()
    match = _IMG_ALT_BRACKET_RE.fullmatch(name)
    if match:
        name = match.group(1).strip()
    return name.lower() in _NON_EMOJI_ALTS


def emoji_from_img(attrs: dict[str, str] | None, url: str = "") -> str | None:
    """Return replacement text when an ``<img>`` is an inline platform emoji.

    ``None`` means this is a normal content image (or sticker) that should be
    kept in the media list.
    """
    if not attrs and not url:
        return None
    attr = {str(k).lower(): str(v or "") for k, v in (attrs or {}).items()}
    alt = (attr.get("alt") or "").strip()
    title = (attr.get("title") or "").strip()
    data_emoji = (attr.get("data-emoji") or "").strip()
    data_face = (attr.get("data-bd-face") or "").strip()
    data_name = (attr.get("data-name") or "").strip()

    # 1) Explicit bracketed alt/title, e.g. Weibo/Bilibili ``alt="[哈哈]"``.
    if alt and not _is_non_emoji_alt(alt):
        alt_match = _IMG_ALT_BRACKET_RE.fullmatch(alt)
        if alt_match:
            token = alt_match.group(1)
            return lookup_emoji(token) or alt
        if len(alt) <= 16 and _contains_emoji_char(alt):
            return normalize_emoji_text(alt)
    if alt and _is_non_emoji_alt(alt) and not data_emoji and not data_face:
        return None
    if title and not _is_non_emoji_alt(title):
        title_match = _IMG_ALT_BRACKET_RE.fullmatch(title)
        if title_match:
            token = title_match.group(1)
            return lookup_emoji(token) or title

    marker = _is_emoji_marker(attr, url)
    if not marker:
        return None

    # 2) Marker images: prefer structured names, then URL/index mapping.
    for candidate in (data_emoji, data_face, data_name, alt, title):
        name = str(candidate or "").strip()
        if not name or _is_non_emoji_alt(name):
            continue
        bracket = _IMG_ALT_BRACKET_RE.fullmatch(name)
        token = bracket.group(1) if bracket else name
        mapped = lookup_emoji(token)
        if mapped:
            return mapped
        if bracket:
            return name
    wechat = _wechat_face_from_url(url)
    if wechat:
        return wechat
    # Try a readable name embedded in the URL's last path segment.
    try:
        basename = unquote(urlsplit(str(url or "")).path.rsplit("/", 1)[-1])
    except Exception:
        basename = ""
    stem = re.sub(r"\.[a-z0-9]{2,5}$", "", basename, flags=re.I)
    if stem:
        mapped = lookup_emoji(stem)
        if mapped:
            return mapped
    # Tieba / other proprietary image packs: keep a visible placeholder so the
    # sentence never collapses around a missing emoji.
    return "[表情]"


__all__ = [
    "APPLE_EMOJI_CDN",
    "APPLE_EMOJI_TOKEN_PREFIX",
    "COOLAPK_EMOJI_ASSET_PREFIX",
    "EMOJI_ALIASES",
    "PLATFORM_EMOJI_PREFIX",
    "TIEBA_EMOJI_ASSET_PREFIX",
    "XHS_EMOJI_ASSET_PREFIX",
    "XHS_EMOJI_IMAGES",
    "apple_emoji_index",
    "apple_emoji_key",
    "apple_emoji_token",
    "apple_emoji_url",
    "clear_official_emoji_registry",
    "collect_apple_emoji_tokens",
    "collect_official_emoji_tokens",
    "coolapk_emoji_names",
    "emoji_from_img",
    "is_apple_emoji_token",
    "is_coolapk_platform",
    "is_xhs_platform",
    "lookup_emoji",
    "normalize_emoji_text",
    "official_emoji_url",
    "plain_emoji_text",
    "platform_emoji_prefix",
    "register_official_emoji",
    "registered_official_emoji_url",
    "supports_official_emoji",
    "tieba_bundled_file",
    "tieba_bundled_name",
    "tieba_bundled_names",
    "xhs_bundled_file",
    "xhs_bundled_names",
]