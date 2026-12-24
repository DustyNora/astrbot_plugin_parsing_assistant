/* ==========================================================================
   Astrbot Plugin Parsing Assistant · WebUI controller
   - AstrBot official plugin view (restricted iframe) → window.AstrBotPluginView bridge
   - Standalone local_server.py / legacy direct route    → relative fetch()
   ========================================================================== */
(function () {
  "use strict";

  const BASE = new URL("./", location.href).pathname;
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const VIEW_META = {
    dashboard: { title: "总览", subtitle: "解析引擎与运行状态一览" },
    parse: { title: "解析", subtitle: "粘贴分享链接，立即获得作品信息与媒体" },
    platforms: { title: "平台", subtitle: "已收录平台、本地解析扩展与域名过滤" },
    settings: { title: "设置", subtitle: "解析引擎、本地扩展与缓存策略" },
  };

  const ENGINE_LABELS = {
    native: "内置引擎",
    api: "解析服务",
    unknown: "未知来源",
  };

  const FONT_PACK_TARGETS = {
    zh: {
      label: "中文字体",
      button: "一键安装中文字体",
      size: "约 66 MB",
      only: ["noto_sans_sc", "noto_serif_sc", "lxgw_wenkai", "zcool_kuaile"],
    },
    en: {
      label: "英文字体",
      button: "一键安装英文字体",
      size: "约 2 MB",
      only: ["inter", "poppins", "montserrat", "jetbrains_mono"],
    },
    all: { label: "完整包", button: "安装完整包", size: "约 68 MB", only: null },
  };

  const state = {
    bridge: null,
    bridgeContext: null,
    status: null,
    stats: null,
    platforms: null,
    platformFilter: "all",
    platformSearch: "",
    platformRenderFrame: 0,
    platformLoadSeq: 0,
    config: null,
    configSchemaSig: "",
    configSaveTimer: null,
    configSaving: false,
    configSaveFollowup: false,
    configRevision: 0,
    configSaveVersion: 0,
    configLoadSeq: 0,
    configFilterFrame: 0,
    configControls: null,
    configFieldMeta: null,
    configSections: null,
    settingsSection: "api",
    settingsCollapsed: [],
    settingsCollapsedInit: false,
    lastParse: null,
    loading: false,
    parseSeq: 0,
    env: null,
    envInstalling: "",
    envLog: null,
    statusLoadSeq: 0,
    statsLoadSeq: 0,
    envLoadSeq: 0,
    refreshing: false,
    cardPreviews: null,
    cardPreviewKey: "",
    cardPreviewSeq: 0,
    cardPreviewTimer: 0,
    cardPreviewError: "",
    fonts: null,
    fontsLoading: false,
    fontInstallBusy: "",
  };

  /* ---------------- settings metadata ---------------- */
  // 分组 / 文案 / 高级项均在前端声明：后端 schema 新增的字段会自动落入「更多选项」，
  // 不会因为配置项增加而挤乱主界面。
  const SETTINGS_SECTIONS_META = [
    {
      key: "api",
      title: "解析引擎",
      blurb: "配置解析引擎、可选解析服务与登录态",
      tabs: "引擎",
      subs: [
        { id: "engine", title: "解析引擎", desc: "解析方式与可选解析服务连接", keys: ["parser_engine", "base_url", "api_key"] },
        { id: "auth", title: "登录态与扩展", desc: "平台 Cookie、Nitter 回退实例等", keys: ["platform_cookies", "nitter_instances"] },
        { id: "pan", title: "网盘直链", desc: "蓝奏云等网盘直链解析", keys: ["pan_enabled"] },
        { id: "network", title: "网络与超时", desc: "代理、服务超时与健康检查", keys: ["timeout", "proxy", "health_check"] },
      ],
    },
    {
      key: "rules",
      title: "自动解析",
      blurb: "触发条件、会话范围与内容处理",
      tabs: "规则",
      subs: [
        { id: "trigger", title: "触发与卡片", desc: "何时自动解析，以及卡片/引用消息处理", keys: ["enable_json_card", "enable_card_title_search", "enable_reply_parse", "require_at_in_group", "debounce_interval", "max_links_per_message", "muted_skip"] },
        { id: "scope", title: "会话范围", desc: "群聊/私聊过滤与域名白名单", keys: ["group_filter_mode", "group_list", "domain_filter_mode", "whitelist", "blacklist", "extra_domains"] },
        { id: "content", title: "内容处理", desc: "去水印、平台开关与互动", keys: ["remove_watermark", "disabled_platforms", "enable_arbiter", "reaction_emoji_enabled", "reaction_emoji_list", "reaction_emoji_strategy", "result_cache_ttl"] },
      ],
    },
    {
      key: "send",
      title: "发送与排版",
      blurb: "摘要卡片、发送方式、图集拼接与下载限制",
      tabs: "发送",
      subs: [
        { id: "summary", title: "摘要与卡片", desc: "消息摘要、信息卡片与热评展示", keys: ["summary_enabled", "summary_mode", "summary_max_length", "card_style", "card_platform_styles", "card_theme", "card_font_zh", "card_font_en", "card_show_cover", "card_show_avatar", "subtitle_preview_lines", "comment_count", "custom_font_path"] },
        { id: "delivery", title: "发送方式", desc: "发送哪些媒体、图集转发与引用回复", keys: ["quote_reply_mode", "album_forward_mode", "merge_send", "merge_as_sender", "cover_mode", "live_photo_mode", "send_video", "send_image", "send_audio", "audio_as_file", "max_images", "max_videos", "max_video_height"] },
        { id: "stitch", title: "图集智能拼接", desc: "无法合并转发时把多图拼成一张", keys: ["image_stitch_mode", "image_stitch_layout", "image_stitch_width"] },
        { id: "download", title: "下载与限制", desc: "媒体下载、体积上限与错误提示", keys: ["download_media", "download_fallback_url", "download_concurrency", "download_timeout", "download_retries", "image_as_file_threshold_mb", "image_max_size_mb", "video_max_size_mb", "audio_max_size_mb", "show_download_fail_tip", "error_notify_mode"] },
      ],
    },
  ];

  const SETTINGS_PRESERVE_KEYS = new Set([
    "base_url", "api_key", "proxy", "timeout", "platform_cookies", "nitter_instances",
    "whitelist", "blacklist", "group_list", "extra_domains", "disabled_platforms", "custom_font_path",
    "card_platform_styles",
  ]);

  const SETTINGS_RECOMMENDED = {
    api: { parser_engine: "内置优先（失败回退解析服务）", health_check: true, pan_enabled: true },
    rules: {
      group_filter_mode: "关闭", require_at_in_group: false, enable_reply_parse: true,
      enable_json_card: true, enable_card_title_search: true, debounce_interval: 10,
      max_links_per_message: 3, domain_filter_mode: "仅已收录平台域名", remove_watermark: true,
      muted_skip: true, enable_arbiter: false, reaction_emoji_enabled: false,
      reaction_emoji_strategy: "随机一个", result_cache_ttl: 0,
    },
    send: {
      summary_enabled: true, summary_mode: "文字+卡片", summary_max_length: 200,
      card_style: "毛玻璃", card_platform_styles: "", card_theme: "自动", card_font_zh: "跟随风格", card_font_en: "跟随风格",
      card_show_cover: true, card_show_avatar: true, subtitle_preview_lines: 3, comment_count: 3,
      max_video_height: "自动", cover_mode: "自动", send_video: true, send_image: true,
      send_audio: true, audio_as_file: false, live_photo_mode: "发送视频", max_videos: 5,
      max_images: 18, album_forward_mode: "多图图集（≥2 张）", quote_reply_mode: "仅首条",
      image_stitch_mode: "智能（不支持的适配器）", image_stitch_layout: "智能", image_stitch_width: 1080,
      download_media: true, download_fallback_url: true, download_concurrency: 4,
      image_as_file_threshold_mb: 0, video_max_size_mb: 100, image_max_size_mb: 20,
      audio_max_size_mb: 50, download_timeout: 60, download_retries: 2, merge_send: false,
      merge_as_sender: false, show_download_fail_tip: true, error_notify_mode: "脱敏",
    },
  };

  /* ---------------- utilities ---------------- */
  const esc = (value) =>
    String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));

  const fmtNumber = (value) => {
    const n = Number(value || 0);
    return Number.isFinite(n) ? n.toLocaleString("zh-CN") : "0";
  };

  const fmtDuration = (seconds) => {
    const s = Math.max(0, Math.floor(Number(seconds || 0)));
    if (s < 60) return s + " 秒";
    const m = Math.floor(s / 60);
    if (m < 60) return m + " 分 " + (s % 60) + " 秒";
    const h = Math.floor(m / 60);
    if (h < 24) return h + " 小时 " + (m % 60) + " 分";
    return Math.floor(h / 24) + " 天 " + (h % 24) + " 小时";
  };

  const shortUrl = (url, max) => {
    const text = String(url || "");
    const limit = max || 64;
    return text.length > limit ? text.slice(0, limit - 1) + "…" : text;
  };

  function scheduleFrame(stateKey, callback) {
    if (state[stateKey]) return;
    state[stateKey] = requestAnimationFrame(() => {
      state[stateKey] = 0;
      callback();
    });
  }

  function cancelFrame(stateKey) {
    if (!state[stateKey]) return;
    cancelAnimationFrame(state[stateKey]);
    state[stateKey] = 0;
  }

  function toast(message, kind) {
    const stack = $("#toast-stack");
    if (!stack) return;
    while (stack.children.length >= 3) stack.removeChild(stack.firstElementChild);
    const node = document.createElement("div");
    node.className = "toast " + (kind || "");
    node.textContent = message;
    stack.appendChild(node);
    setTimeout(() => {
      node.classList.add("out");
      setTimeout(() => node.remove(), 240);
    }, 2800);
  }

  function prefersReducedMotion() {
    return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function bindSearchClear(input, button, onClear) {
    if (!input) return;
    const sync = () => {
      if (button) button.hidden = !input.value;
    };
    input.addEventListener("input", sync);
    if (button) {
      button.addEventListener("click", () => {
        if (!input.value) return;
        input.value = "";
        sync();
        if (onClear) onClear();
        input.focus();
      });
    }
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !input.value) return;
      event.preventDefault();
      input.value = "";
      sync();
      if (onClear) onClear();
    });
    sync();
  }

  function enableTablistKeys(container, itemSelector) {
    if (!container) return;
    container.addEventListener("keydown", (event) => {
      const key = event.key;
      if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].indexOf(key) === -1) return;
      const items = $$(itemSelector, container).filter((el) => !el.disabled && !el.hidden && el.offsetParent !== null);
      if (!items.length) return;
      const current = items.indexOf(document.activeElement);
      let next = current;
      if (key === "Home") next = 0;
      else if (key === "End") next = items.length - 1;
      else if (key === "ArrowRight" || key === "ArrowDown") next = (current + 1 + items.length) % items.length;
      else next = (current - 1 + items.length) % items.length;
      event.preventDefault();
      items[next].focus();
      items[next].click();
    });
  }

  function getBridge() {
    return window.AstrBotPluginView || window.AstrBotPluginPage || null;
  }

  async function waitForBridge() {
    let bridge = getBridge();
    if (bridge) return bridge;
    // AstrBot official view is served under /.../views/<view>/_t/<token>/
    if (!/\/views\/|_t\//.test(location.pathname)) return null;
    for (let i = 0; i < 24; i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 50));
      bridge = getBridge();
      if (bridge) return bridge;
    }
    return getBridge();
  }

  async function api(path, options) {
    const opts = Object.assign({ method: "GET", headers: {} }, options || {});
    const method = String(opts.method || "GET").toUpperCase();
    const bridge = state.bridge;
    if (bridge) {
      try {
        const result =
          method === "GET"
            ? await bridge.apiGet(path, opts.params)
            : await bridge.apiPost(path, opts.body || {});
        return result || {};
      } catch (err) {
        const error = new Error(err && err.message ? err.message : String(err || "请求失败"));
        if (err && err.data) error.data = err.data;
        throw error;
      }
    }

    const headers = Object.assign({ Accept: "application/json" }, opts.headers);
    let body = opts.body;
    if (body !== undefined && body !== null && typeof body !== "string") {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    let res;
    const query = opts.params && typeof opts.params === "object"
      ? new URLSearchParams(
          Object.keys(opts.params)
            .filter((key) => opts.params[key] !== undefined && opts.params[key] !== null && opts.params[key] !== "")
            .map((key) => [key, String(opts.params[key])])
        ).toString()
      : "";
    const requestPath = query ? path + (path.indexOf("?") === -1 ? "?" : "&") + query : path;
    try {
      res = await fetch(BASE + requestPath, { method, headers, body });
    } catch (err) {
      const error = new Error("无法连接到插件接口");
      error.network = true;
      throw error;
    }
    let payload = null;
    try {
      payload = await res.json();
    } catch (err) {
      payload = null;
    }
    if (!res.ok) {
      const message =
        (payload && (payload.message || payload.error || payload.detail)) ||
        "请求失败（HTTP " + res.status + "）";
      const error = new Error(message);
      error.status = res.status;
      error.data = payload && payload.data;
      throw error;
    }
    return payload || {};
  }

  /* ---------------- appearance ---------------- */
  const THEME_KEY = "pa_theme";
  const darkQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function stored(key, fallback) {
    try {
      return localStorage.getItem(key) || fallback;
    } catch (err) {
      return fallback;
    }
  }
  function store(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (err) {
      /* restricted iframe / private mode – ignore */
    }
  }

  function resolveTheme(pref) {
    if (pref === "light" || pref === "dark") return pref;
    const ctx = state.bridgeContext;
    if (ctx && typeof ctx.isDark === "boolean") return ctx.isDark ? "dark" : "light";
    return darkQuery && darkQuery.matches ? "dark" : "light";
  }

  function applyTheme(pref, persist) {
    const value = ["auto", "light", "dark"].includes(pref) ? pref : "auto";
    document.documentElement.dataset.theme = resolveTheme(value);
    $$("[data-theme-btn]").forEach((btn) => {
      const active = btn.dataset.themeBtn === value;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    if (persist !== false) store(THEME_KEY, value);
  }

  function onBridgeContext(ctx) {
    if (ctx) state.bridgeContext = ctx;
    if (stored(THEME_KEY, "auto") === "auto") applyTheme("auto", false);
  }

  function initAppearance() {
    const pref = stored(THEME_KEY, "auto");
    applyTheme(pref, false);
    if (darkQuery) {
      const onChange = () => {
        if (stored(THEME_KEY, "auto") === "auto") applyTheme("auto", false);
      };
      if (darkQuery.addEventListener) darkQuery.addEventListener("change", onChange);
      else if (darkQuery.addListener) darkQuery.addListener(onChange);
    }
    $$("[data-theme-btn]").forEach((btn) =>
      btn.addEventListener("click", () => applyTheme(btn.dataset.themeBtn))
    );
  }

  /* ---------------- navigation ---------------- */
  function switchView(view) {
    if (!VIEW_META[view]) view = "dashboard";
    $$(".nav-item").forEach((item) => {
      const active = item.dataset.view === view;
      item.classList.toggle("is-active", active);
      item.setAttribute("aria-selected", active ? "true" : "false");
    });
    $$(".view").forEach((section) => {
      section.classList.toggle("is-active", section.id === "view-" + view);
    });
    const meta = VIEW_META[view];
    const title = $("#page-title");
    const subtitle = $("#page-subtitle");
    if (title) title.textContent = meta.title;
    if (subtitle) subtitle.textContent = meta.subtitle;
    if (history.replaceState) history.replaceState(null, "", "#" + view);
    if (view === "settings") {
      if (!state.config) loadConfig();
      else if (!state.configSaveTimer && !state.configSaving) pollConfigSync();
    }
    if (view === "platforms" && !state.platforms) loadPlatforms();
    try {
      window.scrollTo({
        top: 0,
        behavior: prefersReducedMotion() ? "auto" : "smooth",
      });
    } catch (err) {
      window.scrollTo(0, 0);
    }
  }

  function initNavigation() {
    $$(".nav-item").forEach((item) =>
      item.addEventListener("click", () => switchView(item.dataset.view))
    );
    enableTablistKeys($(".nav"), ".nav-item");
    $$("[data-goto]").forEach((btn) =>
      btn.addEventListener("click", () => switchView(btn.dataset.goto))
    );
    const initial = (location.hash || "").replace(/^#/, "");
    if (VIEW_META[initial]) switchView(initial);
  }

  /* ---------------- dashboard ---------------- */
  function renderBars(container, entries, labelMap, emptyText) {
    if (!container) return;
    if (!entries.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = emptyText || "暂无解析记录，去「解析」页试试吧。";
      container.innerHTML = "";
      container.appendChild(empty);
      return;
    }
    const max = Math.max.apply(null, entries.map((entry) => Number(entry[1]) || 0)) || 1;
    container.innerHTML = entries
      .sort((a, b) => Number(b[1]) - Number(a[1]))
      .map(([name, count]) => {
        const label = (labelMap && labelMap[name]) || name || "未知";
        const pct = Math.max(6, Math.round((Number(count) || 0) / max * 100));
        return (
          '<div class="bar-row">' +
          '<span class="bar-name" title="' + esc(label) + '">' + esc(label) + "</span>" +
          '<div class="bar-track"><div class="bar-fill" style="width:' + pct + '%"></div></div>' +
          '<span class="bar-count">' + esc(fmtNumber(count)) + "</span>" +
          "</div>"
        );
      })
      .join("");
  }

  function statusCardHint(service, ok) {
    const detail = String((service && service.detail) || "").trim();
    if (!ok) return detail || "服务暂不可用";
    if (/解析服务未连接|解析服务不可用|可选解析服务未连接/.test(detail)) return "本地引擎在线 · 可选解析服务未连接";
    if (/解析服务在线/.test(detail)) return "本地引擎在线 · 可选解析服务在线";
    if (/内置解析引擎/.test(detail)) return "本地引擎在线 · 仅使用本地解析";
    return detail || "运行正常";
  }

  function renderStatus(status) {
    state.status = status;
    const service = status.service || {};
    const engine = status.engine || {};
    const plugin = status.plugin || {};
    const stats = status.stats || {};
    const config = status.config || {};
    const ok = !!service.ok;

    const pill = $("#status-pill");
    if (pill) pill.dataset.ok = ok ? "true" : "false";
    const pillText = $("#status-pill-text");
    if (pillText) pillText.textContent = ok ? "运行正常" : "服务异常";
    if (pill) pill.title = service.detail || "";

    const version = plugin.version ? "v" + plugin.version + " · by " + (plugin.author || "DustyNora") : "";
    const versionLabel = $("#version-label");
    if (versionLabel && version) versionLabel.textContent = version;
    const aboutVersion = $("#about-version");
    if (aboutVersion && plugin.version) aboutVersion.textContent = "v" + plugin.version;
    const list = engine.native_platforms || [];
    const engineChip = $("#engine-mode-chip");
    if (engineChip) engineChip.textContent = engine.mode || "未知引擎";
    const nativeChip = $("#native-chip");
    if (nativeChip) nativeChip.textContent = list.length + " 个内置解析器";

    const stateEl = $("#stat-state");
    if (stateEl) stateEl.textContent = ok ? "在线" : "离线";
    const stateHint = $("#stat-state-hint");
    if (stateHint) stateHint.textContent = statusCardHint(service, ok);

    const engineEl = $("#stat-engine");
    if (engineEl) engineEl.textContent = (engine.mode || "—").replace(/（.*?）/g, "");
    const engineHint = $("#stat-engine-hint");
    if (engineHint) {
      engineHint.textContent =
        "内置 " + list.length + " 个平台解析器" + (engine.ytdlp_available ? " · yt-dlp 可用" : "");
    }

    const parseChip = $("#parse-engine-chip");
    if (parseChip) parseChip.textContent = engine.mode || "—";

    renderStats(stats);
    renderSettingsHint(config);
  }

  function renderStats(stats) {
    if (!stats) return;
    state.stats = stats;
    const set = (id, text) => {
      const el = $(id);
      if (el) el.textContent = text;
    };
    const setHtml = (id, html) => {
      const el = $(id);
      if (el) el.innerHTML = html;
    };

    set("#stat-total", fmtNumber(stats.parses_total));
    set("#stat-total-hint", "成功 " + fmtNumber(stats.parse_success) + " · 失败 " + fmtNumber(stats.parse_failed));
    setHtml("#stat-avg", fmtNumber(stats.avg_parse_ms) + "<small> ms</small>");
    set("#stat-avg-hint", "最近 " + fmtNumber(stats.last_parse_ms) + " ms");
    set("#stat-cache", fmtNumber(stats.cache_hits));
    setHtml("#stat-sent", fmtNumber(stats.messages_sent) + "<small> / " + fmtNumber(stats.media_sent) + "</small>");

    const cfg = (state.config && state.config.config) || (state.status && state.status.config) || {};
    const ttl = cfg.result_cache_ttl != null ? cfg.result_cache_ttl : 0;
    const cacheHint = $("#stat-cache-hint");
    if (cacheHint) cacheHint.textContent = "TTL " + ttl + " 秒 · 运行 " + fmtDuration(stats.uptime_seconds);

    const platformEntries = Object.entries(stats.platform_counts || {});
    const totalPlatforms = platformEntries.reduce((sum, entry) => sum + (Number(entry[1]) || 0), 0);
    const totalChip = $("#platform-total-chip");
    if (totalChip) totalChip.textContent = totalPlatforms ? "共 " + fmtNumber(totalPlatforms) + " 次" : "暂无数据";
    renderBars($("#platform-bars"), platformEntries);

    renderBars($("#engine-bars"), Object.entries(stats.engine_counts || {}), ENGINE_LABELS, "暂无引擎调用记录。");
  }

  function renderNativePlatforms() {
    const holder = $("#native-platforms");
    if (!holder) return;
    const list = (state.status && state.status.engine && state.status.engine.native_platforms) || [];
    if (!list.length) {
      holder.innerHTML = '<p class="empty">未检测到内置解析器。</p>';
      return;
    }
    holder.innerHTML = list
      .map((name) => '<span class="platform-chip"><span class="mini-dot"></span>' + esc(name) + "</span>")
      .join("");
  }

  async function loadStatus() {
    const seq = ++state.statusLoadSeq;
    try {
      const data = await api("status");
      if (seq !== state.statusLoadSeq) return;
      renderStatus(data);
      renderNativePlatforms();
    } catch (err) {
      if (seq !== state.statusLoadSeq) return;
      const pill = $("#status-pill");
      if (pill) pill.dataset.ok = "false";
      const pillText = $("#status-pill-text");
      if (pillText) pillText.textContent = "无法连接接口";
      const stateEl = $("#stat-state");
      if (stateEl) stateEl.textContent = "离线";
      const stateHint = $("#stat-state-hint");
      if (stateHint) stateHint.textContent = err.message || "请求失败";
    }
  }

  async function loadStats() {
    const seq = ++state.statsLoadSeq;
    try {
      const data = await api("stats");
      if (seq !== state.statsLoadSeq) return;
      renderStats(data.stats || {});
      const cache = data.cache;
      if (cache) {
        const hint = $("#stat-cache-hint");
        if (hint) {
          hint.textContent = cache.enabled
            ? "TTL " + cache.ttl_seconds + " 秒 · 已缓存 " + cache.entries + " 条"
            : "结果缓存已关闭";
        }
      }
    } catch (err) {
      /* status loader already reports connectivity problems */
    }
  }

  /* ---------------- parse ---------------- */
  function setParseBusy(busy) {
    state.loading = busy;
    const btn = $("#parse-submit");
    if (btn) {
      btn.disabled = busy;
      btn.setAttribute("aria-busy", busy ? "true" : "false");
      const label = $("span", btn);
      if (label) label.textContent = busy ? "解析中…" : "立即解析";
    }
    const panel = $("#parse-result-panel");
    if (panel) panel.setAttribute("aria-busy", busy ? "true" : "false");
    const status = $("#parse-status");
    if (status && busy) status.textContent = "正在解析链接，请稍候。";
  }

  function showParseSkeleton() {
    const holder = $("#parse-result");
    if (!holder) return;
    holder.className = "result-card";
    holder.innerHTML =
      '<div class="result-hero">' +
      '<div class="skeleton" style="width:200px;height:125px;border-radius:18px"></div>' +
      '<div style="flex:1;min-width:220px;display:flex;flex-direction:column;gap:10px">' +
      '<div class="skeleton" style="width:40%;height:22px"></div>' +
      '<div class="skeleton" style="width:70%"></div>' +
      '<div class="skeleton" style="width:85%"></div>' +
      '<div class="skeleton" style="width:55%"></div>' +
      "</div></div>";
    const actions = $("#result-actions");
    if (actions) actions.hidden = true;
  }

  function showParseEmpty() {
    const holder = $("#parse-result");
    if (holder) {
      holder.className = "result-empty";
      holder.innerHTML =
        '<div class="empty-visual" aria-hidden="true"><span></span><span></span><span></span></div>' +
        '<p class="empty">解析结果会显示在这里，包括标题、作者、封面、视频与图集信息。</p>';
    }
    const actions = $("#result-actions");
    if (actions) actions.hidden = true;
    const status = $("#parse-status");
    if (status) status.textContent = "";
  }

  function invalidatePendingParse() {
    if (!state.loading) return;
    // Editing or replacing the URL changes intent: the in-flight request may
    // finish on the network, but it can no longer update this form.
    state.parseSeq += 1;
    setParseBusy(false);
    showParseEmpty();
  }

  function mediaLinks(urls, label) {
    if (!urls || !urls.length) return "";
    return (
      '<div class="media-block"><h5>' + esc(label) + "（" + urls.length + "）</h5>" +
      '<div class="media-links">' +
      urls.map((url) =>
        '<a class="media-link" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' +
        "<span>" + esc(shortUrl(url, 78)) + "</span></a>"
      ).join("") +
      "</div></div>"
    );
  }

  /* AstrBot bridge unwraps `{status:"ok", data:...}` responses automatically,
     while the standalone local_server returns the raw `{ok, data}` envelope.
     Normalize both shapes so the result is never mistaken for an empty `{}`. */
  function extractParseResult(payload) {
    let current = payload;
    for (let depth = 0; depth < 4; depth += 1) {
      if (!current || typeof current !== "object" || Array.isArray(current)) return {};
      const hasParseKeys =
        "parsed_by" in current || "platform" in current || "video_list" in current;
      if (hasParseKeys) return current;
      const next = current.data;
      if (next && typeof next === "object" && !Array.isArray(next)) {
        current = next;
        continue;
      }
      return current;
    }
    return current && typeof current === "object" && !Array.isArray(current) ? current : {};
  }

  function renderParseResult(data) {
    const holder = $("#parse-result");
    if (!holder) return;
    const actions = $("#result-actions");
    const author = data.author || {};
    const authorName = author.nickname || author.author_id || "";
    const videos = data.video_list || (data.video_url ? [data.video_url] : []);
    const rawImages = data.image_list || [];
    const imageUrls = [];
    rawImages.forEach((item) => {
      if (typeof item === "string") imageUrls.push(item);
      else if (item && item.url) imageUrls.push(item.url);
      else if (item && (item.live_photo_url || item.livePhotoUrl)) imageUrls.push(item.live_photo_url || item.livePhotoUrl);
    });
    const parsedBy = (data.parsed_by || "").toString();

    const chips = [];
    if (data.platform) chips.push('<span class="chip accent">' + esc(data.platform) + "</span>");
    if (parsedBy === "native") chips.push('<span class="chip ok">内置引擎</span>');
    if (parsedBy === "api") chips.push('<span class="chip">解析服务</span>');
    if (authorName) chips.push('<span class="chip">' + esc(authorName) + "</span>");
    if (videos.length) chips.push('<span class="chip">视频×' + videos.length + "</span>");
    if (imageUrls.length) chips.push('<span class="chip">图片×' + imageUrls.length + "</span>");
    const liveCount = Number(data.live_photo_count || 0);
    if (liveCount) chips.push('<span class="chip">实况×' + liveCount + "</span>");
    if (data.audio_url) chips.push('<span class="chip">音频</span>');
    if (data.subtitle_count) chips.push('<span class="chip">字幕×' + data.subtitle_count + "</span>");
    if (data.is_preview) chips.push('<span class="chip">试听片段</span>');

    const cover = data.cover_url
      ? '<div class="result-cover"><img src="' + esc(data.cover_url) + '" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.parentNode.textContent=\'封面加载失败\'" /></div>'
      : "";
    const title = data.title || data.desc || "（无标题）";

    const downloaded = Array.isArray(data.downloaded) ? data.downloaded : [];
    const downloadedBlock = downloaded.length
      ? '<div class="media-block"><h5>已下载到本地（' + downloaded.length + "）</h5>" +
        '<div class="media-links">' +
        downloaded.map((item) => {
          const ok = item && item.path;
          return '<span class="media-link"><span>' + esc(item.kind || "media") + " · " +
            esc(ok ? item.path : ("失败：" + (item.error || "unknown"))) + "</span></span>";
        }).join("") +
        "</div></div>"
      : "";

    holder.className = "result-card";
    holder.innerHTML =
      '<div class="result-hero">' + cover +
      '<div class="result-meta">' +
      "<h4>" + esc(title) + "</h4>" +
      '<div class="meta-row">' + chips.join("") + "</div>" +
      (data.desc && data.desc !== title
        ? '<p class="desc">' + esc(data.desc) + "</p>"
        : "") +
      (data.video_id ? '<div class="meta-row"><span class="muted">ID：' + esc(data.video_id) + "</span></div>" : "") +
      "</div></div>" +
      mediaLinks(videos, "视频直链") +
      mediaLinks(imageUrls, "图片直链") +
      (data.audio_url ? mediaLinks([data.audio_url], "音频直链") : "") +
      downloadedBlock +
      '<details><summary class="muted" style="cursor:pointer;font-size:12px">查看完整 JSON</summary>' +
      '<pre class="result-json">' + esc(JSON.stringify(data, null, 2)) + "</pre></details>";

    if (actions) actions.hidden = false;
  }

  function renderParseError(message, data) {
    const holder = $("#parse-result");
    if (!holder) return;
    const extra = data ? "\n" + JSON.stringify(data, null, 2) : "";
    holder.className = "result-card";
    holder.innerHTML = '<div class="error-banner">' + esc((message || "解析失败") + extra) + "</div>";
    const actions = $("#result-actions");
    if (actions) actions.hidden = true;
  }

  async function submitParse() {
    if (state.loading) return;
    const input = $("#parse-input");
    const url = input ? input.value.trim() : "";
    if (!url) {
      toast("请先粘贴分享链接或分享文案", "err");
      if (input) input.focus();
      return;
    }
    const requestSeq = ++state.parseSeq;
    const download = $("#parse-download");
    setParseBusy(true);
    showParseSkeleton();
    try {
      const payload = await api("parse", {
        method: "POST",
        body: { url, download_media: !!(download && download.checked) },
      });
      if (requestSeq !== state.parseSeq) return;
      state.lastParse = extractParseResult(payload);
      renderParseResult(state.lastParse);
      const status = $("#parse-status");
      if (status) status.textContent = "解析成功：" + (state.lastParse.title || state.lastParse.desc || "作品");
      toast("解析成功", "ok");
      loadStatus();
      loadStats();
    } catch (err) {
      if (requestSeq !== state.parseSeq) return;
      renderParseError(err.message || "解析失败", err.data);
      const status = $("#parse-status");
      if (status) status.textContent = "解析失败：" + (err.message || "未知错误");
      toast(err.message || "解析失败", "err");
    } finally {
      if (requestSeq === state.parseSeq) setParseBusy(false);
    }
  }

  function initParse() {
    const btn = $("#parse-submit");
    if (btn) btn.addEventListener("click", submitParse);
    const input = $("#parse-input");
    if (input) {
      input.addEventListener("keydown", (event) => {
        if ((event.metaKey || event.ctrlKey) && event.key === "Enter") submitParse();
      });
      input.addEventListener("input", invalidatePendingParse);
    }
    const clear = $("#parse-clear");
    if (clear) {
      clear.addEventListener("click", () => {
        state.parseSeq += 1;
        setParseBusy(false);
        if (input) input.value = "";
        state.lastParse = null;
        showParseEmpty();
        if (input) input.focus();
      });
    }
    $$(".sample-chip").forEach((chip) =>
      chip.addEventListener("click", () => {
        invalidatePendingParse();
        if (input) {
          input.value = chip.dataset.sample || "";
          input.focus();
        }
      })
    );
    const copy = $("#copy-json-btn");
    if (copy) {
      copy.addEventListener("click", async () => {
        if (!state.lastParse) return;
        const text = JSON.stringify(state.lastParse, null, 2);
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(text);
          } else {
            const area = document.createElement("textarea");
            area.value = text;
            area.style.position = "fixed";
            area.style.opacity = "0";
            document.body.appendChild(area);
            area.select();
            document.execCommand("copy");
            area.remove();
          }
          toast("已复制 JSON", "ok");
        } catch (err) {
          toast("复制失败，请手动选择文本", "err");
        }
      });
    }
  }

  /* ---------------- platforms ---------------- */
  function platformMatches(item, query) {
    if (!query) return true;
    const haystack = [item.name, item.capabilities || ""].concat(item.domains || []).join(" ").toLowerCase();
    return haystack.indexOf(query) !== -1;
  }

  function renderPlatforms(data) {
    const grid = $("#platform-grid");
    if (!grid) return;
    const allItems = data.platforms || [];
    const filter = state.platformFilter || "all";
    const query = (state.platformSearch || "").trim().toLowerCase();
    const items = allItems.filter((item) => {
      const tier = item.tier || (item.native ? "native" : "service");
      if (filter === "native" && tier !== "native") return false;
      if (filter === "local" && tier !== "local") return false;
      if (filter === "service" && tier !== "service") return false;
      return platformMatches(item, query);
    });
    const count = $("#platforms-count");
    if (count) {
      const localCount = data.local_supported_count != null
        ? data.local_supported_count
        : allItems.filter((item) => item.tier !== "service").length;
      const nativeCount = data.native_count != null
        ? data.native_count
        : allItems.filter((item) => item.tier === "native").length;
      const filtering = filter !== "all" || !!query;
      count.textContent = filtering
        ? "显示 " + items.length + " / " + allItems.length + " 个平台"
        : localCount + " 本地支持 · " + nativeCount + " 内置原生";
    }
    if (!items.length) {
      grid.innerHTML = '<p class="empty">没有匹配的平台，试试其他关键词或筛选条件。</p>';
    } else {
      grid.innerHTML = items
        .map((item) => {
          const tier = item.tier || (item.native ? "native" : "service");
          const tierClass = tier === "native" ? " native" : (tier === "local" ? " local" : "");
          const badge = tier === "native" ? "内置原生" : (tier === "local" ? "本地扩展" : "解析服务");
          const chipClass = item.native ? "chip accent" : "chip";
          return (
            '<div class="platform-card' + tierClass + (item.disabled ? " disabled" : "") + '">' +
            '<div class="platform-card-head"><strong>' + esc(item.name) + "</strong>" +
            '<span class="' + chipClass + '">' + badge + "</span></div>" +
            (item.capabilities ? '<div class="capabilities">' + esc(item.capabilities) + "</div>" : "") +
            '<div class="domains">' + esc((item.domains || []).join(" · ") || "本地通用解析") + "</div>" +
            (item.disabled ? '<div class="platform-card-foot"><span class="chip err">已停用</span></div>' : "") +
            "</div>"
          );
        })
        .join("");
    }

    const extra = $("#platform-extra");
    if (extra) {
      const engine = state.status && state.status.engine;
      const native = data.native_platforms || (engine && engine.native_platforms) || [];
      const extraDomains = data.extra_domains || [];
      extra.innerHTML =
        '<div class="panel-head"><h3>引擎与过滤</h3><span class="chip">' + esc(data.domain_filter_mode || "—") + "</span></div>" +
        '<div class="platform-chips" style="margin-bottom:14px">' +
        native.map((name) => '<span class="platform-chip"><span class="mini-dot"></span>' + esc(name) + "</span>").join("") +
        (native.length ? "" : '<p class="empty">暂无内置解析器</p>') +
        "</div>" +
        '<p class="panel-desc">额外域名：' +
        (extraDomains.length ? esc(extraDomains.join("、")) : "未配置") +
        "。全部已收录平台均优先本地解析（内置原生、本地网页解析或本地 yt-dlp），无需额外配置解析服务" +
        (data.ytdlp_available ? "；已检测到 yt-dlp，YouTube / Instagram / Facebook 可使用本地 yt-dlp 解析。" : "；YouTube / Instagram / Facebook 默认尝试本地分享页解析，安装 yt-dlp 可增强，可在总览页「环境检查」卡片一键安装。") +
        "</p>";
    }
  }

  function initPlatforms() {
    const filter = $("#platform-filter");
    const selectFilter = (btn) => {
      if (!btn) return;
      state.platformFilter = btn.dataset.platformFilter || "all";
      $$("[data-platform-filter]", filter).forEach((b) => {
        const active = b === btn;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-pressed", active ? "true" : "false");
      });
      if (state.platforms) {
        cancelFrame("platformRenderFrame");
        renderPlatforms(state.platforms);
      }
    };
    if (filter) {
      $$("[data-platform-filter]", filter).forEach((btn) =>
        btn.addEventListener("click", () => selectFilter(btn))
      );
      enableTablistKeys(filter, "[data-platform-filter]");
    }
    const search = $("#platform-search");
    const rerenderPlatforms = () => {
      state.platformSearch = search ? search.value || "" : "";
      if (state.platforms) {
        scheduleFrame("platformRenderFrame", () => renderPlatforms(state.platforms));
      }
    };
    if (search) {
      search.addEventListener("input", rerenderPlatforms);
      bindSearchClear(search, $("#platform-search-clear"), () => {
        state.platformSearch = "";
        if (state.platforms) {
          cancelFrame("platformRenderFrame");
          renderPlatforms(state.platforms);
        }
      });
    }
  }

  async function loadPlatforms() {
    const loadSeq = ++state.platformLoadSeq;
    try {
      const data = await api("platforms");
      if (loadSeq !== state.platformLoadSeq) return;
      state.platforms = data;
      cancelFrame("platformRenderFrame");
      renderPlatforms(data);
      syncPlatformStyleManager();
    } catch (err) {
      if (loadSeq !== state.platformLoadSeq) return;
      const grid = $("#platform-grid");
      if (grid) grid.innerHTML = '<p class="empty">加载平台列表失败：' + esc(err.message || err) + "</p>";
    }
  }

  /* ---------------- settings ---------------- */
  function renderSettingsHint(configSummary) {
    if (!configSummary) return;
    const send = configSummary.send || {};
    const hint = $("#settings-mode-hint");
    if (hint) {
      const platformStyleCount =
        send.card_platform_styles && typeof send.card_platform_styles === "object"
          ? Object.keys(send.card_platform_styles).length
          : 0;
      hint.textContent =
        "引擎：" + (configSummary.parser_engine || "—") +
        " · 摘要：" + (send.summary_mode || "—") +
        " · 卡片：" + (send.card_style || "—") +
        (platformStyleCount ? "（专属 " + platformStyleCount + " 个平台）" : "") +
        " · 主题：" + (send.card_theme || "—");
    }
  }

  function schemaSignature(schema) {
    try {
      return JSON.stringify(schema || []);
    } catch (err) {
      return String(Date.now());
    }
  }

  function normalizeCardStyle(value) {
    const style = value == null ? "毛玻璃" : String(value);
    return style === "液态玻璃" ? "毛玻璃" : style;
  }

  function cardStylePickerControl(field, value) {
    const key = esc(field.key);
    const current = normalizeCardStyle(value);
    const options = Array.isArray(field.options) ? field.options : [];
    const cards = options.map((opt) => {
      const active = opt === current;
      return (
        '<button type="button" class="card-style-option' + (active ? " is-active" : "") + '"' +
        ' data-card-style-pick="' + esc(opt) + '" aria-pressed="' + (active ? "true" : "false") + '">' +
        '<span class="card-style-thumb">' +
        '<img alt="' + esc(opt) + ' 预览" decoding="async" data-card-preview-img="' + esc(opt) + '" hidden />' +
        '<span class="card-style-thumb-state" data-card-preview-state="' + esc(opt) + '">预览生成中…</span>' +
        "</span>" +
        '<span class="card-style-option-foot"><span class="card-style-option-name">' + esc(opt) + "</span>" +
        '<span class="card-style-check" aria-hidden="true"></span></span>' +
        "</button>"
      );
    }).join("");
    return (
      '<div class="card-style-picker" data-card-style-picker>' +
      '<div class="card-style-gallery" data-card-style-gallery>' + cards + "</div>" +
      '<div class="card-style-preview-status" data-card-preview-status>点击卡片即可切换发送消息的卡片风格</div>' +
      '<div class="card-style-note" data-card-style-note></div>' +
      '<select id="cfg-' + key + '" data-cfg-key="' + key + '" data-cfg-type="string" hidden>' +
      options.map((opt) => '<option value="' + esc(opt) + '"' + (opt === current ? " selected" : "") + ">" + esc(opt) + "</option>").join("") +
      "</select>" +
      "</div>"
    );
  }

  function fontChoiceControl(field, value) {
    const id = "cfg-" + field.key;
    const key = esc(field.key);
    const current = value == null ? "跟随风格" : String(value);
    const options = Array.isArray(field.options) ? field.options : [];
    const isZh = field.key === "card_font_zh";
    const lang = isZh ? "zh" : "en";
    const packLabel = isZh ? "中文字体" : "英文字体";
    const packActions = isZh
      ? '<div class="font-pack-actions">' +
        '<button type="button" class="btn ghost small font-pack-btn" data-install-font-pack="zh">一键安装中文字体</button>' +
        '<button type="button" class="btn ghost small font-pack-btn" data-install-font-pack="all">安装完整包</button>' +
        "</div>"
      : '<div class="font-pack-actions">' +
        '<button type="button" class="btn ghost small font-pack-btn" data-install-font-pack="en">一键安装英文字体</button>' +
        "</div>";
    return (
      '<div class="font-choice" data-font-field="' + key + '">' +
      '<select id="' + id + '" class="input" data-cfg-key="' + key + '" data-cfg-type="string">' +
      options.map((opt) => '<option value="' + esc(opt) + '"' + (opt === current ? " selected" : "") + ">" + esc(opt) + "</option>").join("") +
      "</select>" +
      '<p class="font-choice-note" data-font-note="' + key + '"></p>' +
      '<div class="font-pack-row" data-font-pack="' + lang + '">' +
      '<div class="font-pack-info" data-font-pack-info="' + lang + '">' + packLabel + "状态检查中…</div>" +
      packActions +
      "</div>" +
      "</div>"
    );
  }

  const COOKIE_PLATFORM_OPTIONS = [
    "默认", "抖音", "小红书", "快手", "哔哩哔哩", "微博", "知乎", "贴吧",
    "视频号", "闲鱼", "拼多多", "西瓜视频", "得物", "LOFTER", "QQ音乐", "YouTube",
  ];

  function parseCookieText(text) {
    const map = new Map();
    String(text || "").split(/\r?\n/).forEach((raw) => {
      let line = raw.trim();
      if (!line || line.startsWith("#")) return;
      let idx = -1;
      ["=", "：", ":"].forEach((sep) => {
        const pos = line.indexOf(sep);
        if (pos > 0 && (idx < 0 || pos < idx)) idx = pos;
      });
      if (idx <= 0) return;
      const name = line.slice(0, idx).trim();
      const cookie = line.slice(idx + 1).trim();
      if (name && cookie) map.set(name, cookie);
    });
    return map;
  }

  function serializeCookieMap(map) {
    return Array.from(map.entries()).map(([name, cookie]) => name + "=" + cookie).join("\n");
  }

  function cookieManagerHidden(manager) {
    return manager ? $("[data-cfg-key='platform_cookies']", manager) : null;
  }

  function cookieManagerValues(manager) {
    const hidden = cookieManagerHidden(manager);
    return parseCookieText(hidden ? hidden.value : "");
  }

  function cookieManagerPlatform(manager) {
    const select = $(".cookie-platform", manager);
    if (!select) return "";
    if (select.value === "__custom__") {
      const custom = $(".cookie-platform-custom", manager);
      return custom ? custom.value.trim() : "";
    }
    return select.value;
  }

  function ensureCookieOption(manager, name) {
    const select = $(".cookie-platform", manager);
    if (!select || !name || name === "__custom__") return;
    if (!Array.from(select.options).some((opt) => opt.value === name)) {
      const opt = document.createElement("option");
      opt.value = name;
      opt.textContent = name;
      const custom = select.querySelector('option[value="__custom__"]');
      if (custom) select.insertBefore(opt, custom);
      else select.appendChild(opt);
    }
  }

  function renderCookieChips(manager) {
    const list = $("[data-cookie-list]", manager);
    if (!list) return;
    const map = cookieManagerValues(manager);
    const current = cookieManagerPlatform(manager);
    if (!map.size) {
      list.innerHTML = '<span class="cookie-empty">尚未保存任何平台 Cookie</span>';
      return;
    }
    list.innerHTML = "";
    map.forEach((_value, name) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "cookie-chip" + (name === current ? " is-active" : "");
      chip.dataset.cookiePick = name;
      chip.textContent = name;
      list.appendChild(chip);
    });
  }

  function loadCookiePlatform(manager, name) {
    const select = $(".cookie-platform", manager);
    const custom = $(".cookie-platform-custom", manager);
    const valueInput = $(".cookie-value", manager);
    const map = cookieManagerValues(manager);
    if (!select || !valueInput) return;
    ensureCookieOption(manager, name);
    if (name && Array.from(select.options).some((opt) => opt.value === name)) {
      select.value = name;
      if (custom) { custom.hidden = true; custom.value = ""; }
    } else if (name) {
      select.value = "__custom__";
      if (custom) { custom.hidden = false; custom.value = name; }
    }
    valueInput.value = map.get(name) || "";
    renderCookieChips(manager);
  }

  function syncCookieManager(force) {
    const manager = $("[data-cookie-manager]");
    if (!manager) return;
    const hidden = cookieManagerHidden(manager);
    if (!hidden) return;
    const source = hidden.value || "";
    if (!force && manager.dataset.cookieSource === source) return;
    manager.dataset.cookieSource = source;
    const map = parseCookieText(source);
    const select = $(".cookie-platform", manager);
    const custom = $(".cookie-platform-custom", manager);
    const valueInput = $(".cookie-value", manager);
    if (!select || !valueInput) return;
    map.forEach((_value, name) => ensureCookieOption(manager, name));
    let initial = "默认";
    const current = select.value && select.value !== "__custom__" ? select.value : "";
    if (current && (map.has(current) || current === "默认")) initial = current;
    else if (map.size) initial = map.keys().next().value;
    if (custom) { custom.hidden = true; custom.value = ""; }
    select.value = initial;
    valueInput.value = map.get(initial) || "";
    renderCookieChips(manager);
  }

  function updateCookieEditor(manager) {
    const name = cookieManagerPlatform(manager);
    const map = cookieManagerValues(manager);
    const del = $("[data-cookie-clear]", manager);
    if (del) del.disabled = !name || !map.has(name);
    renderCookieChips(manager);
  }

  function saveCookiePlatform(manager) {
    const hidden = cookieManagerHidden(manager);
    const valueInput = $(".cookie-value", manager);
    if (!hidden || !valueInput) return;
    const name = cookieManagerPlatform(manager);
    const cookie = valueInput.value.trim();
    if (!name) { toast("请先选择或填写平台名称", "err"); return; }
    if (!cookie) { toast("请粘贴该平台的完整 Cookie", "err"); return; }
    const map = cookieManagerValues(manager);
    map.set(name, cookie);
    hidden.value = serializeCookieMap(map);
    manager.dataset.cookieSource = hidden.value;
    valueInput.value = cookie;
    refreshDirtyFields();
    scheduleConfigSave();
    updateCookieEditor(manager);
    toast("已保存「" + name + "」Cookie，稍后自动保存", "ok");
  }

  function deleteCookiePlatform(manager) {
    const hidden = cookieManagerHidden(manager);
    if (!hidden) return;
    const name = cookieManagerPlatform(manager);
    const map = cookieManagerValues(manager);
    if (!name || !map.has(name)) return;
    map.delete(name);
    hidden.value = serializeCookieMap(map);
    manager.dataset.cookieSource = hidden.value;
    refreshDirtyFields();
    scheduleConfigSave();
    const next = map.size ? map.keys().next().value : "默认";
    loadCookiePlatform(manager, next);
    updateCookieEditor(manager);
    toast("已删除「" + name + "」Cookie，稍后自动保存", "ok");
  }

  function cookieManagerControl(field, value) {
    const id = "cfg-" + field.key;
    const key = esc(field.key);
    const current = value == null ? "" : String(value);
    const options = COOKIE_PLATFORM_OPTIONS.map((name) =>
      '<option value="' + esc(name) + '">' + esc(name) + "</option>"
    ).join("") + '<option value="__custom__">自定义平台…</option>';
    return (
      '<div class="cookie-manager" data-cookie-manager>' +
      '<textarea id="' + id + '" class="sr-only" tabindex="-1" aria-hidden="true" data-cfg-key="' + key +
      '" data-cfg-type="text" spellcheck="false" autocomplete="off" hidden>' + esc(current) + "</textarea>" +
      '<div class="cookie-editor-row">' +
      '<label for="cookie-platform-select">平台</label>' +
      '<select id="cookie-platform-select" class="input cookie-platform">' + options + "</select>" +
      '<input class="input cookie-platform-custom" placeholder="填写平台名称，如 抖音" aria-label="自定义平台名称" hidden />' +
      "</div>" +
      '<div class="cookie-value-row">' +
      '<textarea class="input textarea cookie-value" rows="3" placeholder="粘贴浏览器里复制的完整 Cookie，例如 ttwid=...; sessionid=..." aria-label="平台 Cookie 内容" spellcheck="false" autocomplete="off"></textarea>' +
      '<div class="cookie-actions">' +
      '<button type="button" class="btn primary small" data-cookie-save>保存此平台</button>' +
      '<button type="button" class="btn ghost small" data-cookie-clear>删除此平台</button>' +
      "</div>" +
      "</div>" +
      '<div class="cookie-chips" data-cookie-list></div>' +
      '<p class="cookie-help">选择平台 → 粘贴完整 Cookie → 保存。已保存的平台会出现在这里，可点击切换编辑；平台名与平台支持列表保持一致，「默认」作为未匹配平台的兜底。Cookie 仅保存在本机。</p>' +
      "</div>"
    );
  }

  const CARD_STYLE_FALLBACK_OPTIONS = [
    "毛玻璃", "社交卡片", "暗夜霓虹", "渐变海报", "终端窗口",
    "极简杂志", "便当盒", "极光", "电影票根", "黑胶唱片",
  ];

  const PLATFORM_STYLE_FALLBACK_OPTIONS = [
    "抖音", "小红书", "快手", "哔哩哔哩", "微博", "微信公众号", "视频号",
    "今日头条", "X（Twitter）", "TikTok", "知乎", "贴吧", "豆瓣", "V2EX",
    "GitHub", "酷安", "YouTube", "Instagram", "Facebook", "网页通用",
  ];

  function cardStyleOptionList() {
    const field = state.configFieldMeta ? state.configFieldMeta["send.card_style"] : null;
    const options = field && Array.isArray(field.options) ? field.options : [];
    return options.length ? options.slice() : CARD_STYLE_FALLBACK_OPTIONS.slice();
  }

  function validCardStyle(value) {
    const raw = value == null ? "" : String(value).trim();
    const style = raw === "液态玻璃" ? "毛玻璃" : raw;
    return cardStyleOptionList().indexOf(style) !== -1 ? style : "";
  }

  function platformStyleOptionNames(extraMap) {
    const names = [];
    const push = (raw) => {
      const name = String(raw == null ? "" : raw).trim();
      if (name && names.indexOf(name) === -1) names.push(name);
    };
    const data = state.platforms || {};
    const items = Array.isArray(data.platforms) ? data.platforms : (Array.isArray(data.items) ? data.items : []);
    items.forEach((item) => { if (item && item.name) push(item.name); });
    if (Array.isArray(data.native_platforms)) data.native_platforms.forEach(push);
    if (extraMap && extraMap.forEach) extraMap.forEach((_value, name) => push(name));
    if (!names.length) PLATFORM_STYLE_FALLBACK_OPTIONS.forEach(push);
    return names;
  }

  function parsePlatformStyleText(text) {
    const map = new Map();
    String(text || "").split(/\r?\n/).forEach((raw) => {
      const line = raw.trim();
      if (!line || line.startsWith("#")) return;
      let idx = -1;
      ["=", "：", ":"].forEach((sep) => {
        const pos = line.indexOf(sep);
        if (pos > 0 && (idx < 0 || pos < idx)) idx = pos;
      });
      if (idx <= 0) return;
      const name = line.slice(0, idx).trim();
      const style = validCardStyle(line.slice(idx + 1).trim());
      if (name && style) map.set(name, style);
    });
    return map;
  }

  function serializePlatformStyleMap(map) {
    return Array.from(map.entries()).map(([name, style]) => name + "=" + style).join("\n");
  }

  function platformStyleManagerHidden(manager) {
    return manager ? $("[data-cfg-key='card_platform_styles']", manager) : null;
  }

  function platformStyleManagerValues(manager) {
    const hidden = platformStyleManagerHidden(manager);
    return parsePlatformStyleText(hidden ? hidden.value : "");
  }

  function ensurePlatformStyleOption(select, name) {
    if (!select || !name) return;
    if (!Array.from(select.options).some((opt) => opt.value === name)) {
      const opt = document.createElement("option");
      opt.value = name;
      opt.textContent = name;
      select.appendChild(opt);
    }
  }

  function renderPlatformStyleChips(manager) {
    const list = $("[data-platform-style-list]", manager);
    if (!list) return;
    const map = platformStyleManagerValues(manager);
    const platformSel = $(".platform-style-platform", manager);
    const current = platformSel ? platformSel.value : "";
    if (!map.size) {
      list.innerHTML = '<span class="cookie-empty">尚未设置平台专属风格，全部平台使用默认风格</span>';
      return;
    }
    list.innerHTML = "";
    map.forEach((style, name) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "cookie-chip" + (name === current ? " is-active" : "");
      chip.dataset.platformStylePick = name;
      chip.textContent = name + " · " + style;
      list.appendChild(chip);
    });
  }

  function updatePlatformStyleNote(manager) {
    const note = $("[data-platform-style-note]", manager);
    const platformSel = $(".platform-style-platform", manager);
    if (!note || !platformSel) return;
    const name = platformSel.value || "";
    const map = platformStyleManagerValues(manager);
    if (!name) {
      note.textContent = "选择平台与专属风格即可立即生效；未设置的平台继续使用上方默认风格。";
      return;
    }
    const style = map.get(name);
    if (style) {
      note.textContent = "当前「" + name + "」使用专属风格「" + style + "」；选择「跟随默认」可取消该平台的单独设置。";
    } else {
      note.textContent = "当前「" + name + "」跟随默认风格「" + currentCardStyle() + "」；在右侧选择其他风格即可单独覆盖。";
    }
  }

  function refreshPlatformStyleDefaultLabel() {
    const manager = $("[data-platform-style-manager]");
    if (!manager) return;
    const styleSel = $(".platform-style-value", manager);
    if (!styleSel) return;
    const defaultOpt = styleSel.querySelector('option[value="__default__"]');
    if (defaultOpt) defaultOpt.textContent = "跟随默认（" + currentCardStyle() + "）";
  }

  function syncPlatformStyleManager() {
    const manager = $("[data-platform-style-manager]");
    if (!manager) return;
    const hidden = platformStyleManagerHidden(manager);
    const platformSel = $(".platform-style-platform", manager);
    const styleSel = $(".platform-style-value", manager);
    if (!hidden || !platformSel || !styleSel) return;
    const map = platformStyleManagerValues(manager);
    const names = platformStyleOptionNames(map);
    const namesSig = names.join("\u0001");
    if (platformSel.dataset.optionsSig !== namesSig) {
      const current = platformSel.value;
      platformSel.innerHTML = names
        .map((name) => '<option value="' + esc(name) + '">' + esc(name) + "</option>")
        .join("");
      platformSel.dataset.optionsSig = namesSig;
      if (current && names.indexOf(current) !== -1) platformSel.value = current;
    }
    const defaultStyle = currentCardStyle();
    const styles = cardStyleOptionList();
    const styleSig = styles.join("\u0001") + "\u0002" + defaultStyle;
    if (styleSel.dataset.optionsSig !== styleSig) {
      const currentStyle = styleSel.value;
      styleSel.innerHTML =
        '<option value="__default__">跟随默认（' + esc(defaultStyle) + "）</option>" +
        styles.map((style) => '<option value="' + esc(style) + '">' + esc(style) + "</option>").join("");
      styleSel.dataset.optionsSig = styleSig;
      if (currentStyle && (currentStyle === "__default__" || styles.indexOf(currentStyle) !== -1)) {
        styleSel.value = currentStyle;
      }
    }
    if (!platformSel.value || names.indexOf(platformSel.value) === -1) {
      const firstConfigured = map.size ? map.keys().next().value : "";
      platformSel.value = firstConfigured || names[0] || "";
    }
    styleSel.value = map.get(platformSel.value) || "__default__";
    renderPlatformStyleChips(manager);
    updatePlatformStyleNote(manager);
  }

  function applyPlatformStyleChoice(manager, value) {
    const hidden = platformStyleManagerHidden(manager);
    const platformSel = $(".platform-style-platform", manager);
    if (!hidden || !platformSel) return;
    const name = platformSel.value || "";
    if (!name) return;
    const map = platformStyleManagerValues(manager);
    if (value === "__default__") {
      map.delete(name);
    } else {
      const style = validCardStyle(value);
      if (!style) return;
      map.set(name, style);
    }
    hidden.value = serializePlatformStyleMap(map);
    refreshDirtyFields();
    scheduleConfigSave();
    renderPlatformStyleChips(manager);
    updatePlatformStyleNote(manager);
  }

  function platformStyleManagerControl(field, value) {
    const id = "cfg-" + field.key;
    const key = esc(field.key);
    const current = value == null ? "" : String(value);
    const initialMap = parsePlatformStyleText(current);
    const names = platformStyleOptionNames(initialMap);
    const styles = cardStyleOptionList();
    return (
      '<div class="platform-style-manager" data-platform-style-manager>' +
      '<textarea id="' + id + '" class="sr-only" tabindex="-1" aria-hidden="true" data-cfg-key="' + key +
      '" data-cfg-type="text" spellcheck="false" autocomplete="off" hidden>' + esc(current) + "</textarea>" +
      '<div class="platform-style-row">' +
      '<label class="platform-style-field" for="platform-style-platform"><span>平台</span>' +
      '<select id="platform-style-platform" class="input platform-style-platform">' +
      names.map((name) => '<option value="' + esc(name) + '">' + esc(name) + "</option>").join("") +
      "</select></label>" +
      '<label class="platform-style-field" for="platform-style-value"><span>专属风格</span>' +
      '<select id="platform-style-value" class="input platform-style-value">' +
      '<option value="__default__">跟随默认</option>' +
      styles.map((style) => '<option value="' + esc(style) + '">' + esc(style) + "</option>").join("") +
      "</select></label>" +
      "</div>" +
      '<div class="cookie-chips platform-style-chips" data-platform-style-list></div>' +
      '<p class="cookie-help" data-platform-style-note>选择平台与专属风格即可立即生效；未设置的平台继续使用上方默认风格。</p>' +
      "</div>"
    );
  }

  function fieldControl(field, value) {
    const id = "cfg-" + field.key;
    const key = esc(field.key);
    const type = field.type || "string";
    if (field.key === "platform_cookies") return cookieManagerControl(field, value);
    if (field.key === "card_platform_styles") return platformStyleManagerControl(field, value);
    if (type === "bool") {
      return (
        '<label class="switch" for="' + id + '">' +
        '<input type="checkbox" id="' + id + '" data-cfg-key="' + key + '" data-cfg-type="bool"' + (value ? " checked" : "") + " />" +
        '<span class="switch-track" aria-hidden="true"><span class="switch-knob"></span></span>' +
        "</label>"
      );
    }
    if (type === "int") {
      const slider = field.slider || {};
      const attrs =
        'type="number" class="input input-number"' +
        (slider.min != null ? ' min="' + esc(slider.min) + '"' : "") +
        (slider.max != null ? ' max="' + esc(slider.max) + '"' : "") +
        (slider.step != null ? ' step="' + esc(slider.step) + '"' : "");
      const range =
        slider.min != null || slider.max != null
          ? '<div class="field-range">' + esc(slider.min != null ? slider.min : "") + " – " + esc(slider.max != null ? slider.max : "") +
            (slider.step != null ? " · 步进 " + esc(slider.step) : "") + "</div>"
          : "";
      return (
        '<input id="' + id + '" ' + attrs + ' data-cfg-key="' + key + '" data-cfg-type="int" value="' +
        esc(value == null ? "" : value) + '" />' + range
      );
    }
    if (type === "string" && Array.isArray(field.options) && field.options.length) {
      if (field.key === "card_style") return cardStylePickerControl(field, value);
      if (field.key === "card_font_zh" || field.key === "card_font_en") return fontChoiceControl(field, value);
      return (
        '<select id="' + id + '" class="input" data-cfg-key="' + key + '" data-cfg-type="string">' +
        field.options
          .map((opt) => '<option value="' + esc(opt) + '"' + (opt === value ? " selected" : "") + ">" + esc(opt) + "</option>")
          .join("") +
        "</select>"
      );
    }
    if (type === "list") {
      const items = Array.isArray(value) ? value : [];
      if (Array.isArray(field.options) && field.options.length) {
        const chosen = new Set(items);
        return (
          '<div class="chip-options' + (field.options.length > 12 ? " is-scroll" : "") + '" id="' + id + '" data-cfg-key="' + key + '" data-cfg-type="list-options">' +
          field.options
            .map((opt) =>
              '<label class="check-chip' + (chosen.has(opt) ? " is-checked" : "") + '">' +
              '<input type="checkbox" value="' + esc(opt) + '"' + (chosen.has(opt) ? " checked" : "") + " />" +
              "<span>" + esc(opt) + "</span></label>"
            )
            .join("") +
          "</div>"
        );
      }
      return (
        '<textarea id="' + id + '" class="input textarea" rows="' + Math.min(6, Math.max(2, items.length + 1)) +
        '" data-cfg-key="' + key + '" data-cfg-type="list" spellcheck="false" placeholder="每行填写一项">' +
        esc(items.join("\n")) + "</textarea>"
      );
    }
    if (type === "text") {
      return (
        '<textarea id="' + id + '" class="input textarea" rows="4" data-cfg-key="' + key +
        '" data-cfg-type="text" spellcheck="false" autocomplete="off">' + esc(value == null ? "" : value) + "</textarea>"
      );
    }
    return (
      '<input id="' + id + '" class="input" type="' + (field.secret ? "password" : "text") +
      '" data-cfg-key="' + key + '" data-cfg-type="text" autocomplete="off" spellcheck="false" value="' +
      esc(value == null ? "" : value) + '" />'
    );
  }

  function currentSendControls() {
    return (state.configControls && state.configControls.send) || {};
  }

  function currentCardStyle() {
    const send = currentSendControls();
    return send.card_style && send.card_style.value ? normalizeCardStyle(send.card_style.value) : "毛玻璃";
  }

  function updateCardStyleUi() {
    const send = currentSendControls();
    const styleEl = send.card_style;
    const style = styleEl ? normalizeCardStyle(styleEl.value) : "毛玻璃";
    $$("[data-card-style-pick]").forEach((btn) => {
      const active = btn.dataset.cardStylePick === style;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    const note = $("[data-card-style-note]");
    refreshPlatformStyleDefaultLabel();
    if (!note) return;
    const enabled = send.summary_enabled ? !!send.summary_enabled.checked : true;
    const modeEl = send.summary_mode;
    const mode = modeEl ? modeEl.value : "文字+卡片";
    const cardOn = enabled && (mode === "渲染卡片" || mode === "文字+卡片");
    if (cardOn) {
      note.className = "card-style-note is-ok";
      note.innerHTML =
        '<span>当前发送方式：<strong>' + esc(mode) + "</strong>，默认风格已选中「" + esc(style || "—") +
        "」；点击卡片即时切换，下方可按平台单独指定风格。</span>";
    } else {
      note.className = "card-style-note is-warn";
      note.innerHTML =
        '<span>当前摘要模式为「' + esc(enabled ? mode : "未开启摘要") +
        "」，信息卡片不会随消息发送，切换风格暂时看不到效果。</span>" +
        '<button type="button" class="btn primary small" data-enable-card-send>改为发送卡片</button>';
    }
  }

  function applyCardPreviewImages() {
    const previews = state.cardPreviews || {};
    $$("[data-card-preview-img]").forEach((img) => {
      const style = img.dataset.cardPreviewImg || "";
      const item = previews[style];
      const thumb = img.parentElement;
      const stateEl = thumb ? thumb.querySelector(".card-style-thumb-state") : null;
      if (item && item.data_url) {
        if (img.getAttribute("src") !== item.data_url) img.src = item.data_url;
        img.hidden = false;
        if (stateEl) stateEl.hidden = true;
        if (thumb) thumb.classList.add("is-ready");
      } else {
        img.hidden = true;
        if (thumb) thumb.classList.remove("is-ready");
        if (stateEl) {
          stateEl.hidden = false;
          stateEl.textContent = state.cardPreviewError ? "预览不可用" : "预览生成中…";
        }
      }
    });
  }

  function previewDraftParams() {
    const send = currentSendControls();
    return {
      theme: send.card_theme && send.card_theme.value ? send.card_theme.value : "自动",
      font_zh: send.card_font_zh && send.card_font_zh.value ? send.card_font_zh.value : "跟随风格",
      font_en: send.card_font_en && send.card_font_en.value ? send.card_font_en.value : "跟随风格",
    };
  }

  function scheduleCardPreviewRefresh(delay) {
    clearTimeout(state.cardPreviewTimer);
    state.cardPreviewTimer = setTimeout(() => {
      state.cardPreviewTimer = 0;
      loadCardPreviews();
    }, delay == null ? 220 : delay);
  }

  async function loadCardPreviews() {
    const picker = $("[data-card-style-picker]");
    if (!picker) return;
    const params = previewDraftParams();
    const styleNames = $$("[data-card-style-pick]")
      .map((btn) => btn.dataset.cardStylePick || "")
      .filter(Boolean);
    const key = JSON.stringify(params) + "|" + styleNames.join(",");
    const existing = state.cardPreviews || {};
    const hasAll = styleNames.length > 0 && styleNames.every((name) => existing[name] && existing[name].data_url);
    if (state.cardPreviewKey === key && hasAll) {
      applyCardPreviewImages();
      return;
    }
    state.cardPreviewKey = key;
    const seq = ++state.cardPreviewSeq;
    state.cardPreviewError = "";
    const statusEl = $("[data-card-preview-status]");
    if (statusEl) statusEl.textContent = "正在渲染 " + styleNames.length + " 种风格预览…";
    applyCardPreviewImages();
    try {
      const data = await api("card-preview", { params });
      if (seq !== state.cardPreviewSeq) return;
      state.cardPreviews = (data && data.previews) || {};
      applyCardPreviewImages();
      if (statusEl) {
        const resolved = [data && data.sample_resolved_zh, data && data.sample_resolved_en]
          .filter(Boolean)
          .join(" + ");
        const zhFollow = !params.font_zh || params.font_zh === "跟随风格";
        const enFollow = !params.font_en || params.font_en === "跟随风格";
        if (zhFollow && enFollow) {
          statusEl.textContent = "预览字体：跟随风格（各风格自动搭配）";
        } else {
          statusEl.textContent = resolved ? "预览字体：" + resolved : "点击卡片即可切换发送消息的卡片风格";
        }
      }
    } catch (err) {
      if (seq !== state.cardPreviewSeq) return;
      state.cardPreviewError = err && err.message ? err.message : String(err || "预览失败");
      state.cardPreviews = null;
      state.cardPreviewKey = "";
      applyCardPreviewImages();
      if (statusEl) statusEl.textContent = "预览生成失败：" + state.cardPreviewError;
    }
  }

  function fontEntryByName(name) {
    if (!state.fonts) return null;
    return (state.fonts.fonts || []).find((item) => item.name === name) || null;
  }

  function fontLangSummary(status, lang) {
    if (!status) return null;
    if (status.langs && status.langs[lang]) return status.langs[lang];
    const list = (status.fonts || []).filter((item) => item.lang === lang);
    const installed = list.filter((item) => item.installed).length;
    return {
      installed: installed,
      total: list.length,
      all_installed: list.length > 0 && installed === list.length,
      total_size_mb: Math.round(list.reduce((sum, item) => sum + (Number(item.size_mb) || 0), 0) * 10) / 10,
    };
  }

  function updateFontUi() {
    const status = state.fonts;
    ["card_font_zh", "card_font_en"].forEach((key) => {
      const controls = currentSendControls();
      const sel = controls[key] || $("#settings-groups [data-cfg-key='" + key + "']");
      if (!sel) return;
      const style = currentCardStyle();
      const pair = status && status.style_pairs ? status.style_pairs[style] || null : null;
      Array.from(sel.options || []).forEach((opt) => {
        const value = opt.value;
        let suffix = "";
        if (value === "跟随风格") {
          if (pair) {
            const pairName = key === "card_font_zh" ? pair[0] : pair[1];
            const pairEntry = fontEntryByName(pairName);
            suffix = "（" + pairName + (pairEntry && !pairEntry.available ? " · 需安装" : "") + "）";
          }
        } else if (value !== "系统字体") {
          const entry = fontEntryByName(value);
          if (entry) suffix = entry.installed ? " · 已安装" : entry.bundled ? " · 内置" : " · 需安装字体包";
        }
        const label = value + suffix;
        if (opt.textContent !== label) opt.textContent = label;
      });
      const note = $("[data-font-note='" + key + "']");
      if (note && status) {
        const value = sel.value || "跟随风格";
        if (value === "跟随风格" && pair) {
          const pairName = key === "card_font_zh" ? pair[0] : pair[1];
          const pairEntry = fontEntryByName(pairName);
          const pairState = !pairEntry ? "" : pairEntry.installed
            ? "（完整字体包）"
            : pairEntry.bundled ? "（内置精简字符集）" : "（尚未安装）";
          note.textContent = "跟随「" + style + "」自动搭配：" + pairName + pairState;
        } else if (value === "系统字体") {
          note.textContent = "旧版兼容选项：为保证各设备显示一致，仍使用内置开源字体。";
        } else {
          const entry = fontEntryByName(value);
          note.textContent = entry
            ? entry.style + " · " + entry.license + (entry.installed
              ? " · 已安装完整字体"
              : entry.bundled ? " · 内置精简字符集（覆盖 GB2312 常用汉字与符号）" : " · 尚未安装")
            : "";
        }
      }
    });
    const zh = fontLangSummary(status, "zh");
    const en = fontLangSummary(status, "en");
    const zhInfo = $("[data-font-pack-info='zh']");
    const enInfo = $("[data-font-pack-info='en']");
    if (status && zhInfo && zh) {
      zhInfo.textContent =
        zh.all_installed && en && en.all_installed
          ? "完整字体包已安装（" + status.installed + "/" + status.total + "：中文 " + zh.installed + "/" + zh.total +
            " · 英文 " + en.installed + "/" + en.total + "） · 全部 SIL OFL 1.1 开源可商用"
          : "当前使用插件内置的精简字符集（已覆盖常用汉字与符号，无需安装；生僻字/繁体靠完整包补齐）" +
            " · 完整包约 " + status.total_size_mb + " MB（SIL OFL 1.1 开源可商用），中文已安装 " +
            zh.installed + "/" + zh.total;
    }
    if (status && enInfo && en) {
      enInfo.textContent = en.all_installed
        ? "英文字体已完整安装（" + en.installed + "/" + en.total + "） · 全部 SIL OFL 1.1 开源可商用"
        : "英文字体已安装 " + en.installed + "/" + en.total + " · " + en.total + " 款约 " + en.total_size_mb +
          " MB（SIL OFL 1.1 开源可商用）";
    }
    if (status) {
      $$("[data-install-font-pack]").forEach((btn) => {
        const target = btn.dataset.installFontPack || "all";
        const meta = FONT_PACK_TARGETS[target] || FONT_PACK_TARGETS.all;
        const summary = target === "all" ? status : fontLangSummary(status, target);
        const done = !!(summary && summary.all_installed);
        const busyTarget = state.fontInstallBusy || "";
        btn.disabled = !!busyTarget || !state.config || !state.config.editable || done;
        if (busyTarget) {
          btn.textContent = busyTarget === target ? "正在下载" + meta.label + "…" : "字体下载中…";
        } else if (done) {
          btn.textContent = meta.label + "已安装";
        } else if (summary && summary.installed > 0) {
          btn.textContent = "补齐" + meta.label;
        } else {
          btn.textContent = meta.button;
        }
      });
    }
  }

  async function loadFontStatus(force) {
    if (state.fontsLoading) return;
    if (state.fonts && !force) {
      updateFontUi();
      return;
    }
    state.fontsLoading = true;
    try {
      const data = await api("fonts");
      state.fonts = data;
      state.fontsLoading = false;
      updateFontUi();
      state.cardPreviewKey = "";
      scheduleCardPreviewRefresh(20);
    } catch (err) {
      state.fontsLoading = false;
      const message = "字体状态读取失败：" + (err && err.message ? err.message : String(err || ""));
      $$("[data-font-pack-info]").forEach((info) => {
        info.textContent = message;
      });
    }
  }

  async function installFontPack(target) {
    if (state.fontInstallBusy) return;
    const key = FONT_PACK_TARGETS[target] ? target : "all";
    const meta = FONT_PACK_TARGETS[key];
    state.fontInstallBusy = key;
    updateFontUi();
    const statusEl = $("[data-card-preview-status]");
    if (statusEl) statusEl.textContent = "正在下载开源" + meta.label + "（" + meta.size + "），请保持页面开启…";
    try {
      const body = meta.only ? { only: meta.only.slice() } : {};
      const res = await api("fonts/install", { method: "POST", body });
      if (res && res.data && res.data.status) state.fonts = res.data.status;
      state.fontInstallBusy = "";
      updateFontUi();
      state.cardPreviewKey = "";
      scheduleCardPreviewRefresh(30);
      toast((res && res.message) || meta.label + "安装完成", res && res.ok === false ? "err" : "ok");
    } catch (err) {
      state.fontInstallBusy = "";
      updateFontUi();
      toast((err && err.message) || meta.label + "安装失败", "err");
    }
  }

  function syncSettingsSpecialUi() {
    updateCardStyleUi();
    updateFontUi();
    applyCardPreviewImages();
    syncCookieManager();
    syncPlatformStyleManager();
    if ($("[data-card-style-picker]")) {
      if (!state.fonts && !state.fontsLoading) loadFontStatus();
      scheduleCardPreviewRefresh(40);
    }
  }

  function updateEditableChip(data) {
    const chip = $("#settings-editable-chip");
    if (!chip) return;
    const editable = !!(data && data.editable);
    chip.textContent = editable ? "可编辑 · 自动同步" : "只读";
    chip.className = "chip " + (editable ? "ok" : "");
  }

  function buildSettingsSections(schema) {
    return (schema || []).map((group) => {
      const groupKey = group.key || "";
      const meta = SETTINGS_SECTIONS_META.find((item) => item.key === groupKey) || {};
      const fields = Array.isArray(group.fields) ? group.fields : [];
      const byKey = new Map(fields.map((field) => [field.key, field]));
      const used = new Set();
      const subsections = [];
      (meta.subs || []).forEach((sub) => {
        const picked = (sub.keys || []).map((k) => byKey.get(k)).filter(Boolean);
        picked.forEach((field) => used.add(field.key));
        if (picked.length) {
          subsections.push({ id: sub.id, title: sub.title, desc: sub.desc || "", fields: picked });
        }
      });
      const rest = fields.filter((field) => !used.has(field.key));
      if (rest.length) {
        subsections.push({ id: "more", title: "更多选项", desc: "其他配置项", fields: rest });
      }
      return {
        key: groupKey,
        title: meta.title || group.title || groupKey,
        blurb: meta.blurb || "",
        tabs: meta.tabs || meta.title || group.title || groupKey,
        fields,
        subsections,
      };
    });
  }

  function renderSettingsTabs(sections) {
    const bar = $("#settings-tabs");
    if (!bar) return;
    if (!sections.some((section) => section.key === state.settingsSection)) {
      state.settingsSection = sections.length ? sections[0].key : "api";
    }
    bar.innerHTML = sections
      .map((section) => {
        const active = section.key === state.settingsSection;
        return (
          '<button type="button" role="tab" id="settings-tab-' + esc(section.key) + '" class="settings-tab' +
          (active ? " is-active" : "") +
          '" data-section-tab="' + esc(section.key) + '" aria-controls="settings-section-' + esc(section.key) +
          '" aria-selected="' + (active ? "true" : "false") + '">' +
          "<span>" + esc(section.tabs || section.title) + "</span>" +
          '<span class="settings-tab-count">' + section.fields.length + "</span>" +
          '<span class="settings-tab-dirty" hidden></span>' +
          "</button>"
        );
      })
      .join("");
  }

  function formatDefault(field) {
    const value = field.default;
    if (value == null || value === "") return "空";
    if (typeof value === "boolean") return value ? "开启" : "关闭";
    if (Array.isArray(value)) return value.length ? value.join("、") : "空";
    return String(value);
  }

  function buildFieldHtml(groupKey, field, value) {
    const type = field.type || "string";
    const wide = type === "text" || type === "list" || field.key === "card_style" ||
      field.key === "card_font_zh" || field.key === "card_font_en" ||
      field.key === "custom_font_path";
    const isBool = type === "bool";
    const desc = field.description || field.key;
    const hintText = field.hint || "";
    const fieldId = groupKey + "." + field.key;
    const searchText = [desc, field.key, hintText, groupKey].join(" ").toLowerCase();
    const defaultText = formatDefault(field);
    const labelTip = [field.key === "platform_cookies" ? "" : hintText, "默认：" + defaultText]
      .filter(Boolean)
      .join(" ｜ ");
    return (
      '<div class="form-item' + (wide ? " form-item--wide" : "") + (isBool ? " form-item--bool" : "") + '"' +
      ' data-cfg-field="' + esc(fieldId) + '" data-cfg-group="' + esc(groupKey) + '"' +
      ' data-cfg-keyname="' + esc(field.key) + '"' +
      ' data-search-text="' + esc(searchText) + '">' +
      '<div class="form-label-row">' +
      '<div class="form-label-text">' +
      "<label" + (isBool ? "" : ' for="cfg-' + esc(field.key) + '"') +
      ' title="' + esc(labelTip) + '">' + esc(desc) + "</label>" +
      '<span class="field-dirty" hidden>已修改</span>' +
      '<button type="button" class="field-reset" data-reset-field="' + esc(fieldId) +
      '" title="恢复默认值（默认：' + esc(defaultText) + '）">恢复默认</button>' +
      "</div>" +
      (isBool ? fieldControl(field, value) : "") +
      "</div>" +
      (isBool ? "" : fieldControl(field, value)) +
      "</div>"
    );
  }

  function renderSettingsForm(data) {
    const holder = $("#settings-groups");
    if (!holder) return;
    const schema = Array.isArray(data.schema) ? data.schema : [];
    const values = data.values || {};
    const editable = !!data.editable;
    const sig = schemaSignature(schema);
    if (sig !== state.configSchemaSig || !state.configControls || !state.configSections) {
      state.configSchemaSig = sig;
      const controls = {};
      const fieldMeta = {};
      const sections = buildSettingsSections(schema);
      if (!state.settingsCollapsedInit) {
        const defaults = [];
        sections.forEach((section) => {
          (section.subsections || []).forEach((sub, idx) => {
            if (idx > 0) defaults.push(section.key + ":" + sub.id);
          });
        });
        state.settingsCollapsed = defaults;
        state.settingsCollapsedInit = true;
      }
      state.configSections = sections;
      holder.innerHTML = sections
        .map((section) => {
          const groupKey = section.key;
          const groupValues = values[groupKey] || {};
          controls[groupKey] = {};
          const subsHtml = section.subsections
            .map((sub) => {
              const fieldsHtml = sub.fields
                .map((field) => {
                  fieldMeta[groupKey + "." + field.key] = field;
                  return buildFieldHtml(groupKey, field, groupValues[field.key]);
                })
                .join("");
              return (
                '<section class="settings-subgroup" data-subgroup="' + esc(groupKey + ":" + sub.id) + '">' +
                '<button type="button" class="settings-subgroup-head" aria-expanded="true">' +
                '<span class="subgroup-caret" aria-hidden="true"></span>' +
                '<span class="subgroup-title"><strong>' + esc(sub.title) + "</strong>" +
                (sub.desc ? "<small>" + esc(sub.desc) + "</small>" : "") + "</span>" +
                '<span class="settings-subgroup-count" data-total="' + sub.fields.length + '">' + sub.fields.length + " 项</span>" +
                "</button>" +
                '<div class="settings-subgroup-body"><div class="form-grid">' + fieldsHtml + "</div></div>" +
                "</section>"
              );
            })
            .join("");
          return (
            '<section class="settings-group" id="settings-section-' + esc(groupKey) + '" data-group="' + esc(groupKey) + '" role="tabpanel" aria-labelledby="settings-tab-' + esc(groupKey) + '">' +
            '<div class="settings-group-head"><div>' +
            "<h4>" + esc(section.title) + "</h4>" +
            (section.blurb ? '<p class="settings-group-desc">' + esc(section.blurb) + "</p>" : "") +
            "</div></div>" +
            subsHtml +
            "</section>"
          );
        })
        .join("");
      // Cache control references so values can be refreshed without rebuilding.
      $$("#settings-groups .settings-group").forEach((groupEl) => {
        const groupKey = groupEl.dataset.group || "";
        controls[groupKey] = controls[groupKey] || {};
        $$("[data-cfg-key]", groupEl).forEach((el) => {
          controls[groupKey][el.dataset.cfgKey] = el;
        });
      });
      state.configControls = controls;
      state.configFieldMeta = fieldMeta;
      renderSettingsTabs(sections);
      bindSettingsControls();
    }
    applyConfigValues(values);
    $$("#settings-groups [data-cfg-key], #cfg-save").forEach((el) => {
      el.disabled = !editable;
    });
    updateEditableChip(data);
    refreshDirtyFields();
    applyConfigFilter();
    syncSettingsSpecialUi();
  }

  function setControlValue(el, value) {
    const type = el.dataset.cfgType;
    if (type === "bool") {
      if (el.checked !== !!value) el.checked = !!value;
      return;
    }
    if (type === "int") {
      const next = value == null ? "" : String(value);
      if (el.value !== next) el.value = next;
      return;
    }
    if (type === "list-options") {
      const chosen = new Set(Array.isArray(value) ? value : []);
      $$('input[type="checkbox"]', el).forEach((box) => {
        const checked = chosen.has(box.value);
        if (box.checked !== checked) box.checked = checked;
        if (box.parentElement) box.parentElement.classList.toggle("is-checked", checked);
      });
      return;
    }
    if (type === "list") {
      const next = (Array.isArray(value) ? value : []).join("\n");
      if (el.value !== next) el.value = next;
      return;
    }
    const next = value == null ? "" : String(value);
    if (el.value !== next) el.value = next;
  }

  function applyConfigValues(values) {
    const controls = state.configControls || {};
    Object.keys(controls).forEach((groupKey) => {
      const groupValues = (values && values[groupKey]) || {};
      Object.keys(controls[groupKey]).forEach((key) => {
        setControlValue(controls[groupKey][key], groupValues[key]);
      });
    });
  }

  function collectConfigValues() {
    const payload = {};
    const controls = state.configControls || {};
    Object.keys(controls).forEach((groupKey) => {
      const section = {};
      Object.keys(controls[groupKey]).forEach((key) => {
        const el = controls[groupKey][key];
        const type = el.dataset.cfgType;
        if (type === "bool") {
          section[key] = !!el.checked;
        } else if (type === "int") {
          const num = Number(el.value);
          section[key] = Number.isFinite(num) ? Math.round(num) : 0;
        } else if (type === "list-options") {
          section[key] = $$('input[type="checkbox"]:checked', el).map((box) => box.value);
        } else if (type === "list") {
          section[key] = el.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
        } else {
          section[key] = el.value;
        }
      });
      payload[groupKey] = section;
    });
    return payload;
  }

  function controlTypedValue(el) {
    const type = el.dataset.cfgType;
    if (type === "bool") return !!el.checked;
    if (type === "int") {
      const num = Number(el.value);
      return Number.isFinite(num) ? Math.round(num) : 0;
    }
    if (type === "list-options") {
      return $$('input[type="checkbox"]:checked', el).map((box) => box.value);
    }
    if (type === "list") {
      return el.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    }
    return el.value;
  }

  function fieldIsDirty(el, field) {
    const type = field.type || "string";
    const value = controlTypedValue(el);
    const rawDefault = field.default;
    if (type === "bool") return !!value !== !!rawDefault;
    if (type === "int") {
      const num = Number(value);
      const def = rawDefault == null || rawDefault === "" ? null : Number(rawDefault);
      return !(Number.isFinite(num) && def != null && Math.round(num) === Math.round(def));
    }
    if (type === "list" || type === "list-options") {
      const left = Array.isArray(value) ? value.slice().sort() : [];
      const right = Array.isArray(rawDefault) ? rawDefault.slice().sort() : [];
      return JSON.stringify(left) !== JSON.stringify(right);
    }
    const def = rawDefault == null ? "" : String(rawDefault);
    return String(value == null ? "" : value) !== def;
  }

  function refreshDirtyFields() {
    const meta = state.configFieldMeta || {};
    let totalDirty = 0;
    const sectionDirty = {};
    $$("#settings-groups [data-cfg-field]").forEach((wrap) => {
      const field = meta[wrap.dataset.cfgField];
      const el = $("[data-cfg-key]", wrap);
      if (!field || !el) return;
      const dirty = fieldIsDirty(el, field);
      wrap.classList.toggle("is-dirty", dirty);
      const badge = $(".field-dirty", wrap);
      if (badge) badge.hidden = !dirty;
      if (dirty) {
        totalDirty += 1;
        const g = wrap.dataset.cfgGroup || "";
        sectionDirty[g] = (sectionDirty[g] || 0) + 1;
      }
    });
    const chip = $("#cfg-dirty-count");
    if (chip) {
      chip.hidden = totalDirty === 0;
      chip.textContent = totalDirty + " 项已修改";
    }
    $$("#settings-tabs [data-section-tab]").forEach((btn) => {
      const badge = $(".settings-tab-dirty", btn);
      if (!badge) return;
      const count = sectionDirty[btn.dataset.sectionTab] || 0;
      badge.hidden = count === 0;
      badge.textContent = String(count);
    });
  }

  function refreshToggleAllButton() {
    const btn = $("#cfg-toggle-all");
    if (!btn) return;
    btn.hidden = !!state.settingsSearch;
    const subs = $$("#settings-groups .settings-subgroup").filter((el) => !el.hidden);
    btn.textContent = subs.some((el) => el.classList.contains("is-collapsed")) ? "展开全部" : "收起全部";
  }

  function applyConfigFilter() {
    cancelFrame("configFilterFrame");
    const input = $("#cfg-search");
    const query = (input && input.value ? input.value : "").trim().toLowerCase();
    state.settingsSearch = query;
    const collapsed = new Set(state.settingsCollapsed || []);
    let totalVisible = 0;
    $$("#settings-groups .settings-group").forEach((sectionEl) => {
      const sectionKey = sectionEl.dataset.group || "";
      const sectionActive = query ? true : sectionKey === state.settingsSection;
      let sectionVisible = 0;
      $$(".settings-subgroup", sectionEl).forEach((subEl) => {
        let visible = 0;
        $$("[data-cfg-field]", subEl).forEach((fieldEl) => {
          const haystack = fieldEl.dataset.searchText || fieldEl.textContent.toLowerCase();
          const textMatch = !query || haystack.indexOf(query) !== -1;
          fieldEl.hidden = !textMatch;
          if (textMatch) visible += 1;
        });
        const subId = subEl.dataset.subgroup || "";
        subEl.hidden = !sectionActive || visible === 0;
        subEl.classList.toggle("is-collapsed", query ? false : collapsed.has(subId));
        const head = $(".settings-subgroup-head", subEl);
        if (head) head.setAttribute("aria-expanded", subEl.classList.contains("is-collapsed") ? "false" : "true");
        const countEl = $(".settings-subgroup-count", subEl);
        if (countEl) {
          const total = Number(countEl.dataset.total || 0);
          if (query) countEl.textContent = visible + " 项";
          else if (visible !== total) countEl.textContent = visible + " / " + total + " 项";
          else countEl.textContent = total + " 项";
        }
        sectionVisible += visible;
      });
      sectionEl.hidden = !sectionActive || (query ? sectionVisible === 0 : false);
      if (!query && sectionActive && sectionVisible === 0) {
        // 子分组全部被折叠时仍保留分区本身，避免看起来像加载失败。
        sectionEl.hidden = sectionVisible === 0 && !$$(".settings-subgroup", sectionEl).length;
      }
      totalVisible += sectionVisible;
    });
    const emptyEl = $("#settings-empty");
    if (emptyEl) emptyEl.hidden = !(query && totalVisible === 0);
    refreshToggleAllButton();
    $$("#settings-tabs [data-section-tab]").forEach((btn) => {
      const active = btn.dataset.sectionTab === state.settingsSection;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", query ? "false" : active ? "true" : "false");
      btn.classList.toggle("is-dimmed", !!query);
    });
  }

  function queueConfigFilter() {
    const input = $("#cfg-search");
    state.settingsSearch = (input && input.value ? input.value : "").trim().toLowerCase();
    scheduleFrame("configFilterFrame", applyConfigFilter);
  }

  function toggleFieldHint(hint) {
    if (!hint) return;
    const open = hint.classList.toggle("is-open");
    hint.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function bindSettingsControls() {
    const holder = $("#settings-groups");
    if (!holder || holder.dataset.bound === "1") return;
    holder.dataset.bound = "1";
    holder.addEventListener("keydown", (event) => {
      const target = event.target;
      const hint = target && target.closest ? target.closest(".field-hint") : null;
      if (!hint) return;
      if (event.key === "Enter" || event.key === " " || event.key === "Spacebar") {
        event.preventDefault();
        toggleFieldHint(hint);
      }
    });
    holder.addEventListener("change", (event) => {
      const target = event.target;
      const cookieManager = target && target.closest ? target.closest("[data-cookie-manager]") : null;
      if (cookieManager) {
        if (target.classList && target.classList.contains("cookie-platform")) {
          const custom = $(".cookie-platform-custom", cookieManager);
          const valueInput = $(".cookie-value", cookieManager);
          if (target.value === "__custom__") {
            if (custom) { custom.hidden = false; custom.focus(); }
            if (valueInput) valueInput.value = "";
          } else {
            if (custom) { custom.hidden = true; custom.value = ""; }
            const map = cookieManagerValues(cookieManager);
            if (valueInput) valueInput.value = map.get(target.value) || "";
          }
          updateCookieEditor(cookieManager);
        }
        return;
      }
      const platformStyleManager = target && target.closest ? target.closest("[data-platform-style-manager]") : null;
      if (platformStyleManager) {
        if (target.classList && target.classList.contains("platform-style-platform")) {
          const styleSel = $(".platform-style-value", platformStyleManager);
          const map = platformStyleManagerValues(platformStyleManager);
          if (styleSel) styleSel.value = map.get(target.value) || "__default__";
          renderPlatformStyleChips(platformStyleManager);
          updatePlatformStyleNote(platformStyleManager);
          return;
        }
        if (target.classList && target.classList.contains("platform-style-value")) {
          applyPlatformStyleChoice(platformStyleManager, target.value);
          return;
        }
      }
      if (!target || !target.dataset || (!target.dataset.cfgKey && !(target.closest && target.closest("[data-cfg-key]")))) return;
      if (target.type === "checkbox" && target.parentElement && target.parentElement.classList.contains("check-chip")) {
        target.parentElement.classList.toggle("is-checked", target.checked);
      }
      const keyEl = target.dataset && target.dataset.cfgKey ? target : (target.closest ? target.closest("[data-cfg-key]") : null);
      const changedKey = keyEl && keyEl.dataset ? keyEl.dataset.cfgKey || "" : "";
      refreshDirtyFields();
      if (
        changedKey === "card_style" || changedKey === "card_theme" ||
        changedKey === "card_font_zh" || changedKey === "card_font_en" ||
        changedKey === "summary_mode" || changedKey === "summary_enabled"
      ) {
        updateCardStyleUi();
        updateFontUi();
        if (changedKey === "card_theme" || changedKey === "card_font_zh" || changedKey === "card_font_en") {
          scheduleCardPreviewRefresh();
        }
      }
      scheduleConfigSave();
    });
    holder.addEventListener("input", (event) => {
      const target = event.target;
      if (!target || target.dataset.cfgType !== "text") return;
      if (target.tagName === "INPUT" && target.type !== "password") {
        refreshDirtyFields();
        scheduleConfigSave();
      }
    });
    holder.addEventListener("click", (event) => {
      const target = event.target;
      if (!target || !target.closest) return;
      const cookieManager = target.closest("[data-cookie-manager]");
      if (cookieManager) {
        if (target.closest("[data-cookie-save]")) { saveCookiePlatform(cookieManager); return; }
        if (target.closest("[data-cookie-clear]")) { deleteCookiePlatform(cookieManager); return; }
        const pick = target.closest("[data-cookie-pick]");
        if (pick) {
          loadCookiePlatform(cookieManager, pick.dataset.cookiePick || "");
          updateCookieEditor(cookieManager);
          return;
        }
      }
      const platformStylePick = target.closest("[data-platform-style-pick]");
      if (platformStylePick) {
        const manager = platformStylePick.closest("[data-platform-style-manager]");
        if (manager) {
          const platformSel = $(".platform-style-platform", manager);
          const styleSel = $(".platform-style-value", manager);
          const picked = platformStylePick.dataset.platformStylePick || "";
          if (platformSel && picked) {
            ensurePlatformStyleOption(platformSel, picked);
            platformSel.value = picked;
            const map = platformStyleManagerValues(manager);
            if (styleSel) styleSel.value = map.get(picked) || "__default__";
            renderPlatformStyleChips(manager);
            updatePlatformStyleNote(manager);
          }
        }
        return;
      }
      const stylePick = target.closest("[data-card-style-pick]");
      if (stylePick) {
        const style = stylePick.dataset.cardStylePick || "";
        const styleEl = (state.configControls && state.configControls.send && state.configControls.send.card_style) ||
          $("#settings-groups [data-cfg-key='card_style']");
        if (styleEl && style) {
          setControlValue(styleEl, style);
          updateCardStyleUi();
          updateFontUi();
          refreshDirtyFields();
          scheduleConfigSave();
        }
        return;
      }
      const enableCard = target.closest("[data-enable-card-send]");
      if (enableCard) {
        const send = (state.configControls && state.configControls.send) || {};
        if (send.summary_enabled) setControlValue(send.summary_enabled, true);
        if (send.summary_mode) setControlValue(send.summary_mode, "文字+卡片");
        updateCardStyleUi();
        refreshDirtyFields();
        scheduleConfigSave();
        toast("已改为发送「文字+卡片」，稍后自动保存", "ok");
        return;
      }
      const installFontBtn = target.closest("[data-install-font-pack]");
      if (installFontBtn) {
        installFontPack(installFontBtn.dataset.installFontPack || "all");
        return;
      }
      const resetBtn = target.closest(".field-reset");
      if (resetBtn) {
        const fid = resetBtn.dataset.resetField || "";
        const dot = fid.indexOf(".");
        if (dot < 0) return;
        const groupKey = fid.slice(0, dot);
        const key = fid.slice(dot + 1);
        const controls = state.configControls || {};
        const el = controls[groupKey] && controls[groupKey][key];
        const field = (state.configFieldMeta || {})[fid];
        if (!el || !field) return;
        setControlValue(el, field.default);
        refreshDirtyFields();
        syncSettingsSpecialUi();
        scheduleConfigSave();
        return;
      }
      const subHead = target.closest(".settings-subgroup-head");
      if (subHead && !state.settingsSearch) {
        const subEl = subHead.closest(".settings-subgroup");
        if (!subEl) return;
        const subId = subEl.dataset.subgroup || "";
        const collapsed = new Set(state.settingsCollapsed || []);
        const nextCollapsed = !subEl.classList.contains("is-collapsed");
        if (nextCollapsed) collapsed.add(subId);
        else collapsed.delete(subId);
        state.settingsCollapsed = Array.from(collapsed);
        subEl.classList.toggle("is-collapsed", nextCollapsed);
        subHead.setAttribute("aria-expanded", nextCollapsed ? "false" : "true");
        refreshToggleAllButton();
        try {
          localStorage.setItem("pa.settings.collapsed", JSON.stringify(state.settingsCollapsed));
        } catch (err) {
          /* ignore */
        }
        return;
      }
      const hint = target.closest(".field-hint");
      if (hint) toggleFieldHint(hint);
    });
  }

  function applyRecommendedPreset() {
    const data = state.config;
    if (!data || !data.editable) {
      toast("当前配置不可编辑", "err");
      return;
    }
    if (!window.confirm("将把多数选项恢复为推荐值（保留解析服务地址、API Key、代理、Cookie、黑白名单与自定义域名），继续吗？")) return;
    const controls = state.configControls || {};
    const meta = state.configFieldMeta || {};
    Object.keys(controls).forEach((groupKey) => {
      Object.keys(controls[groupKey]).forEach((key) => {
        if (SETTINGS_PRESERVE_KEYS.has(key)) return;
        const field = meta[groupKey + "." + key];
        if (!field) return;
        const rec = SETTINGS_RECOMMENDED[groupKey] || {};
        const value = Object.prototype.hasOwnProperty.call(rec, key) ? rec[key] : field.default;
        setControlValue(controls[groupKey][key], value);
      });
    });
    refreshDirtyFields();
    syncSettingsSpecialUi();
    scheduleConfigSave();
    toast("已填入推荐配置，稍后自动保存", "ok");
  }

  function setConfigHint(text) {
    const hint = $("#cfg-save-hint");
    if (hint) hint.textContent = text;
  }

  function scheduleConfigSave() {
    const data = state.config;
    if (!data || !data.editable) return;
    state.configRevision += 1;
    clearTimeout(state.configSaveTimer);
    state.configSaveTimer = setTimeout(() => {
      state.configSaveTimer = null;
      saveConfig(true);
    }, 650);
    setConfigHint("等待自动保存…");
  }

  async function loadConfig() {
    const loadSeq = ++state.configLoadSeq;
    const revision = state.configRevision;
    const saveVersion = state.configSaveVersion;
    try {
      const data = await api("config");
      if (loadSeq !== state.configLoadSeq) return;
      // A response that started before an edit/write must not overwrite newer
      // local input or a newer save. The next poll can synchronize afterwards.
      if (
        revision !== state.configRevision ||
        saveVersion !== state.configSaveVersion ||
        state.configSaving ||
        state.configSaveTimer
      ) return;
      state.config = data;
      renderSettingsForm(data);
      setConfigHint(data.editable ? "修改会自动保存并同步到原配置；悬停字段名可查看说明与默认值。" : (data.notice || "当前配置为只读。"));
    } catch (err) {
      if (loadSeq !== state.configLoadSeq) return;
      setConfigHint("加载配置失败：" + (err.message || err));
    }
  }

  async function saveConfig(silent) {
    const data = state.config;
    if (!data) return;
    if (!data.editable) {
      if (!silent) toast(data.notice || "当前配置不可编辑", "err");
      return;
    }
    if (state.configSaving) {
      state.configSaveFollowup = true;
      setConfigHint("有修改待保存…");
      return;
    }
    clearTimeout(state.configSaveTimer);
    state.configSaveTimer = null;
    state.configSaveFollowup = false;
    state.configSaving = true;
    state.configSaveVersion += 1;
    const revision = state.configRevision;
    const btn = $("#cfg-save");
    if (btn) btn.disabled = true;
    if (!silent) setConfigHint("保存中…");
    try {
      const payload = collectConfigValues();
      const saved = await api("config", { method: "POST", body: payload });
      state.config = saved;
      const isCurrent = revision === state.configRevision;
      if (isCurrent) renderSettingsForm(saved);
      const stamp = new Date().toTimeString().slice(0, 8);
      setConfigHint(isCurrent
        ? (silent ? "已自动保存 " : (saved.message || "已保存") + " ") + stamp
        : "有修改待保存…");
      if (!silent && isCurrent) toast("配置已保存", "ok");
      loadStatus();
      loadStats();
    } catch (err) {
      setConfigHint("保存失败：" + (err.message || err));
      toast(err.message || "保存失败", "err");
    } finally {
      state.configSaving = false;
      const refreshBtn = $("#cfg-save");
      if (refreshBtn) refreshBtn.disabled = !(state.config && state.config.editable);
      if (state.configSaveFollowup || revision !== state.configRevision) {
        clearTimeout(state.configSaveTimer);
        state.configSaveFollowup = false;
        state.configSaveTimer = setTimeout(() => {
          state.configSaveTimer = null;
          saveConfig(true);
        }, 0);
      }
    }
  }

  async function pollConfigSync() {
    if (!state.config || !state.config.editable) return;
    if (state.configSaving || state.configSaveTimer) return;
    const active = document.activeElement;
    const holder = $("#settings-groups");
    if (active && holder && holder.contains(active) && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName)) return;
    const loadSeq = ++state.configLoadSeq;
    const revision = state.configRevision;
    const saveVersion = state.configSaveVersion;
    try {
      const data = await api("config");
      if (
        loadSeq !== state.configLoadSeq ||
        revision !== state.configRevision ||
        saveVersion !== state.configSaveVersion ||
        state.configSaving ||
        state.configSaveTimer
      ) return;
      const beforeValues = JSON.stringify(state.config.values || {});
      const afterValues = JSON.stringify(data.values || {});
      const schemaChanged = schemaSignature(data.schema) !== state.configSchemaSig;
      const noticeChanged = (data.notice || "") !== (state.config.notice || "");
      state.config = data;
      if (afterValues !== beforeValues || schemaChanged || noticeChanged) {
        renderSettingsForm(data);
        setConfigHint("已同步原配置项的修改");
      }
    } catch (err) {
      /* transient – next poll retries */
    }
  }

  function initSettings() {
    const save = $("#cfg-save");
    if (save) save.addEventListener("click", () => saveConfig(false));
    try {
      const savedRaw = localStorage.getItem("pa.settings.collapsed");
      if (savedRaw != null) {
        const savedCollapsed = JSON.parse(savedRaw || "[]");
        if (Array.isArray(savedCollapsed)) {
          state.settingsCollapsed = savedCollapsed;
          state.settingsCollapsedInit = true;
        }
      }
      const sectionParam = new URLSearchParams(location.search || "").get("section");
      if (sectionParam && ["api", "rules", "send"].indexOf(sectionParam) !== -1) {
        state.settingsSection = sectionParam;
      }
    } catch (err) {
      /* ignore */
    }
    const reload = $("#cfg-reload");
    if (reload) {
      reload.addEventListener("click", async () => {
        if (state.configSaving) {
          toast("配置正在保存，请稍候再重新加载");
          return;
        }
        clearTimeout(state.configSaveTimer);
        state.configSaveTimer = null;
        state.configSchemaSig = "";
        state.configControls = null;
        state.configSections = null;
        state.config = null;
        await loadConfig();
        toast("已重新加载配置");
      });
    }
    const recommend = $("#cfg-recommend");
    if (recommend) recommend.addEventListener("click", applyRecommendedPreset);
    const toggleAll = $("#cfg-toggle-all");
    if (toggleAll) {
      toggleAll.addEventListener("click", () => {
        if (state.settingsSearch) return;
        const subs = $$("#settings-groups .settings-subgroup").filter((el) => !el.hidden);
        const anyCollapsed = subs.some((el) => el.classList.contains("is-collapsed"));
        const collapsed = new Set(state.settingsCollapsed || []);
        subs.forEach((el) => {
          const subId = el.dataset.subgroup || "";
          if (anyCollapsed) collapsed.delete(subId);
          else collapsed.add(subId);
        });
        state.settingsCollapsed = Array.from(collapsed);
        state.settingsCollapsedInit = true;
        try {
          localStorage.setItem("pa.settings.collapsed", JSON.stringify(state.settingsCollapsed));
        } catch (err) {
          /* ignore */
        }
        applyConfigFilter();
      });
    }
    const tabs = $("#settings-tabs");
    if (tabs) {
      tabs.addEventListener("click", (event) => {
        const btn = event.target && event.target.closest ? event.target.closest("[data-section-tab]") : null;
        if (!btn) return;
        state.settingsSection = btn.dataset.sectionTab || "api";
        const search = $("#cfg-search");
        if (search && search.value) {
          search.value = "";
          const clearBtn = $("#cfg-search-clear");
          if (clearBtn) clearBtn.hidden = true;
        }
        applyConfigFilter();
        const panel = $("#view-settings");
        if (panel && panel.getBoundingClientRect().top < -80) {
          panel.scrollIntoView({
            behavior: prefersReducedMotion() ? "auto" : "smooth",
            block: "start",
          });
        }
      });
      enableTablistKeys(tabs, "[data-section-tab]");
    }
    const search = $("#cfg-search");
    if (search) search.addEventListener("input", queueConfigFilter);
    bindSearchClear(search, $("#cfg-search-clear"), () => {
      state.settingsSearch = "";
      applyConfigFilter();
    });
    const holder = $("#settings-groups");
    if (holder && !holder.dataset.collapseSync) {
      holder.dataset.collapseSync = "1";
      holder.addEventListener("click", (event) => {
        // 搜索期间允许手动展开/收起匹配分组；状态写回后取消搜索时依然记住。
        if (!state.settingsSearch) return;
        const head = event.target && event.target.closest ? event.target.closest(".settings-subgroup-head") : null;
        if (!head) return;
        const subEl = head.closest(".settings-subgroup");
        if (!subEl) return;
        const nextCollapsed = !subEl.classList.contains("is-collapsed");
        subEl.classList.toggle("is-collapsed", nextCollapsed);
        head.setAttribute("aria-expanded", nextCollapsed ? "false" : "true");
        const collapsed = new Set(state.settingsCollapsed || []);
        const subId = subEl.dataset.subgroup || "";
        if (nextCollapsed) collapsed.add(subId);
        else collapsed.delete(subId);
        state.settingsCollapsed = Array.from(collapsed);
        refreshToggleAllButton();
        try {
          localStorage.setItem("pa.settings.collapsed", JSON.stringify(state.settingsCollapsed));
        } catch (err) {
          /* ignore */
        }
      });
    }
    setInterval(() => {
      if (document.visibilityState !== "visible") return;
      const view = $("#view-settings");
      if (view && view.classList.contains("is-active")) pollConfigSync();
    }, 4000);
  }


  /* ---------------- environment check ---------------- */
  function envCard(icon, title, badge, badgeKind, rows, actionHtml, wide) {
    const descHtml = rows && rows.length
      ? '<p class="env-card-desc">' + esc(rows[0]) + "</p>"
      : "";
    const primaryHtml = actionHtml
      ? '<div class="env-card-body">' + descHtml + actionHtml + "</div>"
      : descHtml;
    return (
      '<article class="env-card' + (wide ? " env-card-wide" : "") + '">' +
      '<div class="env-card-head">' +
      '<span class="env-card-icon" aria-hidden="true">' + esc(icon) + "</span>" +
      '<div class="env-card-title"><strong>' + esc(title) + "</strong></div>" +
      '<span class="env-badge ' + esc(badgeKind || "") + '">' + esc(badge) + "</span>" +
      "</div>" +
      primaryHtml +
      (rows && rows.length > 1
        ? '<ul class="env-card-rows">' +
          rows.slice(1).map((r) => "<li>" + esc(r) + "</li>").join("") +
          "</ul>"
        : "") +
      "</article>"
    );
  }

  function renderEnv() {
    const grid = $("#env-grid");
    const chip = $("#env-summary-chip");
    const issuesEl = $("#env-issues");
    if (!grid) return;
    const env = state.env;
    if (!env) {
      grid.innerHTML = '<p class="empty">正在检查运行环境…</p>';
      return;
    }
    const python = env.python || {};
    const runtime = env.runtime || {};
    const deps = env.dependencies || [];
    const tools = env.tools || [];
    const cards = [];

    cards.push(
      envCard(
        "Py",
        "Python",
        python.ok ? "正常" : "版本过低",
        python.ok ? "ok" : "err",
        [
          "v" + (python.version || "—") + " · " + (python.implementation || "CPython") + " · 需 ≥ " + (python.min_version || "3.10"),
        ]
      )
    );

    deps.forEach((dep) => {
      const missing = !dep.installed;
      const busy = state.envInstalling === dep.id;
      const canInstall = missing && dep.installable;
      let badge = dep.installed ? "已安装 " + (dep.version || "") : dep.required ? "未安装（必需）" : "未安装（可选）";
      let kind = dep.installed ? "ok" : dep.required ? "err" : "muted";
      if (busy) {
        badge = "安装中…";
        kind = "busy";
      }
      let action = "";
      if (canInstall) {
        action =
          '<button class="btn small env-install-btn" type="button" data-env-install="' +
          esc(dep.id) + '"' + (state.envInstalling ? " disabled" : "") + ">" +
          (busy ? '<span class="env-spinner"></span>正在安装…' : "一键安装 " + esc(dep.name || dep.id)) +
          "</button>";
      }
      cards.push(
        envCard(
          dep.id === "yt-dlp" ? "yt" : dep.id === "Pillow" ? "Pi" : "Hx",
          dep.name || dep.id,
          badge,
          kind,
          [dep.description || ""],
          action
        )
      );
    });

    tools.forEach((tool) => {
      const toolDesc = tool.description || (tool.id === "ffmpeg" ? "音视频合并 / 转码辅助" : "媒体信息探测 · 随 ffmpeg 安装");
      const version = String(tool.version || "").trim();
      const isPath = version.includes("\\") || version.includes("/");
      const primary = tool.installed
        ? (version && !isPath ? version + " · " + toolDesc : toolDesc + " · 已检测到")
        : "未安装 · " + toolDesc;
      cards.push(
        envCard(
          tool.id === "ffmpeg" ? "ff" : "fp",
          tool.id,
          tool.installed ? "已检测到" : "未安装（可选）",
          tool.installed ? "ok" : "muted",
          [primary]
        )
      );
    });

    const pipOk = !!runtime.pip_available;
    const diskFree = String(runtime.disk_free || "—").replace(/可用\s*$/, "").trim();
    const envBadge = env.ok ? "可正常解析" : "需要处理";
    cards.push(
      envCard(
        "EN",
        "运行环境",
        envBadge,
        env.ok ? "ok" : "warn",
        [
          runtime.mode || (runtime.transport === "astrbot" ? "AstrBot 插件模式" : "本地独立模式"),
          "pip " + (pipOk ? "可用，支持一键安装" : "不可用，请检查 Python 环境"),
          "缓存目录" + (runtime.cache_writable ? "可写" : "不可写") + " · 磁盘可用 " + diskFree,
          "网络代理：" + (runtime.proxy_configured ? "已配置" : "未配置"),
        ],
        null,
        true
      )
    );

    grid.innerHTML = cards.join("");

    if (chip) {
      chip.textContent = env.ok ? "环境正常" : "发现 " + (env.issues || []).length + " 项提示";
      chip.dataset.state = env.ok ? "ok" : "warn";
    }
    if (issuesEl) {
      const issues = env.issues || [];
      if (!issues.length) {
        issuesEl.hidden = true;
        issuesEl.innerHTML = "";
      } else {
        issuesEl.hidden = false;
        issuesEl.innerHTML = issues
          .map((issue) => {
            const level = String(issue.level || "info").toLowerCase();
            const label = level === "error" ? "错误" : level === "warn" || level === "warning" ? "注意" : "提示";
            return (
              '<div class="env-issue ' + esc(level) + '">' +
              "<strong>" + label + "</strong>" +
              "<span>" + esc(issue.message || "") + "</span></div>"
            );
          })
          .join("");
      }
    }
    renderEnvLog();
  }

  function renderEnvLog() {
    const box = $("#env-install-log");
    const title = $("#env-install-title");
    const pre = $("#env-install-output");
    if (!box || !pre || !title) return;
    if (!state.envLog) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    title.textContent = state.envLog.title || "安装输出";
    pre.textContent = state.envLog.output || "（暂无输出）";
  }

  async function loadEnv() {
    const seq = ++state.envLoadSeq;
    let env = null;
    try {
      const payload = await api("env");
      if (seq !== state.envLoadSeq) return;
      env =
        (payload && payload.env) ||
        (payload && payload.data && payload.data.env) ||
        (payload && payload.data && payload.data.dependencies ? payload.data : null) ||
        payload;
      state.env = env && typeof env === "object" ? env : null;
    } catch (err) {
      if (seq !== state.envLoadSeq) return;
      state.env = {
        ok: false,
        python: {},
        runtime: {},
        dependencies: [],
        tools: [],
        issues: [{ level: "error", message: "环境检查失败：" + (err.message || "接口不可用") }],
      };
    }
    renderEnv();
  }

  async function installEnvPackage(pkg) {
    if (!pkg || state.envInstalling) return;
    state.envInstalling = pkg;
    state.envLog = { title: "正在安装 " + pkg + "…", output: "正在执行 python -m pip install，请稍候…" };
    renderEnv();
    try {
      const res = await api("env/install", { method: "POST", body: { package: pkg } });
      const data = (res && (res.data || res.result)) || res || {};
      const message = (res && res.message) || data.message || pkg + " 安装成功";
      state.envLog = { title: "✅ " + message, output: data.log || message };
      toast(message, "ok");
    } catch (err) {
      const data = (err && err.data) || {};
      const message = (err && err.message) || pkg + " 安装失败";
      state.envLog = {
        title: "❌ " + message,
        output: data.log || message + "\n\n也可以在终端手动执行：\npython -m pip install -U " + pkg,
      };
      toast(message, "err");
    } finally {
      state.envInstalling = "";
      renderEnv();
      await loadEnv();
      loadStatus();
      loadPlatforms();
    }
  }

  function initEnv() {
    const grid = $("#env-grid");
    if (grid) {
      grid.addEventListener("click", (event) => {
        const btn = event.target.closest("[data-env-install]");
        if (!btn || btn.disabled) return;
        installEnvPackage(btn.dataset.envInstall);
      });
    }
    const refresh = $("#env-refresh");
    if (refresh) {
      refresh.addEventListener("click", async () => {
        refresh.disabled = true;
        try {
          await loadEnv();
          toast("环境已重新检测", "ok");
        } finally {
          refresh.disabled = false;
        }
      });
    }
    const close = $("#env-log-close");
    if (close) {
      close.addEventListener("click", () => {
        state.envLog = null;
        renderEnvLog();
      });
    }
  }

  /* ---------------- boot ---------------- */
  async function refreshAll(showToast) {
    if (state.refreshing) return;
    state.refreshing = true;
    const btn = $("#refresh-btn");
    if (btn) {
      btn.classList.add("is-spinning");
      btn.disabled = true;
      btn.setAttribute("aria-busy", "true");
    }
    try {
      await Promise.all([loadStatus(), loadStats(), loadPlatforms(), loadEnv()]);
      if (state.config) await loadConfig();
      if (showToast) toast("数据已刷新", "ok");
    } finally {
      state.refreshing = false;
      if (btn) {
        btn.classList.remove("is-spinning");
        btn.disabled = false;
        btn.setAttribute("aria-busy", "false");
      }
    }
  }

  async function init() {
    const bridge = await waitForBridge();
    if (bridge) {
      state.bridge = bridge;
      try {
        const readyTask = typeof bridge.ready === "function" ? bridge.ready() : Promise.resolve(null);
        const ctx = await Promise.race([
          Promise.resolve(readyTask),
          new Promise((resolve) => setTimeout(() => resolve(null), 1800)),
        ]);
        if (ctx) state.bridgeContext = ctx;
        if (typeof bridge.getContext === "function") {
          const latest = bridge.getContext();
          if (latest) state.bridgeContext = latest;
        }
        if (typeof bridge.onContext === "function") bridge.onContext(onBridgeContext);
      } catch (err) {
        /* bridge unavailable – fall back to direct fetch */
        state.bridge = null;
      }
    }
    initAppearance();
    initNavigation();
    initParse();
    initPlatforms();
    initSettings();
    initEnv();
    const refresh = $("#refresh-btn");
    if (refresh) refresh.addEventListener("click", () => refreshAll(true));
    loadConfig();
    refreshAll(false);
    setInterval(() => {
      if (document.visibilityState === "visible") {
        loadStatus();
        loadStats();
      }
    }, 15000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      init();
    });
  } else {
    init();
  }
})();
