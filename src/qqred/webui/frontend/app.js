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
    scheduleRanges: [],
    scheduleDraft: null,
    scheduleEdits: {},
    scheduleBatchTimer: null,
    quietRange: "",
    quietExtras: [],
    quietStatusTimer: null,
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
    pacmanMode: "small",
    configNoticeDismissed: false,
    exiting: false,
    logDirValue: "",
    migrationId: "",
    migrationState: "",
    migrationNewDir: "",
    migrationCancelPending: false,
    migrationPollTimer: null,
    layoutRestartTimer: null,
    starting: false,
    plusRunning: false,
    plusHover: false,
    plusAnimating: false,
    plusStarting: false,
    plusStartingAt: 0,
    plusAnimTimer: null,
    plusAnimToken: 0,
    plusRendered: "",
    plusParticles: [],
    plusRaf: null,
    plusCanvasReady: false,
  };

  let toastTimer = null;

  const pacman = {
    canvas: null,
    ctx: null,
    width: 0,
    height: 0,
    dpr: 1,
    laneY: 0,
    running: false,
    reduced: false,
    raf: null,
    phase: "idle",
    phaseStart: 0,
    lastFrame: 0,
    playerX: -20,
    speed: 140,
    coinCount: 6,
    coinSpacing: 0,
    biteHold: 8,
    mouthLead: 0,
    actionShift: 0,
    startLead: 0,
    startX: -18,
    runStartAt: 0,
    coins: [],
    particles: [],
    chompUntil: 0,
    colors: {
      body: "#ffb31f",
      coin: "#ffd166",
      shine: "#fff6c2",
      eye: "#1b1a17",
    },
    mode: "small",
  };

  // 大吃豆人嘴部：最大张开角度，以及金币被吃掉前的小延迟（避免嘴最大时金币已消失）。
  const PACMAN_START_X = -18;
  const PACMAN_MOUTH_MAX = 0.92;
  const PACMAN_BITE_HOLD_RATIO = 0.04;
  const PACMAN_BITE_HOLD_MIN = 4;
  const PACMAN_BITE_HOLD_MAX = 10;
  // 嘴部相位整体提前量：越接近金币间距的 10%，第一枚张嘴越早。
  const PACMAN_MOUTH_LEAD_RATIO = 0.1;
  const PACMAN_MOUTH_LEAD_MIN = 8;
  const PACMAN_MOUTH_LEAD_MAX = 30;
  // 大吃豆人模式金币整体左移的比例：金币间距不变，只让第一枚更早进入嘴部。
  const PACMAN_COIN_SHIFT_RATIO = 0.2;
  // 金币组：间距不变，只整体右移的像素格数（1 格 = 金币像素块边长）。
  const PACMAN_COIN_RIGHT_CELLS = 6;
  // 吃豆人动作组：嘴部相位与咬合点整体左移的像素格数；节奏与速度不变，只改坐标。
  const PACMAN_ACTION_SHIFT_CELLS = 2;
  // 吃豆人整体动作提前的像素格数：整轮跑动与咬合都按这段距离对应的时长前移。
  const PACMAN_START_LEAD_CELLS = 16;
  // 金币旋转：4 帧 × 110ms，一周 440ms。入场提前量取整周倍数，金币帧序列不变。
  const PACMAN_SPIN_FRAME_MS = 110;
  const PACMAN_SPIN_CYCLE_MS = PACMAN_SPIN_FRAME_MS * 4;
  // 每轮金币入场后的基础停留，以及本轮提前的整周数（n = 周数 × 440ms）。
  const PACMAN_COIN_HOLD_BASE_MS = 6000;
  const PACMAN_ENTRY_ADVANCE_CYCLES = 8;
  const PACMAN_COIN_HOLD_MS =
    PACMAN_COIN_HOLD_BASE_MS - PACMAN_SPIN_CYCLE_MS * PACMAN_ENTRY_ADVANCE_CYCLES;
  // 吃豆人进入画面时的淡入时长，避免在左边界突然出现。
  const PACMAN_ENTRANCE_FADE_MS = 320;
  // 大模式爆散使用更粗的像素块与稍长余韵；小模式继续沿用原有 6 粒子节奏。
  const PACMAN_LARGE_PARTICLE_COUNT = 8;
  const PACMAN_LARGE_PARTICLE_LIFE = 0.42;
  // 旋转点阵提升为静态表，避免每枚金币每帧重复创建嵌套数组。
  const PACMAN_COIN_FRAMES_SMALL = [
    [3, 6, 7, 7, 7, 7, 6, 3],
    [2, 4, 5, 5, 5, 5, 4, 2],
    [1, 1, 2, 2, 2, 2, 1, 1],
    [2, 4, 5, 5, 5, 5, 4, 2],
  ];
  const PACMAN_COIN_FRAMES_LARGE = [
    [2, 5, 7, 8, 8, 7, 5, 2],
    [2, 4, 6, 6, 6, 6, 4, 2],
    [1, 1, 2, 2, 2, 2, 1, 1],
    [2, 4, 6, 6, 6, 6, 4, 2],
  ];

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
    const versionText = boot.version === "preview" ? "预览版" : `v${boot.version}`;
    const versionInput = $("appVersionText");
    if (versionInput) {
      versionInput.value = versionText;
    }
    if (boot.version && boot.version !== "preview") {
      document.title = `Harvest · 收成者 ${versionText}`;
    }
    refreshEnvironment().then((env) => {
      if (env && env.qq_path && !$("qqPath").value) {
        $("qqPath").value = env.qq_path;
        state.baseConfig.platform.qq_path = env.qq_path;
        scheduleConfigSave();
      }
    });
    if (!boot.config.app.onboarded) {
      window.setTimeout(() => maybeOnboard(), 400);
    }
  }

  function fillForm(config) {
    state.fillingForm = true;
    try {
      const types = config.policy.allowed_types || [];
      $("typeNormal").checked = types.includes("normal");
      $("typeLucky").checked = types.includes("lucky");
      $("skipSelf").checked = Boolean(config.policy.skip_self);
      setNumberField("cooldown", config.policy.cooldown_seconds ?? 3);
      setNumberField("maxHour", config.policy.max_actions_per_hour || "");
      setNumberField("maxDay", config.policy.max_actions_per_day || "");
      const quiet = (config.policy.quiet_hours || [])[0] || "";
      const quietParts = splitTimeRange(quiet);
      setTimeInputValue($("quietStart"), quietParts.start);
      setTimeInputValue($("quietEnd"), quietParts.end);
      state.quietRange = quietParts.start && quietParts.end ? quiet : "";
      state.quietExtras = (config.policy.quiet_hours || []).slice(1);
      clearQuietStatus();
      updateQuietCrossBadge();
      $("freshRows").value = config.perception.fresh_row_window ?? 3;
      $("scrollBottom").checked = Boolean(config.action.scroll_to_bottom);
      $("restoreForeground").checked = Boolean(config.action.restore_foreground);
      $("dataDirText").value = config.app.data_dir || "./data";
      $("qqPath").value = config.platform.qq_path || "";
      const ui = config.ui || {};
      $("clearLogOnRun").checked = Boolean(ui.clear_log_on_run);
      $("exitPromptEnabled").checked = ui.exit_prompt_enabled !== false;
      $("qqRestartPromptEnabled").checked =
        ui.qq_restart_prompt_enabled !== false;
      $("qqLaunchShortcut").checked = Boolean(ui.qq_launch_shortcut);
      $("exitCloseQqDefault").checked = Boolean(ui.exit_close_qq);
      $("exitDefaultAction").value = ui.exit_default_action || "quit";
      $("configApplyMode").value =
        ui.config_apply_mode === "immediate" ? "immediate" : "next_run";
      const schedule = config.schedule || {};
      $("scheduleEnabled").checked = Boolean(schedule.enabled);
      const days = Array.isArray(schedule.days) ? schedule.days : [];
      for (let day = 1; day <= 7; day += 1) {
        $(`day${day}`).checked = days.includes(day);
      }
      state.scheduleRanges = Array.isArray(schedule.ranges)
        ? [...schedule.ranges]
        : [];
      state.scheduleEdits = {};
      state.scheduleDraft =
        state.scheduleRanges.length === 0 ? { start: "", end: "" } : null;
      renderScheduleRanges();
      $("scheduleStopManual").checked = Boolean(schedule.stop_manual);
      $("scheduleRunWhenClosed").checked = schedule.run_when_closed !== false;
      updateScheduleMask();
      const startup = config.startup || {};
      $("startupEnabled").checked = Boolean(startup.enabled);
      $("startupLaunchQq").checked = Boolean(startup.launch_qq);
      $("logDir").value = (config.logging && config.logging.dir) || "";
      state.logDirValue = (config.logging && config.logging.dir) || "";
      $("repoUrl").value = (ui.repo_url) || "";
      state.layoutChoice = ui.layout === "plus" ? "plus" : "standard";
      state.pacmanMode = ui.pacman_mode === "large" ? "large" : "small";
      pacman.mode = state.pacmanMode;
      updateLayoutChoice();
      updatePacmanModeChoice();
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
    config.platform = config.platform || {};
    config.platform.qq_path = $("qqPath").value.trim();

    config.policy.allowed_types = [];
    if ($("typeNormal").checked) config.policy.allowed_types.push("normal");
    if ($("typeLucky").checked) config.policy.allowed_types.push("lucky");
    config.policy.skip_self = $("skipSelf").checked;
    config.policy.cooldown_seconds = readCooldown(
      config.policy.cooldown_seconds ?? 3,
    );
    config.policy.max_actions_per_hour = readLimit(
      "maxHour",
      config.policy.max_actions_per_hour ?? 0,
    );
    config.policy.max_actions_per_day = readLimit(
      "maxDay",
      config.policy.max_actions_per_day ?? 0,
    );
    config.policy.quiet_hours = state.quietRange
      ? [state.quietRange, ...(state.quietExtras || [])]
      : [];
    config.policy.allow_automatic = true;

    config.perception.fresh_row_window = Number($("freshRows").value || 3);
    config.action.scroll_to_bottom = $("scrollBottom").checked;
    config.action.restore_foreground = $("restoreForeground").checked;

    config.ui = config.ui || {};
    config.ui.exit_prompt_enabled = $("exitPromptEnabled").checked;
    config.ui.qq_restart_prompt_enabled = $("qqRestartPromptEnabled").checked;
    config.ui.qq_launch_shortcut = $("qqLaunchShortcut").checked;
    config.ui.exit_close_qq = $("exitCloseQqDefault").checked;
    config.ui.exit_default_action = $("exitDefaultAction").value;
    config.ui.config_apply_mode =
      $("configApplyMode").value === "immediate" ? "immediate" : "next_run";
    config.ui.clear_log_on_run = $("clearLogOnRun").checked;

    config.schedule = config.schedule || {};
    config.schedule.enabled = $("scheduleEnabled").checked;
    config.schedule.days = [];
    for (let day = 1; day <= 7; day += 1) {
      if ($(`day${day}`).checked) config.schedule.days.push(day);
    }
    config.schedule.ranges = [...state.scheduleRanges];
    config.schedule.stop_manual = $("scheduleStopManual").checked;
    config.schedule.run_when_closed = $("scheduleRunWhenClosed").checked;

    config.startup = config.startup || {};
    config.startup.enabled = $("startupEnabled").checked;
    config.startup.launch_qq = $("startupLaunchQq").checked;

    config.logging = config.logging || {};
    config.logging.dir = state.logDirValue || "";
    config.ui.repo_url =
      $("repoUrl").value.trim() ||
      "https://github.com/wanwubujichenchen/Harvest";
    config.ui.layout = state.layoutChoice;
    config.ui.pacman_mode = state.pacmanMode;
    return config;
  }

  function readCooldown(fallback) {
    const raw = $("cooldown").value.trim();
    if (!raw) return fallback;
    const value = Number.parseInt(raw, 10);
    return Number.isFinite(value) && value >= 1 && value <= 3600
      ? value
      : fallback;
  }

  function readLimit(inputId, fallback) {
    const raw = $(inputId).value.trim();
    if (!raw) return 0;
    const value = Number.parseInt(raw, 10);
    return Number.isFinite(value) && value >= 1 && value <= 10000
      ? value
      : fallback;
  }

  function splitTimeRange(text) {
    const match = /^(\d{2}:\d{2})-(\d{2}:\d{2})$/.exec(String(text || ""));
    return match ? { start: match[1], end: match[2] } : { start: "", end: "" };
  }

  function clockMinutes(value) {
    const [hour, minute] = String(value || "")
      .split(":")
      .map((item) => Number.parseInt(item, 10));
    if (!Number.isFinite(hour) || !Number.isFinite(minute)) return NaN;
    return hour * 60 + minute;
  }

  function rangeSegments(start, end) {
    const startAt = clockMinutes(start);
    const endAt = clockMinutes(end);
    if (!Number.isFinite(startAt) || !Number.isFinite(endAt) || startAt === endAt) {
      return null;
    }
    if (startAt < endAt) return [[startAt, endAt]];
    return [
      [startAt, 1440],
      [0, endAt],
    ];
  }

  function rangesConflict(aStart, aEnd, bStart, bEnd) {
    const left = rangeSegments(aStart, aEnd);
    const right = rangeSegments(bStart, bEnd);
    if (!left || !right) return false;
    return left.some((a) => right.some((b) => a[0] < b[1] && b[0] < a[1]));
  }

  function quietRanges() {
    const result = [];
    if (state.quietRange) {
      const parts = splitTimeRange(state.quietRange);
      if (parts.start && parts.end) result.push(parts);
    }
    for (const item of state.quietExtras || []) {
      const parts = splitTimeRange(item);
      if (parts.start && parts.end) result.push(parts);
    }
    return result;
  }

  function setFieldError(id, message) {
    const element = $(id);
    if (!element) return;
    element.textContent = message || "";
  }

  function setNumberField(id, value) {
    const input = $(id);
    if (!input) return;
    input.value = value === "" || value == null ? "" : String(value);
    input.dataset.lastValid = input.value;
    setFieldError(`${id}Error`, "");
  }

  function bindNumberGuard(inputId, errorId, min, max, allowEmpty) {
    const input = $(inputId);
    if (!input) return;
    input.dataset.lastValid = input.value;
    const showError = () => setFieldError(errorId, "输入非法，请重新输入");
    const clearError = () => setFieldError(errorId, "");

    input.addEventListener("input", () => {
      const cleaned = input.value.replace(/[^\d]/g, "");
      if (cleaned !== input.value) {
        input.value = cleaned;
        showError();
      }
      const raw = input.value.trim();
      if (!raw) {
        if (allowEmpty) clearError();
        return;
      }
      const value = Number.parseInt(raw, 10);
      if (!Number.isFinite(value) || value < min || value > max) {
        input.value = "";
        showError();
        return;
      }
      input.dataset.lastValid = String(value);
      clearError();
    });

    input.addEventListener("blur", () => {
      const raw = input.value.trim();
      if (!raw) {
        if (allowEmpty) {
          clearError();
          return;
        }
        input.value = input.dataset.lastValid || String(min);
        showError();
        return;
      }
      const value = Number.parseInt(raw, 10);
      if (!Number.isFinite(value) || value < min || value > max) {
        input.value = "";
        showError();
      } else {
        input.dataset.lastValid = String(value);
        clearError();
      }
    });
  }

  function refreshTimeHint(input) {
    if (!input) return;
    const control = input.closest(".time-control");
    if (control) control.classList.toggle("is-empty", !input.value);
  }

  function openTimePicker(input) {
    if (!input || typeof input.showPicker !== "function") return;
    try {
      input.showPicker();
    } catch (error) {
      /* 浏览器不支持或未获得用户手势时，保留原生钟表按钮行为。 */
    }
  }

  function initTimeInput(input) {
    if (!input) return;
    input.type = "time";
    input.step = "60";
    input.classList.add("time-input");
    if (!input._timeClickBound) {
      input._timeClickBound = true;
      input.addEventListener("click", () => openTimePicker(input));
      input.addEventListener("mousedown", () => {
        // 双击时先清掉已有选区，避免把相邻文字一并选中。
        const selection = window.getSelection();
        if (selection && !selection.isCollapsed) selection.removeAllRanges();
      });
      input.addEventListener("input", () => refreshTimeHint(input));
      input.addEventListener("change", () => refreshTimeHint(input));
    }
    refreshTimeHint(input);
  }

  function setTimeInputValue(input, value) {
    if (!input) return;
    input.value = value || "";
    refreshTimeHint(input);
  }

  function initRowTimeInputs(row) {
    if (!row) return;
    initTimeInput(row.querySelector('[data-field="start"]'));
    initTimeInput(row.querySelector('[data-field="end"]'));
  }

  function updateQuietCrossBadge() {
    const start = $("quietStart").value;
    const end = $("quietEnd").value;
    const cross =
      Boolean(start) && Boolean(end) && clockMinutes(end) < clockMinutes(start);
    $("quietCrossBadge").classList.toggle("hidden", !cross);
  }

  function updateRangeCrossBadge(row) {
    const start = row.querySelector('[data-field="start"]').value;
    const end = row.querySelector('[data-field="end"]').value;
    const cross =
      Boolean(start) && Boolean(end) && clockMinutes(end) < clockMinutes(start);
    const badge = row.querySelector(".cross-day-badge");
    if (badge) badge.classList.toggle("hidden", !cross);
  }

  function updateScheduleMask() {
    const body = $("scheduleBody");
    if (!body) return;
    body.classList.toggle("is-disabled", !$("scheduleEnabled").checked);
  }

  function buildRangeRow(kind, index, start, end) {
    const row = document.createElement("div");
    row.className = `range-row${kind === "draft" ? " is-draft" : ""}`;
    row.dataset.kind = kind;
    row.dataset.index = String(index);
    row.innerHTML = `
      <span class="range-state" role="img" aria-label="${kind === "draft" ? "待添加" : "已保存"}"></span>
      <div class="time-field"><span class="time-control" data-hint="开始时间"><input class="time-input" type="time" step="60" data-field="start" aria-label="开始时间" value="${start}"></span></div>
      <span class="range-arrow" aria-hidden="true"></span>
      <div class="time-field"><span class="time-input-wrap"><span class="time-control" data-hint="结束时间"><input class="time-input" type="time" step="60" data-field="end" aria-label="结束时间" value="${end}"></span><span class="cross-day-badge hidden">+1</span></span></div>
      <div class="range-row-actions">
        <span class="range-status" aria-live="polite"></span>
        <button class="ef-btn small" type="button" data-action="submit">${kind === "draft" ? "添加" : "更新"}</button>
        ${
          kind === "saved"
            ? '<button class="ef-btn small" type="button" data-action="delete">删除</button>'
            : state.scheduleRanges.length
              ? '<button class="ef-btn small" type="button" data-action="discard">放弃</button>'
              : ""
        }
      </div>
      <small class="field-error" aria-live="polite"></small>
    `;
    updateRangeCrossBadge(row);
    if (kind === "saved" && state.scheduleEdits[index]) {
      setRangeStatus(row, "未保存", "");
    }
    return row;
  }

  function renderScheduleRanges() {
    const list = $("scheduleRangeList");
    if (!list) return;
    list.innerHTML = "";
    state.scheduleRanges.forEach((text, index) => {
      const parsed = splitTimeRange(text);
      const edit = state.scheduleEdits[index] || parsed;
      const row = buildRangeRow("saved", index, edit.start, edit.end);
      list.appendChild(row);
      initRowTimeInputs(row);
    });
    if (state.scheduleDraft) {
      const row = buildRangeRow(
        "draft",
        0,
        state.scheduleDraft.start,
        state.scheduleDraft.end,
      );
      list.appendChild(row);
      initRowTimeInputs(row);
    }
  }

  function setRangeStatus(row, text, tone) {
    const status = row.querySelector(".range-status");
    if (!status) return;
    window.clearTimeout(row._statusTimer);
    row._statusToken = (row._statusToken || 0) + 1;
    const token = row._statusToken;
    status.classList.remove("is-fading");
    status.textContent = text;
    status.classList.toggle("is-ok", tone === "ok");
    if (tone === "ok") {
      row._statusTimer = window.setTimeout(() => {
        if (!status.isConnected || row._statusToken !== token) return;
        status.classList.add("is-fading");
        row._statusTimer = window.setTimeout(() => {
          if (!status.isConnected || row._statusToken !== token) return;
          status.textContent = "";
          status.classList.remove("is-ok", "is-fading");
        }, 360);
      }, 1400);
    }
  }

  function showScheduleBatchHint() {
    const hint = $("scheduleBatchHint");
    if (!hint) return;
    window.clearTimeout(state.scheduleBatchTimer);
    hint.textContent = "时间段列表不允许批量添加元素，请逐个添加时间段";
    hint.classList.remove("is-fading");
    state.scheduleBatchTimer = window.setTimeout(() => {
      hint.classList.add("is-fading");
      state.scheduleBatchTimer = window.setTimeout(() => {
        hint.textContent = "";
        hint.classList.remove("is-fading");
      }, 520);
    }, 2400);
  }

  function validateScheduleRange(row, kind, index, start, end) {
    if (!start || !end) return "请选择开始和结束时间";
    if (start === end) return "开始和结束时间不能相同";
    const text = `${start}-${end}`;
    const duplicated = state.scheduleRanges.some(
      (item, itemIndex) =>
        item === text && !(kind === "saved" && itemIndex === index),
    );
    if (duplicated) return "该时间段已存在";
    for (const quiet of quietRanges()) {
      if (rangesConflict(start, end, quiet.start, quiet.end)) {
        return "与静默时段冲突";
      }
    }
    if (row) row.querySelector(".field-error").textContent = "";
    return "";
  }

  async function submitScheduleRange(row, kind, index) {
    const start = row.querySelector('[data-field="start"]').value;
    const end = row.querySelector('[data-field="end"]').value;
    const error = validateScheduleRange(row, kind, index, start, end);
    if (error) {
      row.querySelector(".field-error").textContent = error;
      return;
    }
    const text = `${start}-${end}`;
    if (kind === "saved") {
      state.scheduleRanges[index] = text;
      delete state.scheduleEdits[index];
      setRangeStatus(row, "更新成功", "ok");
    } else {
      state.scheduleRanges.push(text);
      state.scheduleDraft = null;
      const hint = $("scheduleBatchHint");
      if (hint) {
        hint.textContent = "";
        hint.classList.remove("is-fading");
      }
      renderScheduleRanges();
    }
    await persistConfigNow();
  }

  async function deleteScheduleRange(index) {
    state.scheduleRanges.splice(index, 1);
    state.scheduleEdits = {};
    if (state.scheduleRanges.length === 0) {
      state.scheduleDraft = { start: "", end: "" };
    }
    renderScheduleRanges();
    await persistConfigNow();
  }

  function addScheduleDraft() {
    if (state.scheduleDraft) {
      showScheduleBatchHint();
      return;
    }
    state.scheduleDraft = { start: "", end: "" };
    renderScheduleRanges();
    const draft = $("scheduleRangeList").querySelector('.range-row[data-kind="draft"]');
    if (draft) {
      const input = draft.querySelector('[data-field="start"]');
      input.focus();
      openTimePicker(input);
    }
  }

  function discardScheduleDraftAndEdits() {
    const hasEdits = Object.keys(state.scheduleEdits).length > 0;
    if (!state.scheduleDraft && !hasEdits) return;
    state.scheduleDraft =
      state.scheduleRanges.length === 0 ? { start: "", end: "" } : null;
    state.scheduleEdits = {};
    const hint = $("scheduleBatchHint");
    if (hint) {
      hint.textContent = "";
      hint.classList.remove("is-fading");
    }
    window.clearTimeout(state.scheduleBatchTimer);
    renderScheduleRanges();
  }

  function handleScheduleRangeInput(event) {
    const row = event.target.closest(".range-row");
    if (!row || !event.target.dataset.field) return;
    updateRangeCrossBadge(row);
    row.querySelector(".field-error").textContent = "";
    const start = row.querySelector('[data-field="start"]').value;
    const end = row.querySelector('[data-field="end"]').value;
    const kind = row.dataset.kind;
    const index = Number(row.dataset.index);
    if (kind === "draft") {
      state.scheduleDraft = { start, end };
    } else {
      state.scheduleEdits[index] = { start, end };
      setRangeStatus(row, "未保存", "");
    }
  }

  async function handleScheduleRangeClick(event) {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const row = button.closest(".range-row");
    if (!row) return;
    const kind = row.dataset.kind;
    const index = Number(row.dataset.index);
    if (button.dataset.action === "delete") {
      await deleteScheduleRange(index);
      return;
    }
    if (button.dataset.action === "discard") {
      state.scheduleDraft = null;
      renderScheduleRanges();
      toast("已放弃待添加时间段");
      return;
    }
    await submitScheduleRange(row, kind, index);
  }

  function clearQuietStatus() {
    const status = $("quietSaveStatus");
    if (!status) return;
    window.clearTimeout(state.quietStatusTimer);
    status.textContent = "";
    status.classList.remove("is-ok", "is-fading");
  }

  function showQuietStatus(text, tone) {
    const status = $("quietSaveStatus");
    if (!status) return;
    window.clearTimeout(state.quietStatusTimer);
    status.classList.remove("is-fading");
    status.textContent = text || "";
    status.classList.toggle("is-ok", tone === "ok");
    if (tone === "ok") {
      state.quietStatusTimer = window.setTimeout(() => {
        if (!status.isConnected) return;
        status.classList.add("is-fading");
        state.quietStatusTimer = window.setTimeout(() => {
          if (!status.isConnected) return;
          status.textContent = "";
          status.classList.remove("is-ok", "is-fading");
        }, 360);
      }, 1600);
    }
  }

  async function saveQuietRange() {
    const start = $("quietStart").value.trim();
    const end = $("quietEnd").value.trim();
    updateQuietCrossBadge();
    if (!start && !end) {
      state.quietRange = "";
      state.quietExtras = [];
      await persistConfigNow();
      showQuietStatus("保存成功", "ok");
      return;
    }
    if (!start || !end) {
      showQuietStatus("请选择开始和结束时间", "");
      return;
    }
    if (start === end) {
      showQuietStatus("开始和结束时间不能相同", "");
      return;
    }
    const conflict = state.scheduleRanges.find((item) => {
      const parts = splitTimeRange(item);
      return (
        parts.start &&
        parts.end &&
        rangesConflict(start, end, parts.start, parts.end)
      );
    });
    if (conflict) {
      showQuietStatus(`与时间段 ${conflict} 冲突`, "");
      return;
    }
    state.quietRange = `${start}-${end}`;
    await persistConfigNow();
    showQuietStatus("保存成功", "ok");
  }

  async function clearQuietRange() {
    setTimeInputValue($("quietStart"), "");
    setTimeInputValue($("quietEnd"), "");
    state.quietRange = "";
    state.quietExtras = [];
    updateQuietCrossBadge();
    await persistConfigNow();
    showQuietStatus("已清除", "ok");
  }

  function discardQuietEdits() {
    const parts = splitTimeRange(state.quietRange);
    setTimeInputValue($("quietStart"), parts.start);
    setTimeInputValue($("quietEnd"), parts.end);
    updateQuietCrossBadge();
    clearQuietStatus();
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

  function updatePacmanModeChoice() {
    const choice = $("pacmanModeChoice");
    if (!choice) return;
    choice.querySelectorAll(".segment").forEach((item) => {
      item.classList.toggle("active", item.dataset.pacman === state.pacmanMode);
    });
  }

  function scheduleConfigSave() {
    if (state.fillingForm || !state.baseConfig) return;
    window.clearTimeout(state.configSaveTimer);
    state.configSaveTimer = window.setTimeout(saveConfigNow, 350);
  }

  function stableConfigString(value) {
    if (Array.isArray(value)) {
      return `[${value.map(stableConfigString).join(",")}]`;
    }
    if (value && typeof value === "object") {
      return `{${Object.keys(value)
        .sort()
        .map((key) => `${JSON.stringify(key)}:${stableConfigString(value[key])}`)
        .join(",")}}`;
    }
    return JSON.stringify(value);
  }

  function syncConfigNoticeOffset() {
    const form = $("configForm");
    const notice = $("configApplyNotice");
    if (!form || !notice) return;
    const scrollbar = Math.max(0, form.offsetWidth - form.clientWidth);
    notice.style.right = `${scrollbar + 2}px`;
  }

  function showConfigNotice() {
    syncConfigNoticeOffset();
    $("configApplyNotice").classList.add("show");
  }

  function hideConfigNotice() {
    $("configApplyNotice").classList.remove("show");
  }

  async function saveConfigNow() {
    if (state.configSaving || !state.baseConfig) return;
    state.configSaving = true;
    const config = collectConfig();
    const changed =
      stableConfigString(state.baseConfig) !== stableConfigString(config);
    // 概览动画属于即时 UI 偏好，不计入“下次任务运行时生效”的配置提醒。
    let noticeChanged = changed;
    if (changed && state.baseConfig.ui && config.ui) {
      const before = {
        ...state.baseConfig,
        ui: { ...state.baseConfig.ui },
      };
      const after = { ...config, ui: { ...config.ui } };
      delete before.ui.pacman_mode;
      delete after.ui.pacman_mode;
      noticeChanged =
        stableConfigString(before) !== stableConfigString(after);
    }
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
      const noticeEnabled =
        noticeChanged &&
        state.lastSnapshot &&
        state.lastSnapshot.running &&
        config.ui.config_apply_mode === "next_run" &&
        !state.configNoticeDismissed &&
        $("panel-config").classList.contains("active");
      if (noticeEnabled) {
        showConfigNotice();
      } else if (config.ui.config_apply_mode === "immediate") {
        hideConfigNotice();
      }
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

  async function persistConfigNow() {
    window.clearTimeout(state.configSaveTimer);
    const deadline = Date.now() + 1500;
    while (state.configSaving && Date.now() < deadline) {
      await delay(50);
    }
    await saveConfigNow();
  }

  async function refreshScheduleStatus(includeTask = false) {
    if (!state.initialized || state.scheduleLoading) return;
    state.scheduleLoading = true;
    try {
      const data = await api().schedule_status(Boolean(includeTask));
      if (!data || !data.ok) {
        $("scheduleTaskHint").textContent =
          (data && data.error) || "读取定时状态失败";
        return;
      }
      state.lastScheduleAt = Date.now();
      renderScheduleStatus(data);
    } catch (error) {
      $("scheduleTaskHint").textContent = `读取定时状态失败：${error}`;
    } finally {
      state.scheduleLoading = false;
    }
  }

  function renderScheduleStatus(data) {
    const scheduler = data.scheduler || {};
    const task = data.task || {};
    let hint = "";
    if (!data.packaged) {
      hint = "";
    } else if (task.checked) {
      hint = task.registered
        ? "任务计划：已注册"
        : "任务计划：未注册（保存设置后自动同步）";
    } else {
      hint = "任务计划状态：未知";
    }
    $("scheduleTaskHint").textContent = hint;
    renderScheduleCard(scheduler);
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
    $("logDir").value = data.log_dir || "";
    $("logDirHint").textContent = data.log_error
      ? data.log_error
      : "更新目录后，会立即进行日志迁移，期间将暂时中断运行中任务，迁移完成后恢复。";
    $("dataDirText").value = data.data_dir || "-";
    if (data.repo_url) {
      $("repoUrl").value = data.repo_url;
    }
  }

  async function chooseLogDir() {
    try {
      await ensureConfigSaved();
      const result = await api().choose_log_dir();
      if (!result || !result.ok) {
        if (result && !result.cancelled) {
          toast((result && result.error) || "选择日志目录失败", true);
        }
        return;
      }
      const newDir = result.log_dir || "";
      if (!newDir) return;
      if (newDir === ($("logDir").value || "")) {
        toast("日志目录未改变。");
        return;
      }
      await beginLogMigration(newDir);
    } catch (error) {
      toast(`选择日志目录失败：${error}`, true);
    }
  }

  function setMigrationProgress(value, message) {
    const progress = Math.max(0, Math.min(100, Math.round(Number(value) || 0)));
    $("migrationFill").style.width = `${progress}%`;
    $("migrationPercent").textContent = `${progress}%`;
    $("migrationBar").setAttribute("aria-valuenow", String(progress));
    if (message) $("migrationMessage").textContent = message;
  }

  function closeMigrationModal() {
    $("migrationModal").classList.add("hidden");
    window.clearTimeout(state.migrationPollTimer);
    state.migrationPollTimer = null;
    state.migrationId = "";
    state.migrationState = "";
    state.migrationNewDir = "";
  }

  function applyMigratedDir(newDir) {
    if (!newDir) return;
    state.logDirValue = newDir;
    state.baseConfig = state.baseConfig || {};
    state.baseConfig.logging = state.baseConfig.logging || {};
    state.baseConfig.logging.dir = newDir;
  }

  async function beginLogMigration(newDir) {
    if (state.migrationId) return;
    state.migrationState = "running";
    state.migrationNewDir = newDir;
    state.migrationCancelPending = false;
    setMigrationProgress(0, "正在准备迁移日志目录…");
    $("migrationModal").classList.remove("hidden");
    try {
      const result = await api().migrate_log_dir(newDir);
      if (!result || !result.ok) {
        closeMigrationModal();
        toast((result && result.error) || "日志目录迁移失败", true);
        refreshPathsStatus();
        return;
      }
      if (result.no_change) {
        closeMigrationModal();
        toast("日志目录未改变。");
        return;
      }
      state.migrationId = result.migration_id;
      state.migrationNewDir = result.new_dir || newDir;
      if (state.migrationCancelPending) {
        state.migrationCancelPending = false;
        await cancelMigration();
        return;
      }
      setMigrationProgress(result.progress || 0, "正在迁移日志文件…");
      pollMigration();
    } catch (error) {
      closeMigrationModal();
      toast(`日志目录迁移失败：${error}`, true);
      refreshPathsStatus();
    }
  }

  async function pollMigration() {
    const id = state.migrationId;
    if (!id) return;
    try {
      const status = await api().migration_status(id);
      if (!status || !status.ok) {
        closeMigrationModal();
        toast((status && status.error) || "读取迁移进度失败", true);
        refreshPathsStatus();
        return;
      }
      state.migrationState = status.state;
      setMigrationProgress(status.progress, status.message);
      if (status.state === "done") {
        const newDir = status.new_dir || state.migrationNewDir;
        applyMigratedDir(newDir);
        setMigrationProgress(100, "日志目录迁移完成。");
        state.migrationPollTimer = window.setTimeout(() => {
          closeMigrationModal();
          toast("日志目录已迁移。");
          refreshPathsStatus();
        }, 420);
        return;
      }
      if (status.state === "error") {
        closeMigrationModal();
        toast(status.message || "日志目录迁移失败", true);
        await refreshPathsStatus();
        state.logDirValue = $("logDir").value || state.logDirValue;
        state.baseConfig = state.baseConfig || {};
        state.baseConfig.logging = state.baseConfig.logging || {};
        state.baseConfig.logging.dir = state.logDirValue;
        return;
      }
      if (status.state === "canceled") {
        closeMigrationModal();
        return;
      }
      state.migrationPollTimer = window.setTimeout(pollMigration, 160);
    } catch (error) {
      closeMigrationModal();
      toast(`读取迁移进度失败：${error}`, true);
      refreshPathsStatus();
    }
  }

  async function cancelMigration() {
    const id = state.migrationId;
    const wasDone = state.migrationState === "done";
    const wasStarting = !id && state.migrationState === "running";
    window.clearTimeout(state.migrationPollTimer);
    state.migrationPollTimer = null;
    closeMigrationModal();
    if (!id) {
      if (wasStarting) state.migrationCancelPending = true;
      return;
    }
    if (wasDone) {
      toast("日志目录已迁移。");
      refreshPathsStatus();
      return;
    }
    try {
      await api().cancel_log_migration(id);
      await delay(220);
      const status = await api().migration_status(id);
      if (status && status.ok && status.state === "done") {
        applyMigratedDir(status.new_dir || state.migrationNewDir);
        toast("日志目录已迁移。");
      } else {
        toast("已取消，日志目录未修改。");
      }
    } catch (error) {
      toast("已取消，日志目录未修改。");
    }
    refreshPathsStatus();
  }

  async function openDataDir() {
    try {
      const result = await api().open_data_dir();
      if (!result || !result.ok) {
        toast((result && result.error) || "无法打开数据目录", true);
      }
    } catch (error) {
      toast(`无法打开数据目录：${error}`, true);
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

  async function openRepo() {
    const repo = ($("repoUrl").value || "").trim();
    if (!repo) {
      toast("仓库地址尚未读取", true);
      return;
    }
    try {
      const result = await api().open_url(repo);
      if (!result || !result.ok) {
        toast((result && result.error) || "无法打开链接", true);
      }
    } catch (error) {
      toast(`无法打开链接：${error}`, true);
    }
  }

  async function checkUpdate() {
    const button = $("checkUpdateBtn");
    if (!button || button.disabled) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "检查中…";
    try {
      const result = await api().check_update();
      if (!result || !result.ok) {
        toast((result && result.error) || "检查更新失败", true);
        return;
      }
      if (!result.has_update) {
        toast(`当前已是最新版本 v${result.current}`);
        return;
      }
      toast(`发现新版本 v${result.latest}，正在打开发布页`);
      await api().open_url(result.url);
    } catch (error) {
      toast(`检查更新失败：${error}`, true);
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  async function copyRepoUrl() {
    const repo = ($("repoUrl").value || "").trim();
    if (!repo) {
      toast("仓库地址尚未读取", true);
      return;
    }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(repo);
      } else {
        const helper = document.createElement("textarea");
        helper.value = repo;
        helper.style.position = "fixed";
        helper.style.opacity = "0";
        document.body.appendChild(helper);
        helper.select();
        document.execCommand("copy");
        helper.remove();
      }
      toast("仓库地址已复制");
    } catch (error) {
      toast(`复制失败：${error}`, true);
    }
  }

  function renderPlusAction(snapshot) {
    state.lastSnapshot = snapshot;
    const running = Boolean(snapshot.running);
    const wasRunning = state.plusRunning;
    state.plusRunning = running;
    if (running) state.plusStarting = false;
    const button = $("plusActionBtn");
    if (!button) return;
    const starting = state.plusStarting;
    $("plusActionKicker").textContent = running
      ? "RUNNING / LIVE"
      : starting
        ? "STARTING / QUEUED"
        : "READY / IDLE";
    $("plusActionSub").textContent = running
      ? "点击停止"
      : starting
        ? "正在启动"
        : "点击启动";
    button.setAttribute(
      "aria-label",
      running ? "停止运行" : starting ? "正在启动" : "开始运行",
    );
    button.classList.toggle("is-running", running);
    button.classList.toggle("is-starting", starting);

    if (state.plusAnimating) return;
    if (starting) {
      if (state.plusRendered !== "启动中") animatePlusText("启动中", true);
      return;
    }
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
    const isStat = text.includes("次 /");
    element.classList.toggle("is-stat", isStat);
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
      if (state.plusStarting) {
        runPlusBurst(10, event.clientX, event.clientY);
        return;
      }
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
      if (state.plusStarting) return;
      if (state.plusRunning && state.lastSnapshot) {
        animatePlusText(
          `${state.lastSnapshot.success_count || 0} 次 / ${state.lastSnapshot.amount || "0.00"} 元`,
          true,
        );
      }
    });
    button.addEventListener("click", async (event) => {
      if (state.plusAnimating || state.plusStarting) return;
      state.plusHover = false;
      button.classList.remove("is-hover");
      runPlusBurst(state.plusRunning ? 54 : 72, event.clientX, event.clientY);
      if (state.plusRunning) {
        animatePlusText("停止中", true);
        try {
          const result = await api().stop_run();
          if (result && result.ok) setPacmanRunning(false);
        } catch (error) {
          toast(`停止失败：${error}`, true);
          state.plusRendered = "";
        }
      } else {
        state.plusStarting = true;
        state.plusStartingAt = Date.now();
        animatePlusText("启动中", true);
        const started = await attemptStart(collectConfig(), 0);
        if (!started) {
          state.plusStarting = false;
          state.plusRendered = "";
          if (state.lastSnapshot) renderPlusAction(state.lastSnapshot);
          return;
        }
        // 启动成功后保持“启动中”，直到轮询确认运行状态；
        // 若进程立刻退出，5 秒后回到“开始”。
        window.setTimeout(() => {
          if (state.plusRunning || !state.plusStarting) return;
          if (Date.now() - state.plusStartingAt < 5000) return;
          state.plusStarting = false;
          if (state.lastSnapshot) renderPlusAction(state.lastSnapshot);
        }, 5000);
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
    const notice = snapshot.notice || snapshot.last_error;
    const hasError = Boolean(notice);

    $("stateText").textContent = running ? "运行中" : hasError ? "已停止" : "未运行";
    $("errorText").textContent = notice || "";
    $("scanText").textContent = snapshot.scan_group || "-";
    $("scanText").dataset.fullName = snapshot.scan_group || "";
    $("statsText").textContent = `${snapshot.success_count || 0} 次 / ${snapshot.amount || "0.00"} 元`;
    renderScheduleCard(snapshot.schedule);
    renderGroupSummary(snapshot.groups, snapshot.window_status);
    renderPlusAction(snapshot);
    setPacmanRunning(running);

    // 启动过程中（例如重启 QQ）保持“启动中”，直到轮询确认运行状态。
    if (running) state.starting = false;
    renderStartButton(running);

    const pending = normalizeApproval(snapshot.pending_approval);
    state.pendingApproval = pending;
    if (pending) {
      showApproval(pending);
    } else if (!$("approvalModal").classList.contains("hidden")) {
      $("approvalModal").classList.add("hidden");
    }
  }

  function renderStartButton(running) {
    const isRunning =
      typeof running === "boolean"
        ? running
        : Boolean(state.lastSnapshot && state.lastSnapshot.running);
    $("startBtn").disabled = isRunning || state.starting;
    $("startBtn").textContent = isRunning
      ? "运行中"
      : state.starting
        ? "启动中"
        : "开始";
    $("stopBtn").disabled = !isRunning;
  }

  function modeName(mode) {
    return { automatic: "自动领取", observe: "只观察", assist: "人工确认" }[mode] || mode || "-";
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
        $("panel-config").classList.contains("active")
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
    const line = document.createElement("div");
    line.className = "log-line";
    const cls = lineClass(text);
    if (cls) line.classList.add(cls);
    line.textContent = text;
    log.appendChild(line);
    while (log.childElementCount > 3000) {
      log.removeChild(log.firstElementChild);
    }
    log.scrollTop = log.scrollHeight;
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

  const fireworks = {
    canvas: null,
    ctx: null,
    width: 0,
    height: 0,
    dpr: 1,
    active: false,
    reduced: false,
    raf: null,
    lastFrame: 0,
    nextSpawn: 0,
    rockets: [],
    particles: [],
    colors: ["#ffb31f", "#ffd166", "#ff8c42", "#f6e7b4", "#e9a23b"],
  };

  function setupFireworks() {
    const canvas = $("logFireworks");
    if (!canvas || !canvas.getContext) return;
    fireworks.canvas = canvas;
    fireworks.ctx = canvas.getContext("2d");
    fireworks.reduced = Boolean(
      window.matchMedia &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    );
    resizeFireworks();
    if (window.ResizeObserver) {
      new ResizeObserver(resizeFireworks).observe(canvas.parentElement);
    } else {
      window.addEventListener("resize", resizeFireworks);
    }
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        stopFireworks();
      } else if (fireworks.active && !fireworks.reduced) {
        startFireworks();
      }
    });
  }

  function resizeFireworks() {
    if (!fireworks.canvas || !fireworks.ctx) return;
    const rect = fireworks.canvas.parentElement.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const changed =
      Math.round(rect.width) !== Math.round(fireworks.width) ||
      Math.round(rect.height) !== Math.round(fireworks.height) ||
      dpr !== fireworks.dpr;
    fireworks.width = rect.width;
    fireworks.height = rect.height;
    fireworks.dpr = dpr;
    if (changed) {
      fireworks.canvas.width = Math.max(1, Math.round(rect.width * dpr));
      fireworks.canvas.height = Math.max(1, Math.round(rect.height * dpr));
      fireworks.ctx.imageSmoothingEnabled = false;
    }
  }

  function setFireworksActive(active) {
    fireworks.active = Boolean(active);
    if (active && !fireworks.reduced) {
      startFireworks();
    } else {
      stopFireworks();
      clearFireworks();
    }
  }

  function startFireworks() {
    if (fireworks.reduced) return;
    if (fireworks.raf) return;
    const now = performance.now();
    fireworks.lastFrame = now;
    if (!fireworks.nextSpawn) fireworks.nextSpawn = now + 500;
    fireworks.raf = requestAnimationFrame(fireworksTick);
  }

  function stopFireworks() {
    if (fireworks.raf) cancelAnimationFrame(fireworks.raf);
    fireworks.raf = null;
  }

  function clearFireworks() {
    if (fireworks.canvas && fireworks.ctx) {
      fireworks.ctx.setTransform(1, 0, 0, 1, 0, 0);
      fireworks.ctx.clearRect(0, 0, fireworks.canvas.width, fireworks.canvas.height);
    }
    fireworks.rockets = [];
    fireworks.particles = [];
    fireworks.nextSpawn = 0;
  }

  function fireworksTick(now) {
    if (!fireworks.active || fireworks.reduced) return;
    const delta = Math.min(0.06, (now - (fireworks.lastFrame || now)) / 1000);
    fireworks.lastFrame = now;
    if (now >= fireworks.nextSpawn) {
      spawnFireworkRocket(now);
      fireworks.nextSpawn = now + 1200 + Math.random() * 1300;
    }
    for (const rocket of fireworks.rockets) {
      rocket.age += delta;
      rocket.y -= rocket.speed * delta;
      if (Math.random() < 0.8) {
        fireworks.particles.push({
          x: rocket.x + (Math.random() - 0.5) * 4,
          y: rocket.y + 2,
          vx: (Math.random() - 0.5) * 16,
          vy: 20 + Math.random() * 26,
          gravity: 20,
          life: 0.36,
          maxLife: 0.36,
          size: Math.random() < 0.5 ? 3 : 2,
          color: Math.random() < 0.4 ? "#ffd166" : "#f6e7b4",
        });
      }
      if (rocket.y <= rocket.targetY) {
        explodeFirework(rocket);
        rocket.dead = true;
      }
    }
    fireworks.rockets = fireworks.rockets.filter((rocket) => !rocket.dead);
    for (const particle of fireworks.particles) {
      particle.x += particle.vx * delta;
      particle.y += particle.vy * delta;
      particle.vy += (particle.gravity || 26) * delta;
      particle.vx *= 0.992;
      particle.life -= delta;
    }
    fireworks.particles = fireworks.particles.filter(
      (particle) => particle.life > 0,
    );
    drawFireworks();
    fireworks.raf = requestAnimationFrame(fireworksTick);
  }

  function spawnFireworkRocket(now) {
    const width = fireworks.width || 800;
    const height = fireworks.height || 400;
    fireworks.rockets.push({
      x: width * (0.16 + Math.random() * 0.68),
      y: height + 4,
      targetY: height * (0.24 + Math.random() * 0.3),
      speed: 115 + Math.random() * 70,
      age: 0,
      color: "#f6e7b4",
    });
  }

  function explodeFirework(rocket) {
    // 三种爆炸形态：0 紧凑圆爆，1 慢落柳枝，2 内外双环。
    const type = Math.floor(Math.random() * 3);
    const colorA = fireworks.colors[Math.floor(Math.random() * fireworks.colors.length)];
    const colorB = fireworks.colors[Math.floor(Math.random() * fireworks.colors.length)];
    const count = type === 2 ? 64 : type === 1 ? 42 : 48;
    for (let index = 0; index < count; index += 1) {
      const angle = (Math.PI * 2 * index) / count + Math.random() * 0.08;
      const ring = type === 2 && index % 2 ? 0.58 : 1;
      const speed = (40 + Math.random() * 72) * ring;
      fireworks.particles.push({
        x: rocket.x,
        y: rocket.y,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed,
        gravity: type === 1 ? 10 : type === 2 ? 26 : 34,
        life: type === 1 ? 1.4 + Math.random() * 0.9 : 0.9 + Math.random() * 0.7,
        maxLife: type === 1 ? 2.3 : 1.6,
        size: type === 1 ? 4 : type === 2 ? 2 : 3,
        color: index % 3 === 0 ? colorB : colorA,
      });
    }
    // 爆心短暂亮块，让烟花在深色日志底上更醒目。
    fireworks.particles.push({
      x: rocket.x,
      y: rocket.y,
      vx: 0,
      vy: 0,
      gravity: 0,
      life: 0.22,
      maxLife: 0.22,
      size: 6,
      color: "#fff6c2",
    });
  }

  function drawFireworks() {
    const ctx = fireworks.ctx;
    if (!ctx || !fireworks.canvas) return;
    const canvas = fireworks.canvas;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(fireworks.dpr, 0, 0, fireworks.dpr, 0, 0);
    for (const particle of fireworks.particles) {
      ctx.globalAlpha = Math.max(0, Math.min(1, particle.life / particle.maxLife)) * 0.9;
      ctx.fillStyle = particle.color;
      ctx.fillRect(
        Math.round(particle.x),
        Math.round(particle.y),
        particle.size,
        particle.size,
      );
    }
    for (const rocket of fireworks.rockets) {
      ctx.globalAlpha = Math.min(1, rocket.age * 6) * 0.9;
      ctx.fillStyle = rocket.color;
      ctx.fillRect(Math.round(rocket.x), Math.round(rocket.y), 3, 5);
    }
    ctx.globalAlpha = 1;
  }

  function setupPacman() {
    const canvas = $("statusPacman");
    if (!canvas || !canvas.getContext) return;
    pacman.canvas = canvas;
    pacman.ctx = canvas.getContext("2d");
    pacman.reduced = Boolean(
      window.matchMedia &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    );
    const styles = getComputedStyle(document.documentElement);
    pacman.colors.body =
      styles.getPropertyValue("--ef-signal").trim() || "#ffb31f";
    pacman.colors.bodyLarge = "#e39a2b";
    pacman.colors.eye = styles.getPropertyValue("--ef-ink").trim() || "#161616";
    resizePacman();
    if (window.ResizeObserver) {
      new ResizeObserver(resizePacman).observe(canvas.parentElement);
    }
    // ResizeObserver 不保证在窗口跨屏、仅 DPR 改变时触发，保留窗口级兜底。
    window.addEventListener("resize", resizePacman);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        stopPacmanLoop();
      } else if (pacman.running && !pacman.reduced) {
        startPacmanCycle(performance.now());
      }
    });
    if (window.matchMedia) {
      const media = window.matchMedia("(prefers-reduced-motion: reduce)");
      if (media.addEventListener) {
        media.addEventListener("change", (event) => {
          pacman.reduced = event.matches;
          if (event.matches) {
            setPacmanRunning(false);
          } else if (state.lastSnapshot && state.lastSnapshot.running) {
            setPacmanRunning(true);
          }
        });
      }
    }
  }

  function resizePacman() {
    if (!pacman.canvas || !pacman.ctx) return;
    const rect = pacman.canvas.parentElement.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const changed =
      Math.round(rect.width) !== Math.round(pacman.width) ||
      Math.round(rect.height) !== Math.round(pacman.height) ||
      dpr !== pacman.dpr;
    pacman.width = rect.width;
    pacman.height = rect.height;
    pacman.dpr = dpr;
    pacman.laneY = pacmanMetrics().laneY;
    if (changed) {
      pacman.canvas.width = Math.max(1, Math.round(rect.width * dpr));
      pacman.canvas.height = Math.max(1, Math.round(rect.height * dpr));
      pacman.ctx.imageSmoothingEnabled = false;
      if (pacman.running && !pacman.reduced) {
        startPacmanCycle(performance.now());
      }
    }
  }

  function pacmanMetrics() {
    const large = pacman.mode === "large";
    // 大型模式让玩家与金币都超过卡片高度的一半，像素块随卡片高度整体放大，
    // 与背景 8px 点阵保持同一套粗颗粒视觉。
    const coinUnit = large
      ? Math.max(6, Math.round((pacman.height * 0.52) / 8))
      : 2;
    // 小吃豆人：金币最宽 14px、吃豆人直径 24px（约 58%）。大模式沿用同一比例
    // 放大吃豆人，保证最宽的金币也能完整落进嘴里。
    const playerCells = large
      ? Math.max(Math.ceil(96 / coinUnit), Math.round(8 / 0.58))
      : 12;
    // 直径固定为像素块的整数倍，避免圆周与嘴缘落在半格上产生抖动。
    const playerSize = large ? coinUnit * playerCells : 24;
    const playerBlock = large ? coinUnit : 2;
    const laneY = large
      ? Math.max(30, pacman.height - playerSize / 2 - 2)
      : Math.max(16, pacman.height - 13);
    return { large, playerSize, playerBlock, coinUnit, laneY };
  }

  function setPacmanMode(mode) {
    const next = mode === "large" ? "large" : "small";
    if (next === pacman.mode) return;
    pacman.mode = next;
    pacman.laneY = pacmanMetrics().laneY;
    if (pacman.running) {
      startPacmanCycle(performance.now());
    } else {
      clearPacman();
    }
  }

  function setPacmanRunning(running) {
    if (!pacman.canvas) return;
    if (pacman.reduced) {
      pacman.running = false;
      stopPacmanLoop();
      clearPacman();
      return;
    }
    if (running === pacman.running) return;
    pacman.running = Boolean(running);
    if (pacman.running) {
      startPacmanCycle(performance.now());
    } else {
      stopPacmanLoop();
      clearPacman();
    }
  }

  function startPacmanCycle(now) {
    window.cancelAnimationFrame(pacman.raf);
    if (!pacman.width || !pacman.height) return;
    preparePacmanRound(now);
    pacman.raf = requestAnimationFrame(pacmanTick);
  }

  function preparePacmanRound(now) {
    pacman.phase = "spawn";
    pacman.phaseStart = now;
    pacman.lastFrame = now;
    pacman.particles = [];
    pacman.chompUntil = 0;
    pacman.coinCount =
      pacman.mode === "large" ? 4 : pacman.width < 560 ? 4 : 6;
    pacman.speed = Math.max(95, Math.min(185, pacman.width / 6.2));
    const metrics = pacmanMetrics();
    const spacing = pacman.width / (pacman.coinCount + 1);
    pacman.coinSpacing = spacing;
    pacman.startX = PACMAN_START_X;
    pacman.playerX = pacman.startX;
    pacman.actionShift =
      pacman.mode === "large"
        ? metrics.coinUnit * PACMAN_ACTION_SHIFT_CELLS
        : 0;
    pacman.biteHold = Math.min(
      spacing / 2 - 1,
      Math.min(
        PACMAN_BITE_HOLD_MAX,
        Math.max(PACMAN_BITE_HOLD_MIN, spacing * PACMAN_BITE_HOLD_RATIO),
      ),
    );
    pacman.mouthLead = Math.min(
      PACMAN_MOUTH_LEAD_MAX,
      Math.max(PACMAN_MOUTH_LEAD_MIN, spacing * PACMAN_MOUTH_LEAD_RATIO),
    );
    pacman.startLead =
      pacman.mode === "large"
        ? ((metrics.coinUnit * PACMAN_START_LEAD_CELLS) / pacman.speed) * 1000
        : 0;
    // 入场等待不能为负；大模式再叠加金币停留时间，使每枚金币的可视时长延长。
    pacman.runStartAt =
      now +
      Math.max(
        0,
        160 + (pacman.coinCount - 1) * 130 + 300 - pacman.startLead,
      ) +
      (pacman.mode === "large" ? PACMAN_COIN_HOLD_MS : 0);
    // 退出边界用吃豆人半径兜底：整只离开画布后才进入停顿，避免右边界突然消失。
    pacman.exitX = pacman.width + metrics.playerSize / 2 + 4;
    // 金币整体右移量：不改变间距，只整体平移；窄窗口时收敛到最右金币仍完整可见。
    const coinHalf = metrics.coinUnit * 4;
    const wantedShift =
      metrics.coinUnit * PACMAN_COIN_RIGHT_CELLS -
      spacing * PACMAN_COIN_SHIFT_RATIO;
    const maxShift = Math.max(
      0,
      pacman.width - coinHalf - 6 - spacing * pacman.coinCount,
    );
    const coinShift =
      pacman.mode === "large" ? Math.min(wantedShift, maxShift) : 0;
    pacman.coins = [];
    for (let index = 0; index < pacman.coinCount; index += 1) {
      const x = spacing * (index + 1) + coinShift;
      const reachMs =
        ((x -
          pacman.startX -
          pacman.mouthLead -
          pacman.actionShift +
          pacman.biteHold) /
          pacman.speed) *
        1000;
      pacman.coins.push({
        x,
        y: metrics.laneY,
        spawnAt: now + 160 + index * 130,
        eaten: false,
        // 旋转时钟锁定实际吃掉时刻：最宽帧（正面）覆盖嘴部最大张开
        // 与闭嘴起始的那几帧；每帧 110ms，一周 440ms。
        spinAt:
          pacman.runStartAt +
          reachMs -
          PACMAN_SPIN_FRAME_MS -
          Math.ceil(reachMs / PACMAN_SPIN_CYCLE_MS) * PACMAN_SPIN_CYCLE_MS,
      });
    }
  }

  function stopPacmanLoop() {
    if (pacman.raf) window.cancelAnimationFrame(pacman.raf);
    pacman.raf = null;
  }

  function clearPacman() {
    if (!pacman.canvas || !pacman.ctx) return;
    pacman.ctx.setTransform(1, 0, 0, 1, 0, 0);
    pacman.ctx.clearRect(0, 0, pacman.canvas.width, pacman.canvas.height);
    pacman.coins = [];
    pacman.particles = [];
    pacman.phase = "idle";
  }

  function pacmanTick(now) {
    if (!pacman.running || pacman.reduced) return;
    const currentDpr = Math.min(window.devicePixelRatio || 1, 2);
    if (currentDpr !== pacman.dpr) {
      resizePacman();
      return;
    }
    const delta = Math.min(0.06, (now - (pacman.lastFrame || now)) / 1000);
    pacman.lastFrame = now;

    if (pacman.phase === "spawn") {
      if (now >= pacman.runStartAt) {
        pacman.phase = "run";
        pacman.phaseStart = now;
        pacman.playerX = pacman.startX;
      }
    } else if (pacman.phase === "run") {
      pacman.playerX =
        pacman.startX + pacman.speed * ((now - pacman.phaseStart) / 1000);
      for (const coin of pacman.coins) {
        // 嘴部相位整体提前 mouthLead，金币在峰值后稍晚一点消失，
        // 保证闭嘴第一帧仍有金币，且第一枚不会等到中点才张嘴。
        const biteX =
          coin.x - pacman.mouthLead - pacman.actionShift + pacman.biteHold;
        if (!coin.eaten && pacman.playerX >= biteX) {
          coin.eaten = true;
          if (pacman.mode !== "large") {
            pacman.chompUntil = now + 170;
          }
          spawnCoinBurst(coin.x, coin.y);
        }
      }
      if (pacman.playerX > pacman.exitX) {
        pacman.phase = "pause";
        pacman.phaseStart = now;
      }
    } else if (pacman.phase === "pause") {
      if (now - pacman.phaseStart > 620) {
        preparePacmanRound(now);
      }
    }

    updateCoinParticles(delta);
    drawPacmanScene(now);
    pacman.raf = requestAnimationFrame(pacmanTick);
  }

  function drawPacmanScene(now) {
    const ctx = pacman.ctx;
    const canvas = pacman.canvas;
    if (!ctx || !canvas) return;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(pacman.dpr, 0, 0, pacman.dpr, 0, 0);
    ctx.imageSmoothingEnabled = false;
    const metrics = pacmanMetrics();

    if (pacman.phase !== "pause") {
      ctx.globalAlpha = metrics.large ? 0.3 : 1;
      for (const coin of pacman.coins) {
        if (coin.eaten) continue;
        const age = now - coin.spawnAt;
        if (age < 0) continue;
        const progress = Math.min(1, age / 260);
        const scale = 0.35 + 0.65 * (1 - Math.pow(1 - progress, 3));
        const lift = (1 - progress) * (metrics.coinUnit * 3);
        const cycle =
          (((now - coin.spinAt) % PACMAN_SPIN_CYCLE_MS) + PACMAN_SPIN_CYCLE_MS) %
          PACMAN_SPIN_CYCLE_MS;
        const frame = Math.floor(cycle / PACMAN_SPIN_FRAME_MS) % 4;
        drawPacmanCoin(
          ctx,
          coin.x,
          coin.y - lift,
          scale,
          frame,
          metrics.coinUnit,
        );
      }
      ctx.globalAlpha = 1;
    }

    if (pacman.phase === "run") {
      const mouth = Math.floor(now / 90) % 3;
      const mouthAngle = metrics.large ? pacmanMouthAngle() : null;
      // 入场淡入：从 0 逐渐到正常透明度，衔接左侧边界。
      const entranceFade = metrics.large
        ? Math.min(
            1,
            Math.max(0, (now - pacman.phaseStart) / PACMAN_ENTRANCE_FADE_MS),
          )
        : 1;
      // 中心越过右边界后再渐隐；状态仍等整只离场才进入 pause。
      const exitFade = metrics.large
        ? Math.min(
            1,
            Math.max(
              0,
              (pacman.exitX - pacman.playerX) /
                (metrics.playerSize / 2 + 4),
            ),
          )
        : 1;
      ctx.globalAlpha =
        (metrics.large ? 0.5 : 1) * Math.min(entranceFade, exitFade);
      drawPacmanSprite(
        ctx,
        pacman.playerX,
        metrics.laneY,
        metrics.playerSize,
        mouth,
        metrics.playerBlock,
        mouthAngle,
      );
      ctx.globalAlpha = 1;
    }

    drawCoinParticles(ctx, metrics.large ? 0.24 : 1);
    ctx.globalAlpha = 1;
  }

  function pacmanMouthAngle() {
    const coins = pacman.coins;
    if (!coins.length) return 0.62;
    // 对称等速：中点为闭合、峰值在金币前方 mouthLead 处，闭嘴首帧即峰值。
    // 相位整体提前后，第一枚金币更早开始张嘴，节奏不落后。
    const half = Math.max(12, pacman.coinSpacing / 2);
    const phaseX = pacman.playerX + pacman.mouthLead + pacman.actionShift;
    let nearest = Infinity;
    for (const coin of coins) {
      nearest = Math.min(nearest, Math.abs(phaseX - coin.x));
    }
    const progress = Math.max(0, 1 - nearest / half);
    return PACMAN_MOUTH_MAX * progress;
  }

  function drawPacmanSprite(ctx, cx, cy, size, mouthFrame, block, mouthAngle = null) {
    const radius = size / 2;
    const large = pacman.mode === "large";
    const closed = mouthAngle !== null ? mouthAngle <= 0.02 : mouthFrame >= 3;
    const mouth =
      mouthAngle !== null
        ? mouthAngle
        : (large
            ? [0.38, 0.62, 0.88]
            : [0.08, 0.35, 0.62])[mouthFrame % 3];
    const bodyAlpha = ctx.globalAlpha;
    const mouthSlope = large ? Math.tan(mouth) : 0;
    ctx.fillStyle = large ? pacman.colors.bodyLarge : pacman.colors.body;
    for (let y = -radius; y < radius; y += block) {
      for (let x = -radius; x < radius; x += block) {
        const dx = x + block / 2;
        const dy = y + block / 2;
        if (dx * dx + dy * dy > radius * radius) continue;
        if (!closed && dx > 0) {
          const insideMouth = large
            ? Math.abs(dy) < dx * mouthSlope
            : Math.abs(Math.atan2(dy, dx)) < mouth;
          if (insideMouth) continue;
        }
        ctx.fillRect(Math.round(cx + x), Math.round(cy + y), block, block);
      }
    }
    // 大眼睛单独加深，让大型半透明精灵仍能被一眼识别。
    ctx.globalAlpha = large ? Math.min(1, bodyAlpha * 1.6) : bodyAlpha;
    const eyeBlock = large ? block * 2 : block;
    const eyeX =
      pacman.mode === "large" ? cx - size * 0.13 : cx - block * 1.5;
    const eyeY =
      pacman.mode === "large" ? cy - size * 0.3 : cy - block * 4;
    ctx.fillStyle = pacman.colors.eye;
    ctx.fillRect(Math.round(eyeX), Math.round(eyeY), eyeBlock, eyeBlock);
    if (large) {
      // 右上角留一格反光，半透明大精灵的眼睛仍保持清晰的像素层次。
      ctx.globalAlpha = Math.min(1, bodyAlpha * 1.2);
      ctx.fillStyle = pacman.colors.shine;
      ctx.fillRect(
        Math.round(eyeX + block),
        Math.round(eyeY),
        block,
        block,
      );
    }
    ctx.globalAlpha = bodyAlpha;
  }

  function drawPacmanCoin(ctx, cx, cy, scale, frame, unit) {
    const large = pacman.mode === "large";
    const frameIndex = frame % 4;
    const widths = (large
      ? PACMAN_COIN_FRAMES_LARGE
      : PACMAN_COIN_FRAMES_SMALL)[frameIndex];
    ctx.save();
    ctx.translate(Math.round(cx), Math.round(cy));
    ctx.scale(scale, scale);
    ctx.fillStyle = pacman.colors.coin;
    for (let row = 0; row < widths.length; row += 1) {
      const width = widths[row] * unit;
      ctx.fillRect(-width / 2, -4 * unit + row * unit, width, unit);
    }
    // 大型金币挖出方形中心孔，避免大尺寸下看起来像竖条。
    if (large && frameIndex !== 2) {
      const alpha = ctx.globalAlpha;
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = "destination-out";
      ctx.fillRect(-unit, -unit, unit * 2, unit * 2);
      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = alpha;
    }
    if (frameIndex === 0) {
      ctx.fillStyle = pacman.colors.shine;
      ctx.fillRect(-unit * 1.5, -unit * 3, unit, unit);
    } else if (large && frameIndex !== 2) {
      // 两个侧转帧把窄高光放在相反内沿，补足四帧旋转的透视方向。
      ctx.fillStyle = pacman.colors.shine;
      const shineX = frameIndex === 1 ? -unit * 2 : unit;
      ctx.fillRect(shineX, -unit, unit, unit * 2);
    }
    ctx.restore();
  }

  function spawnCoinBurst(x, y) {
    const large = pacman.mode === "large";
    const count = large ? PACMAN_LARGE_PARTICLE_COUNT : 6;
    const unit = large ? pacmanMetrics().coinUnit : 2;
    for (let index = 0; index < count; index += 1) {
      const angle =
        (Math.PI * 2 * index) / count + Math.random() * (large ? 0.18 : 0.5);
      const speed = large
        ? unit * (3.2 + Math.random() * 2.2)
        : 35 + Math.random() * 35;
      pacman.particles.push({
        x,
        y,
        vx: Math.cos(angle) * speed,
        vy: large
          ? Math.sin(angle) * speed - unit * 1.4
          : Math.sin(angle) * (25 + Math.random() * 35) - 20,
        gravity: large ? unit * 18 : 260,
        size: large ? Math.max(3, Math.round(unit * 0.38)) : 2,
        life: large ? PACMAN_LARGE_PARTICLE_LIFE : 0.35,
        maxLife: large ? PACMAN_LARGE_PARTICLE_LIFE : 0.35,
      });
    }
  }

  function updateCoinParticles(delta) {
    let aliveCount = 0;
    for (let index = 0; index < pacman.particles.length; index += 1) {
      const particle = pacman.particles[index];
      particle.x += particle.vx * delta;
      particle.y += particle.vy * delta;
      particle.vy += particle.gravity * delta;
      particle.life -= delta;
      if (particle.life > 0) {
        pacman.particles[aliveCount] = particle;
        aliveCount += 1;
      }
    }
    pacman.particles.length = aliveCount;
  }

  function drawCoinParticles(ctx, sceneAlpha) {
    if (!pacman.particles.length) return;
    ctx.save();
    for (const particle of pacman.particles) {
      ctx.globalAlpha =
        sceneAlpha * Math.max(0, particle.life / particle.maxLife);
      ctx.fillStyle = pacman.colors.coin;
      ctx.fillRect(
        Math.round(particle.x),
        Math.round(particle.y),
        particle.size,
        particle.size,
      );
    }
    ctx.restore();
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
    link.download = `Harvest-log-${stamp}.txt`;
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
    const previous = document.querySelector(".tab.active")?.dataset.tab || "";
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.tab === name);
    });
    document.querySelectorAll(".panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `panel-${name}`);
    });
    setFireworksActive(name === "log");
    if (previous === "config" && name !== "config") {
      hideConfigNotice();
      state.configNoticeDismissed = false;
      discardScheduleDraftAndEdits();
      discardQuietEdits();
    }
    if (name !== "config") hideConfigNotice();
    if (name === "stats") refreshStats();
    if (name === "config") {
      state.configNoticeDismissed = false;
      refreshScheduleStatus(true);
    }
    if (name === "settings") {
      refreshPathsStatus();
    }
  }

  function bindUi() {
    // 时间控件内禁止起选：覆盖提示是生成内容，双击也不应选中相邻文字。
    document.addEventListener("selectstart", (event) => {
      const target = event.target;
      if (target && target.closest && target.closest(".time-control")) {
        event.preventDefault();
      }
    });
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.addEventListener("click", () => setTab(tab.dataset.tab));
    });
    $("configApplyNoticeClose").addEventListener("click", () => {
      state.configNoticeDismissed = true;
      hideConfigNotice();
    });
    window.addEventListener("resize", () => {
      if ($("configApplyNotice").classList.contains("show")) {
        syncConfigNoticeOffset();
      }
    });

    $("startBtn").addEventListener("click", async () => {
      if (!state.baseConfig || state.starting) return;
      clearStartHint();
      const config = collectConfig();
      if (!config.app.onboarded) {
        const ready = await maybeOnboard();
        if (!ready) return;
        config.app.onboarded = true;
      }
      // 启动包含可能的重启 QQ 等待，期间按钮保持“启动中”。
      state.starting = true;
      renderStartButton(false);
      const started = await attemptStart(config, 0);
      if (!started) {
        state.starting = false;
        renderStartButton();
        return;
      }
      window.setTimeout(() => {
        if (!state.starting) return;
        if (state.lastSnapshot && state.lastSnapshot.running) return;
        state.starting = false;
        renderStartButton();
      }, 5000);
    });

    $("detectQqBtn").addEventListener("click", async () => {
      const env = await refreshEnvironment();
      if (env && env.qq_path) {
        $("qqPath").value = env.qq_path;
        scheduleConfigSave();
        toast("已检测到 QQ 路径");
      } else {
        toast("未检测到 QQ，请选择 QQ.exe 路径", true);
      }
    });
    $("qqPath").addEventListener("click", chooseQqPath);
    $("qqPath").addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        chooseQqPath();
      }
    });

    $("confirmOk").addEventListener("click", () => resolveConfirm(true));
    $("confirmCancel").addEventListener("click", () => resolveConfirm(false));

    $("stopBtn").addEventListener("click", async () => {
      try {
        const result = await api().stop_run();
        if (result && result.ok) setPacmanRunning(false);
      } catch (error) {
        toast(`停止失败：${error}`, true);
      }
    });

    $("configForm").addEventListener("input", scheduleConfigSave);
    $("configForm").addEventListener("change", scheduleConfigSave);
    $("settingsForm").addEventListener("input", scheduleConfigSave);
    $("settingsForm").addEventListener("change", scheduleConfigSave);
    $("qqLaunchShortcut").addEventListener("change", async () => {
      const box = $("qqLaunchShortcut");
      const enabled = box.checked;
      box.disabled = true;
      try {
        const result = await api().set_qq_launch_shortcut(enabled);
        if (!result || !result.ok) {
          box.checked = !enabled;
          toast((result && result.error) || "快捷方式操作失败", true);
          return;
        }
        toast(
          enabled
            ? "已创建“QQ（收成者）”快捷方式"
            : "已删除“QQ（收成者）”快捷方式",
        );
      } catch (error) {
        box.checked = !enabled;
        toast(`快捷方式操作失败：${error}`, true);
      } finally {
        box.disabled = false;
        scheduleConfigSave();
      }
    });

    $("scheduleEnabled").addEventListener("change", updateScheduleMask);
    $("scheduleRangeList").addEventListener("input", handleScheduleRangeInput);
    $("scheduleRangeList").addEventListener("change", handleScheduleRangeInput);
    $("scheduleRangeList").addEventListener("click", handleScheduleRangeClick);
    $("addScheduleRangeBtn").addEventListener("click", addScheduleDraft);
    initTimeInput($("quietStart"));
    initTimeInput($("quietEnd"));
    $("quietStart").addEventListener("input", updateQuietCrossBadge);
    $("quietEnd").addEventListener("input", updateQuietCrossBadge);
    $("saveQuietBtn").addEventListener("click", saveQuietRange);
    $("clearQuietBtn").addEventListener("click", clearQuietRange);
    bindNumberGuard("cooldown", "cooldownError", 1, 3600, false);
    bindNumberGuard("maxHour", "maxHourError", 1, 10000, true);
    bindNumberGuard("maxDay", "maxDayError", 1, 10000, true);

    $("logDir").addEventListener("click", chooseLogDir);
    $("openLogDirBtn").addEventListener("click", openLogDir);
    $("copyRepoBtn").addEventListener("click", copyRepoUrl);
    $("openRepoBtn").addEventListener("click", openRepo);
    $("checkUpdateBtn").addEventListener("click", checkUpdate);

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
      showLayoutRestartHint();
    });

    $("pacmanModeChoice").addEventListener("click", (event) => {
      const button = event.target.closest(".segment");
      if (!button) return;
      state.pacmanMode = button.dataset.pacman === "large" ? "large" : "small";
      updatePacmanModeChoice();
      setPacmanMode(state.pacmanMode);
      scheduleConfigSave();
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
    setupFireworks();
    setFireworksActive($("panel-log").classList.contains("active"));
    setupPacman();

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

    $("openDataBtn").addEventListener("click", openDataDir);
    $("openDataDirBtn").addEventListener("click", openDataDir);
    $("migrationCloseBtn").addEventListener("click", cancelMigration);

    $("approveBtn").addEventListener("click", () => resolveApproval(true));
    $("rejectBtn").addEventListener("click", () => resolveApproval(false));

    $("exitCancelBtn").addEventListener("click", () => {
      $("exitModal").classList.add("hidden");
    });
    $("exitTrayBtn").addEventListener("click", () => finishExit("tray"));
    $("exitQuitBtn").addEventListener("click", () => finishExit("quit"));
  }

  function showLayoutRestartHint() {
    const hint = $("layoutRestartHint");
    if (!hint) return;
    window.clearTimeout(state.layoutRestartTimer);
    hint.classList.add("show");
    state.layoutRestartTimer = window.setTimeout(() => {
      hint.classList.remove("show");
    }, 3200);
  }

  async function refreshEnvironment() {
    try {
      const env = await api().environment_status();
      if (env && env.ok) {
        $("qqEnvHint").textContent = "示例：C:\\Program Files\\Tencent\\QQNT\\QQ.exe";
      }
      return env;
    } catch (error) {
      $("qqEnvHint").textContent = `环境检查失败：${error}`;
      return null;
    }
  }

  async function chooseQqPath() {
    try {
      const result = await api().choose_qq_file();
      if (!result || !result.ok) {
        if (!(result && result.cancelled)) {
          toast((result && result.error) || "选择 QQ 程序失败", true);
        }
        return;
      }
      $("qqPath").value = result.path || "";
      state.baseConfig.platform = state.baseConfig.platform || {};
      state.baseConfig.platform.qq_path = result.path || "";
      await persistConfigNow();
      toast("已保存 QQ 程序路径");
    } catch (error) {
      toast(`选择 QQ 程序失败：${error}`, true);
    }
  }

  async function maybeOnboard() {
    if (!state.baseConfig) return false;
    if (state.baseConfig.app.onboarded) return true;
    const env = await refreshEnvironment();
    const lines = [
      "系统将检查并配置以下内容：",
      `• QQ 程序：${(env && env.qq_path) || "未检测到（可在设置页选择 QQ.exe）"}`,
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
    if (attempt === 0) {
      discardScheduleDraftAndEdits();
      discardQuietEdits();
    }
    if (attempt === 0 && config.ui && config.ui.clear_log_on_run) clearLog();
    try {
      const result = await api().start_run(config);
      if (result && result.ok) {
        clearStartHint();
        state.baseConfig = config;
        setPacmanRunning(true);
        setTab("log");
        return true;
      }
      if (result && result.code === "qq_restart_required") {
        const promptEnabled =
          !config.ui || config.ui.qq_restart_prompt_enabled !== false;
        let remember = false;
        if (promptEnabled) {
          const answer = await showConfirm({
            title: "需要重启 QQ",
            message: "本次任务需要重启 QQ，是否立即重启？",
            okText: "立即重启",
            cancelText: "取消",
            checkboxLabel: "下次不再询问",
          });
          if (!answer.ok) return false;
          remember = answer.checked;
        }
        if (remember) {
          const next = JSON.parse(JSON.stringify(config));
          next.ui = next.ui || {};
          next.ui.qq_restart_prompt_enabled = false;
          try {
            const saved = await api().save_config(next);
            if (saved && saved.ok) state.baseConfig = next;
          } catch (error) {
            // 记住选择失败不影响本次重启。
          }
          if ($("qqRestartPromptEnabled")) {
            $("qqRestartPromptEnabled").checked = false;
          }
        }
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
    if (state.exiting || !$("exitModal").classList.contains("hidden")) return;
    const ui = (state.baseConfig && state.baseConfig.ui) || {};
    const promptEnabled = $("exitPromptEnabled")
      ? $("exitPromptEnabled").checked
      : ui.exit_prompt_enabled !== false;
    const defaultAction = $("exitDefaultAction")
      ? $("exitDefaultAction").value
      : ui.exit_default_action || "quit";
    if (!promptEnabled) {
      applyExitAction(defaultAction, currentExitCloseQq());
      return;
    }
    $("exitRemember").checked = false;
    $("exitModal").classList.remove("hidden");
  }

  function currentExitCloseQq() {
    if ($("exitCloseQqDefault")) return $("exitCloseQqDefault").checked;
    const ui = (state.baseConfig && state.baseConfig.ui) || {};
    return Boolean(ui.exit_close_qq);
  }

  window.hbRequestExit = () => requestExit();

  async function finishExit(action) {
    if (state.exiting) return;
    state.exiting = true;
    try {
      const closeQq = currentExitCloseQq();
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
    } finally {
      state.exiting = false;
    }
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
      migration: null,
      migrationTimer: null,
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
        notice: null,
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
          repo_url: (config.ui && config.ui.repo_url) || "https://github.com/wanwubujichenchen/Harvest",
        };
      },
      async choose_log_dir() {
        pushLine("浏览器预览模式：已模拟选择日志目录。");
        return { ok: true, log_dir: "D:\\Harvest\\logs" };
      },
      async migrate_log_dir(newDir) {
        const id = `mock-${Date.now()}`;
        runtime.migration = {
          id,
          progress: 0,
          state: "running",
          message: "正在迁移日志文件…",
          new_dir: newDir,
        };
        window.clearInterval(runtime.migrationTimer);
        runtime.migrationTimer = window.setInterval(() => {
          const migration = runtime.migration;
          if (!migration || migration.id !== id) return;
          migration.progress = Math.min(100, migration.progress + 8);
          if (migration.progress >= 100) {
            migration.state = "done";
            migration.message = "日志目录迁移完成。";
            config.logging = config.logging || {};
            config.logging.dir = newDir;
            window.clearInterval(runtime.migrationTimer);
            runtime.migrationTimer = null;
          }
        }, 120);
        return { ok: true, migration_id: id, new_dir: newDir };
      },
      async migration_status(id) {
        const migration = runtime.migration;
        if (!migration || migration.id !== id) {
          return { ok: false, error: "迁移任务不存在或已结束。" };
        }
        return { ok: true, ...migration };
      },
      async cancel_log_migration(id) {
        const migration = runtime.migration;
        if (migration && migration.id === id) {
          migration.state = "canceled";
          migration.message = "已取消日志目录迁移。";
        }
        window.clearInterval(runtime.migrationTimer);
        runtime.migrationTimer = null;
        return { ok: true };
      },
      async choose_qq_file() {
        config.platform = config.platform || {};
        config.platform.qq_path = "C:\\Program Files\\Tencent\\QQNT\\QQ.exe";
        pushLine("浏览器预览模式：已模拟选择 QQ.exe。");
        return { ok: true, path: config.platform.qq_path };
      },
      async open_log_dir() {
        pushLine("浏览器预览模式：已模拟打开日志目录。");
        return { ok: true, log_dir: config.logging.dir || "./data" };
      },
      async open_url(url) {
        pushLine(`浏览器预览模式：已模拟打开 ${url}`);
        return { ok: true };
      },
      async check_update() {
        pushLine("浏览器预览模式：已模拟检查更新。");
        return { ok: false, error: "浏览器预览模式无法检查更新" };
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
            stop_manual: Boolean(plan.stop_manual),
            run_when_closed: plan.run_when_closed !== false,
            active: null,
            next: previewSchedule().next,
          },
          startup: {
            enabled: Boolean((config.startup || {}).enabled),
            launch_qq: Boolean((config.startup || {}).launch_qq),
            registered: Boolean((config.startup || {}).enabled),
          },
          task: {
            name: "Harvest-Schedule",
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
      async set_qq_launch_shortcut(enabled) {
        pushLine(`浏览器预览模式：模拟${enabled ? "创建" : "删除"} QQ 快捷方式。`);
        return { ok: true, enabled: Boolean(enabled) };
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
        quiet_hours: [],
        candidate_ttl_seconds: 600,
        min_confidence: 0.98,
        allow_automatic: true,
      },
      perception: {
        poll_interval_ms: 100,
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
        result_ready_timeout_ms: 600,
        max_attempts_per_candidate: 1,
        respect_user_input_ms: 500,
        scroll_to_bottom: true,
        scroll_notches: 5,
        restore_foreground: false,
        focus_hold_seconds: 1,
        auto_focus_idle_ms: 500,
      },
      privacy: {
        save_screenshots_on_failure: false,
        retention_days: 14,
        store_message_text: false,
      },
      ui: {
        exit_prompt_enabled: true,
        exit_default_action: "quit",
        exit_close_qq: false,
        clear_log_on_run: false,
        repo_url: "https://github.com/wanwubujichenchen/Harvest",
        config_apply_mode: "immediate",
        pacman_mode: "small",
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
        stop_manual: false,
        run_when_closed: true,
      },
      startup: {
        enabled: false,
        launch_qq: false,
      },
    };
  }
})();
