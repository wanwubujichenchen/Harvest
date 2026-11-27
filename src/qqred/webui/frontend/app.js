(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = {
    baseConfig: null,
    lineSeq: 0,
    eventSeq: 0,
    initialized: false,
    polling: false,
    pendingApproval: null,
    mock: false,
    pollTimer: null,
    lastErrorToast: false,
    confirmResolver: null,
    detectingGroups: false,
    groupsSignature: "",
    statsScope: "current",
    statsFilter: "",
    statsSort: { key: "amount", dir: "desc" },
    statsData: null,
    statsLoading: false,
    lastStatsAt: 0,
    logEntries: [],
    logFilter: "",
    logLevel: "all",
    fillingForm: false,
    configSaveTimer: null,
    configSaving: false,
    lastScheduleAt: 0,
    scheduleLoading: false,
    lastPathsAt: 0,
    pathsLoading: false,
    groupsCache: [],
    windowStatusCache: {},
    groupPopoverOpen: false,
    groupPopoverSig: "",
    tooltipTimer: null,
    tooltipTarget: null,
    layoutChoice: "standard",
    plusRunning: false,
    plusHover: false,
    plusAnimating: false,
    plusAnimTimer: null,
    plusAnimToken: 0,
    plusRendered: "",
    plusParticles: [],
    plusRaf: null,
    plusCanvasReady: false,
  };

  let toastTimer = null;

  document.addEventListener("DOMContentLoaded", () => {
    bindUi();
    if (window.pywebview && window.pywebview.api) {
      init();
    } else {
      window.addEventListener("pywebviewready", init);
    }
    window.setTimeout(() => {
      if (!state.initialized && !window.pywebview) {
        enableMock();
      }
    }, 900);
  });

  function api() {
    return window.pywebview.api;
  }

  async function init() {
    if (state.initialized) return;
    state.initialized = true;
    try {
      const boot = await api().bootstrap();
      applyBootstrap(boot);
    } catch (error) {
      toast(`后端连接失败：${error}`, true);
    }
    startPolling();
  }

  function applyBootstrap(boot) {
    if (!boot || !boot.ok) {
      toast("后端返回异常", true);
      return;
    }
    state.baseConfig = boot.config;
    state.lineSeq = boot.line_seq || 0;
    state.eventSeq = boot.event_seq || 0;
    applyLayout((boot.config.ui && boot.config.ui.layout) || "standard");
    fillForm(boot.config);
    updateState(boot.state);
    refreshPathsStatus();
    if (boot.version === "preview") {
      $("previewBadge").classList.remove("hidden");
      appendLine("浏览器预览模式：UI 可操作，但不会连接 QQ 或执行真实领取。");
    }
    refreshEnvironment().then((env) => {
      if (env && env.qq_running) refreshGroups();
    });
    if (!boot.config.app.onboarded) {
      window.setTimeout(() => maybeOnboard(), 400);
    }
  }

  function fillForm(config) {
    state.fillingForm = true;
    try {
      $("selfName").value = config.session.self_name || "";
      const types = config.policy.allowed_types || [];
      $("typeNormal").checked = types.includes("normal");
      $("typeLucky").checked = types.includes("lucky");
      $("skipSelf").checked = Boolean(config.policy.skip_self);
      $("cooldown").value = config.policy.cooldown_seconds ?? 3;
      $("maxHour").value = config.policy.max_actions_per_hour ?? 0;
      $("maxDay").value = config.policy.max_actions_per_day ?? 0;
      $("quietHours").value = (config.policy.quiet_hours || []).join(", ");
      $("freshRows").value = config.perception.fresh_row_window ?? 3;
      $("scrollBottom").checked = Boolean(config.action.scroll_to_bottom);
      $("restoreForeground").checked = Boolean(config.action.restore_foreground);
      $("dataDirText").textContent = config.app.data_dir || "./data";
      $("qqPath").value = config.platform.qq_path || "";
      const ui = config.ui || {};
      $("clearLogOnRun").checked = Boolean(ui.clear_log_on_run);
      $("exitPromptEnabled").checked = ui.exit_prompt_enabled !== false;
      $("exitCloseQqDefault").checked = Boolean(ui.exit_close_qq);
      $("exitDefaultAction").value = ui.exit_default_action || "quit";
      $("exitPromptText").value = ui.exit_prompt_text || "";
      const schedule = config.schedule || {};
      $("scheduleEnabled").checked = Boolean(schedule.enabled);
      const days = Array.isArray(schedule.days) ? schedule.days : [];
      for (let day = 1; day <= 7; day += 1) {
        $(`day${day}`).checked = days.includes(day);
      }
      $("scheduleRanges").value = (schedule.ranges || []).join("\n");
      $("scheduleStopOutside").checked = schedule.stop_outside !== false;
      const startup = config.startup || {};
      $("startupEnabled").checked = Boolean(startup.enabled);
      $("startupLaunchQq").checked = Boolean(startup.launch_qq);
      $("logDir").value = (config.logging && config.logging.dir) || "";
      $("repoUrl").value = (ui.repo_url) || "";
      state.layoutChoice = ui.layout === "plus" ? "plus" : "standard";
      updateLayoutChoice();
    } finally {
      state.fillingForm = false;
    }
  }

  function collectConfig() {
    const config = JSON.parse(JSON.stringify(state.baseConfig || {}));
    config.app = config.app || {};
    config.session = config.session || {};
    config.policy = config.policy || {};
    config.perception = config.perception || {};
    config.action = config.action || {};

    config.app.mode = "automatic";
    // 目标群由用户拖出的独立窗口决定，不再保存群号/群名列表。
    config.session.window_mode = "independent_windows";
    config.session.window_title = config.session.window_title || "QQ";
    config.session.target_chat = null;
    config.session.self_name = $("selfName").value.trim() || null;
    config.platform = config.platform || {};
    config.platform.qq_path = $("qqPath").value.trim();

    config.policy.allowed_types = [];
    if ($("typeNormal").checked) config.policy.allowed_types.push("normal");
    if ($("typeLucky").checked) config.policy.allowed_types.push("lucky");
    config.policy.skip_self = $("skipSelf").checked;
    config.policy.cooldown_seconds = Number($("cooldown").value || 3);
    config.policy.max_actions_per_hour = Number($("maxHour").value || 0);
    config.policy.max_actions_per_day = Number($("maxDay").value || 0);
    config.policy.quiet_hours = $("quietHours").value
      .split(/[,，;；\s]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    config.policy.allow_automatic = true;

    config.perception.fresh_row_window = Number($("freshRows").value || 3);
    config.action.scroll_to_bottom = $("scrollBottom").checked;
    config.action.restore_foreground = $("restoreForeground").checked;

    config.ui = config.ui || {};
    config.ui.exit_prompt_enabled = $("exitPromptEnabled").checked;
    config.ui.exit_close_qq = $("exitCloseQqDefault").checked;
    config.ui.exit_default_action = $("exitDefaultAction").value;
    config.ui.exit_prompt_text =
      $("exitPromptText").value.trim() || "退出 HongBao Hunter？";
    config.ui.clear_log_on_run = $("clearLogOnRun").checked;

    config.schedule = config.schedule || {};
    config.schedule.enabled = $("scheduleEnabled").checked;
    config.schedule.days = [];
    for (let day = 1; day <= 7; day += 1) {
      if ($(`day${day}`).checked) config.schedule.days.push(day);
    }
    config.schedule.ranges = $("scheduleRanges").value
      .split(/\r?\n|[,，;；]/)
      .map((item) => item.trim())
      .filter(Boolean);
    config.schedule.stop_outside = $("scheduleStopOutside").checked;

    config.startup = config.startup || {};
    config.startup.enabled = $("startupEnabled").checked;
    config.startup.launch_qq = $("startupLaunchQq").checked;

    config.logging = config.logging || {};
    config.logging.dir = $("logDir").value.trim();
    config.ui.repo_url =
      $("repoUrl").value.trim() ||
      "https://github.com/wanwubujichenchen/HongBao-Hunter";
    config.ui.layout = state.layoutChoice;
    return config;
  }

  function applyLayout(layout) {
    const plus = layout === "plus";
    document.documentElement.classList.toggle("layout-plus", plus);
    state.layoutChoice = plus ? "plus" : "standard";
    try {
      localStorage.setItem("hb-layout", state.layoutChoice);
    } catch (error) {
      /* WebView 禁用 localStorage 时忽略 */
    }
    updateLayoutChoice();
  }

  function updateLayoutChoice() {
    const choice = $("layoutChoice");
    if (!choice) return;
    choice.querySelectorAll(".segment").forEach((item) => {
      item.classList.toggle("active", item.dataset.layout === state.layoutChoice);
    });
  }

  function scheduleConfigSave() {
    if (state.fillingForm || !state.baseConfig) return;
    window.clearTimeout(state.configSaveTimer);
    state.configSaveTimer = window.setTimeout(saveConfigNow, 350);
  }

  async function saveConfigNow() {
    if (state.configSaving || !state.baseConfig) return;
    state.configSaving = true;
    const config = collectConfig();
    try {
      const result = await api().save_config(config);
      if (!result || !result.ok) {
        $("configStatus").textContent =
          (result && result.error) || "自动保存失败";
        $("configStatus").classList.add("err");
        return;
      }
      state.baseConfig = config;
      $("configStatus").classList.remove("err");
      $("configStatus").textContent =
        `已自动保存 ${new Date().toLocaleTimeString()}`;
      $("settingsStatus").classList.toggle("err", Boolean(result.warnings && result.warnings.length));
      $("settingsStatus").textContent =
        result.warnings && result.warnings.length
          ? result.warnings.join("；")
          : `已自动保存 ${new Date().toLocaleTimeString()}`;
      if (result.warnings && result.warnings.length) {
        toast(result.warnings[0], true);
      }
      refreshScheduleStatus(false);
      refreshPathsStatus();
    } catch (error) {
      $("configStatus").textContent = `自动保存失败：${error}`;
      $("configStatus").classList.add("err");
    } finally {
      state.configSaving = false;
    }
  }

  async function syncScheduleTask(action) {
    const button = action === "register" ? $("registerTaskBtn") : $("removeTaskBtn");
    button.disabled = true;
    try {
      await ensureConfigSaved();
      const result = await api().sync_schedule_task(action);
      if (!result || !result.ok) {
        toast(
          (result && result.error) ||
            (action === "register" ? "注册任务计划失败" : "移除任务计划失败"),
          true,
        );
      } else {
        toast(result.message || "任务计划已更新");
      }
    } catch (error) {
      toast(`任务计划操作失败：${error}`, true);
    } finally {
      button.disabled = false;
      refreshScheduleStatus(true);
    }
  }

  async function ensureConfigSaved() {
    window.clearTimeout(state.configSaveTimer);
    if (!state.configSaving) {
      await saveConfigNow();
    }
    const deadline = Date.now() + 1500;
    while (state.configSaving && Date.now() < deadline) {
      await delay(100);
    }
  }

  async function refreshScheduleStatus(includeTask = false) {
    if (!state.initialized || state.scheduleLoading) return;
    state.scheduleLoading = true;
    try {
      const data = await api().schedule_status(Boolean(includeTask));
      if (!data || !data.ok) {
        $("scheduleStatusText").textContent =
          (data && data.error) || "读取定时状态失败";
        return;
      }
      state.lastScheduleAt = Date.now();
      renderScheduleStatus(data);
    } catch (error) {
      $("scheduleStatusText").textContent = `读取定时状态失败：${error}`;
    } finally {
      state.scheduleLoading = false;
    }
  }

  function renderScheduleStatus(data) {
    const plan = data.plan || {};
    const scheduler = data.scheduler || {};
    const task = data.task || {};
    const parts = [];
    parts.push(`计划：${plan.description || "未设置"}`);
    parts.push(`状态：${scheduler.message || "-"}`);
    if (plan.next) {
      parts.push(`下次：${shortTime(plan.next.start)}（${plan.next.range}）`);
    }
    if (task.checked) {
      parts.push(`任务计划：${task.registered ? "已注册" : "未注册"}`);
    }
    if (!data.packaged) {
      parts.push("源码运行：不会注册任务计划/开机自启");
    }
    $("scheduleStatusText").textContent = parts.join(" · ");

    const startup = data.startup || {};
    $("startupStatusText").textContent =
      `注册表：${startup.registered ? "已写入" : "未写入"}` +
      ` · 配置：${startup.enabled ? "启用" : "关闭"}` +
      ` · QQ 连锁：${startup.launch_qq ? "开启" : "关闭"}`;
    renderScheduleCard(scheduler);
  }

  function shortTime(value) {
    if (!value) return "-";
    const text = String(value);
    return `${text.slice(5, 10)} ${text.slice(11, 16)}`.trim() || "-";
  }

  function localDateKey(date) {
    const pad = (value) => String(value).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  function formatScheduleWindow(window) {
    if (!window || !window.start) return "";
    const start = String(window.start);
    const end = String(window.end || "");
    const startDate = start.slice(0, 10);
    const endDate = end.slice(0, 10);
    const startTime = start.slice(11, 16);
    const endTime = end.slice(11, 16);
    const now = new Date();
    const today = localDateKey(now);
    const tomorrow = localDateKey(
      new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1),
    );
    let prefix = "";
    if (startDate === tomorrow) {
      prefix = "明天 ";
    } else if (startDate !== today) {
      prefix = `${startDate.slice(5)} `;
    }
    // 只把同一天内的区间展开成完整起止时间，跨天区间只给出起点。
    if (startDate === endDate && endTime) {
      return `${prefix}${startTime}-${endTime}`;
    }
    return `${prefix}${startTime} 起`;
  }

  function renderScheduleCard(schedule) {
    if (!$("scheduleText")) return;
    const stateName = (schedule && schedule.state) || "disabled";
    const window = schedule && schedule.window;
    const next = schedule && schedule.next;
    let text = "未启用";
    if (stateName === "waiting") {
      text = next ? `等待 ${formatScheduleWindow(next)}` : "无后续区间";
    } else if (stateName === "running") {
      text = `运行中 ${formatScheduleWindow(window)}`.trim();
    } else if (stateName === "manual") {
      text = `手动运行 ${formatScheduleWindow(window)}`.trim();
    } else if (stateName === "finished") {
      text = next ? `已结束 · 下次 ${formatScheduleWindow(next)}` : "本时段已结束";
    } else if (stateName === "retry") {
      text = "等待重试";
    } else if (stateName === "blocked") {
      text = "启动受阻";
    }
    $("scheduleText").textContent = text;
  }

  async function refreshPathsStatus() {
    if (!state.initialized || state.pathsLoading) return;
    state.pathsLoading = true;
    try {
      const data = await api().paths_status();
      if (!data || !data.ok) {
        $("logDirHint").textContent =
          (data && data.error) || "读取目录状态失败";
        return;
      }
      state.pathsData = data;
      state.lastPathsAt = Date.now();
      renderPathsStatus(data);
    } catch (error) {
      $("logDirHint").textContent = `读取目录状态失败：${error}`;
    } finally {
      state.pathsLoading = false;
    }
  }

  function renderPathsStatus(data) {
    if (!data) return;
    const parts = [];
    parts.push(`实际路径：${data.log_dir}`);
    parts.push(data.log_writable ? "可写" : "不可写");
    if (data.log_dir_custom) parts.push("自定义目录");
    if (data.log_error) parts.push(data.log_error);
    $("logDirHint").textContent = parts.join(" │ ");
    $("dataDirText").textContent = data.data_dir || "-";
    if (!$("repoUrl").value && data.repo_url) {
      $("repoUrl").value = data.repo_url;
    }
  }

  async function chooseLogDir() {
    const button = $("chooseLogDirBtn");
    button.disabled = true;
    try {
      await ensureConfigSaved();
      const result = await api().choose_log_dir();
      if (result && result.ok) {
        $("logDir").value = result.log_dir || "";
        state.baseConfig = state.baseConfig || {};
        state.baseConfig.logging = state.baseConfig.logging || {};
        state.baseConfig.logging.dir = result.log_dir || "";
        if (result.warnings && result.warnings.length) {
          toast(result.warnings[0], true);
        }
        toast("日志目录已更新，下一次运行生效。");
        refreshPathsStatus();
      } else if (result && !result.cancelled) {
        toast((result && result.error) || "选择日志目录失败", true);
      }
    } catch (error) {
      toast(`选择日志目录失败：${error}`, true);
    } finally {
      button.disabled = false;
    }
  }

  async function openLogDir() {
    try {
      const result = await api().open_log_dir();
      if (!result || !result.ok) {
        toast((result && result.error) || "无法打开日志目录", true);
      }
    } catch (error) {
      toast(`无法打开日志目录：${error}`, true);
    }
  }

  async function openRepo(issues) {
    const repo = ($("repoUrl").value || "").trim();
    if (!repo) {
      toast("请先填写仓库地址", true);
      return;
    }
    const target = issues ? `${repo.replace(/\/+$/, "")}/issues/new` : repo;
    try {
      const result = await api().open_url(target);
      if (!result || !result.ok) {
        toast((result && result.error) || "无法打开链接", true);
      }
    } catch (error) {
      toast(`无法打开链接：${error}`, true);
    }
  }

  function renderPlusAction(snapshot) {
    state.lastSnapshot = snapshot;
    const running = Boolean(snapshot.running);
    const wasRunning = state.plusRunning;
    state.plusRunning = running;
    const button = $("plusActionBtn");
    if (!button) return;
    $("plusActionKicker").textContent = running
      ? "RUNNING / LIVE"
      : "READY / ARMED";
    $("plusActionSub").textContent = running ? "点击停止" : "点击启动";
    button.setAttribute("aria-label", running ? "停止运行" : "开始运行");
    button.classList.toggle("is-running", running);

    if (state.plusAnimating) return;
    const text = running
      ? state.plusHover
        ? "停止"
        : `${snapshot.success_count || 0} 次 / ${snapshot.amount || "0.00"} 元`
      : "开始";
    if (text !== state.plusRendered) {
      state.plusRendered = text;
      animatePlusText(text, running !== wasRunning);
    }
  }

  function animatePlusText(text, glitch = true) {
    const element = $("plusActionText");
    if (!element) return;
    const token = state.plusAnimToken + 1;
    state.plusAnimToken = token;
    state.plusRendered = text;
    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced || !glitch) {
      element.textContent = text;
      element.dataset.text = text;
      element.classList.remove("glitching");
      state.plusAnimating = false;
      return;
    }
    state.plusAnimating = true;
    window.clearTimeout(state.plusAnimTimer);
    const glyphs = "01#/¥×+=-[]<>";
    const duration = 320;
    const started = performance.now();
    element.classList.add("glitching");
    const frame = (now) => {
      if (token !== state.plusAnimToken) return;
      const progress = Math.min(1, (now - started) / duration);
      let rendered = "";
      for (let index = 0; index < text.length; index += 1) {
        rendered +=
          Math.random() < progress
            ? text[index]
            : glyphs[Math.floor(Math.random() * glyphs.length)];
      }
      element.textContent = rendered;
      element.dataset.text = rendered;
      if (progress < 1) {
        requestAnimationFrame(frame);
      } else {
        element.textContent = text;
        element.dataset.text = text;
        element.classList.remove("glitching");
        state.plusAnimating = false;
      }
    };
    requestAnimationFrame(frame);
  }

  function setupPlusCanvas() {
    const canvas = $("plusParticles");
    if (!canvas || state.plusCanvasReady) return;
    state.plusCanvasReady = true;
    const resize = () => {
      const rect = canvas.parentElement.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(rect.width * ratio));
      canvas.height = Math.max(1, Math.floor(rect.height * ratio));
      canvas.style.width = `${rect.width}px`;
      canvas.style.height = `${rect.height}px`;
    };
    resize();
    if (window.ResizeObserver) {
      new ResizeObserver(resize).observe(canvas.parentElement);
    } else {
      window.addEventListener("resize", resize);
    }
  }

  function runPlusBurst(count, clientX, clientY) {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    const canvas = $("plusParticles");
    if (!canvas) return;
    setupPlusCanvas();
    const rect = canvas.getBoundingClientRect();
    const ratio = rect.width ? canvas.width / rect.width : 1;
    const originX =
      clientX == null ? canvas.width / 2 : (clientX - rect.left) * ratio;
    const originY =
      clientY == null ? canvas.height / 2 : (clientY - rect.top) * ratio;
    const colors = [
      "rgba(255, 179, 31, ",
      "rgba(22, 22, 22, ",
      "rgba(138, 106, 42, ",
      "rgba(243, 231, 207, ",
    ];
    for (let index = 0; index < count; index += 1) {
      const angle = Math.random() * Math.PI * 2;
      const speed = (0.8 + Math.random() * 3.2) * ratio;
      state.plusParticles.push({
        x: originX,
        y: originY,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed - 1.2 * ratio,
        gravity: 0.06 * ratio,
        life: 1,
        decay: 0.012 + Math.random() * 0.018,
        size: (1.5 + Math.random() * 2.6) * ratio,
        rotation: Math.random() * Math.PI,
        spin: (Math.random() - 0.5) * 0.2,
        color: colors[Math.floor(Math.random() * colors.length)],
      });
    }
    if (!state.plusRaf) {
      state.plusRaf = requestAnimationFrame(drawPlusParticles);
    }
  }

  function drawPlusParticles(now) {
    const canvas = $("plusParticles");
    if (!canvas) {
      state.plusRaf = null;
      return;
    }
    const context = canvas.getContext("2d");
    context.clearRect(0, 0, canvas.width, canvas.height);
    const alive = [];
    for (const particle of state.plusParticles) {
      particle.x += particle.vx;
      particle.y += particle.vy;
      particle.vy += particle.gravity;
      particle.vx *= 0.985;
      particle.rotation += particle.spin;
      particle.life -= particle.decay;
      if (particle.life <= 0) continue;
      alive.push(particle);
      context.save();
      context.translate(particle.x, particle.y);
      context.rotate(particle.rotation);
      context.fillStyle = `${particle.color}${particle.life.toFixed(3)})`;
      context.fillRect(
        -particle.size / 2,
        -particle.size / 2,
        particle.size,
        particle.size,
      );
      context.restore();
    }
    state.plusParticles = alive;
    if (alive.length) {
      state.plusRaf = requestAnimationFrame(drawPlusParticles);
    } else {
      state.plusRaf = null;
      context.clearRect(0, 0, canvas.width, canvas.height);
    }
  }

  function bindPlusAction() {
    const button = $("plusActionBtn");
    if (!button) return;
    setupPlusCanvas();
    button.addEventListener("pointerenter", (event) => {
      state.plusHover = true;
      button.classList.add("is-hover");
      if (state.plusRunning) {
        animatePlusText("停止", true);
        runPlusBurst(10, event.clientX, event.clientY);
      } else {
        animatePlusText("开始", true);
        runPlusBurst(7, event.clientX, event.clientY);
      }
    });
    button.addEventListener("pointerleave", () => {
      state.plusHover = false;
      button.classList.remove("is-hover");
      if (state.plusRunning && state.lastSnapshot) {
        animatePlusText(
          `${state.lastSnapshot.success_count || 0} 次 / ${state.lastSnapshot.amount || "0.00"} 元`,
          true,
        );
      }
    });
    button.addEventListener("click", async (event) => {
      if (state.plusAnimating) return;
      state.plusHover = false;
      button.classList.remove("is-hover");
      runPlusBurst(state.plusRunning ? 54 : 72, event.clientX, event.clientY);
      if (state.plusRunning) {
        animatePlusText("停止中", true);
        try {
          await api().stop_run();
        } catch (error) {
          toast(`停止失败：${error}`, true);
          state.plusRendered = "";
        }
      } else {
        animatePlusText("启动中", true);
        await attemptStart(collectConfig(), 0);
      }
    });
  }
  async function refreshStats() {
    if (state.statsLoading) return;
    state.statsLoading = true;
    state.lastStatsAt = Date.now();
    const button = $("refreshStatsBtn");
    button.disabled = true;
    $("statsHint").textContent = "正在读取统计…";
    try {
      const data = await api().stats(state.statsScope);
      if (!data || !data.ok) {
        $("statsHint").textContent = (data && data.error) || "读取统计失败";
        return;
      }
      state.statsData = data;
      renderStats();
      $("statsHint").textContent = `已更新至 ${new Date().toLocaleTimeString()}`;
    } catch (error) {
      $("statsHint").textContent = `读取统计失败：${error}`;
    } finally {
      state.statsLoading = false;
      button.disabled = false;
    }
  }

  function renderStats() {
    const data = state.statsData;
    if (!data) return;
    const summary = data.summary || {};
    $("statsCount").textContent = summary.success_count ?? 0;
    $("statsAmount").textContent = `${summary.amount ?? "0.00"} 元`;
    $("statsScans").textContent = summary.scan_count ?? 0;
    $("statsDuration").textContent = formatDuration(summary.duration_seconds);

    const groups = data.groups || [];
    $("statsTableWrap").classList.toggle("hidden", groups.length === 0);
    renderStatsTable(groups);
  }

  function renderStatsTable(groups) {
    const tbody = $("statsTable");
    if (!tbody) return;
    const filter = state.statsFilter.trim().toLowerCase();
    const rows = groups.filter((group) =>
      (group.group_name || "未知群").toLowerCase().includes(filter),
    );
    const sort = state.statsSort;
    const direction = sort.dir === "asc" ? 1 : -1;
    rows.sort((left, right) => {
      if (sort.key === "group_name") {
        return (
          (left.group_name || "").localeCompare(right.group_name || "", "zh-CN")
          * direction
        );
      }
      if (sort.key === "last_at") {
        return String(left.last_at || "").localeCompare(String(right.last_at || ""))
          * direction;
      }
      const leftValue =
        sort.key === "amount"
          ? Number(left.amount || 0)
          : Number(left[sort.key] || 0);
      const rightValue =
        sort.key === "amount"
          ? Number(right.amount || 0)
          : Number(right[sort.key] || 0);
      return (leftValue - rightValue) * direction;
    });

    document.querySelectorAll("#statsTableEl th[data-sort]").forEach((header) => {
      const active = header.dataset.sort === sort.key;
      header.setAttribute(
        "aria-sort",
        active ? (sort.dir === "asc" ? "ascending" : "descending") : "none",
      );
    });

    tbody.innerHTML = "";
    if (!rows.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 5;
      cell.className = "hint";
      cell.textContent = filter ? "没有匹配的群" : "暂无群统计";
      row.appendChild(cell);
      tbody.appendChild(row);
      return;
    }
    for (const group of rows) {
      const row = document.createElement("tr");
      const name = document.createElement("td");
      name.textContent = group.group_name || "未知群";
      const count = document.createElement("td");
      count.className = "num";
      count.textContent = group.success_count ?? 0;
      const amount = document.createElement("td");
      amount.className = "num amount";
      amount.textContent = `${group.amount ?? "0.00"} 元`;
      const attempts = document.createElement("td");
      attempts.className = "num";
      attempts.textContent = group.attempt_count ?? 0;
      const last = document.createElement("td");
      last.className = "num";
      last.textContent = formatTableTime(group.last_at);
      last.title = formatTime(group.last_at);
      row.append(name, count, amount, attempts, last);
      tbody.appendChild(row);
    }
  }

  function formatTableTime(value) {
    if (!value) return "-";
    const text = String(value).replace("T", " ");
    return text.length >= 16 ? text.slice(5, 16) : text;
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    if (total >= 3600) {
      const hours = Math.floor(total / 3600);
      const minutes = Math.floor((total % 3600) / 60);
      return `${hours} 小时 ${String(minutes).padStart(2, "0")} 分`;
    }
    if (total >= 60) {
      const minutes = Math.floor(total / 60);
      const rest = total % 60;
      return `${minutes} 分 ${String(rest).padStart(2, "0")} 秒`;
    }
    return `${total} 秒`;
  }

  const STATS_DEFAULT_COLS = ["32%", "14%", "18%", "14%", "22%"];

  function bindStatsTable() {
    const table = $("statsTableEl");
    if (!table) return;
    table.addEventListener("click", (event) => {
      const header = event.target.closest("th[data-sort]");
      if (!header || event.target.closest(".col-resizer")) return;
      setStatsSort(header.dataset.sort);
    });
    table.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      const header = event.target.closest("th[data-sort]");
      if (!header) return;
      event.preventDefault();
      setStatsSort(header.dataset.sort);
    });
    table.querySelectorAll(".col-resizer").forEach(bindStatsColumnResize);
    window.addEventListener("resize", resetStatsColumns);
  }

  function setStatsSort(key) {
    if (!key) return;
    const current = state.statsSort;
    const direction =
      current.key === key
        ? current.dir === "asc"
          ? "desc"
          : "asc"
        : key === "group_name"
          ? "asc"
          : "desc";
    state.statsSort = { key, dir: direction };
    renderStats();
  }

  function resetStatsColumns() {
    const table = $("statsTableEl");
    if (!table) return;
    table.querySelectorAll("colgroup col").forEach((column, index) => {
      column.style.width = STATS_DEFAULT_COLS[index] || "auto";
    });
  }

  function bindStatsColumnResize(handle) {
    handle.addEventListener("pointerdown", (event) => {
      const table = $("statsTableEl");
      if (!table) return;
      const index = Number(handle.dataset.col);
      const columns = table.querySelectorAll("colgroup col");
      const headers = table.querySelectorAll("thead th");
      if (!columns[index] || !columns[index + 1] || !headers[index + 1]) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      const startX = event.clientX;
      const startWidth = headers[index].getBoundingClientRect().width;
      const nextWidth = headers[index + 1].getBoundingClientRect().width;
      const totalWidth = startWidth + nextWidth;
      const minimum = 64;
      const move = (moveEvent) => {
        const delta = moveEvent.clientX - startX;
        const currentNext = Math.min(
          totalWidth - minimum,
          Math.max(minimum, nextWidth - delta),
        );
        const current = totalWidth - currentNext;
        columns[index].style.width = `${current}px`;
        columns[index + 1].style.width = `${currentNext}px`;
      };
      const stop = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", stop);
        document.body.classList.remove("col-resizing");
      };
      document.body.classList.add("col-resizing");
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", stop);
    });
  }

  function formatTime(value) {
    if (!value) return "-";
    return String(value).replace("T", " ").slice(0, 19);
  }

  function updateState(snapshot) {
    if (!snapshot) return;
    const running = Boolean(snapshot.running);
    const hasError = Boolean(snapshot.last_error);

    $("stateText").textContent = running ? "运行中" : hasError ? "已停止" : "未运行";
    $("errorText").textContent = snapshot.last_error || "";
    $("scanText").textContent = snapshot.scan_group || "-";
    $("scanText").dataset.fullName = snapshot.scan_group || "";
    $("statsText").textContent = `${snapshot.success_count || 0} 次 / ${snapshot.amount || "0.00"} 元`;
    renderScheduleCard(snapshot.schedule);
    renderGroupSummary(snapshot.groups, snapshot.window_status);
    renderGroups(snapshot.groups, snapshot.window_status);
    renderPlusAction(snapshot);

    $("startBtn").disabled = running;
    $("startBtn").textContent = running ? "运行中" : "开始";
    $("stopBtn").disabled = !running;
    $("configForm")
      .querySelectorAll("input, select, button")
      .forEach((element) => {
        element.disabled = running;
      });

    const pending = normalizeApproval(snapshot.pending_approval);
    state.pendingApproval = pending;
    if (pending) {
      showApproval(pending);
    } else if (!$("approvalModal").classList.contains("hidden")) {
      $("approvalModal").classList.add("hidden");
    }
  }

  function modeName(mode) {
    return { automatic: "自动领取", observe: "只观察", assist: "人工确认" }[mode] || mode || "-";
  }

  function groupStatusInfo(item, detail) {
    if (detail.error) {
      return { tone: "err", text: `扫描失败：${detail.error}` };
    }
    if (detail.at_bottom === false) {
      return {
        tone: "warn",
        text: `未在底部 · 自动模式会跳过（${detail.rows ?? "-"} 行 / 可见 ${detail.visible_rows ?? "-"}）`,
      };
    }
    if (detail.at_bottom === true) {
      return {
        tone: "ok",
        text: `已就绪 · ${detail.rows ?? "-"} 行 / 可见 ${detail.visible_rows ?? "-"} · ${detail.elapsed_ms ?? "-"}ms`,
      };
    }
    if (detail.rows != null) {
      return {
        tone: "warn",
        text: `底部状态未知 · ${detail.rows} 行，请保持窗口显示最新消息`,
      };
    }
    return {
      tone: "",
      text: item.minimized ? "已最小化 · 等待扫描" : "等待扫描",
    };
  }

  function groupBriefStatus(item, detail) {
    if (detail.error) return { tone: "err", text: "扫描失败" };
    if (detail.at_bottom === false) return { tone: "warn", text: "未在底部" };
    if (detail.at_bottom === true) {
      return { tone: "ok", text: `${detail.rows ?? "-"} 行` };
    }
    if (detail.rows != null) return { tone: "warn", text: `${detail.rows} 行` };
    return { tone: "", text: item.minimized ? "已最小化" : "等待扫描" };
  }

  function renderGroups(groups, statuses) {
    const list = $("groupWindowList");
    if (!list) return;
    const items = Array.isArray(groups) ? groups : [];
    const statusMap = statuses && typeof statuses === "object" ? statuses : {};
    const signature = JSON.stringify({ items, statusMap });
    if (signature === state.groupsSignature) return;
    state.groupsSignature = signature;
    list.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("li");
      empty.className = "group-empty";
      empty.textContent = "未检测到群窗口。请在 QQ 中把目标群拖出为独立聊天窗口。";
      list.appendChild(empty);
      return;
    }
    for (const item of items) {
      const row = document.createElement("li");
      const info = document.createElement("div");
      info.className = "group-info";
      const name = document.createElement("strong");
      name.textContent = item.label || item.name || "未命名群";
      const meta = document.createElement("span");
      meta.className = "hint";
      meta.textContent = `${item.hwnd || ""}${item.minimized ? " · 已最小化" : ""}`;
      info.append(name, meta);

      const status = document.createElement("span");
      status.className = "group-status";
      const detail = statusMap[item.hwnd] || {};
      const statusInfo = groupStatusInfo(item, detail);
      if (statusInfo.tone) status.classList.add(statusInfo.tone);
      status.textContent = statusInfo.text;

      row.append(info, status);
      list.appendChild(row);
    }
  }

  function renderGroupSummary(groups, statuses) {
    const items = Array.isArray(groups) ? groups : [];
    const statusMap = statuses && typeof statuses === "object" ? statuses : {};
    state.groupsCache = items;
    state.windowStatusCache = statusMap;

    const button = $("groupSummaryBtn");
    const value = $("targetText");
    const tag = $("groupCountTag");
    if (!button || !value || !tag) return;

    const first = items[0];
    const label = first
      ? first.label || first.name || "未命名群"
      : "未检测到群窗口";
    value.textContent = label;
    value.dataset.fullName = first ? first.name || first.label || label : label;

    const multiple = items.length > 1;
    if (multiple) {
      tag.textContent = `全部 ${items.length} ▾`;
      tag.classList.remove("hidden");
      button.classList.remove("is-static");
      button.setAttribute("aria-disabled", "false");
      button.setAttribute("aria-expanded", state.groupPopoverOpen ? "true" : "false");
    } else {
      tag.classList.add("hidden");
      button.classList.add("is-static");
      button.setAttribute("aria-disabled", "true");
      button.setAttribute("aria-expanded", "false");
      if (state.groupPopoverOpen) setGroupPopover(false);
    }

    if (state.groupPopoverOpen && multiple) {
      const signature = JSON.stringify({ items, statusMap });
      if (signature !== state.groupPopoverSig) {
        state.groupPopoverSig = signature;
        renderGroupPopover();
      }
    }
  }

  function renderGroupPopover() {
    const list = $("groupPopoverList");
    const count = $("groupPopoverCount");
    if (!list || !count) return;
    const items = state.groupsCache;
    count.textContent = String(items.length);
    list.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("li");
      empty.className = "group-empty-row";
      empty.textContent = "未检测到群窗口";
      list.appendChild(empty);
      return;
    }
    for (const item of items) {
      const row = document.createElement("li");
      const name = document.createElement("span");
      name.className = "group-popover-name";
      name.textContent = item.label || item.name || "未命名群";
      name.dataset.fullName = item.name || item.label || "";
      const status = document.createElement("span");
      const info = groupBriefStatus(
        item,
        state.windowStatusCache[item.hwnd] || {},
      );
      status.className = `group-popover-status ${info.tone}`.trim();
      status.textContent = info.text;
      row.append(name, status);
      list.appendChild(row);
    }
  }

  function setGroupPopover(open) {
    const allowed = Boolean(open) && state.groupsCache.length > 1;
    state.groupPopoverOpen = allowed;
    const popover = $("groupPopover");
    if (!popover) return;
    popover.classList.toggle("open", allowed);
    popover.setAttribute("aria-hidden", allowed ? "false" : "true");
    $("groupSummaryBtn").setAttribute("aria-expanded", allowed ? "true" : "false");
    if (allowed) {
      state.groupPopoverSig = "";
      renderGroupPopover();
    }
  }

  function startPolling() {
    if (state.pollTimer) return;
    pollOnce();
    state.pollTimer = window.setInterval(pollOnce, 350);
  }

  async function pollOnce() {
    if (state.polling || !state.initialized) return;
    state.polling = true;
    try {
      const result = await api().poll(state.lineSeq, state.eventSeq);
      if (!result || !result.ok) return;
      // 先处理事件：run_started 可能在清空控制台后再追加本轮日志。
      for (const item of result.events || []) {
        handleEvent(item.record || {});
        state.eventSeq = Math.max(state.eventSeq, item.seq);
      }
      state.eventSeq = Math.max(state.eventSeq, result.event_seq || 0);
      for (const line of result.lines || []) {
        appendLine(line.text);
        state.lineSeq = Math.max(state.lineSeq, line.seq);
      }
      state.lineSeq = Math.max(state.lineSeq, result.line_seq || 0);
      updateState(result.state);
      if (
        $("panel-stats").classList.contains("active")
        && Date.now() - state.lastStatsAt > 3000
      ) {
        refreshStats();
      }
      if (
        $("panel-settings").classList.contains("active")
        && Date.now() - state.lastScheduleAt > 10000
      ) {
        refreshScheduleStatus(false);
      }
      if (
        $("panel-settings").classList.contains("active")
        && Date.now() - state.lastPathsAt > 15000
      ) {
        refreshPathsStatus();
      }
      state.lastErrorToast = false;
    } catch (error) {
      if (!state.lastErrorToast) {
        state.lastErrorToast = true;
        $("logHint").textContent = "后端暂时无响应…";
      }
    } finally {
      state.polling = false;
    }
  }

  function handleEvent(record) {
    const event = record.event;
    if (event === "run_started") {
      clearStartHint();
      const ui = (state.baseConfig && state.baseConfig.ui) || {};
      if (ui.clear_log_on_run) clearLog();
    }
    if (event === "approval_required") {
      const payload = normalizeApproval({
        id: record.request_id,
        candidate: record.candidate,
      });
      if (payload) showApproval(payload);
    } else if (event === "schedule_started") {
      toast(`定时任务：${record.message || "已按计划开始"}`);
    } else if (event === "schedule_blocked") {
      toast(`定时任务：${record.message || "启动受阻"}`, true);
    } else if (event === "schedule_task_error") {
      toast(`任务计划：${record.message || "同步失败"}`, true);
    } else if (event === "group_windows") {
      renderGroups(record.groups || []);
    } else if (event === "grab_finished" && record.status === "success") {
      const group = record.group_name ? `${record.group_name} · ` : "";
      toast(`领取成功：${group}${record.amount ?? "-"} 元`);
    } else if (event === "run_failed") {
      toast(`启动/运行失败：${record.reason || record.message || "未知"}`, true);
    } else if (event === "runner_exit" && Number(record.code) !== 0) {
      toast(`运行退出（代码 ${record.code}），请查看日志。`, true);
    } else if (event === "qq_missing") {
      toast("未检测到 QQ 进程，已暂停等待；请重新登录 QQ。", true);
    } else if (event === "qq_accessibility_lost") {
      toast("QQ 未带辅助功能参数，消息树可能不可读；请重启 QQ。", true);
    } else if (event === "qq_restarted") {
      toast("QQ 已重新启动，正在重新识别群窗口。");
    } else if (event === "qq_recovered") {
      toast("QQ 已恢复连接。");
    } else if (event === "chat_selected" && record.ok === false) {
      toast(
        "切换目标群失败：请确认 QQ 以 --force-renderer-accessibility 启动，且群名正确。",
        true,
      );
    }
    if (
      ["run_started", "grab_finished", "run_finished", "runner_exit"].includes(event)
      && $("panel-stats").classList.contains("active")
    ) {
      state.lastStatsAt = 0;
      refreshStats();
    }
  }

  function normalizeApproval(payload) {
    if (!payload || !payload.candidate) return null;
    return {
      id: payload.id || payload.request_id,
      candidate: payload.candidate,
    };
  }

  function showApproval(payload) {
    const candidate = payload.candidate || {};
    $("approvalGroup").textContent = candidate.group_name || "-";
    $("approvalType").textContent = candidate.card_type || "-";
    $("approvalTitleText").textContent = candidate.title || "无标题";
    $("approvalSender").textContent = candidate.sender || "未知";
    $("approvalState").textContent = candidate.state || "-";
    $("approvalModal").dataset.requestId = payload.id || "";
    $("approvalModal").classList.remove("hidden");
  }

  async function resolveApproval(allowed) {
    const requestId = $("approvalModal").dataset.requestId;
    $("approvalModal").classList.add("hidden");
    if (!requestId) return;
    try {
      const result = await api().resolve_approval(requestId, allowed);
      if (!result || !result.ok) {
        toast((result && result.error) || "确认失败", true);
      }
    } catch (error) {
      toast(`确认失败：${error}`, true);
    }
  }

  function lineClass(text) {
    if (text.startsWith("[错误]") || text.includes("失败")) return "err";
    if (text.includes("[领取]")) return "grab";
    if (text.includes("[结果]") || text.includes("[完成]")) return "ok";
    if (
      text.includes("[自动]") ||
      text.includes("[扫描]") ||
      text.includes("[定时]") ||
      text.includes("[启动]")
    )
      return "dim";
    return "";
  }

  function matchesLogFilter(text) {
    const keyword = state.logFilter.trim().toLowerCase();
    if (keyword && !text.toLowerCase().includes(keyword)) return false;
    if (state.logLevel === "all") return true;
    const cls = lineClass(text);
    if (state.logLevel === "error") return cls === "err";
    if (state.logLevel === "grab") return cls === "grab" || cls === "ok";
    if (state.logLevel === "auto") return cls === "dim";
    return true;
  }

  function clearLog() {
    state.logEntries = [];
    $("log").innerHTML = "";
  }

  function appendLineDom(text) {
    const log = $("log");
    const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 30;
    const line = document.createElement("div");
    line.className = "log-line";
    const cls = lineClass(text);
    if (cls) line.classList.add(cls);
    line.textContent = text;
    log.appendChild(line);
    while (log.childElementCount > 3000) {
      log.removeChild(log.firstElementChild);
    }
    if (nearBottom) log.scrollTop = log.scrollHeight;
  }

  function appendLine(text) {
    state.logEntries.push(text);
    while (state.logEntries.length > 3000) state.logEntries.shift();
    if (matchesLogFilter(text)) appendLineDom(text);
  }

  function renderLog() {
    const log = $("log");
    log.innerHTML = "";
    const fragment = document.createDocumentFragment();
    const visible = state.logEntries.filter(matchesLogFilter);
    for (const text of visible.slice(-3000)) {
      const line = document.createElement("div");
      line.className = "log-line";
      const cls = lineClass(text);
      if (cls) line.classList.add(cls);
      line.textContent = text;
      fragment.appendChild(line);
    }
    log.appendChild(fragment);
    log.scrollTop = log.scrollHeight;
  }

  function setupLogSignal() {
    const canvas = $("logSignal");
    if (!canvas || !canvas.getContext) return;
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    const context = canvas.getContext("2d");
    const width = canvas.width;
    const height = canvas.height;
    const middle = (height - 1) / 2;
    let raf = null;

    const draw = (progress) => {
      context.clearRect(0, 0, width, height);
      const sweep = Math.min(width - 1, Math.floor(progress * width));
      for (let x = 0; x < width; x += 2) {
        const taper = Math.sin((x / (width - 1)) * Math.PI);
        const wave = Math.sin(x * 0.33 - progress * Math.PI * 4);
        const y = Math.round(middle + wave * (middle - 1) * taper);
        context.fillStyle =
          x <= sweep ? "rgba(255, 250, 0, 0.92)" : "rgba(255, 250, 0, 0.24)";
        context.fillRect(x, y, 1, 1);
      }
      context.fillStyle = "rgba(255, 250, 0, 0.45)";
      context.fillRect(sweep, 0, 1, height);
    };

    const pulse = () => {
      const panel = $("panel-log");
      if (document.hidden || !panel || !panel.classList.contains("active")) return;
      const started = performance.now();
      const duration = 1100;
      canvas.classList.add("active");
      const frame = (now) => {
        const progress = Math.min(1, (now - started) / duration);
        draw(progress);
        if (progress < 1) {
          raf = requestAnimationFrame(frame);
          return;
        }
        window.setTimeout(() => {
          context.clearRect(0, 0, width, height);
          canvas.classList.remove("active");
        }, 260);
      };
      window.cancelAnimationFrame(raf);
      raf = requestAnimationFrame(frame);
    };

    window.setTimeout(pulse, 1200);
    window.setInterval(pulse, 5200);
  }

  function exportVisibleLog() {
    const lines = state.logEntries.filter(matchesLogFilter);
    if (!lines.length) {
      toast("没有可导出的日志", true);
      return;
    }
    const stamp = new Date()
      .toISOString()
      .replace(/[:.]/g, "-")
      .slice(0, 19);
    const blob = new Blob([`${lines.join("\n")}\n`], {
      type: "text/plain;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `HongBaoHunter-log-${stamp}.txt`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    toast(`已导出 ${lines.length} 行日志`);
  }

  function toast(message, isError = false) {
    const element = $("toast");
    element.textContent = message;
    element.classList.toggle("error", Boolean(isError));
    element.classList.remove("hidden");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => element.classList.add("hidden"), 4500);
  }

  function bindNameTooltip() {
    document.addEventListener("pointerover", (event) => {
      const target = event.target.closest("[data-full-name]");
      if (!target) return;
      if (event.relatedTarget && target.contains(event.relatedTarget)) return;
      if (state.tooltipTarget === target) return;
      state.tooltipTarget = target;
      window.clearTimeout(state.tooltipTimer);
      state.tooltipTimer = window.setTimeout(() => showNameTooltip(target), 480);
    });
    document.addEventListener("pointerout", (event) => {
      const target = event.target.closest("[data-full-name]");
      if (!target) return;
      if (event.relatedTarget && target.contains(event.relatedTarget)) return;
      if (state.tooltipTarget === target) {
        state.tooltipTarget = null;
        hideNameTooltip();
      }
    });
    document.addEventListener("focusin", (event) => {
      const target = event.target.closest("[data-full-name]");
      if (!target) return;
      state.tooltipTarget = target;
      window.clearTimeout(state.tooltipTimer);
      state.tooltipTimer = window.setTimeout(() => showNameTooltip(target), 300);
    });
    document.addEventListener("focusout", () => {
      state.tooltipTarget = null;
      hideNameTooltip();
    });
    window.addEventListener("scroll", hideNameTooltip, true);
    window.addEventListener("resize", hideNameTooltip);
  }

  function showNameTooltip(target) {
    const text = (target.dataset.fullName || target.textContent || "").trim();
    if (!text) return;
    const truncated =
      target.scrollWidth > target.clientWidth + 1 ||
      target.scrollHeight > target.clientHeight + 1;
    const renamed =
      Boolean(target.dataset.fullName) &&
      target.dataset.fullName.trim() !== target.textContent.trim();
    if (!truncated && !renamed) return;

    const tip = $("nameTooltip");
    if (!tip) return;
    tip.textContent = text;
    tip.classList.remove("hidden");
    const rect = target.getBoundingClientRect();
    const tipRect = tip.getBoundingClientRect();
    let left = rect.left;
    let top = rect.bottom + 6;
    if (left + tipRect.width > window.innerWidth - 10) {
      left = window.innerWidth - tipRect.width - 10;
    }
    if (left < 10) left = 10;
    if (top + tipRect.height > window.innerHeight - 10) {
      top = rect.top - tipRect.height - 6;
    }
    tip.style.left = `${left}px`;
    tip.style.top = `${Math.max(8, top)}px`;
  }

  function hideNameTooltip() {
    window.clearTimeout(state.tooltipTimer);
    const tip = $("nameTooltip");
    if (tip) tip.classList.add("hidden");
  }

  function setTab(name) {
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.tab === name);
    });
    document.querySelectorAll(".panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `panel-${name}`);
    });
    if (name === "stats") refreshStats();
    if (name === "settings") {
      refreshScheduleStatus(true);
      refreshPathsStatus();
    }
  }

  function bindUi() {
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.addEventListener("click", () => setTab(tab.dataset.tab));
    });

    $("startBtn").addEventListener("click", async () => {
      if (!state.baseConfig) return;
      clearStartHint();
      const config = collectConfig();
      if (!config.app.onboarded) {
        const ready = await maybeOnboard();
        if (!ready) return;
        config.app.onboarded = true;
      }
      await attemptStart(config, 0);
    });

    $("detectQqBtn").addEventListener("click", async () => {
      const env = await refreshEnvironment();
      if (env && env.qq_path) {
        $("qqPath").value = env.qq_path;
        scheduleConfigSave();
        toast("已检测到 QQ 路径");
      } else {
        toast("未检测到 QQ，请手动选择 QQ.exe 路径", true);
      }
    });

    $("confirmOk").addEventListener("click", () => resolveConfirm(true));
    $("confirmCancel").addEventListener("click", () => resolveConfirm(false));

    $("stopBtn").addEventListener("click", async () => {
      try {
        await api().stop_run();
      } catch (error) {
        toast(`停止失败：${error}`, true);
      }
    });

    $("configForm").addEventListener("input", scheduleConfigSave);
    $("configForm").addEventListener("change", scheduleConfigSave);
    $("settingsForm").addEventListener("input", scheduleConfigSave);
    $("settingsForm").addEventListener("change", scheduleConfigSave);

    $("refreshScheduleBtn").addEventListener("click", () => {
      refreshScheduleStatus(true);
    });
    $("registerTaskBtn").addEventListener("click", () => {
      syncScheduleTask("register");
    });
    $("removeTaskBtn").addEventListener("click", () => {
      syncScheduleTask("remove");
    });
    $("chooseLogDirBtn").addEventListener("click", chooseLogDir);
    $("openLogDirBtn").addEventListener("click", openLogDir);
    $("openRepoBtn").addEventListener("click", () => openRepo(false));
    $("openIssuesBtn").addEventListener("click", () => openRepo(true));

    $("refreshGroupsBtn").addEventListener("click", () => refreshGroups());

    $("statsScope").querySelectorAll(".segment").forEach((button) => {
      button.addEventListener("click", () => {
        state.statsScope = button.dataset.scope || "current";
        $("statsScope")
          .querySelectorAll(".segment")
          .forEach((item) => item.classList.toggle("active", item === button));
        refreshStats();
      });
    });

    $("refreshStatsBtn").addEventListener("click", refreshStats);
    $("statsFilter").addEventListener("input", () => {
      state.statsFilter = $("statsFilter").value;
      renderStats();
    });
    bindStatsTable();
    bindPlusAction();

    $("layoutChoice").addEventListener("click", (event) => {
      const button = event.target.closest(".segment");
      if (!button) return;
      state.layoutChoice = button.dataset.layout === "plus" ? "plus" : "standard";
      updateLayoutChoice();
      try {
        localStorage.setItem("hb-layout", state.layoutChoice);
      } catch (error) {
        /* 忽略 */
      }
      scheduleConfigSave();
      toast("布局已保存，重启应用后生效。");
    });

    $("groupSummaryBtn").addEventListener("click", () => {
      if (state.groupsCache.length > 1) {
        setGroupPopover(!state.groupPopoverOpen);
      }
    });
    document.addEventListener("click", (event) => {
      if (!state.groupPopoverOpen) return;
      if (
        event.target.closest("#groupPopover") ||
        event.target.closest("#groupSummaryBtn")
      ) {
        return;
      }
      setGroupPopover(false);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && state.groupPopoverOpen) {
        setGroupPopover(false);
        $("groupSummaryBtn").focus();
      }
    });
    bindNameTooltip();
    setupLogSignal();

    $("clearLogBtn").addEventListener("click", clearLog);

    $("logFilter").addEventListener("input", () => {
      state.logFilter = $("logFilter").value;
      renderLog();
    });

    $("logLevel").addEventListener("change", () => {
      state.logLevel = $("logLevel").value;
      renderLog();
    });

    $("exportLogBtn").addEventListener("click", exportVisibleLog);

    $("openDataBtn").addEventListener("click", async () => {
      try {
        const result = await api().open_data_dir();
        if (!result || !result.ok) {
          toast((result && result.error) || "无法打开数据目录", true);
        }
      } catch (error) {
        toast(`无法打开数据目录：${error}`, true);
      }
    });

    $("approveBtn").addEventListener("click", () => resolveApproval(true));
    $("rejectBtn").addEventListener("click", () => resolveApproval(false));

    $("exitCancelBtn").addEventListener("click", () => {
      $("exitModal").classList.add("hidden");
    });
    $("exitTrayBtn").addEventListener("click", () => finishExit("tray"));
    $("exitQuitBtn").addEventListener("click", () => finishExit("quit"));
    $("quitAppBtn").addEventListener("click", requestExit);
  }

  async function refreshEnvironment() {
    try {
      const env = await api().environment_status();
      if (env && env.ok) updateEnvHint(env);
      return env;
    } catch (error) {
      $("qqEnvHint").textContent = `环境检查失败：${error}`;
      return null;
    }
  }

  function updateEnvHint(env) {
    const parts = [];
    parts.push(env.qq_path ? `QQ：${env.qq_path}` : "QQ：未检测到");
    parts.push(env.qq_running ? "运行中" : "未运行");
    parts.push(env.qq_accessibility ? "辅助功能已启用" : "辅助功能未启用");
    $("qqEnvHint").textContent = parts.join(" · ");
  }

  async function refreshGroups() {
    if (state.detectingGroups) return;
    const button = $("refreshGroupsBtn");
    state.detectingGroups = true;
    button.disabled = true;
    $("groupHint").textContent = "正在检测 QQ 群窗口（首次可能需要几秒）…";
    try {
      const result = await api().detect_windows();
      if (!result || !result.ok) {
        $("groupHint").textContent = (result && result.error) || "检测失败";
        return;
      }
      const groups = result.groups || [];
      renderGroups(groups);
      $("groupHint").textContent = groups.length
        ? `已检测到 ${groups.length} 个群窗口；系统会逐群扫描，关闭窗口后自动移除。`
        : "未检测到群窗口。请在 QQ 中把目标群拖出为独立聊天窗口。";
    } catch (error) {
      $("groupHint").textContent = `检测失败：${error}`;
    } finally {
      state.detectingGroups = false;
      button.disabled = false;
    }
  }

  async function maybeOnboard() {
    if (!state.baseConfig) return false;
    if (state.baseConfig.app.onboarded) return true;
    const env = await refreshEnvironment();
    const lines = [
      "系统将检查并配置以下内容：",
      `• QQ 程序：${(env && env.qq_path) || "未检测到（可在配置页手动指定）"}`,
      `• QQ 状态：${env && env.qq_running ? "运行中" : "未运行"}`,
      `• 辅助功能参数：${env && env.qq_accessibility ? "已启用" : "未启用"}`,
      "• WebView2：已就绪",
      `• 数据目录：${state.baseConfig.app.data_dir || "./data"}`,
      "• 目标群：在 QQ 中把群拖出为独立聊天窗口即可，系统自动识别。",
      "",
      "系统组件（.NET / WebView2）安装在系统默认位置，不会询问自定义盘符。",
      "关闭此弹窗将不会启动程序。",
    ];
    const answer = await showConfirm({
      title: "首次运行环境检查",
      message: lines.join("\n"),
      okText: "确认并继续",
      cancelText: "关闭",
    });
    if (!answer.ok) return false;
    try {
      const result = await api().complete_onboarding();
      if (!result || !result.ok) {
        toast((result && result.error) || "保存引导状态失败", true);
        return false;
      }
      state.baseConfig = result.config;
      return true;
    } catch (error) {
      toast(`环境配置失败：${error}`, true);
      return false;
    }
  }

  function showStartHint(message) {
    $("startHint").textContent = message || "";
  }

  function clearStartHint() {
    $("startHint").textContent = "";
  }

  async function attemptStart(config, attempt) {
    if (attempt === 0 && config.ui && config.ui.clear_log_on_run) clearLog();
    try {
      const result = await api().start_run(config);
      if (result && result.ok) {
        clearStartHint();
        state.baseConfig = config;
        setTab("log");
        return true;
      }
      if (result && result.code === "qq_restart_required") {
        const answer = await showConfirm({
          title: "需要重启 QQ",
          message:
            "系统启动需要重启 QQ，是否立即执行？\n\n重启后 QQ 会带 --force-renderer-accessibility 参数运行。",
          okText: "立即重启",
          cancelText: "取消",
        });
        if (!answer.ok) return false;
        const restart = await api().restart_qq();
        if (!restart || !restart.ok) {
          const message = (restart && restart.error) || "QQ 重启失败";
          showStartHint(message);
          toast(message, true);
          return false;
        }
        toast("QQ 正在重启，等待就绪…");
        await delay(6000);
        return attemptStart(config, attempt + 1);
      }
      if (result && result.code === "qq_launching") {
        if (attempt >= 4) {
          const message = "QQ 启动超时，请手动启动 QQ 后重试。";
          showStartHint(message);
          toast(message, true);
          return false;
        }
        toast(`QQ 正在启动，等待就绪…（${attempt + 1}/4）`);
        await delay(5000);
        return attemptStart(config, attempt + 1);
      }

      const message = (result && result.error) || "启动失败";
      showStartHint(message);
      if (result && result.code === "group_windows_not_found") {
        // 只刷新群窗口列表，不强制切换页面；当前停留页保持不变。
        refreshGroups();
      }
      toast(message, true);
      return false;
    } catch (error) {
      const message = `启动失败：${error}`;
      showStartHint(message);
      toast(message, true);
      return false;
    }
  }

  function showConfirm({
    title,
    message,
    okText = "确定",
    cancelText = "取消",
    checkboxLabel = "",
  }) {
    return new Promise((resolve) => {
      state.confirmResolver = resolve;
      $("confirmTitle").textContent = title;
      $("confirmMessage").textContent = message;
      $("confirmOk").textContent = okText;
      $("confirmCancel").textContent = cancelText;
      $("confirmCheck").checked = false;
      if (checkboxLabel) {
        $("confirmCheckLabel").textContent = checkboxLabel;
        $("confirmCheckRow").classList.remove("hidden");
      } else {
        $("confirmCheckRow").classList.add("hidden");
      }
      $("confirmModal").classList.remove("hidden");
    });
  }

  function resolveConfirm(ok) {
    $("confirmModal").classList.add("hidden");
    const resolve = state.confirmResolver;
    state.confirmResolver = null;
    if (resolve) resolve({ ok, checked: $("confirmCheck").checked });
  }

  function requestExit() {
    const ui = (state.baseConfig && state.baseConfig.ui) || {};
    if (ui.exit_prompt_enabled === false) {
      applyExitAction(
        ui.exit_default_action || "quit",
        Boolean(ui.exit_close_qq),
      );
      return;
    }
    $("exitMessage").textContent =
      ui.exit_prompt_text || "退出 HongBao Hunter？";
    $("exitCloseQq").checked = Boolean(ui.exit_close_qq);
    $("exitRemember").checked = false;
    $("exitModal").classList.remove("hidden");
  }

  async function finishExit(action) {
    const closeQq = $("exitCloseQq").checked;
    const remember = $("exitRemember").checked;
    $("exitModal").classList.add("hidden");
    if (remember) {
      const config = collectConfig();
      config.ui.exit_prompt_enabled = false;
      config.ui.exit_default_action = action;
      config.ui.exit_close_qq = closeQq;
      try {
        const result = await api().save_config(config);
        if (result && result.ok) {
          state.baseConfig = config;
        } else {
          toast((result && result.error) || "退出偏好保存失败", true);
        }
      } catch (error) {
        toast(`退出偏好保存失败：${error}`, true);
      }
    }
    await applyExitAction(action, closeQq);
  }

  async function applyExitAction(action, closeQq) {
    try {
      if (action === "tray") {
        await api().hide_to_tray();
      } else {
        await api().quit_app(Boolean(closeQq));
      }
    } catch (error) {
      toast(`退出失败：${error}`, true);
    }
  }

  function delay(ms) {
    return new Promise((resolve) => window.setTimeout(resolve, ms));
  }

  // ---------- 浏览器预览（没有 pywebview 时） ----------

  function enableMock() {
    if (state.initialized) return;
    state.mock = true;
    state.initialized = true;
    const mock = createMockApi();
    window.pywebview = { api: mock.api };
    mock.api.bootstrap().then(applyBootstrap);
    startPolling();
  }

  function createMockApi() {
    const config = sampleConfig();
    const runtime = {
      running: false,
      lineSeq: 0,
      eventSeq: 0,
      lines: [],
      events: [],
      pending: null,
      groups: [],
      mockTask: false,
    };

    function pushLine(text) {
      runtime.lineSeq += 1;
      runtime.lines.push({ seq: runtime.lineSeq, text });
    }

    function snapshot() {
      return {
        running: runtime.running,
        mode: config.app.mode,
        target: runtime.groups.length
          ? runtime.groups.map((item) => item.label).join("、")
          : "自动检测",
        scan: runtime.running ? "预览模式：无真实扫描" : "",
        scan_group: runtime.running ? "示例群" : "",
        success_count: 0,
        amount: "0.00",
        last_error: null,
        pending_approval: runtime.pending,
        groups: runtime.groups,
        window_status: {
          "0x90bb6": {
            rows: 12,
            visible_rows: 3,
            candidates: 1,
            at_bottom: false,
            elapsed_ms: 130,
          },
          "0xf0c16": {
            rows: 17,
            visible_rows: 3,
            candidates: 0,
            at_bottom: true,
            elapsed_ms: 160,
          },
        },
        schedule: previewSchedule(),
      };
    }

    function previewSchedule() {
      const plan = config.schedule || {};
      const enabled = Boolean(plan.enabled);
      const ranges = plan.ranges || [];
      return {
        enabled,
        state: enabled ? "waiting" : "disabled",
        active: false,
        window: null,
        next:
          enabled && ranges.length
            ? { range: ranges[0], start: "2026-11-27T12:00", end: "2026-11-27T13:00" }
            : null,
        message: enabled ? "等待下一个时间段：11-27 12:00" : "定时未启用",
        auto_started: false,
        updated_at: new Date().toISOString(),
      };
    }

    const api = {
      async bootstrap() {
        return {
          ok: true,
          version: "preview",
          config,
          state: snapshot(),
          line_seq: runtime.lineSeq,
          event_seq: runtime.eventSeq,
        };
      },
      async poll(lineSeq, eventSeq) {
        return {
          ok: true,
          line_seq: runtime.lineSeq,
          event_seq: runtime.eventSeq,
          lines: runtime.lines.filter((item) => item.seq > lineSeq),
          events: runtime.events.filter((item) => item.seq > eventSeq),
          state: snapshot(),
        };
      },
      async save_config(payload) {
        Object.assign(config, payload);
        return { ok: true, warnings: [] };
      },
      async paths_status() {
        const logDir = (config.logging && config.logging.dir) || "./data";
        return {
          ok: true,
          config_path: "preview/config.yaml",
          data_dir: "./data",
          log_dir: logDir,
          log_dir_custom: Boolean(config.logging && config.logging.dir),
          log_writable: true,
          log_error: "",
          repo_url: (config.ui && config.ui.repo_url) || "",
        };
      },
      async choose_log_dir() {
        config.logging = config.logging || {};
        config.logging.dir = "D:\\HongBaoHunter\\logs";
        pushLine("浏览器预览模式：已模拟选择日志目录。");
        return { ok: true, log_dir: config.logging.dir, warnings: [] };
      },
      async open_log_dir() {
        pushLine("浏览器预览模式：已模拟打开日志目录。");
        return { ok: true, log_dir: config.logging.dir || "./data" };
      },
      async open_url(url) {
        pushLine(`浏览器预览模式：已模拟打开 ${url}`);
        return { ok: true };
      },
      async schedule_status(includeTask) {
        const plan = config.schedule || {};
        const enabled = Boolean(plan.enabled);
        const ranges = plan.ranges || [];
        const description = ranges.length
          ? `${(plan.days || []).length === 7 ? "每天" : "部分星期"} · ${ranges.join("、")}`
          : "未设置";
        return {
          ok: true,
          packaged: false,
          scheduler: previewSchedule(),
          plan: {
            days: plan.days || [],
            ranges,
            description,
            stop_outside: plan.stop_outside !== false,
            active: null,
            next: previewSchedule().next,
          },
          startup: {
            enabled: Boolean((config.startup || {}).enabled),
            launch_qq: Boolean((config.startup || {}).launch_qq),
            registered: Boolean((config.startup || {}).enabled),
          },
          task: {
            name: "HongBaoHunter-Schedule",
            registered: runtime.mockTask,
            checked: Boolean(includeTask),
          },
        };
      },
      async sync_schedule_task(action) {
        runtime.mockTask = action === "register";
        return {
          ok: true,
          message: action === "register" ? "任务计划已注册（预览）。" : "任务计划已移除（预览）。",
        };
      },
      async environment_status() {
        return {
          ok: true,
          qq_path: config.platform.qq_path || "C:\\Program Files\\Tencent\\QQNT\\QQ.exe",
          qq_running: true,
          qq_accessibility: true,
          webview2: true,
        };
      },
      async save_qq_path(path) {
        config.platform.qq_path = path;
        return { ok: true };
      },
      async complete_onboarding() {
        config.app.onboarded = true;
        return { ok: true, config };
      },
      async restart_qq() {
        return { ok: true };
      },
      async detect_windows() {
        runtime.groups = [
          { name: "示例群", label: "示例群", hwnd: "0x90bb6", minimized: true },
          { name: "示例群二", label: "示例群二", hwnd: "0xf0c16", minimized: true },
        ];
        return { ok: true, groups: runtime.groups };
      },
      async stats(scope) {
        const groups = [
          {
            group_name: "示例群",
            attempt_count: 3,
            success_count: 2,
            amount: "0.02",
            last_at: "2026-11-26T20:45:00",
          },
          {
            group_name: "示例群二",
            attempt_count: 2,
            success_count: 1,
            amount: "0.01",
            last_at: "2026-11-26T20:42:00",
          },
        ];
        return {
          ok: true,
          scope,
          run_id: scope === "current" ? "preview-run" : null,
          run:
            scope === "current"
              ? {
                  run_id: "preview-run",
                  mode: "automatic",
                  started_at: "2026-11-26T20:40:00",
                  status: "success",
                }
              : null,
          summary: {
            attempt_count: 5,
            success_count: 3,
            unknown_count: 0,
            other_count: 2,
            amount: "0.03",
            last_at: "2026-11-26T20:45:00",
            scan_count: 24,
            duration_seconds: 3752,
          },
          groups,
          runs: [
            {
              run_id: "preview-run",
              mode: "automatic",
              started_at: "2026-11-26T20:40:00",
              status: "success",
            },
          ],
        };
      },
      async start_run(payload) {
        Object.assign(config, payload);
        runtime.running = true;
        pushLine("浏览器预览模式：已模拟启动，不会连接 QQ。");
        pushLine(`运行: mode=${config.app.mode}`);
        return { ok: true };
      },
      async stop_run() {
        runtime.running = false;
        pushLine("浏览器预览模式：已停止。");
        return { ok: true };
      },
      async resolve_approval() {
        runtime.pending = null;
        return { ok: true };
      },
      async open_data_dir() {
        return { ok: true };
      },
      async hide_to_tray() {
        pushLine("浏览器预览模式：已模拟最小化到托盘。");
        return { ok: true };
      },
      async quit_app(closeQq) {
        pushLine(
          `浏览器预览模式：已模拟退出${closeQq ? "（同时关闭 QQ）" : ""}。`,
        );
        return { ok: true, close_qq: Boolean(closeQq) };
      },
    };
    return { api };
  }

  function sampleConfig() {
    return {
      schema_version: 1,
      app: { mode: "automatic", start_paused: false, data_dir: "./data", onboarded: true },
      platform: {
        adapter: "windows_uia",
        process_name: "QQ.exe",
        window_class: "Chrome_WidgetWin_1",
        qq_path: "C:\\Program Files\\Tencent\\QQNT\\QQ.exe",
        expected_launcher_version: "9.9.33.51802",
        expected_app_version: "9.9.37-54395",
        require_accessibility_flag: true,
      },
      session: {
        id: "test-group",
        window_title: "QQ",
        window_mode: "independent_windows",
        target_chat: null,
        account_scope: "primary",
        self_name: "示例用户",
      },
      policy: {
        allowed_types: ["normal", "lucky"],
        skip_self: false,
        cooldown_seconds: 3,
        max_actions_per_hour: 0,
        max_actions_per_day: 0,
        quiet_hours: ["23:30-07:30"],
        candidate_ttl_seconds: 600,
        min_confidence: 0.98,
        allow_automatic: true,
      },
      perception: {
        poll_interval_ms: 200,
        visible_only: true,
        focus_before_scan: true,
        focus_settle_ms: 1200,
        pause_on_user_active: true,
        fresh_row_window: 3,
        bottom_tolerance_px: 2,
      },
      action: {
        activate_timeout_ms: 1000,
        dialog_timeout_ms: 1500,
        result_timeout_ms: 2000,
        max_attempts_per_candidate: 1,
        respect_user_input_ms: 500,
        scroll_to_bottom: true,
        scroll_notches: 5,
        restore_foreground: true,
        focus_hold_seconds: 10,
        auto_focus_idle_ms: 2000,
      },
      privacy: {
        save_screenshots_on_failure: false,
        retention_days: 14,
        store_message_text: false,
      },
      ui: {
        exit_prompt_enabled: true,
        exit_prompt_text:
          "退出 HongBao Hunter？\n\n最小化到托盘后程序仍会继续运行。",
        exit_default_action: "quit",
        exit_close_qq: false,
        clear_log_on_run: false,
        repo_url: "https://github.com/wanwubujichenchen/HongBao-Hunter",
        layout:
          typeof localStorage !== "undefined" &&
          localStorage.getItem("hb-layout") === "plus"
            ? "plus"
            : "standard",
      },
      logging: {
        dir: "",
      },
      schedule: {
        enabled: false,
        days: [1, 2, 3, 4, 5, 6, 7],
        ranges: ["12:00-13:00", "19:30-21:00"],
        stop_outside: true,
      },
      startup: {
        enabled: false,
        launch_qq: false,
      },
    };
  }
})();
