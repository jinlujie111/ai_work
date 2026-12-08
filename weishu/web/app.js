(() => {
  const TOKEN_KEY = "weishu_token";
  let currentId = null;
  let currentWork = null;
  let pollTimer = null;
  let trackingStopped = false;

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

  function statusLabel(s) {
    const map = {
      draft: "草稿",
      story_generating: "写故事中",
      story_ready: "待审故事",
      story_failed: "故事失败",
      story_approved: "故事已通过",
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
    return s === "story_generating" || s === "cards_generating" || s === "draft" || s === "story_approved";
  }

  function setRunBadge(mode, title, sub) {
    const badge = $("run-badge");
    badge.dataset.mode = mode || "idle";
    $("run-title").textContent = title;
    $("run-sub").textContent = sub || "";
    const stop = $("btn-stop");
    const canStop = !!currentId && busyStatus((currentWork && currentWork.status) || "") && !trackingStopped;
    stop.disabled = !canStop;
  }

  function stopPoll() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startPoll() {
    stopPoll();
    trackingStopped = false;
    pollTimer = setInterval(() => {
      if (currentId && !trackingStopped) refreshWork(currentId, false);
    }, 2500);
  }

  function closeDrawers() {
    document.querySelector(".rail")?.classList.remove("open");
    $("aside")?.classList.remove("open");
    const mask = $("drawer-mask");
    mask.classList.add("hidden");
    mask.hidden = true;
  }

  function openDrawer(which) {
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
        const needs = ["story_ready", "cards_ready"].includes(w.status);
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
    trackingStopped = false;
    await refreshWork(id, true);
    startPoll();
    loadList();
  }

  async function refreshWork(id, scrollStream) {
    try {
      const w = await api(`/api/works/${id}`);
      currentWork = w;
      renderWorkbench(w, scrollStream);
    } catch (e) {
      setRunBadge("failed", "加载失败", e.message);
    }
  }

  function syncRunForWork(w) {
    if (trackingStopped) {
      setRunBadge("stopped", "已停止跟踪", "服务端可能仍在生成；点作品可继续查看");
      return;
    }
    const s = w.status;
    const progress = w.progress_message || "";
    if (s === "story_generating" || s === "draft") {
      setRunBadge("running", "正在写故事", progress || "大约十几秒");
    } else if (s === "story_ready") {
      setRunBadge("needs", "1 件事在等你", "审故事：通过后才会分镜出图");
    } else if (s === "story_failed") {
      setRunBadge("failed", "故事失败", w.error_message || "可打回或重写");
    } else if (s === "cards_generating" || s === "story_approved") {
      const cards = w.cards || [];
      const ready = cards.filter((c) => c.image_url || c.status === "ready").length;
      const total = cards.length || "…";
      setRunBadge("running", "正在分镜出图", progress || `已就绪 ${ready}/${total}`);
    } else if (s === "cards_ready") {
      setRunBadge("needs", "1 件事在等你", "审图文：通过后打包发布素材");
    } else if (s === "cards_failed") {
      setRunBadge("failed", "部分出图失败", progress || "可单卡重画或整组重来");
    } else if (s === "publish_ready") {
      setRunBadge("idle", "可发平台", "头条微头条 / 抖音图文：复制 → 存图 → App 粘贴");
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

  function renderStream(w) {
    const root = $("run-stream");
    const empty = $("stream-empty");
    root.innerHTML = "";
    empty.classList.add("hidden");
    root.classList.remove("hidden");

    const s = w.status;
    const cards = w.cards || [];
    const ready = cards.filter((c) => c.image_url || c.status === "ready").length;

    // 1 inspiration
    root.appendChild(
      stepEl({
        kind: "auto",
        icon: "1",
        label: "收到灵感",
        meta: `#${w.id}`,
        result: (w.inspiration || "").slice(0, 80),
        bodyHtml: `<pre>${escapeHtml(w.inspiration || "")}</pre>`,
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
        "cards_generating",
        "cards_ready",
        "cards_failed",
        "publish_ready",
        "done",
      ].includes(s);

    if (storyVisible) {
      const needApprove = s === "story_ready";
      const topics = (w.topics || []).map((t) => `<span>#${escapeHtml(t)}</span>`).join("");
      const approval = needApprove
        ? `<div class="approval">
            <h4>待你确认</h4>
            <p><strong>要做什么</strong>：通过后进入分镜出图（会消耗生图额度）。<br/>
            <strong>影响</strong>：确认标题、正文与话题是否可发。<br/>
            <strong>凭什么</strong>：下方完整故事正文。</p>
            <div class="actions">
              <button type="button" class="danger" data-act="reject-story">打回重写</button>
              <button type="button" class="ghost" data-act="regen-story">仅重写故事</button>
              <button type="button" class="primary" data-act="approve-story">通过并分镜出图</button>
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
          bodyHtml: `<div class="story-block"><h3>${escapeHtml(w.title || "")}</h3><pre>${escapeHtml(
            w.story || ""
          )}</pre><div class="topics">${topics}</div></div>${approval}`,
          open: needApprove || ["story_approved", "cards_generating"].includes(s),
        })
      );
    }

    if (["cards_generating", "story_approved"].includes(s)) {
      root.appendChild(
        stepEl({
          kind: "auto",
          icon: "…",
          label: "分镜出图中",
          meta: `${ready}/${cards.length || "…"}`,
          result: w.progress_message || "出图中（逐张或组图）+ 本地压旁白",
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
          const rawSrc = c.raw_image_url ? `${url(c.raw_image_url)}?t=${Date.now()}` : "";
          const composedSrc = c.image_url ? `${url(c.image_url)}?t=${Date.now()}` : "";
          const imgSrc = composedSrc || rawSrc;
          const isReady = !!(c.image_url || c.status === "ready");
          const img = imgSrc
            ? `<img src="${imgSrc}" alt="card ${c.index}" ${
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
            <div class="cap">${escapeHtml(c.caption || "")}</div>
            ${img}${btns}
          </article>`;
        })
        .join("");

      const approval = needCards
        ? `<div class="approval">
            <h4>${s === "cards_failed" ? "部分失败 · 仍可处理" : "图文待审"}</h4>
            <p><strong>要做什么</strong>：确认分镜后打包发布素材。<br/>
            <strong>影响</strong>：通过后可复制文案并保存图片发头条。<br/>
            <strong>凭什么</strong>：上方分镜条（成片优先）。</p>
            <div class="actions">
              <button type="button" class="ghost" data-act="recompose">补压旁白</button>
              <button type="button" class="ghost" data-act="regen-cards">整组重来</button>
              <button type="button" class="primary" data-act="approve-cards">图文通过，做发布包</button>
            </div>
          </div>`
        : "";

      const step = stepEl({
        kind: needCards ? (s === "cards_failed" ? "failed" : "needs") : "auto",
        icon: needCards ? (s === "cards_failed" ? "!" : "?") : "✓",
        label: needCards ? (s === "cards_failed" ? "出图部分失败" : "图文待审") : "分镜已就绪",
        meta: `${ready}/${cards.length} 张`,
        result: w.progress_message || "",
        bodyHtml: `<div class="cards-strip">${strip}</div>${approval}`,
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
          result: "右侧可选头条 / 抖音，分别复制文案并存图",
          bodyHtml: `<p class="muted">个人号无官方直发：头条发微头条、抖音发图文，均在 App/创作后台人工粘贴。不要用模拟点击代发。</p>
            <div class="actions">
              <button type="button" class="primary" data-act="focus-publish">打开右侧发布</button>
            </div>`,
          open: true,
        })
      );
    }

    bindStreamActions(root);
    const scroller = $("stream-scroll");
    if (scrollStream !== false) {
      scroller.scrollTop = scroller.scrollHeight;
    }
  }

  function bindStreamActions(root) {
    root.querySelectorAll("[data-act]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const act = btn.getAttribute("data-act");
        const index = Number(btn.getAttribute("data-index") || 0);
        try {
          if (act === "approve-story") {
            const hasCards = (currentWork && currentWork.cards && currentWork.cards.length) || 0;
            let force = "";
            if (hasCards) {
              if (
                !confirm(
                  `已有 ${hasCards} 张分镜/出图。再次通过将整组重分镜并覆盖旧图，且消耗额度。确定继续？`
                )
              ) {
                return;
              }
              force = "&force=1";
            } else if (!confirm("通过后将分镜出图，会消耗生图额度。确定？")) {
              return;
            }
            await api(`/api/works/${currentId}/story/approve?with_images=true${force}`, {
              method: "POST",
            });
          } else if (act === "reject-story") {
            const reason = prompt("打回原因（可空）") || "";
            await api(`/api/works/${currentId}/story/reject`, {
              method: "POST",
              body: JSON.stringify({ reason }),
            });
          } else if (act === "regen-story") {
            await api(`/api/works/${currentId}/story/regen`, { method: "POST" });
          } else if (act === "approve-cards") {
            const cards = (currentWork && currentWork.cards) || [];
            const ready = cards.filter((c) => c.image_url || c.status === "ready").length;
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
            await api(`/api/works/${currentId}/cards/recompose`, { method: "POST" });
            alert("旁白已重新压到图片上");
          } else if (act === "regen-cards") {
            if (!confirm("整组重新分镜出图？将覆盖现有分镜与图片，并消耗额度。")) return;
            await api(`/api/works/${currentId}/cards/generate?with_images=true`, { method: "POST" });
          } else if (act === "prompt") {
            await openPromptDialog(index);
            return;
          } else if (act === "regen-card") {
            await api(`/api/works/${currentId}/cards/${index}/regen`, { method: "POST" });
          } else if (act === "focus-publish") {
            openDrawer("aside");
            return;
          }
          await refreshWork(currentId, true);
          await loadList();
        } catch (e) {
          alert(e.message);
        }
      });
    });
  }

  function renderAside(w) {
    $("aside-idle").classList.add("hidden");
    $("aside-body").classList.remove("hidden");

    const cards = w.cards || [];
    const ready = cards.filter((c) => c.image_url || c.status === "ready").length;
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
    grid.innerHTML = "";
    cards.forEach((c) => {
      const src = c.image_url || c.raw_image_url;
      const tile = document.createElement(src ? "a" : "div");
      tile.className = "tile";
      if (src) {
        tile.href = url(src);
        tile.target = "_blank";
        tile.rel = "noopener";
        tile.innerHTML = `<span class="no">${c.index}</span><img src="${url(src)}?t=${Date.now()}" alt="" />`;
      } else {
        tile.innerHTML = `<span class="no">${c.index}</span>`;
        tile.style.minHeight = "80px";
      }
      grid.appendChild(tile);
    });

    const showPub = ["publish_ready", "done"].includes(w.status);
    $("aside-publish").classList.toggle("hidden", !showPub);
    if (showPub) {
      document.querySelectorAll(".pub-steps li").forEach((li) => li.classList.remove("done"));
      setPlatform("toutiao");
      renderPublishImages(cards);
      $("btn-download-zip").href = url(`/api/works/${w.id}/publish.zip`);
    }
  }

  function clearWorkbench() {
    currentId = null;
    currentWork = null;
    stopPoll();
    $("run-stream").classList.add("hidden");
    $("run-stream").innerHTML = "";
    $("stream-empty").classList.remove("hidden");
    $("aside-idle").classList.remove("hidden");
    $("aside-body").classList.add("hidden");
    setRunBadge("idle", "就绪", "写一句灵感，开始一组头条图文");
    $("btn-stop").disabled = true;
  }

  function renderWorkbench(w, scrollStream) {
    syncRunForWork(w);
    renderStream(w);
    renderAside(w);
    if (scrollStream === false) {
      /* keep scroll */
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
  }

  function setPlatform(plat) {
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
    objectUrls: [],
  };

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
    (albumSheet.objectUrls || []).forEach((u) => {
      try {
        URL.revokeObjectURL(u);
      } catch (_) {
        /* ignore */
      }
    });
    albumSheet.objectUrls = [];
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
    img.src = cur.src;
    img.alt = `第 ${cur.index} 张，长按保存到相册`;
    if (badge) badge.textContent = `${i + 1}/${items.length} · 第${cur.index}张`;
    if (prev) prev.disabled = i <= 0;
    if (next) {
      next.textContent = i >= items.length - 1 ? "完成" : "下一张";
      next.disabled = false;
    }
    const tip = $("album-sheet-tip");
    if (tip) {
      tip.textContent =
        "小米：长按大图 →「保存图片」或「添加到相册」。存完点「下一张」，按 01→末张顺序保存。";
    }
  }

  async function openAlbumSheet(files, hintPlat) {
    closeAlbumSheet();
    const items = [];
    const objectUrls = [];
    for (const f of files) {
      const src = URL.createObjectURL(f);
      objectUrls.push(src);
      const m = String(f.name || "").match(/^(\d+)/);
      items.push({
        src,
        file: f,
        index: m ? Number(m[1]) : items.length + 1,
      });
    }
    albumSheet = { plat: hintPlat || "toutiao", items, index: 0, objectUrls };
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

  async function shareImagesFlow(hintPlat) {
    if (!currentWork) return;
    try {
      let cards = currentWork.cards || [];
      let withComposed = cards.filter((c) => c.image_url).length;
      if (!withComposed && cards.some((c) => c.raw_image_url)) {
        await api(`/api/works/${currentId}/cards/recompose`, { method: "POST" });
        await refreshWork(currentId, false);
        cards = currentWork.cards || [];
        withComposed = cards.filter((c) => c.image_url).length;
      }
      const files = await fetchCardImageFiles(cards);
      if (!files.length) {
        alert(
          withComposed
            ? "成片下载失败，请刷新后重试"
            : "还没有可分享的成片。请先出图完成，再点「补压旁白」或存到相册。"
        );
        return;
      }

      const shareText =
        hintPlat === "douyin"
          ? "按序号保存到相册后，打开抖音发图文上传"
          : "按序号保存到相册后，打开今日头条发微头条上传";

      // 手机（含小米）：优先整组系统分享；失败则逐张长按存相册
      if (isMobileLike()) {
        try {
          if (navigator.canShare && navigator.canShare({ files })) {
            await navigator.share({
              files,
              title: currentWork.title || "微述图集",
              text: shareText,
            });
            markPubStep(hintPlat === "douyin" ? "douyin" : "toutiao", "images");
            return;
          }
        } catch (e) {
          if (!(e && e.name === "AbortError")) {
            console.warn("share files failed, fallback album sheet", e);
          } else {
            return;
          }
        }
        await openAlbumSheet(files, hintPlat);
        return;
      }

      // 桌面：尝试分享，否则触发下载
      try {
        if (navigator.canShare && navigator.canShare({ files })) {
          await navigator.share({
            files,
            title: currentWork.title || "微述图集",
            text: shareText,
          });
          markPubStep(hintPlat === "douyin" ? "douyin" : "toutiao", "images");
          return;
        }
      } catch (_) {
        /* fall through */
      }
      for (const f of files) {
        const obj = URL.createObjectURL(f);
        const a = document.createElement("a");
        a.href = obj;
        a.download = f.name;
        a.click();
        URL.revokeObjectURL(obj);
        await new Promise((r) => setTimeout(r, 250));
      }
      markPubStep(hintPlat === "douyin" ? "douyin" : "toutiao", "images");
      alert("已按顺序下载。小米手机请用「存到手机相册」长按保存到图库。");
    } catch (e) {
      alert(e.message || String(e));
    }
  }

  function renderPublishImages(cards) {
    const box = $("publish-image-list");
    if (!box) return;
    box.innerHTML = "";
    cards
      .filter((c) => c.image_url)
      .sort((a, b) => Number(a.index) - Number(b.index))
      .forEach((c) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "album-thumb";
        btn.title = `第${c.index}张 · 点开后长按保存到相册`;
        btn.innerHTML = `<span class="no">${c.index}</span><img src="${url(
          c.image_url
        )}?t=${Date.now()}" alt="card ${c.index}" /><span class="album-thumb__hint">长按保存</span>`;
        btn.onclick = async () => {
          try {
            const files = await fetchCardImageFiles([c]);
            if (!files.length) throw new Error("图片加载失败");
            await openAlbumSheet(files, "toutiao");
          } catch (e) {
            alert(e.message || String(e));
          }
        };
        box.appendChild(btn);
      });
  }

  async function fetchCardImageFiles(cards) {
    const sorted = (cards || [])
      .filter((c) => c.image_url)
      .sort((a, b) => Number(a.index) - Number(b.index));
    const files = [];
    for (const c of sorted) {
      const res = await fetch(url(c.image_url), { headers: { Authorization: `Bearer ${token()}` } });
      if (!res.ok) throw new Error(`第 ${c.index} 张下载失败`);
      const blob = await res.blob();
      const type = blob.type || "image/jpeg";
      const ext = type.includes("png") ? "png" : "jpg";
      files.push(new File([blob], `${String(c.index).padStart(2, "0")}.${ext}`, { type }));
    }
    return files;
  }

  // events
  $("btn-token").onclick = openTokenDialog;
  $("btn-logout").onclick = () => {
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

  $("btn-create").onclick = async () => {
    const inspiration = $("inspiration").value.trim();
    if (inspiration.length < 2) {
      alert("请先写一句灵感");
      return;
    }
    if (!token()) {
      openTokenDialog();
      return;
    }
    try {
      $("btn-create").disabled = true;
      const w = await api("/api/works", {
        method: "POST",
        body: JSON.stringify({ inspiration }),
      });
      $("inspiration").value = "";
      await openWork(w.id);
      await loadList();
    } catch (e) {
      alert(e.message);
    } finally {
      $("btn-create").disabled = false;
    }
  };

  $("btn-stop").onclick = async () => {
    trackingStopped = true;
    stopPoll();
    setRunBadge("stopped", "正在请求取消…", "将通知服务端在下一检查点停止；已发出的 API 仍可能计费");
    $("btn-stop").disabled = true;
    if (!currentId) return;
    try {
      await api(`/api/works/${currentId}/cancel`, { method: "POST" });
      setRunBadge(
        "stopped",
        "已请求取消",
        "服务端将尽快停下；已在途的生图/LLM 请求可能仍计费。点左侧作品可继续查看"
      );
      await refreshWork(currentId, false);
      await loadList();
    } catch (e) {
      setRunBadge(
        "stopped",
        "已停止前端跟踪",
        (e && e.message) || "取消接口失败；服务端任务可能仍在跑"
      );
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

  if ($("album-sheet-close")) {
    $("album-sheet-close").onclick = () => closeAlbumSheet();
  }
  if ($("album-sheet-done")) {
    $("album-sheet-done").onclick = () => {
      markPubStep(albumSheet.plat === "douyin" ? "douyin" : "toutiao", "images");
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
        markPubStep(albumSheet.plat === "douyin" ? "douyin" : "toutiao", "images");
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
        const ok = await shareOneFile(cur.file);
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
