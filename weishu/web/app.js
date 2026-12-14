(() => {
  const TOKEN_KEY = "weishu_token";
  let currentId = null;
  let currentWork = null;
  let pollTimer = null;
  let pollGen = 0;
  let cancelling = false;
  let lastStreamFingerprint = "";
  let pubUi = {
    workId: null,
    plat: "toutiao",
    steps: { toutiao: new Set(), douyin: new Set() },
  };

  const $ = (id) => document.getElementById(id);

  function apiBase() {
    // 页面在 /ai_work/weishu/ 时，API 同前缀
    if (location.protocol === "file:") return "http://127.0.0.1:7104";
    const path = location.pathname || "";
    const m = path.match(/^(.*?\/ai_work\/weishu)(?:\/|$)/);
    if (m) return m[1].replace(/\/$/, "");
    return "";
  }

  function url(path) {
    if (!path) return apiBase() || "/";
    if (/^https?:\/\//i.test(path)) return path;
    const base = apiBase();
    const p = path.startsWith("/") ? path : `/${path}`;
    return `${base}${p}`;
  }

  function token() {
    return localStorage.getItem(TOKEN_KEY) || "";
  }

  function setToken(v) {
    localStorage.setItem(TOKEN_KEY, v.trim());
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ Accept: "application/json" }, options.headers || {});
    const t = token();
    if (t) headers.Authorization = `Bearer ${t}`;
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const res = await fetch(url(path), { ...options, headers });
    if (res.status === 401) {
      openTokenDialog();
      throw new Error("未授权，请设置令牌");
    }
    if (!res.ok) {
      let msg = res.statusText;
      try {
        const j = await res.json();
        msg = j.detail || JSON.stringify(j);
      } catch (_) {
        /* ignore */
      }
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    if (res.status === 204) return null;
    const ct = res.headers.get("content-type") || "";
    if (ct.includes("application/json")) return res.json();
    return res;
  }

  function showLogin(err) {
    const gate = $("loginGate");
    const desk = $("desk");
    if (desk) {
      desk.hidden = true;
      desk.setAttribute("hidden", "");
    }
    if (gate) {
      gate.hidden = false;
      gate.removeAttribute("hidden");
    }
    const errEl = $("loginErr");
    if (errEl) {
      if (err) {
        errEl.hidden = false;
        errEl.removeAttribute("hidden");
        errEl.textContent = err;
      } else {
        errEl.hidden = true;
        errEl.setAttribute("hidden", "");
      }
    }
    if ($("login-user")) $("login-user").value = "";
    if ($("login-pass")) $("login-pass").value = "";
  }

  function showDesk() {
    const gate = $("loginGate");
    const desk = $("desk");
    if (gate) {
      gate.hidden = true;
      gate.setAttribute("hidden", "");
    }
    if (desk) {
      desk.hidden = false;
      desk.removeAttribute("hidden");
    }
  }

  function openTokenDialog() {
    showLogin();
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /** 旁白 **关键词** → 暗红标亮（与成片压字一致） */
  function formatCaptionHtml(s) {
    const esc = escapeHtml(s || "");
    return esc.replace(/\*\*(.+?)\*\*/g, '<span class="cap-kw">$1</span>');
  }

  function statusLabel(s) {
    const map = {
      draft: "草稿",
      story_generating: "写故事中",
      story_ready: "待审故事",
      story_failed: "故事失败",
      story_approved: "故事已通过",
      lookbook_generating: "定妆出图中",
      lookbook_ready: "待审定妆",
      lookbook_failed: "定妆失败",
      cards_generating: "分镜出图中",
      cards_ready: "待审图文",
      cards_failed: "图文失败",
      cards_approved: "图文已通过",
      publish_ready: "可发布",
      done: "已完成",
    };
    return map[s] || s;
  }

  function busyStatus(s) {
    return (
      s === "story_generating" ||
      s === "lookbook_generating" ||
      s === "cards_generating"
    );
  }

  /** 与后端 cards_util 对齐：只有 status===ready 算就绪 */
  function cardReady(c) {
    return !!(c && c.status === "ready");
  }

  function cardFailed(c) {
    return !!(c && c.status === "failed");
  }

  function setRunBadge(mode, title, sub) {
    const badge = $("run-badge");
    badge.dataset.mode = mode || "idle";
    $("run-title").textContent = title;
    $("run-sub").textContent = sub || "";
    const stop = $("btn-stop");
    const canStop =
      !!currentId &&
      !cancelling &&
      busyStatus((currentWork && currentWork.status) || "");
    stop.disabled = !canStop;
  }

  function mediaVersion(w) {
    return String((w && (w.updated_at || w.id)) || "");
  }

  function imgUrl(path, w, thumb) {
    if (!path) return "";
    const base = url(path);
    const v = mediaVersion(w);
    let out = `${base}${base.includes("?") ? "&" : "?"}v=${encodeURIComponent(v)}`;
    if (thumb) out += "&thumb=1";
    return out;
  }

  function isNarrowLayout() {
    return window.matchMedia("(max-width: 1180px)").matches;
  }

  function stopPoll() {
    pollGen += 1;
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function startPoll() {
    stopPoll();
    const gen = pollGen;
    const schedule = (ms) => {
      pollTimer = setTimeout(async () => {
        if (gen !== pollGen || !currentId) return;
        try {
          await refreshWork(currentId, false);
        } finally {
          if (gen !== pollGen || !currentId) return;
          const busy = busyStatus((currentWork && currentWork.status) || "");
          schedule(busy ? 2500 : 8000);
        }
      }, ms);
    };
    schedule(2500);
  }

  function closeDrawers() {
    document.querySelector(".rail")?.classList.remove("open");
    $("aside")?.classList.remove("open");
    const mask = $("drawer-mask");
    mask.classList.add("hidden");
    mask.hidden = true;
  }

  function openDrawer(which) {
    // 宽屏 aside 已在网格里：只滚动到发布区，不要盖遮罩
    if (which === "aside" && !isNarrowLayout()) {
      closeDrawers();
      const target = $("aside-publish") || $("aside");
      target?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      return;
    }
    closeDrawers();
    if (which === "rail") document.querySelector(".rail")?.classList.add("open");
    if (which === "aside") $("aside")?.classList.add("open");
    const mask = $("drawer-mask");
    mask.classList.remove("hidden");
    mask.hidden = false;
  }

  async function loadList() {
    try {
      const data = await api("/api/works");
      const ul = $("work-list");
      const empty = $("list-empty");
      ul.innerHTML = "";
      const items = data.items || [];
      empty.classList.toggle("hidden", items.length > 0);
      items.forEach((w) => {
        const li = document.createElement("li");
        li.dataset.id = String(w.id);
        const needs = ["story_ready", "lookbook_ready", "cards_ready"].includes(w.status);
        const running = busyStatus(w.status);
        if (needs) li.classList.add("needs");
        if (running) li.classList.add("running");
        if (currentId === w.id) li.classList.add("active");
        li.innerHTML = `<div class="t">${escapeHtml(w.title || w.inspiration.slice(0, 24) || "#" + w.id)}</div>
          <div class="s">${statusLabel(w.status)} · #${w.id}</div>`;
        li.onclick = () => {
          closeDrawers();
          openWork(w.id);
        };
        ul.appendChild(li);
      });
    } catch (e) {
      console.warn(e);
    }
  }

  async function openWork(id) {
    currentId = id;
    await refreshWork(id, true);
    startPoll();
    loadList();
  }

  async function refreshWork(id, shouldScrollStream) {
    try {
      const w = await api(`/api/works/${id}`);
      currentWork = w;
      renderWorkbench(w, shouldScrollStream !== false);
    } catch (e) {
      setRunBadge("failed", "加载失败", e.message || String(e));
      // 接口已成功但渲染中断时：尽量把右侧发布区补上，避免「打开右侧发布」空白
      if (currentWork && currentWork.id === id) {
        try {
          renderAside(currentWork);
        } catch (_) {
          /* ignore */
        }
      }
    }
  }

  function syncRunForWork(w) {
    const s = w.status;
    const progress = w.progress_message || "";
    if (s === "story_generating") {
      setRunBadge("running", "正在写故事", progress || "大约十几秒");
    } else if (s === "draft") {
      setRunBadge("idle", "草稿", progress || "可重新生成故事");
    } else if (s === "story_ready") {
      setRunBadge("needs", "1 件事在等你", "审故事：通过后先出定妆图");
    } else if (s === "story_failed") {
      setRunBadge("failed", "故事失败", w.error_message || "可打回或重写");
    } else if (s === "lookbook_generating") {
      setRunBadge("running", "正在生成定妆图", progress || "全员人物设定图");
    } else if (s === "lookbook_ready") {
      setRunBadge("needs", "1 件事在等你", "审定妆：确认人物外观后再出分镜");
    } else if (s === "lookbook_failed") {
      const splitStuck = !(w.characters || "").trim() && !w.lookbook_url;
      setRunBadge(
        "failed",
        splitStuck ? "拆分镜失败" : "定妆失败",
        w.error_message || (splitStuck ? "可重新拆分镜或打回故事" : "可重画定妆或打回故事")
      );
    } else if (s === "cards_generating" || s === "story_approved") {
      const cards = w.cards || [];
      const ready = cards.filter(cardReady).length;
      const total = cards.length || "…";
      setRunBadge("running", "正在分镜出图", progress || `已就绪 ${ready}/${total}`);
    } else if (s === "cards_ready") {
      setRunBadge("needs", "1 件事在等你", "审图文：通过后打包发布素材");
    } else if (s === "cards_failed") {
      setRunBadge("failed", "部分出图失败", progress || "可单卡重画或整组重来");
    } else if (s === "publish_ready") {
      setRunBadge("idle", "可发平台", "头条 / 抖音：复制 → 一键导出 → App 选图");
    } else if (s === "done") {
      setRunBadge("idle", "已完成", "这组已标记发布完成");
    } else {
      setRunBadge("idle", statusLabel(s), progress);
    }
  }

  function stepEl({ kind, icon, label, meta, result, bodyHtml, open }) {
    const wrap = document.createElement("article");
    wrap.className = "step";
    wrap.dataset.kind = kind || "auto";
    wrap.innerHTML = `
      <div class="step-rail-icon" aria-hidden="true">${icon || "·"}</div>
      <div class="step-card">
        <div class="step-head">
          <div>
            <div class="step-label">${escapeHtml(label)}</div>
            ${result ? `<div class="step-result">${escapeHtml(result)}</div>` : ""}
          </div>
          <div class="step-meta">${escapeHtml(meta || "")}</div>
        </div>
        <div class="step-body ${open ? "" : "hidden"}"></div>
      </div>`;
    const body = wrap.querySelector(".step-body");
    if (bodyHtml) {
      body.innerHTML = bodyHtml;
    } else {
      body.remove();
    }
    const head = wrap.querySelector(".step-head");
    if (body && body.parentNode) {
      head.addEventListener("click", () => body.classList.toggle("hidden"));
    }
    return wrap;
  }

  function storyEditHtml(w, summary, saveLabel) {
    return `<details class="story-edit">
      <summary>${escapeHtml(summary)}</summary>
      <label class="field"><span>标题</span><input class="edit-title" type="text" maxlength="40" value="${escapeHtml(
        w.title || ""
      )}" /></label>
      <label class="field"><span>正文</span><textarea class="edit-story" rows="8">${escapeHtml(
        w.story || ""
      )}</textarea></label>
      <button type="button" class="ghost" data-act="save-story">${escapeHtml(saveLabel)}</button>
    </details>`;
  }

  function renderStream(w) {
    const root = $("run-stream");
    const empty = $("stream-empty");
    root.innerHTML = "";
    empty.classList.add("hidden");
    root.classList.remove("hidden");

    const s = w.status;
    const cards = w.cards || [];
    const ready = cards.filter(cardReady).length;

    // 1 entry
    const source = w.source || "inspiration";
    let entryLabel = "收到灵感";
    let entryResult = (w.inspiration || "").slice(0, 80);
    let entryBody = `<pre>${escapeHtml(w.inspiration || "")}</pre>`;
    if (source === "random") {
      entryLabel = "随机成稿";
      entryResult = "模型自由发挥（无写死灵感）";
      entryBody = `<pre>${escapeHtml(w.inspiration || "（模型自由发挥）")}</pre>`;
    } else if (source === "manual") {
      entryLabel = "手工录入";
      entryResult = (w.title || "未命名").slice(0, 40);
      entryBody = "";
    }
    root.appendChild(
      stepEl({
        kind: "auto",
        icon: "1",
        label: entryLabel,
        meta: `#${w.id}`,
        result: entryResult,
        bodyHtml: entryBody,
        open: false,
      })
    );

    // 2 story gen
    if (["story_generating", "draft"].includes(s)) {
      root.appendChild(
        stepEl({
          kind: "auto",
          icon: "…",
          label: "正在写故事",
          meta: "进行中",
          result: w.progress_message || "LLM 生成标题与正文",
        })
      );
    }

    if (s === "story_failed") {
      root.appendChild(
        stepEl({
          kind: "failed",
          icon: "!",
          label: "故事生成失败",
          meta: "失败",
          result: w.error_message || "可重写",
          bodyHtml: `<pre>${escapeHtml(w.error_message || "")}</pre>
            <div class="approval">
              <div class="actions">
                <button type="button" class="primary" data-act="regen-story">仅重写故事</button>
              </div>
              ${storyEditHtml(w, "改成手工录入", "保存并进入审核")}
            </div>`,
          open: true,
        })
      );
    }

    const storyVisible =
      w.story &&
      [
        "story_ready",
        "story_approved",
        "lookbook_generating",
        "lookbook_ready",
        "lookbook_failed",
        "cards_generating",
        "cards_ready",
        "cards_failed",
        "publish_ready",
        "done",
      ].includes(s);

    if (storyVisible) {
      const needApprove = s === "story_ready";
      const topics = (w.topics || []).map((t) => `<span>#${escapeHtml(t)}</span>`).join("");
      const hookLine = (w.hook || "").trim()
        ? `<p class="story-hook"><strong>钩子</strong>：${escapeHtml(w.hook.trim())}</p>`
        : needApprove
          ? `<p class="story-hook muted">（无钩子摘要：可打回重写）</p>`
          : "";
      const approval = needApprove
        ? `<div class="approval">
            <h4>待你确认</h4>
            <p><strong>要做什么</strong>：先看标题是否想点开、钩子是否能让人留言；通过后先出定妆。<br/>
            <strong>影响</strong>：标题会作发布首行钩子；正文与话题一并带走。<br/>
            <strong>凭什么</strong>：下方标题、钩子摘要与完整故事。</p>
            <div class="actions">
              <button type="button" class="danger" data-act="reject-story">打回重写</button>
              <button type="button" class="ghost" data-act="regen-story">仅重写故事</button>
              <button type="button" class="primary" data-act="approve-story">通过并生成定妆</button>
            </div>
          </div>`
        : "";
      root.appendChild(
        stepEl({
          kind: needApprove ? "needs" : "auto",
          icon: needApprove ? "?" : "✓",
          label: needApprove ? "故事待审" : "故事已就绪",
          meta: needApprove ? "等你" : statusLabel(s),
          result: w.title || "（无标题）",
          bodyHtml: `<div class="story-block"><h3>${escapeHtml(w.title || "")}</h3>${hookLine}<pre>${escapeHtml(
            w.story || ""
          )}</pre><div class="topics">${topics}</div>${
            needApprove ? storyEditHtml(w, "手工修改这篇", "保存修改") : ""
          }</div>${approval}`,
          open:
            needApprove ||
            ["story_approved", "lookbook_generating", "lookbook_ready", "lookbook_failed"].includes(
              s
            ),
        })
      );
    }

    if (s === "lookbook_generating") {
      root.appendChild(
        stepEl({
          kind: "auto",
          icon: "…",
          label: "定妆出图中",
          meta: "全员设定",
          result: w.progress_message || "正在生成角色定妆图…",
        })
      );
    }

    if (["lookbook_ready", "lookbook_failed"].includes(s) || (w.lookbook_url && cards.length)) {
      const needLookbook = s === "lookbook_ready" || s === "lookbook_failed";
      if (needLookbook || w.lookbook_url) {
        const lbSrc = w.lookbook_url ? imgUrl(w.lookbook_url, w, true) : "";
        const img = lbSrc
          ? `<img class="lookbook-img" src="${lbSrc}" alt="定妆图" />`
          : `<div class="ph">定妆图缺失</div>`;
        const chars = escapeHtml(w.characters || "（无定妆文案）");
        const splitStuck = s === "lookbook_failed" && !(w.characters || "").trim() && !w.lookbook_url;
        const approval = needLookbook
          ? splitStuck
            ? `<div class="approval">
              <h4>拆分镜失败 · 还没到定妆</h4>
              <p><strong>要做什么</strong>：这次停在分镜文案（常见是首卡旁白没过验收），人物定妆还没写出来。<br/>
              <strong>影响</strong>：现在重画定妆没有对象，确认出图也会被拦住。<br/>
              <strong>凭什么</strong>：上方失败原因。重新拆分镜会再写一遍分镜和定妆；不满意这篇就打回故事。</p>
              <div class="actions">
                <button type="button" class="primary" data-act="regen-cards">重新拆分镜</button>
                <button type="button" class="danger" data-act="reject-story">打回故事</button>
              </div>
            </div>`
            : `<div class="approval">
              <h4>${s === "lookbook_failed" ? "定妆失败 · 可重试" : "定妆待审"}</h4>
              <p><strong>要做什么</strong>：确认全员人物五官/发型/服装是否可用。<br/>
              <strong>影响</strong>：确认后按此定妆 + 滑动窗口参考出全部分镜。<br/>
              <strong>凭什么</strong>：上方定妆图与人物设定文案。</p>
              <div class="actions">
                <button type="button" class="ghost" data-act="regen-lookbook">重画定妆</button>
                <button type="button" class="danger" data-act="reject-story">打回故事</button>
                <button type="button" class="primary" data-act="approve-lookbook" ${
                  w.lookbook_url ? "" : "disabled"
                }>确认定妆，开始出图</button>
              </div>
            </div>`
          : "";
        if (needLookbook) {
          root.appendChild(
            stepEl({
              kind: s === "lookbook_failed" ? "failed" : "needs",
              icon: s === "lookbook_failed" ? "!" : "?",
              label: splitStuck ? "拆分镜失败" : s === "lookbook_failed" ? "定妆失败" : "定妆待审",
              meta: needLookbook ? "等你" : statusLabel(s),
              result: w.progress_message || "",
              bodyHtml: `<div class="lookbook-block">${img}<pre class="lookbook-chars">${chars}</pre></div>${approval}`,
              open: true,
            })
          );
        }
      }
    }

    if (["cards_generating", "story_approved"].includes(s)) {
      root.appendChild(
        stepEl({
          kind: "auto",
          icon: "…",
          label: "分镜出图中",
          meta: `${ready}/${cards.length || "…"}`,
          result: w.progress_message || "按定妆参考逐张出图 + 本地压旁白",
        })
      );
    }

    if (
      cards.length &&
      ["cards_ready", "cards_failed", "publish_ready", "done", "cards_generating"].includes(s)
    ) {
      const needCards = s === "cards_ready" || s === "cards_failed";
      const strip = cards
        .map((c) => {
          const rawSrc = c.raw_image_url ? imgUrl(c.raw_image_url, w, true) : "";
          const composedSrc = c.image_url ? imgUrl(c.image_url, w, true) : "";
          const imgSrc = composedSrc || rawSrc;
          const isReady = cardReady(c);
          const img = imgSrc
            ? `<img src="${imgSrc}" alt="card ${c.index}" loading="lazy" decoding="async" ${
                composedSrc && rawSrc ? `data-fallback="${rawSrc}"` : ""
              } />`
            : `<div class="ph">${c.status === "failed" ? "失败" : "排队…"}</div>`;
          const btns =
            s === "cards_generating"
              ? ""
              : `<div class="row">
                  <button type="button" class="ghost" data-act="prompt" data-index="${c.index}">提示词</button>
                  <button type="button" class="ghost" data-act="regen-card" data-index="${c.index}">重画</button>
                </div>`;
          return `<article class="card-mini" data-ready="${isReady ? "1" : "0"}">
            <div class="cap">${formatCaptionHtml(c.caption || "")}</div>
            ${img}${btns}
          </article>`;
        })
        .join("");

      const canRecompose = ["cards_ready", "cards_failed", "publish_ready", "done"].includes(s);
      const approval = canRecompose
        ? `<div class="approval">
            <h4>${s === "cards_failed" ? "部分失败 · 仍可处理" : s === "cards_ready" ? "图文待审" : "分镜成片"}</h4>
            <div class="actions">
              <button type="button" class="ghost" data-act="recompose">补压旁白</button>
              ${
                needCards
                  ? `<button type="button" class="ghost" data-act="regen-cards">整组重来</button>
              <button type="button" class="primary" data-act="approve-cards">图文通过，做发布包</button>`
                  : ""
              }
            </div>
            <p class="muted" data-recompose-note>补压只重贴旁白，不重新出图。点下去按钮会变成「正在压字」。</p>
          </div>`
        : "";

      const step = stepEl({
        kind: needCards ? (s === "cards_failed" ? "failed" : "needs") : "auto",
        icon: needCards ? (s === "cards_failed" ? "!" : "?") : "✓",
        label: needCards ? (s === "cards_failed" ? "出图部分失败" : "图文待审") : "分镜已就绪",
        meta: `${ready}/${cards.length} 张`,
        result: w.progress_message || "",
        bodyHtml: `${approval}<div class="cards-strip">${strip}</div>`,
        open: true,
      });
      root.appendChild(step);
      step.querySelectorAll("img[data-fallback]").forEach((img) => {
        img.addEventListener("error", () => {
          if (img.dataset.fallback) {
            img.src = img.dataset.fallback;
            delete img.dataset.fallback;
          }
        });
      });
    }

    if (["publish_ready", "done"].includes(s)) {
      root.appendChild(
        stepEl({
          kind: "auto",
          icon: "↑",
          label: s === "done" ? "已标记发布完成" : "发布素材已就绪",
          meta: statusLabel(s),
          result: "右侧可选头条 / 抖音：复制文案 → 一键导出全部",
          bodyHtml: `<p class="muted">个人号无官方直发：头条发微头条、抖音发图文，均在 App/创作后台人工粘贴。不要用模拟点击代发。</p>
            <div class="actions">
              <button type="button" class="primary" data-act="focus-publish">打开右侧发布</button>
            </div>`,
          open: true,
        })
      );
    }

    bindStreamActions(root);
  }

  function bindStreamActions(root) {
    root.querySelectorAll("[data-act]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const act = btn.getAttribute("data-act");
        const index = Number(btn.getAttribute("data-index") || 0);
        const mutating = ![
          "focus-publish",
          "prompt",
        ].includes(act);
        if (mutating) {
          if (btn.dataset.busy === "1") return;
          btn.dataset.busy = "1";
          btn.disabled = true;
        }
        try {
          if (act === "approve-story") {
            const hasCards = (currentWork && currentWork.cards && currentWork.cards.length) || 0;
            let force = "";
            if (hasCards) {
              if (
                !confirm(
                  `已有 ${hasCards} 张分镜/定妆/出图。再次通过将整组重分镜并覆盖，且消耗额度。确定继续？`
                )
              ) {
                return;
              }
              force = "&force=1";
            } else if (!confirm("通过后将生成定妆图（确认定妆后再出分镜），会消耗额度。确定？")) {
              return;
            }
            await api(`/api/works/${currentId}/story/approve?with_images=true${force}`, {
              method: "POST",
            });
          } else if (act === "approve-lookbook") {
            if (!confirm("确认定妆无误，开始按定妆参考出全部分镜？会消耗生图额度。")) return;
            await api(`/api/works/${currentId}/lookbook/approve`, { method: "POST" });
          } else if (act === "regen-lookbook") {
            if (!confirm("重画定妆图？不会立刻重出分镜，确认新定妆后再出图。")) return;
            await api(`/api/works/${currentId}/lookbook/regen`, { method: "POST" });
          } else if (act === "reject-story") {
            const reason = prompt("打回原因（可空）") || "";
            await api(`/api/works/${currentId}/story/reject`, {
              method: "POST",
              body: JSON.stringify({ reason }),
            });
          } else if (act === "regen-story") {
            await api(`/api/works/${currentId}/story/regen`, { method: "POST" });
          } else if (act === "save-story") {
            const box = btn.closest(".story-edit");
            const title = ((box && box.querySelector(".edit-title").value) || "").trim();
            const story = ((box && box.querySelector(".edit-story").value) || "").trim();
            if (story.length < 40) {
              alert("故事至少 40 字");
              return;
            }
            if (title.length > 40) {
              alert("标题不超过 40 字");
              return;
            }
            await api(`/api/works/${currentId}/story`, {
              method: "POST",
              body: JSON.stringify({ title, story }),
            });
          } else if (act === "approve-cards") {
            const cards = (currentWork && currentWork.cards) || [];
            const ready = cards.filter(cardReady).length;
            const failed = cards.filter((c) => c.status === "failed").length;
            let force = "";
            if (failed || ready < cards.length) {
              if (
                !confirm(
                  `就绪 ${ready}/${cards.length}，失败 ${failed}。仍只用现有成片打发布包？`
                )
              ) {
                return;
              }
              force = "?force=1";
            }
            const packed = await api(`/api/works/${currentId}/cards/approve${force}`, {
              method: "POST",
            });
            if (packed && packed.progress_message && packed.progress_message.includes("不完整")) {
              alert(packed.progress_message);
            }
          } else if (act === "recompose") {
            const prevLabel = btn.textContent;
            btn.textContent = "正在压字…";
            try {
              const updated = await api(`/api/works/${currentId}/cards/recompose`, { method: "POST" });
              btn.textContent = "已压上";
              if (updated && updated.progress_message) {
                const note = btn.closest(".approval") && btn.closest(".approval").querySelector("[data-recompose-note]");
                if (note) note.textContent = updated.progress_message;
              }
            } catch (err) {
              btn.textContent = prevLabel;
              throw err;
            }
          } else if (act === "regen-cards") {
            if (
              !confirm(
                "整组重新拆分镜并生成定妆？将覆盖现有分镜与图片，确认新定妆后才会再出分镜。"
              )
            )
              return;
            await api(`/api/works/${currentId}/cards/generate?with_images=true`, { method: "POST" });
          } else if (act === "prompt") {
            await openPromptDialog(index);
            return;
          } else if (act === "regen-card") {
            await api(`/api/works/${currentId}/cards/${index}/regen`, { method: "POST" });
          } else if (act === "focus-publish") {
            // 加载流曾中断时 aside 可能仍是占位；先用当前作品把发布区画出来
            if (currentWork) {
              try {
                renderAside(currentWork);
              } catch (err) {
                console.warn("renderAside", err);
              }
            }
            openDrawer("aside");
            const pub = $("aside-publish");
            if (pub && !pub.classList.contains("hidden")) {
              pub.scrollIntoView({ behavior: "smooth", block: "nearest" });
            } else if (!currentWork) {
              alert("请先在左侧选中一组作品");
            } else if (!["publish_ready", "done"].includes(currentWork.status)) {
              alert("请先「图文通过」生成发布包，右侧才会出现头条/抖音操作");
            }
            return;
          }
          await refreshWork(currentId, true);
          await loadList();
        } catch (e) {
          alert(e.message);
        } finally {
          if (mutating) {
            btn.dataset.busy = "0";
            btn.disabled = false;
          }
        }
      });
    });
  }

  function renderAside(w) {
    $("aside-idle").classList.add("hidden");
    $("aside-body").classList.remove("hidden");

    const cards = w.cards || [];
    const ready = cards.filter(cardReady).length;
    $("receipt").innerHTML = `<strong>#${w.id}</strong> · ${escapeHtml(statusLabel(w.status))}<br/>
      分镜 ${ready}/${cards.length || 0} 张成片就绪<br/>
      ${escapeHtml(w.progress_message || "—")}`;

    $("aside-title").textContent = w.title || "（无标题）";
    $("aside-story").textContent = w.story || "";
    const topics = $("aside-topics");
    topics.innerHTML = "";
    (w.topics || []).forEach((t) => {
      const span = document.createElement("span");
      span.textContent = "#" + t;
      topics.appendChild(span);
    });

    const grid = $("aside-cards");
    const gridKey = cards
      .map((c) => `${c.index}:${c.image_url || ""}:${c.raw_image_url || ""}:${w.updated_at || ""}`)
      .join("|");
    if (grid.dataset.key !== gridKey) {
      grid.dataset.key = gridKey;
      grid.innerHTML = "";
      cards.forEach((c, i) => {
        const src = c.image_url || c.raw_image_url;
        const tile = document.createElement(src ? "a" : "div");
        tile.className = "tile";
        if (src) {
          tile.href = url(src);
          tile.target = "_blank";
          tile.rel = "noopener";
          const eager = i < 4 ? 'fetchpriority="high"' : 'loading="lazy"';
          tile.innerHTML = `<span class="no">${c.index}</span><img src="${imgUrl(
            src,
            w,
            true
          )}" alt="" decoding="async" ${eager} />`;
        } else {
          tile.innerHTML = `<span class="no">${c.index}</span>`;
          tile.style.minHeight = "80px";
        }
        grid.appendChild(tile);
      });
    }

    const showPub = ["publish_ready", "done"].includes(w.status);
    $("aside-publish").classList.toggle("hidden", !showPub);
    if (showPub) {
      const workChanged = pubUi.workId !== w.id;
      if (workChanged) {
        pubUi = {
          workId: w.id,
          plat: "toutiao",
          steps: { toutiao: new Set(), douyin: new Set() },
        };
        document.querySelectorAll(".pub-steps li").forEach((li) => li.classList.remove("done"));
        setPlatform("toutiao");
      } else {
        setPlatform(pubUi.plat || "toutiao");
        ["toutiao", "douyin"].forEach((plat) => {
          (pubUi.steps[plat] || []).forEach((step) => {
            const ol = $(plat === "douyin" ? "steps-douyin" : "steps-toutiao");
            const li = ol && ol.querySelector(`[data-step="${step}"]`);
            if (li) li.classList.add("done");
          });
        });
      }
      const pubKey = cards
        .map((c) => `${c.index}:${c.image_url || ""}:${c.status || ""}:${w.updated_at || ""}`)
        .join("|");
      const pubBox = $("publish-image-list");
      if (pubBox && pubBox.dataset.key !== pubKey) {
        pubBox.dataset.key = pubKey;
        renderPublishImages(cards, w);
      }
      $("btn-download-zip").href = url(`/api/works/${w.id}/publish.zip`);
    }
  }

  function clearWorkbench() {
    currentId = null;
    currentWork = null;
    lastStreamFingerprint = "";
    pubUi = {
      workId: null,
      plat: "toutiao",
      steps: { toutiao: new Set(), douyin: new Set() },
    };
    stopPoll();
    $("run-stream").classList.add("hidden");
    $("run-stream").innerHTML = "";
    $("stream-empty").classList.remove("hidden");
    $("aside-idle").classList.remove("hidden");
    $("aside-body").classList.add("hidden");
    setRunBadge("idle", "就绪", "随机一篇，或自己把故事写进去");
    $("btn-stop").disabled = true;
  }

  /** 轮询刷新用：状态/图文没变就不重画流，避免闪一下又滚回第一张 */
  function streamFingerprint(w) {
    if (!w) return "";
    const cards = (w.cards || [])
      .map(
        (c) =>
          `${c.index}:${c.status || ""}:${c.image_url || ""}:${c.raw_image_url || ""}:${c.caption || ""}`
      )
      .join("|");
    return [
      w.id,
      w.status,
      w.updated_at || "",
      w.progress_message || "",
      w.error_message || "",
      w.title || "",
      w.story || "",
      w.hook || "",
      w.lookbook_url || "",
      w.characters || "",
      cards,
    ].join("::");
  }

  function captureStreamViewState() {
    const scroller = $("stream-scroll");
    const strip = document.querySelector("#run-stream .cards-strip");
    return {
      scrollTop: scroller ? scroller.scrollTop : 0,
      stripLeft: strip ? strip.scrollLeft : 0,
    };
  }

  function restoreStreamViewState(state) {
    if (!state) return;
    const scroller = $("stream-scroll");
    if (scroller) scroller.scrollTop = state.scrollTop;
    const strip = document.querySelector("#run-stream .cards-strip");
    if (strip) strip.scrollLeft = state.stripLeft;
  }

  function renderWorkbench(w, shouldScrollStream) {
    syncRunForWork(w);
    const forceScroll = shouldScrollStream !== false;
    const fp = streamFingerprint(w);
    const streamUnchanged = !forceScroll && fp && fp === lastStreamFingerprint;

    // 先画右侧，避免后续步骤抛错时 aside 一直停在占位文案
    renderAside(w);

    if (streamUnchanged) {
      return;
    }

    const viewState = forceScroll ? null : captureStreamViewState();
    renderStream(w);
    lastStreamFingerprint = fp;

    if (forceScroll) {
      const scroller = $("stream-scroll");
      if (scroller) scroller.scrollTop = scroller.scrollHeight;
    } else {
      // 等图片布局后再恢复，避免 strip 宽度未就绪时 scrollLeft 被钳成 0
      restoreStreamViewState(viewState);
      requestAnimationFrame(() => restoreStreamViewState(viewState));
    }
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      alert("已复制");
    } catch (_) {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      alert("已复制");
    }
  }

  async function openPromptDialog(index) {
    const data = await api(`/api/works/${currentId}/cards/${index}/prompt`);
    $("prompt-card-index").value = String(index);
    $("prompt-title").textContent = `第 ${index} 张 · 出图提示词`;
    $("prompt-scene").value = data.scene || "";
    $("prompt-final").value = data.final_prompt || "";
    $("prompt-dialog").showModal();
  }

  function markPubStep(plat, step) {
    const ol = $(plat === "douyin" ? "steps-douyin" : "steps-toutiao");
    if (!ol) return;
    const li = ol.querySelector(`[data-step="${step}"]`);
    if (li) li.classList.add("done");
    if (!pubUi.steps[plat]) pubUi.steps[plat] = new Set();
    pubUi.steps[plat].add(step);
  }

  function setPlatform(plat) {
    pubUi.plat = plat;
    document.querySelectorAll(".plat-tab").forEach((tab) => {
      const on = tab.dataset.plat === plat;
      tab.classList.toggle("active", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
    });
    $("plat-panel-toutiao").classList.toggle("hidden", plat !== "toutiao");
    $("plat-panel-douyin").classList.toggle("hidden", plat !== "douyin");
  }

  function topicLine(w, joiner) {
    return (w.topics || [])
      .map((t) => {
        const s = String(t).trim();
        if (!s) return "";
        return s.startsWith("#") ? s : `#${s}`;
      })
      .filter(Boolean)
      .join(joiner);
  }

  /** 头条微头条：标题 + 正文 + 话题 */
  function toutiaoCopyText(w) {
    const title = (w.title || "").trim();
    const story = (w.story || "").trim();
    const topics = topicLine(w, " ");
    return [title, story, topics].filter(Boolean).join("\n\n");
  }

  /** 抖音图文：标题作首行钩子，正文，话题空格分隔（抖音习惯） */
  function douyinCopyText(w) {
    const title = (w.title || "").trim();
    const story = (w.story || "").trim();
    const topics = topicLine(w, " ");
    const head = title ? `${title}` : "";
    const body = [head, story].filter(Boolean).join("\n\n");
    return [body, topics].filter(Boolean).join("\n\n");
  }

  let albumSheet = {
    plat: "toutiao",
    items: [],
    index: 0,
    partial: false,
  };

  function markAlbumImagesStepIfComplete() {
    if (albumSheet.partial) return;
    const totalReady = ((currentWork && currentWork.cards) || []).filter(cardReady).length;
    if (!totalReady || (albumSheet.items || []).length < totalReady) return;
    markPubStep(albumSheet.plat === "douyin" ? "douyin" : "toutiao", "images");
  }

  function isMobileLike() {
    return (
      /Android|iPhone|iPad|iPod|Mobile|MIUI|XiaoMi|Redmi/i.test(navigator.userAgent || "") ||
      (navigator.maxTouchPoints > 0 && window.matchMedia("(max-width: 900px)").matches)
    );
  }

  function closeAlbumSheet() {
    const sheet = $("album-sheet");
    if (!sheet) return;
    sheet.classList.add("hidden");
    sheet.hidden = true;
    albumSheet.items = [];
  }

  function renderAlbumSheet() {
    const items = albumSheet.items || [];
    const i = albumSheet.index;
    const img = $("album-sheet-img");
    const badge = $("album-sheet-badge");
    const prev = $("album-sheet-prev");
    const next = $("album-sheet-next");
    if (!items.length || !img) return;
    const cur = items[i];
    // 使用同源 HTTP 地址，小米长按「保存图片」才稳定；blob: 经常无入口
    img.src = cur.src;
    img.alt = `导出${cur.exportNo || i + 1}（故事第${cur.index}张），长按保存到相册`;
    if (badge) {
      const cover = !albumSheet.partial && i === 0 && items.length > 1 ? "封面·" : "";
      badge.textContent = `${cover}${i + 1}/${items.length} · 故事#${cur.index}`;
    }
    if (prev) prev.disabled = i <= 0;
    if (next) {
      next.textContent = i >= items.length - 1 ? "完成" : "下一张";
      next.disabled = false;
    }
    const tip = $("album-sheet-tip");
    if (tip) {
      tip.textContent = albumSheet.partial
        ? "长按大图 →「保存图片 / 添加到相册」；或点单张分享。"
        : "优先「一键分享全部到系统」选相册/文件；不行再长按单张保存。";
    }
    const shareAll = $("album-sheet-share-all");
    if (shareAll) {
      const showAll = !albumSheet.partial && items.length > 1;
      shareAll.hidden = !showAll;
      shareAll.style.display = showAll ? "" : "none";
    }
  }

  /** cards: 带 image_url；files 可选；partial=true 表示单张预览，不勾整组存图步骤 */
  async function openAlbumSheet(cards, files, hintPlat, opts) {
    closeAlbumSheet();
    const fileMap = new Map();
    (files || []).forEach((f, i) => {
      const m = String(f.name || "").match(/^(\d+)/);
      if (m) fileMap.set(Number(m[1]), f);
      // 封面优先导出时 files 已按 01.. 命名，用序号对齐
      if (!fileMap.has(i + 1)) fileMap.set(i + 1, f);
    });
    const ordered = opts && opts.partial ? (cards || []).filter((c) => cardReady(c) && c.image_url) : coverFirstCards(cards);
    const items = ordered.map((c, i) => ({
      src: url(c.image_url),
      file: fileMap.get(i + 1) || fileMap.get(Number(c.index)) || null,
      index: Number(c.index),
      exportNo: i + 1,
    }));
    if (!items.length) throw new Error("没有可保存的成片");
    albumSheet = {
      plat: hintPlat || "toutiao",
      items,
      index: 0,
      partial: !!(opts && opts.partial),
    };
    const sheet = $("album-sheet");
    sheet.hidden = false;
    sheet.classList.remove("hidden");
    renderAlbumSheet();
  }

  async function shareOneFile(file) {
    if (!file) return false;
    try {
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        await navigator.share({
          files: [file],
          title: file.name,
          text: "保存到相册后按序号上传",
        });
        return true;
      }
    } catch (e) {
      if (e && e.name === "AbortError") return false;
      throw e;
    }
    return false;
  }

  function shareExportText(hintPlat) {
    return hintPlat === "douyin"
      ? "保存到相册后按 01→末张顺序打开抖音发图文"
      : "保存到相册后按 01→末张顺序打开今日头条发微头条";
  }

  /** Web Share 一次甩出全部成片（安卓 Chrome/部分国产浏览器可选相册/文件） */
  async function shareAllFiles(files, hintPlat) {
    if (!files || !files.length || !navigator.share || !navigator.canShare) {
      return "unsupported";
    }
    const payload = {
      files,
      title: (currentWork && currentWork.title) || "微述图集",
      text: shareExportText(hintPlat),
    };
    try {
      if (!navigator.canShare({ files })) return "unsupported";
      await navigator.share(payload);
      return "ok";
    } catch (e) {
      if (e && e.name === "AbortError") return "abort";
      // 部分机型 canShare(全量) 过严，再试单张确认能力后仍算失败
      console.warn("shareAllFiles failed", e);
      return "failed";
    }
  }

  /** 桌面 Chrome：选文件夹一次写入全部 JPG */
  async function saveAllToDirectory(files) {
    if (!files || !files.length || !window.showDirectoryPicker) return false;
    try {
      const dir = await window.showDirectoryPicker({ mode: "readwrite" });
      for (const f of files) {
        const handle = await dir.getFileHandle(f.name, { create: true });
        const writable = await handle.createWritable();
        await writable.write(f);
        await writable.close();
      }
      return true;
    } catch (e) {
      if (e && e.name === "AbortError") return false;
      console.warn("saveAllToDirectory failed", e);
      return false;
    }
  }

  async function downloadAllFiles(files) {
    for (const f of files) {
      const obj = URL.createObjectURL(f);
      const a = document.createElement("a");
      a.href = obj;
      a.download = f.name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(obj), 1500);
      await new Promise((r) => setTimeout(r, 220));
    }
  }

  function setExportBusy(busy, label) {
    ["btn-share-images", "btn-share-images-dy"].forEach((id) => {
      const btn = $(id);
      if (!btn) return;
      if (busy) {
        if (!btn.dataset.label) btn.dataset.label = btn.textContent;
        btn.disabled = true;
        btn.textContent = label || "导出中…";
      } else {
        btn.disabled = false;
        btn.textContent = btn.dataset.label || "一键导出全部";
      }
    });
  }

  async function ensureReadyCardsForExport() {
    if (!currentWork) return [];
    let cards = currentWork.cards || [];
    let withComposed = cards.filter(cardReady).length;
    if (!withComposed && cards.some((c) => c.raw_image_url && !cardFailed(c))) {
      await api(`/api/works/${currentId}/cards/recompose`, { method: "POST" });
      await refreshWork(currentId, false);
      cards = currentWork.cards || [];
      withComposed = cards.filter(cardReady).length;
    }
    const readyCards = (cards || []).filter((c) => cardReady(c) && c.image_url);
    if (!readyCards.length) {
      throw new Error(
        withComposed
          ? "成片下载失败，请刷新后重试"
          : "还没有可导出的成片。请先出图完成，再点「补压旁白」。"
      );
    }
    return readyCards;
  }

  function attachFilesToAlbumSheet(files) {
    const map = new Map();
    (files || []).forEach((f) => {
      const m = String(f.name || "").match(/^(\d+)/);
      if (m) map.set(Number(m[1]), f);
    });
    (albumSheet.items || []).forEach((it) => {
      if (!it.file && map.has(it.index)) it.file = map.get(it.index);
    });
  }

  /** 一键导出：优先系统分享全部 → 选文件夹写入 → 逐张下载 / 长按底板 */
  async function shareImagesFlow(hintPlat) {
    if (!currentWork) return;
    setExportBusy(true, "准备成片…");
    try {
      const readyCards = await ensureReadyCardsForExport();
      setExportBusy(true, `拉取 ${readyCards.length} 张…`);
      const files = await fetchCardImageFiles(readyCards);
      if (!files.length) throw new Error("成片下载失败，请刷新后重试");

      const plat = hintPlat === "douyin" ? "douyin" : "toutiao";

      setExportBusy(true, "唤起系统分享…");
      const shared = await shareAllFiles(files, hintPlat);
      if (shared === "ok") {
        markPubStep(plat, "images");
        alert(
          `已唤起系统分享（${files.length} 张）。请选「相册 / 图库 / 文件 / 下载」一次收下；再按 01→末张顺序上传。`
        );
        return;
      }
      if (shared === "abort") return;

      if (!isMobileLike()) {
        setExportBusy(true, "写入文件夹…");
        const saved = await saveAllToDirectory(files);
        if (saved) {
          markPubStep(plat, "images");
          alert(`已把 ${files.length} 张按序号写入所选文件夹。`);
          return;
        }
        setExportBusy(true, "下载中…");
        await downloadAllFiles(files);
        markPubStep(plat, "images");
        alert(
          `已触发 ${files.length} 张下载（浏览器可能提示「下载多个文件」一次即可）。也可用下方 ZIP。`
        );
        return;
      }

      // 手机不支持多文件分享：底板 + 仍可点「一键分享全部」重试
      await openAlbumSheet(readyCards, files, hintPlat);
      attachFilesToAlbumSheet(files);
      alert(
        "当前浏览器不便一次写入相册。已打开底板：优先点「一键分享全部到系统」；仍不行再逐张长按保存。"
      );
    } catch (e) {
      alert(e.message || String(e));
    } finally {
      setExportBusy(false);
    }
  }

  /** 仅打开逐张长按底板（兜底） */
  async function openAlbumSheetFlow(hintPlat) {
    if (!currentWork) return;
    try {
      const readyCards = await ensureReadyCardsForExport();
      await openAlbumSheet(readyCards, [], hintPlat);
      fetchCardImageFiles(readyCards)
        .then((files) => attachFilesToAlbumSheet(files))
        .catch((e) => console.warn("prefetch files for album sheet failed", e));
    } catch (e) {
      alert(e.message || String(e));
    }
  }

  async function shareAllFromAlbumSheet() {
    const items = albumSheet.items || [];
    if (!items.length) return;
    try {
      const btn = $("album-sheet-share-all");
      if (btn) {
        btn.disabled = true;
        btn.textContent = "准备中…";
      }
      const files = [];
      for (const it of items) {
        let file = it.file;
        if (!file && it.src) {
          const res = await fetch(it.src, { headers: { Authorization: `Bearer ${token()}` } });
          if (!res.ok) throw new Error(`第 ${it.index} 张加载失败`);
          const blob = await res.blob();
          const type = blob.type || "image/jpeg";
          const ext = type.includes("png") ? "png" : "jpg";
          file = new File([blob], `${String(it.index).padStart(2, "0")}.${ext}`, { type });
          it.file = file;
        }
        if (file) files.push(file);
      }
      if (!files.length) throw new Error("没有可分享的图片");
      if (btn) btn.textContent = "唤起分享…";
      const shared = await shareAllFiles(files, albumSheet.plat || "toutiao");
      if (shared === "ok") {
        markPubStep(albumSheet.plat === "douyin" ? "douyin" : "toutiao", "images");
        alert(`已分享 ${files.length} 张。请在系统里选相册/文件保存。`);
        closeAlbumSheet();
        return;
      }
      if (shared === "abort") return;
      alert("系统不支持一次分享多张，请逐张长按大图保存，或点单张分享。");
    } catch (e) {
      alert(e.message || "分享失败");
    } finally {
      const btn = $("album-sheet-share-all");
      if (btn) {
        btn.disabled = false;
        btn.textContent = "一键分享全部到系统";
      }
    }
  }

  function renderPublishImages(cards, w) {
    const box = $("publish-image-list");
    if (!box) return;
    box.innerHTML = "";
    cards
      .filter((c) => cardReady(c) && c.image_url)
      .sort((a, b) => Number(a.index) - Number(b.index))
      .forEach((c) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "album-thumb";
        btn.title = `第${c.index}张 · 点开后长按大图保存到相册`;
        btn.innerHTML = `<span class="no">${c.index}</span><img src="${imgUrl(
          c.image_url,
          w || currentWork,
          true
        )}" alt="card ${c.index}" loading="lazy" decoding="async" /><span class="album-thumb__hint">点开保存</span>`;
        btn.onclick = async () => {
          try {
            // 单张预览不勾整组「存图」；传入 partial 标记
            await openAlbumSheet([c], [], pubUi.plat || "toutiao", { partial: true });
            fetchCardImageFiles([c])
              .then((files) => {
                if (files[0] && albumSheet.items[0]) albumSheet.items[0].file = files[0];
              })
              .catch(() => {});
          } catch (e) {
            alert(e.message || String(e));
          }
        };
        box.appendChild(btn);
      });
  }

  /** 导出顺序：末卡（共鸣问）作 01 封面，再故事 1→n-1 */
  function coverFirstCards(cards) {
    const ready = (cards || [])
      .filter((c) => cardReady(c) && c.image_url)
      .sort((a, b) => Number(a.index) - Number(b.index));
    if (ready.length <= 1) return ready;
    const last = ready[ready.length - 1];
    return [last].concat(ready.slice(0, -1));
  }

  async function fetchCardImageFiles(cards) {
    const ordered = coverFirstCards(cards);
    const files = [];
    for (let i = 0; i < ordered.length; i++) {
      const c = ordered[i];
      const res = await fetch(url(c.image_url), { headers: { Authorization: `Bearer ${token()}` } });
      if (!res.ok) throw new Error(`第 ${c.index} 张下载失败`);
      const blob = await res.blob();
      const type = blob.type || "image/jpeg";
      const ext = type.includes("png") ? "png" : "jpg";
      const name = `${String(i + 1).padStart(2, "0")}.${ext}`;
      files.push(new File([blob], name, { type }));
    }
    return files;
  }

  // events
  let promptItems = [];
  let promptCurrent = "";
  let promptSaved = "";

  function promptDirty() {
    const box = $("prompt-editor-text");
    return !!box && box.value !== promptSaved;
  }

  function renderPromptList() {
    const ul = $("prompt-list");
    if (!ul) return;
    ul.innerHTML = "";
    let group = "";
    promptItems.forEach((item) => {
      if (item.group !== group) {
        group = item.group;
        const label = document.createElement("li");
        label.className = "prompt-group";
        label.textContent = group;
        ul.appendChild(label);
      }
      const li = document.createElement("li");
      li.className =
        "prompt-item" +
        (item.id === promptCurrent ? " active" : "") +
        (item.customized ? " custom" : "");
      li.textContent = item.title + (item.customized ? " · 已改" : "");
      li.onclick = () => selectPrompt(item.id);
      ul.appendChild(li);
    });
  }

  function selectPrompt(id) {
    if (id !== promptCurrent && promptDirty()) {
      if (!confirm("这条还没保存，切换后会丢掉刚才的修改。")) return;
    }
    const item = promptItems.find((row) => row.id === id);
    if (!item) return;
    promptCurrent = id;
    promptSaved = item.text || "";
    $("prompt-editor-title").textContent = item.title;
    $("prompt-editor-hint").textContent = item.hint || "";
    $("prompt-editor-text").value = promptSaved;
    $("prompt-status").textContent = item.customized ? "当前是你改过的版本" : "当前是默认";
    renderPromptList();
  }

  async function openPromptDesk() {
    const data = await api("/api/prompts/catalog");
    promptItems = data.items || [];
    promptCurrent = "";
    promptSaved = "";
    const dlg = $("prompt-desk");
    if (dlg && !dlg.open) dlg.showModal();
    if (promptItems[0]) selectPrompt(promptItems[0].id);
    else renderPromptList();
  }

  $("btn-prompts").onclick = () => {
    openPromptDesk().catch((e) => alert(e.message || String(e)));
  };
  $("prompt-desk-close").onclick = () => {
    if (promptDirty() && !confirm("还有没保存的修改，关闭后会丢掉。")) return;
    $("prompt-desk").close();
  };
  $("prompt-save").onclick = async () => {
    if (!promptCurrent) return;
    const text = $("prompt-editor-text").value;
    try {
      const saved = await api(`/api/prompts/${promptCurrent}`, {
        method: "PUT",
        body: JSON.stringify({ text }),
      });
      const item = promptItems.find((row) => row.id === promptCurrent);
      if (item) {
        item.text = saved.text || "";
        item.customized = !!saved.customized;
        promptSaved = item.text;
        $("prompt-editor-text").value = item.text;
      }
      $("prompt-status").textContent = saved.customized
        ? "已保存，下一轮生成生效"
        : "已恢复成默认";
      renderPromptList();
    } catch (e) {
      alert(e.message || String(e));
    }
  };
  $("prompt-reset").onclick = async () => {
    if (!promptCurrent) return;
    if (!confirm("恢复成代码里的默认提示词？你改过的这一条会被清掉。")) return;
    try {
      const saved = await api(`/api/prompts/${promptCurrent}/reset`, { method: "POST" });
      const item = promptItems.find((row) => row.id === promptCurrent);
      if (item) {
        item.text = saved.text || "";
        item.default_text = saved.text || "";
        item.customized = false;
        promptSaved = item.text;
        $("prompt-editor-text").value = item.text;
      }
      $("prompt-status").textContent = "已恢复默认";
      renderPromptList();
    } catch (e) {
      alert(e.message || String(e));
    }
  };

  $("btn-token").onclick = openTokenDialog;
  $("btn-logout").onclick = async () => {
    try {
      if (token()) await api("/api/auth/logout", { method: "POST" });
    } catch (_) {
      /* ignore */
    }
    localStorage.removeItem(TOKEN_KEY);
    stopPoll();
    currentId = null;
    currentWork = null;
    showLogin();
  };
  $("token-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const username = ($("login-user").value || "").trim();
    const password = ($("login-pass").value || "").trim();
    if (!username || !password) {
      showLogin("请填写用户名和密码");
      return;
    }
    try {
      $("loginBtn").disabled = true;
      const res = await fetch(url("/api/auth/login"), {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = data.detail;
        const msg = typeof detail === "string" ? detail : "用户名或密码错误";
        throw new Error(msg);
      }
      if (!data.token) throw new Error("登录失败：未返回令牌");
      setToken(data.token);
      showDesk();
      clearWorkbench();
      await loadList();
    } catch (e) {
      localStorage.removeItem(TOKEN_KEY);
      showLogin(e.message || "登录失败");
    } finally {
      if ($("loginBtn")) $("loginBtn").disabled = false;
    }
  };

  function setComposerMode(mode) {
    document.querySelectorAll(".mode-chip").forEach((btn) => {
      const on = btn.dataset.mode === mode;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".composer-panel").forEach((panel) => {
      panel.classList.toggle("hidden", panel.dataset.panel !== mode);
    });
  }

  document.querySelectorAll(".mode-chip").forEach((btn) => {
    btn.onclick = () => {
      const mode = btn.dataset.mode || "random";
      setComposerMode(mode);
      if (mode === "manual") $("manual-story")?.focus();
      if (mode === "inspiration") $("inspiration")?.focus();
    };
  });

  function ensureToken() {
    if (!token()) {
      openTokenDialog();
      return false;
    }
    return true;
  }

  async function createWork(payload, busyButtons) {
    if (!ensureToken()) return null;
    const buttons = (busyButtons || []).filter(Boolean);
    buttons.forEach((b) => {
      b.disabled = true;
    });
    try {
      const w = await api("/api/works", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      await openWork(w.id);
      await loadList();
      return w;
    } catch (e) {
      alert(e.message);
      return null;
    } finally {
      buttons.forEach((b) => {
        b.disabled = false;
      });
    }
  }

  async function createRandomStory() {
    await createWork({ mode: "random" }, [$("btn-random"), $("btn-empty-random")]);
  }

  $("btn-random").onclick = createRandomStory;
  $("btn-empty-random").onclick = createRandomStory;
  $("btn-empty-manual").onclick = () => {
    setComposerMode("manual");
    $("manual-story")?.focus();
    $("composer")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  $("btn-new-work").onclick = () => {
    closeDrawers();
    clearWorkbench();
    setComposerMode("random");
    $("stream-scroll")?.scrollTo({ top: 0, behavior: "smooth" });
  };

  $("btn-manual").onclick = async () => {
    const title = ($("manual-title").value || "").trim();
    const story = ($("manual-story").value || "").trim();
    if (story.length < 40) {
      alert("故事至少 40 字");
      return;
    }
    if (title.length > 40) {
      alert("标题不超过 40 字");
      return;
    }
    const w = await createWork({ mode: "manual", title, story }, [$("btn-manual")]);
    if (w) {
      $("manual-title").value = "";
      $("manual-story").value = "";
    }
  };

  $("btn-create").onclick = async () => {
    const inspiration = $("inspiration").value.trim();
    if (inspiration.length < 2) {
      alert("请先写一句灵感");
      return;
    }
    const w = await createWork({ mode: "inspiration", inspiration }, [$("btn-create")]);
    if (w) $("inspiration").value = "";
  };

  $("btn-stop").onclick = async () => {
    if (!currentId || cancelling) return;
    cancelling = true;
    $("btn-stop").disabled = true;
    setRunBadge(
      "running",
      "正在取消…",
      "已通知服务端；将在下一检查点停止。已发出的上游请求可能仍计费"
    );
    try {
      await api(`/api/works/${currentId}/cancel`, { method: "POST" });
      // 继续轮询直到落到失败/就绪，避免「取消后看不到结果」
      startPoll();
      await refreshWork(currentId, false);
      await loadList();
    } catch (e) {
      setRunBadge(
        "failed",
        "取消失败",
        (e && e.message) || "取消接口失败；服务端任务可能仍在跑"
      );
    } finally {
      cancelling = false;
      if (currentWork) syncRunForWork(currentWork);
    }
  };

  $("btn-rail-toggle").onclick = () => openDrawer("rail");
  $("btn-aside-toggle").onclick = () => openDrawer("aside");
  $("btn-aside-close").onclick = closeDrawers;
  $("drawer-mask").onclick = closeDrawers;

  $("btn-prompt-copy").onclick = () => copyText($("prompt-final").value || "");
  $("btn-prompt-preview").onclick = async () => {
    try {
      const scene = $("prompt-scene").value.trim();
      const packed = await api("/api/prompts/preview", {
        method: "POST",
        body: JSON.stringify({ scene, characters: (currentWork && currentWork.characters) || "" }),
      });
      $("prompt-final").value = packed.final_prompt || "";
    } catch (e) {
      alert(e.message);
    }
  };
  $("btn-prompt-save-regen").onclick = async () => {
    const index = Number($("prompt-card-index").value || 0);
    if (!index) return;
    try {
      await api(`/api/works/${currentId}/cards/${index}/prompt`, {
        method: "PUT",
        body: JSON.stringify({
          scene_prompt: $("prompt-scene").value,
          final_prompt: $("prompt-final").value,
        }),
      });
      $("prompt-dialog").close();
      await api(`/api/works/${currentId}/cards/${index}/regen`, { method: "POST" });
      await refreshWork(currentId, false);
    } catch (e) {
      alert(e.message);
    }
  };

  document.querySelectorAll(".plat-tab").forEach((tab) => {
    tab.onclick = () => setPlatform(tab.dataset.plat);
  });

  $("btn-copy-toutiao").onclick = async () => {
    if (!currentWork) return;
    await copyText(toutiaoCopyText(currentWork));
    markPubStep("toutiao", "copy");
  };

  $("btn-copy-douyin").onclick = async () => {
    if (!currentWork) return;
    await copyText(douyinCopyText(currentWork));
    markPubStep("douyin", "copy");
  };

  $("btn-share-images").onclick = () => shareImagesFlow("toutiao");
  $("btn-share-images-dy").onclick = () => shareImagesFlow("douyin");
  if ($("btn-album-sheet")) {
    $("btn-album-sheet").onclick = () => openAlbumSheetFlow("toutiao");
  }
  if ($("btn-album-sheet-dy")) {
    $("btn-album-sheet-dy").onclick = () => openAlbumSheetFlow("douyin");
  }

  if ($("album-sheet-close")) {
    $("album-sheet-close").onclick = () => closeAlbumSheet();
  }
  if ($("album-sheet-share-all")) {
    $("album-sheet-share-all").onclick = () => shareAllFromAlbumSheet();
  }
  if ($("album-sheet-done")) {
    $("album-sheet-done").onclick = () => {
      markAlbumImagesStepIfComplete();
      closeAlbumSheet();
    };
  }
  if ($("album-sheet-prev")) {
    $("album-sheet-prev").onclick = () => {
      if (albumSheet.index > 0) {
        albumSheet.index -= 1;
        renderAlbumSheet();
      }
    };
  }
  if ($("album-sheet-next")) {
    $("album-sheet-next").onclick = () => {
      if (albumSheet.index >= albumSheet.items.length - 1) {
        markAlbumImagesStepIfComplete();
        closeAlbumSheet();
        return;
      }
      albumSheet.index += 1;
      renderAlbumSheet();
    };
  }
  if ($("album-sheet-share")) {
    $("album-sheet-share").onclick = async () => {
      const cur = albumSheet.items[albumSheet.index];
      if (!cur) return;
      try {
        let file = cur.file;
        if (!file && cur.src) {
          const res = await fetch(cur.src, { headers: { Authorization: `Bearer ${token()}` } });
          if (!res.ok) throw new Error("图片加载失败");
          const blob = await res.blob();
          const type = blob.type || "image/jpeg";
          const ext = type.includes("png") ? "png" : "jpg";
          file = new File([blob], `${String(cur.index).padStart(2, "0")}.${ext}`, { type });
          cur.file = file;
        }
        const ok = await shareOneFile(file);
        if (!ok) {
          alert("当前浏览器不支持系统分享，请直接长按上方大图保存到相册。");
        }
      } catch (e) {
        alert(e.message || "分享失败，请长按图片保存");
      }
    };
  }

  document.querySelectorAll('a[href*="mp.toutiao.com"]').forEach((a) => {
    a.addEventListener("click", () => markPubStep("toutiao", "open"));
  });
  document.querySelectorAll('a[href*="creator.douyin.com"]').forEach((a) => {
    a.addEventListener("click", () => markPubStep("douyin", "open"));
  });

  $("btn-copy-title").onclick = () => {
    if (currentWork) copyText(currentWork.title || "");
  };
  $("btn-copy-body").onclick = () => {
    if (!currentWork) return;
    const topics = (currentWork.topics || []).map((t) => "#" + t).join(" ");
    const body = [currentWork.story, topics].filter(Boolean).join("\n\n");
    copyText(body);
  };

  $("btn-download-zip").onclick = async (ev) => {
    ev.preventDefault();
    if (!currentId) return;
    try {
      const res = await api(`/api/works/${currentId}/publish.zip`);
      const blob = await res.blob();
      const obj = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = obj;
      a.download = `weishu_${currentId}.zip`;
      a.click();
      URL.revokeObjectURL(obj);
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-done").onclick = async () => {
    try {
      await api(`/api/works/${currentId}/done`, { method: "POST" });
      await refreshWork(currentId, false);
      await loadList();
    } catch (e) {
      alert(e.message);
    }
  };

  // wire hidden buttons for any leftover refs (no-op safety)
  ["btn-approve-story", "btn-reject-story", "btn-regen-story", "btn-approve-cards", "btn-recompose-cards", "btn-regen-cards"].forEach(
    (id) => {
      const el = $(id);
      if (el) el.onclick = () => {};
    }
  );

  if (!token()) {
    showLogin();
  } else {
    showDesk();
    clearWorkbench();
    loadList().catch(() => showLogin("请重新登录"));
  }
})();
